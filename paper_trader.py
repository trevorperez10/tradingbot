"""Paper-trading loop: scan for edges, wait out simulated latency, re-check, log fills.

Each tick:
  1. Pull sharp markets, devig them, and read every linked Kalshi book.
  2. Size each candidate with engine.size_order. A positive size is a signal.
  3. Every signal gets its own latency drawn from latency_range. Orders are in
     flight concurrently, so we wait until each one's arrival time in order.
  4. On arrival, re-read the book and re-size against it. We act as a limit order:
     only levels at or below the original worst price, and at most the dollars
     committed at signal time. Fair value stays the signal-time number, which
     is all we knew when we sent the order.
  5. Log the fill to SQLite. Exposure and cash update immediately.

By default the run uses a simulated clock: sleeps advance time instantly, so a
10-minute session finishes in seconds. Pass --realtime to sleep for real.
"""

from __future__ import annotations

import argparse
import logging
import time
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Protocol

import numpy as np

import engine
import view_logs
from database import PaperTrade, TradeDB
from engine import SizingConfig, SizingResult
from kalshi_client import KalshiClient, KalshiMarket, KalshiRestClient, MockKalshiClient, OrderBook
from mock_world import MockWorld
from odds_client import MockOddsClient, OddsClient, SharpMarket

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TraderConfig:
    bankroll: float = 1000.0
    sizing: SizingConfig = field(default_factory=SizingConfig)
    max_exposure_per_ticker: float = 50.0   # total open dollars per Kalshi market
    latency_range: tuple[float, float] = (1.0, 1.5)
    poll_interval: float = 1.0
    sports: tuple[str, ...] | None = ("tennis", "esports")
    max_edge: float | None = None           # skip when the best ask's edge is above this (likely a stale fair value)
    min_fair: float | None = None           # skip sides whose fair value is below this (underdogs)

    def __post_init__(self):
        lo, hi = self.latency_range
        if not 0 <= lo <= hi:
            raise ValueError(f"latency_range must satisfy 0 <= min <= max, got {self.latency_range}")
        if self.poll_interval <= 0:
            raise ValueError("poll_interval must be > 0")


class SimClock:
    """Simulated time: sleep() advances the clock instantly."""

    def __init__(self, t: float = 0.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def sleep(self, dt: float) -> None:
        self.t += max(0.0, dt)


class Settler(Protocol):
    def winner(self, event_id: str) -> int | None: ...


class MockSettler:
    """Resolves each mock event once and caches it, so both sides agree."""

    def __init__(self, world: MockWorld):
        self.world = world
        self._winners: dict[str, int] = {}

    def winner(self, event_id: str) -> int | None:
        if event_id not in self._winners:
            self._winners[event_id] = self.world.settle(event_id)
        return self._winners[event_id]


@dataclass
class Signal:
    market: KalshiMarket
    sharp: SharpMarket
    fair_prob: float
    book: OrderBook
    order: SizingResult
    signal_time: float
    latency: float


@dataclass
class RunSummary:
    run_id: str
    ticks: int = 0
    checks: int = 0
    signals: int = 0
    fills: int = 0
    contracts: int = 0
    cost: float = 0.0
    skips: Counter = field(default_factory=Counter)
    settled: int = 0
    pnl: float = 0.0

    def __str__(self) -> str:
        lines = [
            f"run {self.run_id}: {self.ticks} ticks, {self.checks} book checks",
            f"  signals {self.signals}  fills {self.fills}  "
            f"fill rate {self.fills / self.signals:.0%}" if self.signals else "  no signals",
            f"  contracts {self.contracts}  cost ${self.cost:,.2f}",
        ]
        decayed = {k: v for k, v in self.skips.items() if k.startswith("after_latency")}
        if decayed:
            lines.append("  lost after latency: " + ", ".join(f"{k.split(':')[1]}={v}" for k, v in decayed.items()))
        if self.settled:
            lines.append(f"  settled {self.settled}  P&L ${self.pnl:+,.2f}  ROI {self.pnl / self.cost:+.1%}")
        return "\n".join(lines)


class PaperTrader:
    def __init__(
        self,
        odds: OddsClient,
        kalshi: KalshiClient,
        db: TradeDB,
        config: TraderConfig = TraderConfig(),
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        seed: int | None = None,
        run_id: str | None = None,
        recheck: Callable[[SharpMarket], SharpMarket | None] | None = None,
        on_quote: Callable[[KalshiMarket, SharpMarket, OrderBook], None] | None = None,
        on_execute: Callable[[Signal, OrderBook | None], None] | None = None,
    ):
        self.odds, self.kalshi, self.db, self.config = odds, kalshi, db, config
        self.recheck = recheck  # optional fresh price for a signal found against a cached line
        self.on_quote = on_quote  # optional observer of every Kalshi vs book comparison
        self.on_execute = on_execute  # optional observer of each signal when its order arrives, with the book then
        self.clock, self.sleep = clock, sleep
        self.rng = np.random.default_rng(seed)
        self.run_id = run_id or uuid.uuid4().hex[:8]
        self.summary = RunSummary(self.run_id)
        self.cash = config.bankroll
        # Scoped to this run: mock event ids repeat across runs with different seeds.
        self.exposure: dict[str, float] = db.open_exposure_by_ticker(self.run_id)
        self.cash -= sum(self.exposure.values())  # non-zero only when resuming a run with open trades
        self.markets = self._linked_markets()
        self._t0 = clock()
        self._wall0 = datetime.now(timezone.utc)

    def now(self) -> datetime:
        return self._wall0 + timedelta(seconds=self.clock() - self._t0)

    def run(self, duration_s: float) -> RunSummary:
        end = self.clock() + duration_s
        while self.clock() < end:
            started = self.clock()
            self.tick()
            self.sleep(max(0.0, self.config.poll_interval - (self.clock() - started)))
        return self.summary

    def tick(self) -> list[str]:
        self.summary.ticks += 1
        return self.execute(self.scan())

    def _linked_markets(self) -> list[KalshiMarket]:
        # Only markets linked to a sharp event (event_id/outcome_index set) are tradable.
        return [m for m in self.kalshi.list_markets() if m.event_id is not None]

    def _fair(self, sm: SharpMarket) -> list[float] | tuple[float, ...]:
        cached = getattr(self.odds, "fair_probs", None)  # BudgetedOddsClient caches devigged probs
        return (cached(sm.event_id) if callable(cached) else None) or sm.fair_probs

    def scan(self) -> list[Signal]:
        self.markets = self._linked_markets()  # live links change as matches enter the window
        sharp = {m.event_id: m for m in self.odds.get_markets(self.config.sports)}
        signals = []
        for market in self.markets:
            sm = sharp.get(market.event_id)
            if sm is None:
                continue
            self.summary.checks += 1
            room = self._room(market.ticker)
            if room < 0.01:
                self.summary.skips["exposure_cap"] += 1
                continue
            book = self._read_book(market.ticker)
            if book is None:
                continue
            fair = self._fair(sm)[market.outcome_index]
            if self.on_quote is not None:
                self.on_quote(market, sm, book)
            if self.config.min_fair is not None and fair < self.config.min_fair:
                self.summary.skips["below_min_fair"] += 1
                continue
            best = book.best_ask
            if (self.config.max_edge is not None and best is not None
                    and engine.edge(fair, best + engine.fee_per_contract(best, self.config.sizing.fee_rate))
                    > self.config.max_edge):
                self.summary.skips["above_max_edge"] += 1
                continue
            order = engine.size_order(fair, book.yes_asks, self.cash, replace(self.config.sizing, max_stake=room),
                                          existing_cost=self.exposure.get(market.ticker, 0.0))
            if not order.should_trade:
                self.summary.skips[order.reason] += 1
                continue
            if self.recheck is not None:
                sm = self.recheck(sm)
                if sm is None:
                    self.summary.skips["recheck_no_line"] += 1
                    continue
                fair = sm.fair_probs[market.outcome_index]
                order = engine.size_order(fair, book.yes_asks, self.cash,
                                          replace(self.config.sizing, max_stake=room),
                                          existing_cost=self.exposure.get(market.ticker, 0.0))
                if not order.should_trade:
                    self.summary.skips[f"recheck_{order.reason}"] += 1
                    continue
            signals.append(Signal(market, sm, fair, book, order, self.clock(),
                                  float(self.rng.uniform(*self.config.latency_range))))
        self.summary.signals += len(signals)
        return signals

    def execute(self, signals: list[Signal]) -> list[str]:
        trade_ids = []
        for sig in sorted(signals, key=lambda s: s.signal_time + s.latency):
            self.sleep(max(0.0, sig.signal_time + sig.latency - self.clock()))
            ticker = sig.market.ticker
            book = self._read_book(ticker)
            if self.on_execute is not None:
                self.on_execute(sig, book)
            if book is None:
                continue
            limit = max(price for price, _ in sig.order.fills)
            asks = [lvl for lvl in book.yes_asks if lvl.price <= limit + 1e-9]
            budget = min(sig.order.total_cost, self._room(ticker))
            fill = engine.size_order(sig.fair_prob, asks, self.cash, replace(self.config.sizing, max_stake=budget),
                                      existing_cost=self.exposure.get(ticker, 0.0))
            if not fill.should_trade:
                self.summary.skips[f"after_latency:{fill.reason}"] += 1
                continue
            trade_ids.append(self._record(sig, book, fill))
        return trade_ids

    def settle_open(self, settler: Settler) -> int:
        n = 0
        for row in self.db.open_trades(self.run_id):
            winner = settler.winner(row["event_id"])
            if winner is None:
                continue
            self.summary.pnl += self.db.settle(row["trade_id"], winner == row["outcome_index"], self.now())
            self.cash += row["contracts"] if winner == row["outcome_index"] else 0.0
            self.exposure[row["ticker"]] = self.exposure.get(row["ticker"], 0.0) - row["total_cost"]
            n += 1
        self.summary.settled += n
        self.summary.pnl = round(self.summary.pnl, 2)
        return n

    def _read_book(self, ticker: str) -> OrderBook | None:
        """One market's network trouble skips that market for this tick instead of ending the run."""
        try:
            return self.kalshi.get_orderbook(ticker)
        except Exception as exc:
            self.summary.skips["book_error"] += 1
            log.warning("order book %s failed: %s", ticker, exc)
            return None

    def _room(self, ticker: str) -> float:
        return min(self.config.sizing.max_stake,
                   self.config.max_exposure_per_ticker - self.exposure.get(ticker, 0.0))

    def _record(self, sig: Signal, book: OrderBook, fill: SizingResult) -> str:
        m, i = sig.market, sig.market.outcome_index
        signal_ts = self._wall0 + timedelta(seconds=sig.signal_time - self._t0)
        trade = PaperTrade(
            run_id=self.run_id,
            signal_ts=signal_ts,
            fill_ts=self.now(),
            latency_s=round(self.clock() - sig.signal_time, 4),
            ticker=m.ticker,
            event_id=m.event_id,
            outcome_index=i,
            outcome_name=sig.sharp.outcomes[i],
            sport=sig.sharp.sport,
            sharp_book=sig.sharp.book,
            sharp_source=sig.sharp.sharp_source,
            sharp_odds=sig.sharp.decimal_odds[i],
            fair_prob=sig.fair_prob,
            signal_ask=sig.book.best_ask,
            fill_price=fill.avg_price,
            depth_contracts=book.ask_depth_contracts,
            depth_dollars=book.ask_depth_dollars,
            contracts=fill.contracts,
            stake=fill.stake,
            fee=fill.fee,
            total_cost=fill.total_cost,
            edge=fill.edge,
            size_reason=fill.reason,
        )
        self.db.insert(trade)
        self.cash -= fill.total_cost
        self.exposure[m.ticker] = self.exposure.get(m.ticker, 0.0) + fill.total_cost
        s = self.summary
        s.fills += 1
        s.contracts += fill.contracts
        s.cost = round(s.cost + fill.total_cost, 2)
        return trade.trade_id


def run_session(seed: int, args: argparse.Namespace, db: TradeDB) -> RunSummary:
    """One seeded mock session: run, settle, and record run metadata."""
    if args.realtime:
        clock, sleep = time.monotonic, time.sleep
    else:
        sim = SimClock()
        clock, sleep = sim, sim.sleep

    config = TraderConfig(
        bankroll=args.bankroll,
        sizing=SizingConfig(kelly_multiplier=args.kelly, max_stake=args.max_stake, min_edge=args.min_edge),
        max_exposure_per_ticker=args.max_ticker_exposure,
        latency_range=(args.latency_min, args.latency_max),
    )
    # Independent streams per component, and no overlap between consecutive seeds.
    world_s, odds_s, kalshi_s, trader_s = (
        int(ss.generate_state(1)[0]) for ss in np.random.SeedSequence(seed).spawn(4)
    )
    world = MockWorld(seed=world_s, events_per_sport=args.events_per_sport,
                      kalshi_lag_seconds=args.kalshi_lag, clock=clock)
    trader = PaperTrader(MockOddsClient(world, quote_noise=args.quote_noise, seed=odds_s),
                         MockKalshiClient(world, seed=kalshi_s),
                         db, config, clock=clock, sleep=sleep, seed=trader_s)
    summary = trader.run(args.seconds)
    if not args.no_settle:
        trader.settle_open(MockSettler(world))
    db.record_run(
        trader.run_id, seed=seed, started_ts=trader._wall0, duration_s=args.seconds,
        simulated=not args.realtime, bankroll=args.bankroll, signals=summary.signals,
        fills=summary.fills, skips=summary.skips,
        config=asdict(config) | {"quote_noise": args.quote_noise, "kalshi_lag": args.kalshi_lag,
                                 "events_per_sport": args.events_per_sport},
    )
    return summary


def main(argv: list[str] | None = None) -> list[RunSummary]:
    p = argparse.ArgumentParser(description="Run paper-trading sessions against the mock feeds.")
    p.add_argument("--seconds", type=float, default=600, help="session length (default 600)")
    p.add_argument("--seed", type=int, default=0, help="first seed (default 0)")
    p.add_argument("--seeds", type=int, default=1, help="run N sessions on seeds seed..seed+N-1 and report "
                                                        "the cross-seed distribution")
    p.add_argument("--db", default="paper_trades.db")
    p.add_argument("--realtime", action="store_true", help="sleep for real instead of simulating time")
    p.add_argument("--bankroll", type=float, default=1000.0)
    p.add_argument("--kelly", type=float, default=0.25)
    p.add_argument("--min-edge", type=float, default=0.04)
    p.add_argument("--max-stake", type=float, default=50.0)
    p.add_argument("--max-ticker-exposure", type=float, default=50.0)
    p.add_argument("--latency-min", type=float, default=1.0)
    p.add_argument("--latency-max", type=float, default=1.5)
    p.add_argument("--events-per-sport", type=int, default=4)
    p.add_argument("--quote-noise", type=float, default=0.0,
                   help="log-odds noise on mock sharp quotes (0 = sharp book is the truth)")
    p.add_argument("--kalshi-lag", type=float, default=30.0, help="mock Kalshi lag time constant, seconds")
    p.add_argument("--no-settle", action="store_true", help="leave trades open at the end")
    live = p.add_argument_group("live esports (OddsPapi Pinnacle vs Kalshi; needs ODDSPAPI_API_KEY)")
    live.add_argument("--live", action="store_true", help="paper trade live markets instead of the mocks")
    live.add_argument("--games", nargs="+", default=["cs2"], choices=["lol", "cs2", "dota2", "valorant"])
    live.add_argument("--sharp-interval", type=float, default=450.0,
                      help="seconds between OddsPapi checks (default 450 = 7.5 min)")
    live.add_argument("--kalshi-poll", type=float, default=1.5, help="seconds between Kalshi order-book scans")
    live.add_argument("--window-hours", type=float, default=2.0, help="trade matches starting within N hours")
    live.add_argument("--min-quota", type=int, default=10, help="halt OddsPapi calls below this many left")
    live.add_argument("--max-sharp-requests", type=int, default=12, help="OddsPapi request cap per session")
    live.add_argument("--settle-live", action="store_true",
                      help="only settle open live trades from Kalshi market results, then exit")
    args = p.parse_args(argv)
    if args.live or args.settle_live:
        import logging
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        import live as live_mode  # deferred: live imports this module
        if args.settle_live:
            with TradeDB(args.db) as db:
                n, pnl = live_mode.settle_live_trades(db, KalshiRestClient())
            print(f"settled {n} live trade(s), P&L ${pnl:+,.2f}")
            return []
        return [live_mode.run_live(args)]
    if args.seeds < 1:
        p.error("--seeds must be >= 1")

    summaries = []
    with TradeDB(args.db) as db:
        for seed in range(args.seed, args.seed + args.seeds):
            summary = run_session(seed, args, db)
            summaries.append(summary)
            if args.seeds == 1:
                print(summary)
            else:
                print(f"seed {seed}: {summary.fills} fills, cost ${summary.cost:,.2f}, P&L ${summary.pnl:+,.2f}")
        if args.seeds > 1:
            run_ids = [s.run_id for s in summaries]
            print()
            print(view_logs.report(*view_logs.select_runs(db.trades_df(), db.runs_df(), run_ids, None)))
    print(f"logged to {args.db}")
    return summaries


if __name__ == "__main__":
    main()
