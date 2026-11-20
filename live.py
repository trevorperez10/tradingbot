"""Live esports paper trading on a request budget.

Two loops run at different speeds:

* **Sharp (slow, budgeted).** Every `sharp_interval_s` (default 7.5 min), check
  OddsPapi quota (free), retarget, then fetch Pinnacle odds.
  - Retarget: refresh Kalshi esports events (free) and OddsPapi fixtures
    (cached, about one request per game per session). Link the two with the
    matcher using names and start times only, and keep matches starting within
    `window_ahead_s` (2h) or started less than `in_play_s` ago.
  - Fetch: one /odds-by-tournaments call for the targeted tournaments
    (up to 3 per call). Fair probabilities are devigged once and cached.
* **Kalshi (fast, free).** Every `kalshi_poll_s` (1.5s), PaperTrader reads the
  order book of each linked market and sizes against the cached fair values.

Guardrails:
- The sharp feed halts for the session when quota remaining drops below
  `min_quota` (10), when the session request cap `max_sharp_requests` is
  reached, or when OddsPapi reports the quota exhausted.
- Fair values older than 2 × sharp_interval_s are never traded.

Budget for a 1-hour CS2 session at 7.5 min: about 1 fixtures request plus
8 odds requests. That is roughly the free tier's daily allowance (250 a month).
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

from coverage import record_resolution
from database import TradeDB
import engine
from engine import SizingConfig
from games import KALSHI_SERIES_GAMES
from kalshi_client import KalshiEvent, KalshiMarket, KalshiRestClient, OrderBook, market_result, result_payout
from matcher import EventResolver, Resolution, SharpEvent
from odds_client import BudgetedOddsClient, SharpMarket
from oddspapi_client import Fixture, OddsPapiClient
from paper_trader import PaperTrader, RunSummary, TraderConfig

log = logging.getLogger(__name__)
SOURCE = "oddspapi:pinnacle"


@dataclass(frozen=True)
class LiveConfig:
    games: tuple[str, ...] = ("cs2",)
    sharp_interval_s: float = 450.0          # 7.5 min between OddsPapi checks
    kalshi_poll_s: float = 1.5               # fast order-book loop
    window_ahead_s: float = 2 * 3600.0       # trade matches starting within 2h...
    in_play_s: float = 3 * 3600.0            # ...or started less than 3h ago
    events_refresh_s: float = 600.0          # Kalshi event list refresh (free)
    min_quota: int = 10                      # halt sharp calls below this many requests left
    max_sharp_requests: int = 12             # hard per-session OddsPapi request cap
    status_every_s: float = 30.0             # feed_status write interval
    trader: TraderConfig = TraderConfig(sports=("esports",))


def fixture_event(f: Fixture) -> SharpEvent:
    return SharpEvent(f"oddspapi:{f.fixture_id}", (f.participant1, f.participant2), f.start_time,
                      f.tournament_name, f.game)


def in_window(start: datetime | None, now: datetime, ahead_s: float, in_play_s: float) -> bool:
    if start is None:
        return False
    return now - timedelta(seconds=in_play_s) <= start <= now + timedelta(seconds=ahead_s)


def select_targets(fixtures: dict[str, Fixture], kalshi_events: Sequence[KalshiEvent], resolver: EventResolver,
                   now: datetime, ahead_s: float, in_play_s: float) -> tuple[list[SharpEvent], Resolution, set[str]]:
    """Link in-window fixtures to Kalshi events. Returns (events, resolution, fixture ids to price)."""
    events = [fixture_event(f) for f in fixtures.values() if in_window(f.start_time, now, ahead_s, in_play_s)]
    resolution = resolver.resolve(events, kalshi_events)
    return events, resolution, {m.sharp_event_id.split(":", 1)[1] for m in resolution.matches}


class LinkedKalshi:
    """KalshiClient view over live REST: list_markets() returns only matcher-linked markets."""

    def __init__(self, rest: KalshiRestClient):
        self.rest = rest
        self.markets: list[KalshiMarket] = []

    def update(self, resolution: Resolution) -> None:
        self.markets = resolution.kalshi_markets()

    def list_markets(self) -> list[KalshiMarket]:
        return list(self.markets)

    def get_orderbook(self, ticker: str) -> OrderBook:
        return self.rest.get_orderbook(ticker)


class QuoteLog:
    """Saves the latest Kalshi vs book comparison per ticker for the dashboard."""

    def __init__(self, db: TradeDB, run_id: str, sizing: SizingConfig, now: Callable[[], datetime]):
        self.db, self.run_id, self.sizing, self.now = db, run_id, sizing, now

    def priced(self, market: KalshiMarket, sm: SharpMarket, book: OrderBook) -> None:
        i = market.outcome_index
        fair = sm.fair_probs[i]
        ask = book.best_ask
        edge = None
        if ask is not None:
            edge = engine.edge(fair, ask + engine.fee_per_contract(ask, self.sizing.fee_rate))
        lines = ", ".join(f"{name} {odds[i]:.3f}" for name, odds in sm.book_lines) or f"{sm.book} {sm.decimal_odds[i]:.3f}"
        self._write(market.ticker, " vs ".join(sm.outcomes), sm.outcomes[i], sm.start_time, book, sharp_source=sm.sharp_source,
                    sharp_book=sm.book, book_lines=lines, fair_prob=fair, edge=edge)

    def unpriced(self, ticker: str, match_title: str, side: str, start: datetime | None, book: OrderBook | None) -> None:
        self._write(ticker, match_title, side, start, book)

    def _write(self, ticker: str, match_title: str, side: str, start: datetime | None, book: OrderBook | None,
               **fields) -> None:
        self.db.upsert_quote({
            "ticker": ticker, "run_id": self.run_id, "updated_ts": self.now().isoformat(), "match_title": match_title,
            "side": side, "start_ts": start.isoformat() if start else None, "min_edge": self.sizing.min_edge,
            "kalshi_bid": book.best_bid if book else None, "kalshi_ask": book.best_ask if book else None,
            "ask_depth_dollars": book.ask_depth_dollars if book else None, **fields,
        })


def settle_live_trades(db: TradeDB, rest: KalshiRestClient, run_id: str | None = None,
                       now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> tuple[int, float]:
    """Settle open trades from each trade's own Kalshi market result ("yes" wins, "no" loses, a voided "scalar"
    market pays Kalshi's settlement value a contract).

    Markets without a result yet stay open. Safe to
    rerun later: `paper_trader.py --settle-live`. Returns (trades settled, P&L).
    """
    settled, pnl, results = 0, 0.0, {}
    for row in db.open_trades(run_id):
        ticker = row["ticker"]
        if ticker.startswith("KXMOCK"):  # simulated runs left open with --no-settle
            continue
        if ticker not in results:
            try:
                results[ticker] = market_result(rest.get_market(ticker))
            except Exception as exc:
                log.warning("could not read result for %s: %s", ticker, exc)
                results[ticker] = None
        pay = result_payout(results[ticker])
        if pay is not None:
            won = {1.0: True, 0.0: False}.get(pay)
            pnl += db.settle(row["trade_id"], won, now(), payout_per_contract=pay)
            settled += 1
    return settled, round(pnl, 2)


class LiveSession:
    def __init__(
        self,
        db: TradeDB,
        config: LiveConfig = LiveConfig(),
        *,
        oddspapi: OddsPapiClient,
        kalshi: KalshiRestClient,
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
        self.run_id = run_id or "live-" + uuid.uuid4().hex[:6]
        # The session cap is enforced by the client itself, counting every billed call.
        self.oddspapi.max_requests = config.max_sharp_requests
        self.oddspapi.odds_refresh_s = 0.0          # the budget wrapper owns the cadence
        self.oddspapi.target_fixture_ids = set()    # nothing priced until retarget() finds matches
        self.linked = LinkedKalshi(kalshi)
        self.target_fixtures: set[str] = set()
        self._kalshi_events: list[KalshiEvent] = []
        self._events_at: float | None = None
        self.feed = BudgetedOddsClient(
            oddspapi, source_name=SOURCE, min_interval_s=config.sharp_interval_s, min_quota=config.min_quota,
            quota_remaining=lambda: oddspapi.account().get("requests_remaining"),
            before_fetch=self.retarget, clock=clock, now=now,
        )
        self.quotes = QuoteLog(db, self.run_id, config.trader.sizing, now)
        self.trader = PaperTrader(self.feed, self.linked, db, config.trader, clock=clock, sleep=sleep,
                                  run_id=self.run_id, on_quote=self.quotes.priced)

    def retarget(self) -> None:
        """Runs right before each sharp fetch. Kalshi calls are free, fixtures are cached."""
        if self._events_at is None or self.clock() - self._events_at >= self.config.events_refresh_s:
            self._kalshi_events = self.kalshi.esports_events()
            self._events_at = self.clock()
        events, resolution, targets = select_targets(
            self.oddspapi.fixtures(), self._kalshi_events, self.resolver, self.now(),
            self.config.window_ahead_s, self.config.in_play_s)
        self.target_fixtures = targets
        self.oddspapi.target_fixture_ids = targets
        self.linked.update(resolution)
        record_resolution(self.db, self._kalshi_events, events, resolution, SOURCE, self.resolver.threshold)
        log.info("retarget: %d in-window fixtures, %d linked, %d to price", len(events),
                 len(resolution.matches), len(targets))

    def write_status(self) -> None:
        row = self.feed.status().as_row() | {
            "updated_ts": self.now().isoformat(), "run_id": self.run_id,
            "linked_markets": len(self.linked.markets), "target_fixtures": len(self.target_fixtures),
        }
        self.db.upsert_feed_status(row)

    def run(self, duration_s: float, settle: bool = True) -> RunSummary:
        end = self.clock() + duration_s
        last_status = None
        while self.clock() < end:
            started = self.clock()
            self.trader.tick()
            if last_status is None or self.clock() - last_status >= self.config.status_every_s:
                self.write_status()
                last_status = self.clock()
            self.sleep(max(0.0, self.config.kalshi_poll_s - (self.clock() - started)))
        self.write_status()
        s = self.trader.summary
        if settle:
            n, pnl = settle_live_trades(self.db, self.kalshi, self.run_id, self.now)
            s.settled += n
            s.pnl = round(s.pnl + pnl, 2)
        self.db.record_run(
            self.run_id, seed=None, started_ts=self.trader._wall0, duration_s=duration_s, simulated=False,
            bankroll=self.config.trader.bankroll, signals=s.signals, fills=s.fills, skips=s.skips,
            config=asdict(self.config) | {"sharp_requests": self.oddspapi.requests_made},
        )
        return s


def run_live(args) -> RunSummary:
    """Entry point for `paper_trader.py --live`."""
    games = tuple(args.games)
    trader = TraderConfig(
        bankroll=args.bankroll,
        sizing=SizingConfig(kelly_multiplier=args.kelly, max_stake=args.max_stake, min_edge=args.min_edge),
        max_exposure_per_ticker=args.max_ticker_exposure,
        latency_range=(args.latency_min, args.latency_max),
        poll_interval=args.kalshi_poll, sports=("esports",),
    )
    config = LiveConfig(games=games, sharp_interval_s=args.sharp_interval, kalshi_poll_s=args.kalshi_poll,
                        window_ahead_s=args.window_hours * 3600, min_quota=args.min_quota,
                        max_sharp_requests=args.max_sharp_requests, trader=trader)
    series = [s for s, g in KALSHI_SERIES_GAMES.items() if g in games]
    oddspapi = OddsPapiClient.from_env(games=games)
    checks = int(args.seconds // args.sharp_interval) + 1
    print(f"live session {args.seconds:.0f}s: up to {checks} sharp checks, ~{len(games)} fixtures request(s) "
          f"+ ~1 odds request per check; session cap {args.max_sharp_requests}, halt below {args.min_quota} left")
    with TradeDB(args.db) as db:
        session = LiveSession(db, config, oddspapi=oddspapi,
                              kalshi=KalshiRestClient(series_tickers=series, auth=None))
        summary = session.run(args.seconds, settle=not args.no_settle)
        status = session.feed.status()
    print(summary)
    print(f"sharp fetches {status.fetches}, OddsPapi requests {oddspapi.requests_made}, quota left "
          f"{status.quota_remaining}, halted={status.halted} {status.halt_reason or ''}")
    return summary
