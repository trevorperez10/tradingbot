"""Full-day sweep: price every match in the next 24h, watch Kalshi, grade the bets later.

    ODDSPAPI_API_KEY=... caffeinate -i python sweep.py --games cs2 --hours 24
    python sweep.py --grade          # any time later: settle what has resolved, report by price source

Pinnacle is assumed to move slowly, so Kalshi does the fast polling:
  * Fixtures (1 request per game) are refreshed every `fixtures_refresh_s` (6h): about 4 a day.
  * Prices come from OddsPapi's free price history, once at the start of each
    `reprice_s` pass (1h). Pinnacle first; if it has no line, the median of 2+ other books.
  * Kalshi order books of priced matches are read every `kalshi_poll_s` against those prices.
  * Every signal is re-priced from the free history before it counts, so a cached line
    that has gone stale can't produce a trade (skips: recheck_*).

A match stops trading `stop_before_start_s` before its listed start. These are pre-match
lines: against a live in-play Kalshi price they would look like enormous false edges.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

import metrics
from coverage import record_resolution
from database import TradeDB
from engine import SizingConfig
from games import KALSHI_SERIES_GAMES
from kalshi_client import KalshiEvent, KalshiRestClient
from live import LinkedKalshi, QuoteLog, select_targets, settle_live_trades
from matcher import EventResolver
from odds_client import BudgetedOddsClient, SharpMarket
from oddspapi_client import Fixture, OddsPapiClient, OddsPapiHistory
from paper_trader import PaperTrader, RunSummary, TraderConfig
from view_logs import fmt, md_table

log = logging.getLogger(__name__)
SOURCE = "oddspapi:composite"


@dataclass(frozen=True)
class SweepConfig:
    games: tuple[str, ...] = ("cs2",)
    hours: float = 24.0
    kalshi_poll_s: float = 5.0
    reprice_s: float = 3600.0            # free pricing pass over all matches
    fixtures_refresh_s: float = 6 * 3600.0
    stop_before_start_s: float = 60.0    # no new trades this close to a listed start
    recheck_cache_s: float = 60.0
    retry_s: float = 120.0               # retry a failed pricing pass sooner than reprice_s
    min_quota: int = 10
    max_requests: int | None = None      # default: 6 per game
    status_every_s: float = 30.0
    trader: TraderConfig = TraderConfig(sports=("esports",), poll_interval=5.0)


class SweepFeed(BudgetedOddsClient):
    """Budgeted feed that hides matches about to start and accepts re-priced lines."""

    def __init__(self, *args, stop_before_start_s: float = 60.0, **kwargs):
        super().__init__(*args, **kwargs)
        self.stop_before_start_s = stop_before_start_s

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        cutoff = self.now() + timedelta(seconds=self.stop_before_start_s)
        return [m for m in super().get_markets(sports) if m.start_time is not None and m.start_time > cutoff]

    def replace_market(self, event_id: str, market: SharpMarket | None) -> None:
        self._markets = [m for m in self._markets if m.event_id != event_id] + ([market] if market else [])
        if market:
            self._fair[event_id] = tuple(market.fair_probs)
        else:
            self._fair.pop(event_id, None)


class DailySweep:
    def __init__(
        self,
        db: TradeDB,
        config: SweepConfig = SweepConfig(),
        *,
        oddspapi: OddsPapiClient,
        kalshi: KalshiRestClient,
        history: OddsPapiHistory | None = None,
        resolver: EventResolver | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        run_id: str | None = None,
    ):
        self.db, self.config = db, config
        self.oddspapi, self.kalshi = oddspapi, kalshi
        self.resolver = resolver or EventResolver()
        self.clock, self.sleep, self.now = clock, sleep, now
        self.run_id = run_id or "sweep-" + uuid.uuid4().hex[:6]
        oddspapi.horizon_days = max(config.hours / 24.0, 1.0)
        oddspapi.fixtures_refresh_s = config.fixtures_refresh_s
        oddspapi.require_odds = False  # lower-tier lines are often posted late
        oddspapi.max_requests = config.max_requests or 6 * len(config.games)
        oddspapi.target_fixture_ids = set()
        self.history = history or OddsPapiHistory(oddspapi)
        self.linked = LinkedKalshi(kalshi)
        self.fixtures: dict[str, Fixture] = {}
        self._kalshi_events: list[KalshiEvent] = []
        self._rechecked: dict[str, tuple[float, SharpMarket | None]] = {}
        self.feed = SweepFeed(
            self.history, source_name=SOURCE, min_interval_s=config.reprice_s, min_quota=config.min_quota,
            max_staleness_s=2 * config.reprice_s,
            quota_remaining=lambda: oddspapi.account().get("requests_remaining"),
            before_fetch=self.retarget, stop_before_start_s=config.stop_before_start_s, clock=clock, now=now,
        )
        self.quotes = QuoteLog(db, self.run_id, config.trader.sizing, now)
        self.trader = PaperTrader(self.feed, self.linked, db, config.trader, clock=clock, sleep=sleep,
                                  run_id=self.run_id, recheck=self.recheck, on_quote=self.quotes.priced)

    def retarget(self) -> None:
        """Before each pricing pass: fresh Kalshi events (free), fixtures (cached), and links."""
        self._kalshi_events = self.kalshi.esports_events()
        self.fixtures = self.oddspapi.fixtures()
        events, resolution, targets = select_targets(
            self.fixtures, self._kalshi_events, self.resolver, self.now(), self.config.hours * 3600, 0.0)
        self.oddspapi.target_fixture_ids = targets
        self.linked.update(resolution)
        self.targets = targets
        record_resolution(self.db, self._kalshi_events, events, resolution, SOURCE, self.resolver.threshold)
        log.info("sweep: %d Kalshi events, %d fixtures in window, %d linked", len(self._kalshi_events),
                 len(events), len(targets))

    def recheck(self, sm: SharpMarket) -> SharpMarket | None:
        """Fresh line for a signal, from free history. Cached briefly: both sides can signal at once."""
        cached = self._rechecked.get(sm.event_id)
        if cached and self.clock() - cached[0] < self.config.recheck_cache_s:
            return cached[1]
        fx = self.fixtures.get(sm.event_id.split(":", 1)[1])
        try:
            fresh = self.history.price(fx) if fx else None
        except Exception as exc:
            log.warning("re-check of %s failed: %s", sm.event_id, exc)
            return None  # can't confirm the line, so no trade; the cached line stays for the next try
        self._rechecked[sm.event_id] = (self.clock(), fresh)
        self.feed.replace_market(sm.event_id, fresh)
        return fresh

    def publish_unpriced(self) -> None:
        """Linked matches no book prices yet still show on the dashboard, with Kalshi's side only."""
        priced = {m.event_id for m in self.feed.get_markets(self.config.trader.sports)}
        for market in self.linked.markets:
            if market.event_id in priced:
                continue
            fx = self.fixtures.get(market.event_id.split(":", 1)[1])
            if fx is None:
                continue
            names = (fx.participant1, fx.participant2)
            try:
                book = self.kalshi.get_orderbook(market.ticker)
            except Exception as exc:
                log.warning("order book %s failed: %s", market.ticker, exc)
                book = None
            self.quotes.unpriced(market.ticker, " vs ".join(names), names[market.outcome_index], fx.start_time, book)

    def write_status(self) -> None:
        self.db.upsert_feed_status(self.feed.status().as_row() | {
            "updated_ts": self.now().isoformat(), "run_id": self.run_id,
            "linked_markets": len(self.linked.markets), "target_fixtures": len(getattr(self, "targets", ())),
        })

    def run(self, settle: bool = True) -> RunSummary:
        started_wall = self.now()
        end = self.clock() + self.config.hours * 3600
        last_status = None
        while self.clock() < end:
            tick_start = self.clock()
            self.trader.tick()
            if (self.feed.last_error and not self.feed.halted
                    and self.clock() - self.feed._last_attempt >= self.config.retry_s):
                self.feed.refresh(self.config.trader.sports)
            if last_status is None or self.clock() - last_status >= self.config.status_every_s:
                self.write_status()
                self.publish_unpriced()
                last_status = self.clock()
            self.sleep(max(0.0, self.config.kalshi_poll_s - (self.clock() - tick_start)))
        self.write_status()
        s = self.trader.summary
        if settle:
            n, pnl = settle_live_trades(self.db, self.kalshi, self.run_id, self.now)
            s.settled += n
            s.pnl = round(s.pnl + pnl, 2)
        self.db.record_run(
            self.run_id, seed=None, started_ts=started_wall, duration_s=self.config.hours * 3600, simulated=False,
            bankroll=self.config.trader.bankroll, signals=s.signals, fills=s.fills, skips=s.skips,
            config=asdict(self.config) | {"sharp_requests": self.oddspapi.requests_made,
                                          "last_pricing_pass": self.history.last_pass},
        )
        return s


def grade_report(trades) -> str:
    """Graded sweep bets, split by where the fair value came from."""
    trades = trades[trades["run_id"].str.startswith("sweep-")]
    if trades.empty:
        return "No sweep trades logged yet."
    rows = []
    groups = [("all", trades), *trades.groupby(trades["sharp_source"].fillna("unknown"))]
    for name, group in groups:
        s = metrics.summarize(group)
        rows.append([str(name), str(s["trades"]), str(s["settled"]), fmt(s["win_rate"], "rate"),
                     fmt(s["exp_win_rate"], "rate"), fmt(s["cost"], "usd"), fmt(s["pnl"], "pnl"),
                     fmt(s["roi"], "pct"), fmt(s["exp_roi"], "pct")])
    matches = trades["event_id"].nunique()
    return "\n".join([
        md_table(["source", "trades", "settled", "win%", "exp win%", "cost", "P&L", "ROI", "exp edge"], rows),
        "",
        f"{matches} distinct match(es). Fills on the same match win or lose together, so judge by matches, "
        "not by trades.",
    ])


def grade(db_path: str, kalshi: KalshiRestClient | None = None) -> str:
    with TradeDB(db_path) as db:
        n, pnl = settle_live_trades(db, kalshi or KalshiRestClient())
        report = grade_report(db.trades_df())
    return f"newly settled {n} trade(s), P&L ${pnl:+,.2f}\n\n{report}"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="24-hour esports sweep: Pinnacle + fallback fair values vs Kalshi.")
    p.add_argument("--grade", action="store_true", help="settle resolved trades, print graded results, and exit")
    p.add_argument("--db", default="paper_trades.db")
    p.add_argument("--resume", metavar="RUN_ID", help="continue a run: keeps its open positions, exposure and cash")
    p.add_argument("--games", nargs="+", default=["cs2"], choices=["lol", "cs2", "dota2", "valorant"])
    p.add_argument("--hours", type=float, default=24.0)
    p.add_argument("--kalshi-poll", type=float, default=5.0, help="seconds between Kalshi order-book scans")
    p.add_argument("--reprice-minutes", type=float, default=60.0, help="free pricing pass interval")
    p.add_argument("--fixtures-hours", type=float, default=6.0, help="fixtures refresh (costs 1 request per game)")
    p.add_argument("--max-requests", type=int, help="OddsPapi request cap (default 6 per game)")
    p.add_argument("--min-quota", type=int, default=10, help="halt OddsPapi calls below this many left")
    p.add_argument("--bankroll", type=float, default=1000.0)
    p.add_argument("--kelly", type=float, default=0.25)
    p.add_argument("--min-edge", type=float, default=0.04)
    p.add_argument("--max-stake", type=float, default=50.0)
    p.add_argument("--max-ticker-exposure", type=float, default=50.0)
    args = p.parse_args(argv)
    if args.grade:
        print(grade(args.db))
        return 0

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not os.environ.get("ODDSPAPI_API_KEY"):
        print("ODDSPAPI_API_KEY is not set", file=sys.stderr)
        return 2
    games = tuple(args.games)
    config = SweepConfig(
        games=games, hours=args.hours, kalshi_poll_s=args.kalshi_poll, reprice_s=args.reprice_minutes * 60,
        fixtures_refresh_s=args.fixtures_hours * 3600, min_quota=args.min_quota, max_requests=args.max_requests,
        trader=TraderConfig(
            bankroll=args.bankroll, poll_interval=args.kalshi_poll, sports=("esports",),
            sizing=SizingConfig(kelly_multiplier=args.kelly, max_stake=args.max_stake, min_edge=args.min_edge),
            max_exposure_per_ticker=args.max_ticker_exposure),
    )
    series = [s for s, g in KALSHI_SERIES_GAMES.items() if g in games]
    oddspapi = OddsPapiClient.from_env(games=games)
    with TradeDB(args.db) as db:
        sweep = DailySweep(db, config, oddspapi=oddspapi, kalshi=KalshiRestClient(series_tickers=series),
                           run_id=args.resume)
        print(f"sweep {sweep.run_id}: {args.hours:g}h, games {list(games)}, fixtures every {args.fixtures_hours:g}h")
        summary = sweep.run()
        status = sweep.feed.status()
    print(summary)
    print(f"last pricing pass {sweep.history.last_pass}; OddsPapi requests {oddspapi.requests_made}, quota left "
          f"{status.quota_remaining}, halted={status.halted} {status.halt_reason or ''}")
    print("Grade later with: python sweep.py --grade")
    return 0


if __name__ == "__main__":
    sys.exit(main())
