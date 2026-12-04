"""Live paper test of buying in-play Kalshi esports asks priced just below Polymarket.

research/lag.py found, on 90 days of history, that Kalshi prints 0-4% below the last Polymarket price returned
+2-7% after fees while bigger gaps didn't pay. Those prints were asks someone else chose to take, so this tests
it forward against every ask:

  * Fair value is the Polymarket CLOB mid for the same match, polled every tick (`POST /books`, no CDN cache).
  * Kalshi books come from one batched `/markets/orderbooks` call per tick.
  * An unchanged PaperTrader buys Kalshi YES asks whose fee-inclusive edge is within [--min-edge, --max-edge],
    in-play only by default. Latency, re-read and re-size work as everywhere else.
  * Every comparison, traded or not, goes to `lag_quotes`, so `--grade` can score the whole opportunity set.

    python lagtrader.py --seconds 3600          # paper session -> lag_trades.db
    python lagtrader.py --settle                # settle open trades from Kalshi results (free)
    python lagtrader.py --grade                 # fills + every logged quote, scored against results
    python lagtrader.py --sport tennis --db lag_tennis.db --min-side-fair 0.65 --favourites   # tennis, + Kalshi favourites

Read-only on both venues. Nothing here places orders.
"""

from __future__ import annotations

import argparse
import logging
import math
import signal
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Sequence

import pandas as pd
import requests

import engine
from database import TradeDB
from engine import SizingConfig
from kalshi_client import KalshiMarket, KalshiRestClient, OrderBook, market_result, result_payout
from live import settle_live_trades
from matcher import EventMatch, EventResolver, SharpEvent
from odds_client import SharpMarket
from paper_trader import PaperTrader, TraderConfig
from polymarket_client import ESPORTS_SERIES, TENNIS_SERIES, PolyMatch, PolymarketClient
from shadow import ShadowExecutor, ShadowLimits, settle_shadow
from view_logs import fmt, md_table

log = logging.getLogger(__name__)
CLOB_BASE = "https://clob.polymarket.com"
# Live from Nov 12 2026: sides under a 35% Polymarket chance won 7% vs 24% priced in live fills, and lost in every-ask
# grading (both halves) and in the 90-day backtest. Their "discount" was Polymarket overrating them.
MIN_SIDE_FAIR = 0.35
CLOB_BATCH = 100


# --------------------------------------------------------------------------
# Polymarket CLOB books
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class PolyQuote:
    bid: float | None
    ask: float | None
    age_s: float | None     # server time minus the book's own timestamp
    last: float | None = None   # last trade price

    @property
    def mid(self) -> float | None:
        return None if self.bid is None or self.ask is None else (self.bid + self.ask) / 2

    @property
    def spread(self) -> float | None:
        return None if self.bid is None or self.ask is None else self.ask - self.bid


def parse_clob_book(row: dict[str, Any], server_ts: float | None) -> PolyQuote:
    """One `/books` entry. Level order isn't relied on: best bid = max, best ask = min."""
    bids = [float(b["price"]) for b in row.get("bids") or [] if float(b.get("size", 0)) > 0]
    asks = [float(a["price"]) for a in row.get("asks") or [] if float(a.get("size", 0)) > 0]
    book_ts = float(row["timestamp"]) / 1000 if row.get("timestamp") else None
    age = server_ts - book_ts if server_ts is not None and book_ts is not None else None
    last = float(row["last_trade_price"]) if row.get("last_trade_price") not in (None, "") else None
    return PolyQuote(max(bids) if bids else None, min(asks) if asks else None, age, last)


class ClobBooks:
    """Batched Polymarket order books by token id."""

    def __init__(self, session: requests.Session | None = None, timeout: float = 5.0):
        self.session = session or requests.Session()
        self.timeout = timeout

    def books(self, token_ids: Sequence[str]) -> dict[str, PolyQuote]:
        out: dict[str, PolyQuote] = {}
        for i in range(0, len(token_ids), CLOB_BATCH):
            resp = self.session.post(f"{CLOB_BASE}/books", json=[{"token_id": t} for t in token_ids[i:i + CLOB_BATCH]],
                                     timeout=self.timeout)
            resp.raise_for_status()
            date = (getattr(resp, "headers", None) or {}).get("Date")
            server_ts = parsedate_to_datetime(date).timestamp() if date else None
            for row in resp.json():
                out[str(row["asset_id"])] = parse_clob_book(row, server_ts)
        return out


# --------------------------------------------------------------------------
# Feed: Polymarket fair values + linked Kalshi books, for PaperTrader
# --------------------------------------------------------------------------

# Kalshi match-winner series per sport. Esports uses games.KALSHI_SERIES_GAMES (KalshiRestClient's default).
# Tennis: tour and Challenger singles. ITF has no Polymarket counterpart; KXATPGAME / KXWTAGAME are empty (Nov 2026).
TENNIS_KALSHI_SERIES = ("KXATPMATCH", "KXWTAMATCH", "KXATPCHALLENGERMATCH", "KXWTACHALLENGERMATCH")
SPORT_GAMES = {"esports": tuple(sorted(ESPORTS_SERIES)), "tennis": tuple(sorted(TENNIS_SERIES))}


@dataclass(frozen=True)
class LagConfig:
    games: tuple[str, ...] = tuple(sorted(ESPORTS_SERIES))
    sport: str = "esports"           # labels the fair values; the Kalshi series come from the KalshiRestClient
    ahead_s: float = 7200.0          # link (and log) matches starting within 2h; trading waits for the start
    in_play_s: float = 4 * 3600.0    # ... or started under 4h ago
    refresh_s: float = 300.0         # re-list matches and re-link this often
    in_play_only: bool = True
    max_spread: float = 0.04         # wider Polymarket books give no usable fair value
    min_fair: float = 0.03           # skip near-decided matches
    book_ttl_s: float = 0.5          # batched Kalshi books serve scan(); the post-latency re-read fetches fresh


class LagFeed:
    """Both PaperTrader clients at once: `get_markets` (fair values) and `list_markets` / `get_orderbook` (Kalshi).

    Market event ids are `poly:<condition_id>`, outcome i = Polymarket outcome i.
    """

    def __init__(self, poly: PolymarketClient, rest: KalshiRestClient, clob: ClobBooks,
                 config: LagConfig = LagConfig(), resolver: EventResolver | None = None,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], datetime] | None = None,
                 recorder: Callable[[list[dict]], None] | None = None, fee_rate: float = engine.KALSHI_TAKER_FEE_RATE,
                 heartbeat: Callable[[dict], None] | None = None, heartbeat_s: float = 30.0):
        self.poly, self.rest, self.clob, self.config = poly, rest, clob, config
        self.recorder, self.fee_rate = recorder, fee_rate  # gets every linked side each tick, traded or not
        # Called every heartbeat_s even with nothing linked, so "running but no matches" isn't mistaken for "stopped".
        self.heartbeat, self.heartbeat_s = heartbeat, heartbeat_s
        self._beat_at: float | None = None
        self.window_matches = 0
        self.resolver = resolver or EventResolver()
        self.clock = clock
        self.wall = wall or (lambda: datetime.now(timezone.utc))
        self.links: dict[str, tuple[PolyMatch, EventMatch]] = {}
        self.quotes: dict[str, PolyQuote] = {}
        self.stats: dict[str, int] = {"poly_errors": 0, "kalshi_batch_errors": 0, "refresh_errors": 0}
        self._refreshed: float | None = None
        self._books: dict[str, OrderBook] = {}
        self._books_at: float | None = None

    # -- linking -------------------------------------------------------------

    def refresh(self) -> None:
        self._refreshed = self.clock()
        now = self.wall()
        try:
            matches = self.poly.upcoming(list(self.config.games), now, self.config.ahead_s, self.config.in_play_s)
            events = self.rest.esports_events()
        except Exception as exc:
            self.stats["refresh_errors"] += 1
            log.warning("match refresh failed: %s", exc)
            return
        self.window_matches = len(matches)
        by_id = {f"poly:{m.condition_id}": m for m in matches}
        # Kalshi tennis events carry no game, so the tour isn't compared (the series already pick tennis)
        sharp = [SharpEvent(eid, m.outcomes, m.start_time, m.league, m.game if self.config.sport == "esports" else None)
                 for eid, m in by_id.items()]
        res = self.resolver.resolve(sharp, events)
        self.links = {em.sharp_event_id: (by_id[em.sharp_event_id], em) for em in res.matches}
        log.info("linked %d of %d Polymarket matches to Kalshi", len(self.links), len(matches))

    def _due(self) -> bool:
        return self._refreshed is None or self.clock() - self._refreshed >= self.config.refresh_s

    def tradable(self, m: PolyMatch) -> bool:
        if not self.config.in_play_only:
            return True
        return m.start_time is not None and m.start_time <= self.wall()

    # -- KalshiClient ------------------------------------------------------------

    def list_markets(self) -> list[KalshiMarket]:
        if self._due():
            self.refresh()
        return [km for m, em in self.links.values() if self.tradable(m) for km in em.kalshi_markets()]

    def get_orderbook(self, ticker: str) -> OrderBook:
        fresh = self._books_at is not None and self.clock() - self._books_at <= self.config.book_ttl_s
        if fresh and ticker in self._books:
            return self._books[ticker]
        return self.rest.get_orderbook(ticker)

    # -- OddsClient --------------------------------------------------------------

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        """Polls books for every linked match (pre-match too, for the log); returns fair values to trade."""
        self.beat()
        linked = list(self.links.values())
        if self.recorder is None:
            linked = [(m, em) for m, em in linked if self.tradable(m)]
        if not linked:
            return []
        try:
            self.quotes = self.clob.books([t for m, _ in linked for t in m.token_ids])
        except Exception as exc:
            self.stats["poly_errors"] += 1
            log.warning("Polymarket books failed: %s", exc)
            self.quotes = {}
            return []   # no fresh fair value, no trades this tick
        try:
            self._books = self.rest.get_orderbooks([t for _, em in linked for t in em.tickers])
            self._books_at = self.clock()
        except Exception as exc:
            self.stats["kalshi_batch_errors"] += 1
            log.warning("Kalshi batch books failed: %s", exc)
            self._books = {}
        if self.recorder is not None:
            self.recorder(self.snapshot(linked))
        out = []
        for m, em in linked:
            if not self.tradable(m):
                continue
            p0 = self.fair0(m)
            if p0 is None:
                continue
            out.append(SharpMarket(event_id=em.sharp_event_id, sport=self.config.sport, league=m.league, sport_key=m.game,
                                   outcomes=m.outcomes, decimal_odds=(1 / p0, 1 / (1 - p0)), book="polymarket_mid",
                                   timestamp=self.wall(), start_time=m.start_time, sharp_source="polymarket"))
        return out

    def beat(self) -> None:
        """Write a feed_status row (source "lagtrader") at most every heartbeat_s. For this source the shared columns
        mean: linked_markets = matches linked to Kalshi, target_fixtures = Polymarket matches in the window,
        cached_markets = linked matches in play now, errors = feed error count."""
        if self.heartbeat is None or (self._beat_at is not None and self.clock() - self._beat_at < self.heartbeat_s):
            return
        self._beat_at = self.clock()
        in_play = sum(1 for m, _ in self.links.values() if self.tradable(m))
        self.heartbeat({"source": "lagtrader", "updated_ts": self.wall().isoformat(), "halted": 0,
                        "fetches": 0, "errors": sum(self.stats.values()), "cached_markets": in_play,
                        "linked_markets": len(self.links), "target_fixtures": self.window_matches})

    def fair0(self, m: PolyMatch) -> float | None:
        """Outcome-0 probability from outcome 0's mid, else 1 - outcome 1's mid. None if too wide or decided."""
        for i, token in enumerate(m.token_ids):
            q = self.quotes.get(token)
            if q is not None and q.mid is not None and q.spread <= self.config.max_spread + 1e-9:
                p0 = q.mid if i == 0 else 1 - q.mid
                if self.config.min_fair <= p0 <= 1 - self.config.min_fair:
                    return p0
                return None
        return None

    def side_fair(self, m: PolyMatch, i: int) -> float | None:
        """Raw Polymarket mid for side i, unfiltered (the log keeps wide and decided books; replay filters)."""
        own, other = self.quotes.get(m.token_ids[i]), self.quotes.get(m.token_ids[1 - i])
        if own is not None and own.mid is not None:
            return own.mid
        if other is not None and other.mid is not None:
            return 1 - other.mid
        return None

    def snapshot(self, linked: list[tuple[PolyMatch, EventMatch]]) -> list[dict]:
        """One log row per linked side with both venues' prices this tick."""
        now = self.wall()
        ts = now.timestamp()
        rows = []
        for m, em in linked:
            for i, ticker in enumerate(em.tickers):
                fair = self.side_fair(m, i)
                if fair is None:
                    continue
                q = self.quotes.get(m.token_ids[i])
                book = self._books.get(ticker)
                ask = book.best_ask if book else None
                asks = book.yes_asks if book else ()
                edge = None
                if ask is not None and 0 < fair < 1:
                    edge = engine.edge(fair, ask + engine.fee_per_contract(ask, self.fee_rate))
                last = q.last if q else None
                if last is not None and abs((1 - last) - fair) < abs(last - fair):
                    last = 1 - last   # /books reports one market-wide last trade on both tokens; orient it to this side
                rows.append({
                    "ts": ts, "ticker": ticker, "event_id": em.sharp_event_id, "outcome_index": i,
                    "in_play": int(m.start_time is not None and m.start_time <= now),
                    "start_ts": m.start_time.timestamp() if m.start_time else None, "fair_prob": fair,
                    "poly_spread": q.spread if q else None, "poly_age_s": q.age_s if q else None,
                    "poly_bid": q.bid if q else None, "poly_ask": q.ask if q else None,
                    "poly_last": last, "kalshi_ask": ask,
                    "ask_size": asks[0].size if asks else None,
                    "ask_size_2c": sum(l.size for l in asks if l.price <= ask + 0.02 + 1e-9) if asks else None,
                    "kalshi_bid": book.best_bid if book else None,
                    "bid_size": book.yes_bids[0].size if book and book.yes_bids else None, "edge": edge,
                    "match_title": " vs ".join(m.outcomes), "side": m.outcomes[i],
                })
        return rows

    def quote_for(self, event_id: str, outcome_index: int) -> PolyQuote | None:
        link = self.links.get(event_id)
        return self.quotes.get(link[0].token_ids[outcome_index]) if link else None


# --------------------------------------------------------------------------
# Kalshi-only favourites (tennis): buy in-play favourites at the ask, whatever Polymarket says
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FavConfig:
    """research (Nov 14 2026): every in-play Kalshi tennis print on a side rated 65%+ returned +4-5% after fees in
    every gap band. This paper-tests that forward with flat stakes. "Favourite" is Kalshi's own ask, so the
    strategy needs no second venue to trade (Polymarket is only used to find the matches)."""
    min_ask: float = 0.65
    max_ask: float = 0.95
    assumed_edge: float = 0.045   # the backtest's average; it only sets the limit price (fair = cost × 1.045)
    offer_every_s: float = 300.0  # offer each market at most this often, so entries spread over the match


class KalshiFavourites:
    """A second PaperTrader's clients, sharing a LagFeed's links and this tick's batched Kalshi books (no extra calls).

    Fair value for a favourite is its own fee-inclusive ask × (1 + assumed_edge): with min_edge 0.03 that buys at the
    best ask and at most about a cent above. Stake size comes from TraderConfig (flat: max_stake, huge Kelly)."""

    SOURCE = "kalshi_fav"

    def __init__(self, feed: LagFeed, config: FavConfig = FavConfig(), fee_rate: float = engine.KALSHI_TAKER_FEE_RATE):
        self.feed, self.config, self.fee_rate = feed, config, fee_rate
        self._offered: dict[str, float] = {}

    def list_markets(self) -> list[KalshiMarket]:
        return self.feed.list_markets()

    def get_orderbook(self, ticker: str) -> OrderBook:
        return self.feed.get_orderbook(ticker)

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        c, now, out = self.config, self.feed.clock(), []
        for m, em in self.feed.links.values():
            if not self.feed.tradable(m):
                continue
            for i, tk in enumerate(em.tickers):
                b = self.feed._books.get(tk)
                ask = b.best_ask if b is not None else None
                if ask is None or not c.min_ask - 1e-9 <= ask <= c.max_ask + 1e-9:
                    continue
                if now - self._offered.get(tk, -math.inf) < c.offer_every_s:
                    continue
                self._offered[tk] = now
                fair = min(0.99, (ask + self.fee_rate * ask * (1 - ask)) * (1 + c.assumed_edge))
                p = (fair, 1 - fair) if i == 0 else (1 - fair, fair)
                out.append(SharpMarket(event_id=em.sharp_event_id, sport=self.feed.config.sport, league=m.league,
                                       sport_key=m.game, outcomes=m.outcomes, decimal_odds=(1 / p[0], 1 / p[1]),
                                       book=self.SOURCE, timestamp=self.feed.wall(), start_time=m.start_time,
                                       sharp_source=self.SOURCE))
                break   # both sides can't be 65%+
        return out


class LagQuoteLog:
    """LagFeed recorder: buffers every logged side into `lag_quotes`, tagged with the run id. Flushes every
    `flush_every` rows or `flush_s` seconds, whichever comes first, so the dashboard is never far behind."""

    def __init__(self, db: TradeDB, run_id: str = "", flush_every: int = 500, flush_s: float = 15.0,
                 clock: Callable[[], float] = time.monotonic):
        self.db, self.run_id, self.flush_every, self.flush_s, self.clock = db, run_id, flush_every, flush_s, clock
        self.rows: list[dict] = []
        self.logged = 0
        self._flushed = clock()

    def record(self, rows: list[dict]) -> None:
        self.rows.extend({**r, "run_id": self.run_id} for r in rows)
        if len(self.rows) >= self.flush_every or self.clock() - self._flushed >= self.flush_s:
            self.flush()

    def flush(self) -> None:
        try:
            self.db.insert_lag_quotes(self.rows)
        except sqlite3.OperationalError as exc:   # e.g. locked by a long read: keep the rows, retry next flush
            log.warning("quote flush failed, %d rows kept for retry: %s", len(self.rows), exc)
            self._flushed = self.clock()
            return
        self.logged += len(self.rows)
        self.rows = []
        self._flushed = self.clock()


# --------------------------------------------------------------------------
# Grading
# --------------------------------------------------------------------------

def opportunity_episodes(quotes: pd.DataFrame, min_edge: float, max_edge: float | None,
                         max_gap_s: float = 10.0) -> pd.DataFrame:
    """Collapse per-tick quotes into stretches where a market's ask sat inside the edge band.

    A stretch continues while consecutive quotes of one ticker are in band and no more than `max_gap_s` apart.
    One row per stretch: when, how long, how good, and the ask/size a 1-contract buy would have got at the start.
    """
    cols = ["run_id", "ticker", "event_id", "outcome_index", "match_title", "side", "start", "end", "duration_s",
            "quotes", "first_edge", "best_edge", "entry_ask", "entry_size", "fair_at_entry"]
    q = quotes[quotes.edge.notna()].sort_values(["ticker", "ts"])
    hi = math.inf if max_edge is None else max_edge
    q = q.assign(inband=(q.edge >= min_edge) & (q.edge <= hi))
    if not q.inband.any():
        return pd.DataFrame(columns=cols)
    new = q.inband & ~(q.groupby("ticker").inband.shift(fill_value=False)
                       & (q.groupby("ticker").ts.diff() <= max_gap_s))
    q["ep"] = new.cumsum()
    e = q[q.inband].groupby("ep")
    out = e.agg(run_id=("run_id", "first"), ticker=("ticker", "first"), event_id=("event_id", "first"),
                outcome_index=("outcome_index", "first"),
                match_title=("match_title", "first") if "match_title" in q else ("ticker", "first"),
                side=("side", "first") if "side" in q else ("ticker", "first"),
                start=("ts", "min"), end=("ts", "max"), quotes=("ts", "size"), first_edge=("edge", "first"),
                best_edge=("edge", "max"), entry_ask=("kalshi_ask", "first"), entry_size=("ask_size", "first"),
                fair_at_entry=("fair_prob", "first")).reset_index(drop=True)
    out["duration_s"] = out.end - out.start
    return out[cols]


def grade_quotes(quotes: pd.DataFrame, results: dict[str, str | None], bands: Sequence[float],
                 sample_s: float = 60.0, fee_rate: float = engine.KALSHI_TAKER_FEE_RATE) -> pd.DataFrame:
    """Score every logged ask as a 1-contract buy held to resolution, by edge band.

    Quotes repeat every tick, so each ticker counts at most once per `sample_s` window (the first quote in it).
    Matches are correlated, so `matches` (distinct events) is the honest sample size.
    """
    q = quotes[quotes.kalshi_ask.notna() & quotes.edge.notna()].copy()
    q["result"] = q.ticker.map(results)
    q = q[q.result.isin(["yes", "no"])]
    if q.empty:
        return pd.DataFrame()
    q["bucket"] = (q.ts // sample_s).astype("int64")
    q = q.sort_values("ts").drop_duplicates(["ticker", "bucket"])
    cost = q.kalshi_ask + fee_rate * q.kalshi_ask * (1 - q.kalshi_ask)
    q["ret"] = (q.result == "yes") / cost - 1
    q["band"] = pd.cut(q.edge, list(bands), right=False)
    rows = []
    for band, d in q.groupby("band", observed=True):
        pm = d.groupby("event_id").ret.mean()
        rows.append({"edge band": str(band), "quotes": len(d), "matches": len(pm), "exp_edge": d.edge.mean(),
                     "realised": d.ret.mean(),
                     "t (by match)": pm.mean() / (pm.std() / math.sqrt(len(pm))) if len(pm) > 2 and pm.std() > 0 else math.nan})
    return pd.DataFrame(rows)


def fetch_results(db: TradeDB, rest: KalshiRestClient, tickers: Sequence[str],
                  now: Callable[[], float] = time.time) -> dict[str, str | None]:
    """Kalshi results for `tickers`, from the DB cache when final ("yes", "no", "scalar:<value>"), else one free
    call each."""
    cached = db.results()
    fresh = {}
    for ticker in tickers:
        if result_payout(cached.get(ticker)) is not None:
            continue
        try:
            fresh[ticker] = market_result(rest.get_market(ticker))
        except Exception as exc:
            log.warning("result for %s failed: %s", ticker, exc)
    if fresh:
        db.upsert_results(fresh, now())
    return {t: {**cached, **fresh}.get(t) for t in tickers}


def grade(db: TradeDB, rest: KalshiRestClient, run_id: str | None = None) -> str:
    n, pnl = settle_live_trades(db, rest, run_id)
    quotes = db.lag_quotes_df(run_id)
    trades = db.trades_df(run_id)
    trades = trades[trades.run_id.isin(set(quotes.run_id))]
    lines = [f"Settled {n} trades now (P&L ${pnl:+,.2f})."]
    done = trades[trades.status == "settled"]
    if len(done):
        lines.append(f"Fills: {len(trades)} ({len(done)} settled) on {done.event_id.nunique()} matches, cost "
                     f"${done.total_cost.sum():,.2f}, P&L ${done.pnl.sum():+,.2f}, ROI {done.pnl.sum() / done.total_cost.sum():+.1%}, "
                     f"mean edge at fill {done.edge.mean():+.1%}.")
    results = fetch_results(db, rest, list(quotes.ticker.unique()))
    g = grade_quotes(quotes, results, bands=[-1, 0, 0.01, 0.02, 0.04, 0.06, 0.10, 10])
    resolved = sum(r in ("yes", "no") for r in results.values())
    lines.append(f"\nEvery logged ask ({len(quotes):,} quotes, {resolved} of {len(results)} markets resolved), "
                 "one 1-contract buy per ticker per minute, held to resolution after Kalshi fees:")
    if g.empty:
        lines.append("(nothing resolved yet)")
    else:
        lines.append(md_table(["edge band", "quotes", "matches", "expected edge", "realised", "t (by match)"],
                              [[r["edge band"], f"{r['quotes']:,}", str(r["matches"]), fmt(r["exp_edge"], "pct"),
                                fmt(r["realised"], "pct"), fmt(r["t (by match)"], "num")] for r in g.to_dict("records")],
                              "lrrrrr"))
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def run_together(traders: Sequence[PaperTrader], duration_s: float, poll_s: float,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
    """Tick several PaperTraders on one shared feed: the first one polls the books, the rest reuse them."""
    end = clock() + duration_s
    while clock() < end:
        started = clock()
        for t in traders:
            t.tick()
        sleep(max(0.0, poll_s - (clock() - started)))
    return traders[0].summary


def _interrupt(signum, frame):
    raise KeyboardInterrupt


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="lag_trades.db")
    p.add_argument("--seconds", type=float, default=3600.0)
    p.add_argument("--sport", choices=sorted(SPORT_GAMES), default="esports",
                   help="tennis: ATP/WTA tour and Challenger singles; run it as its own process with its own --db")
    p.add_argument("--games", nargs="+", choices=sorted(ESPORTS_SERIES | TENNIS_SERIES),
                   help="default: every game of --sport")
    p.add_argument("--poll", type=float, default=1.5, help="seconds between ticks (one Polymarket + one Kalshi call)")
    p.add_argument("--min-edge", type=float, default=0.01)
    p.add_argument("--max-edge", type=float, default=0.04, help="bigger gaps lost in the backtest: Polymarket was stale")
    p.add_argument("--max-spread", type=float, default=LagConfig.max_spread)
    p.add_argument("--min-side-fair", type=float, default=MIN_SIDE_FAIR,
                   help="skip sides Polymarket rates below this: underdogs bought at a 'discount' lost (Nov 12 2026)")
    p.add_argument("--pre-match", action="store_true", help="also trade before the start (backtest sample was tiny)")
    p.add_argument("--bankroll", type=float, default=1000.0)
    p.add_argument("--kelly", type=float, default=0.25)
    p.add_argument("--max-stake", type=float, default=50.0)
    p.add_argument("--max-ticker-exposure", type=float, default=50.0)
    p.add_argument("--latency-min", type=float, default=0.5)
    p.add_argument("--latency-max", type=float, default=1.0)
    p.add_argument("--shadow", action="store_true",
                   help="shadow mode: log the orders a live bot would send (shadow.py), never sending anything")
    p.add_argument("--demo", action="store_true",
                   help="with --shadow: also send every 'would_send' order to Kalshi's DEMO exchange (fake money; "
                        "executor.py, needs KALSHI_DEMO_API_KEY / KALSHI_DEMO_PRIVATE_KEY_PATH)")
    p.add_argument("--demo-max-orders", type=int, default=300, help="demo sends per UTC day")
    p.add_argument("--demo-stop-file", default="/var/lib/tradingbot/DEMO_STOP",
                   help="if this file exists, nothing is sent to demo")
    p.add_argument("--real-money", action="store_true",
                   help="with --shadow: send every 'would_send' order to Kalshi PRODUCTION (real money), within "
                        "executor.LiveLimits; needs KALSHI_LIVE_API_KEY / KALSHI_LIVE_PRIVATE_KEY_PATH")
    p.add_argument("--live-max-orders", type=int, default=200, help="real-money sends per UTC day")
    p.add_argument("--live-stop-file", default="/var/lib/tradingbot/LIVE_STOP",
                   help="if this file exists, no real-money order is sent")
    p.add_argument("--shadow-bankroll", type=float, default=ShadowLimits.bankroll)
    p.add_argument("--shadow-max-order", type=float, default=ShadowLimits.max_order_usd)
    p.add_argument("--shadow-max-match", type=float, default=ShadowLimits.max_match_usd)
    p.add_argument("--shadow-max-open", type=float, default=ShadowLimits.max_open_usd)
    p.add_argument("--shadow-max-daily-loss", type=float, default=ShadowLimits.max_daily_loss)
    p.add_argument("--favourites", action="store_true",
                   help="also run a second paper trader (own run id) buying in-play Kalshi favourites at flat stakes")
    p.add_argument("--fav-min-ask", type=float, default=FavConfig.min_ask)
    p.add_argument("--fav-max-ask", type=float, default=FavConfig.max_ask)
    p.add_argument("--fav-stake", type=float, default=5.0, help="dollars per order, fees included")
    p.add_argument("--fav-max-market", type=float, default=20.0, help="open dollars per Kalshi market")
    p.add_argument("--fav-every", type=float, default=FavConfig.offer_every_s, help="seconds between offers per market")
    p.add_argument("--settle", action="store_true", help="settle open trades from Kalshi results and exit")
    p.add_argument("--grade", action="store_true", help="settle, then score fills and every logged quote")
    p.add_argument("--run", help="limit --grade / --settle to one run id")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if (args.demo or args.real_money) and not args.shadow:
        p.error("--demo / --real-money need --shadow: the shadow executor makes every decision")
    if args.demo and args.real_money:
        p.error("--demo and --real-money are exclusive")
    games = tuple(args.games or SPORT_GAMES[args.sport])
    if not set(games) <= set(SPORT_GAMES[args.sport]):
        p.error(f"--games {' '.join(games)} aren't all {args.sport}")
    db = TradeDB(args.db)
    rest = KalshiRestClient(series_tickers=list(TENNIS_KALSHI_SERIES)) if args.sport == "tennis" else KalshiRestClient()
    if args.settle:
        print("settled %d trades, P&L $%+.2f" % settle_live_trades(db, rest, args.run))
        open_live = [r["ticker"] for r in db.live_unsettled()]
        if open_live:
            from executor import settle_live_orders
            print("settled %d REAL-MONEY orders, P&L $%+.2f" % settle_live_orders(
                db, fetch_results(db, rest, sorted(set(open_live)))))
        open_shadow = [r["ticker"] for r in db.shadow_unsettled()]
        if open_shadow:
            print("settled %d shadow orders, P&L $%+.2f" % settle_shadow(db, fetch_results(db, rest, sorted(set(open_shadow)))))
        # Cache results for every recently quoted market, traded or not, so the every-ask tests (dashboard) can score
        # them. Markets quiet for 30 min (the match is likely over), quoted in the last 3 days.
        quoted = db.lag_quoted_tickers(since_ts=time.time() - 3 * 86400, quiet_s=1800)
        got = fetch_results(db, rest, quoted)
        print(f"results: {sum(v in ('yes', 'no') for v in got.values())} of {len(quoted)} quoted markets final")
        return 0
    if args.grade:
        print(grade(db, rest, args.run))
        return 0

    lag = LagConfig(games=games, sport=args.sport, in_play_only=not args.pre_match, max_spread=args.max_spread)
    qlog = LagQuoteLog(db)
    status = {"run_id": None}
    feed = LagFeed(PolymarketClient(), rest, ClobBooks(), lag, recorder=qlog.record,
                   heartbeat=lambda row: db.upsert_feed_status({**row, "run_id": status["run_id"]}))
    cfg = TraderConfig(bankroll=args.bankroll, poll_interval=args.poll, latency_range=(args.latency_min, args.latency_max),
                       max_exposure_per_ticker=args.max_ticker_exposure, max_edge=args.max_edge, sports=None,
                       min_fair=args.min_side_fair or None,
                       sizing=SizingConfig(kelly_multiplier=args.kelly, max_stake=args.max_stake, min_edge=args.min_edge))
    started = datetime.now(timezone.utc)
    trader = PaperTrader(feed, feed, db, cfg)
    fav = None
    if args.favourites:
        favs = KalshiFavourites(feed, FavConfig(min_ask=args.fav_min_ask, max_ask=args.fav_max_ask,
                                                offer_every_s=args.fav_every))
        fav = PaperTrader(favs, favs, db, TraderConfig(
            bankroll=args.bankroll, poll_interval=args.poll, latency_range=(args.latency_min, args.latency_max),
            max_exposure_per_ticker=args.fav_max_market, max_edge=None, sports=None, min_fair=None,
            sizing=SizingConfig(kelly_multiplier=1e9, max_stake=args.fav_stake, min_edge=0.03)))   # flat stakes
        print(f"favourites run {fav.run_id}: Kalshi ask {args.fav_min_ask:.2f}-{args.fav_max_ask:.2f}, "
              f"${args.fav_stake:g}/order, ${args.fav_max_market:g}/market")
    qlog.run_id = status["run_id"] = trader.run_id
    shadow = None
    if args.shadow:
        shadow = ShadowExecutor(db, trader.run_id, ShadowLimits(
            bankroll=args.shadow_bankroll, kelly=args.kelly, min_edge=args.min_edge, max_order_usd=args.shadow_max_order,
            max_match_usd=args.shadow_max_match, max_open_usd=args.shadow_max_open,
            max_daily_loss=args.shadow_max_daily_loss))
        trader.on_execute = shadow.on_execute
        print(f"shadow mode on: ${shadow.open_usd:.2f} already open from earlier sessions")
    demo = None
    if args.demo:
        from executor import DemoExecutor, DemoLimits, DemoTrader, demo_auth_from_env
        demo_trader = DemoTrader(demo_auth_from_env())
        demo = DemoExecutor(shadow, demo_trader, db, DemoLimits(max_orders_per_day=args.demo_max_orders,
                                                                 stop_file=args.demo_stop_file))
        trader.on_execute = demo.on_execute
        print(f"DEMO exchange on ({demo_trader.base_url}): shadow 'would_send' orders are sent there (fake money); "
              f"balance ${demo_trader.balance():,.2f}; stop file {args.demo_stop_file}")
    live = None
    if args.real_money:
        from executor import LiveExecutor, LiveLimits, LiveTrader, live_auth_from_env
        live_trader = LiveTrader(live_auth_from_env(), real_money=True)
        live = LiveExecutor(shadow, live_trader, db, LiveLimits(max_orders_per_day=args.live_max_orders,
                                                                stop_file=args.live_stop_file))
        trader.on_execute = live.on_execute
        print(f"REAL MONEY on ({live_trader.base_url}): shadow 'would_send' orders are sent to production within "
              f"{live.limits}; balance ${live_trader.balance():,.2f}; settled real P&L "
              f"${db.live_settled_pnl():+.2f}; stop file {args.live_stop_file}")
    print(f"run {trader.run_id}: {len(feed.links)} linked matches, {len(trader.markets)} tradable Kalshi markets now")
    signal.signal(signal.SIGTERM, _interrupt)   # systemd stops services with SIGTERM: flush the log and record the run
    try:
        summary = trader.run(args.seconds) if fav is None else run_together([trader, fav], args.seconds, args.poll)
    except KeyboardInterrupt:
        summary = trader.summary
    finally:
        qlog.flush()
        if fav is not None:
            db.record_run(fav.run_id, seed=None, started_ts=started,
                          duration_s=(datetime.now(timezone.utc) - started).total_seconds(), simulated=False,
                          bankroll=args.bankroll, signals=fav.summary.signals, fills=fav.summary.fills,
                          skips=dict(fav.summary.skips),
                          config={"strategy": "kalshi_fav", "quotes_run_id": trader.run_id,
                                  **{k: v for k, v in vars(args).items()}})
        db.record_run(trader.run_id, seed=None, started_ts=started,
                      duration_s=(datetime.now(timezone.utc) - started).total_seconds(), simulated=False,
                      bankroll=args.bankroll, signals=trader.summary.signals, fills=trader.summary.fills,
                      skips=dict(trader.summary.skips),
                      config={"strategy": "lag", **{k: v for k, v in vars(args).items()}, **feed.stats})
    print(summary)
    if fav is not None:
        print(f"favourites: {fav.summary}")
    if shadow is not None:
        print(f"shadow orders: {shadow.counts}")
    if live is not None:
        print(f"REAL-MONEY orders: {live.counts}" + (f"; halted: {live.halted}" if live.halted else ""))
    if demo is not None:
        print(f"demo orders: {demo.counts}" + (f"; halted: {demo.halted}" if demo.halted else ""))
    print(f"logged {qlog.logged:,} quotes; feed errors {feed.stats}. Grade later: python lagtrader.py --grade --db {args.db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
