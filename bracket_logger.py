"""Kalshi bracket-sum log: read-only check for buy-every-leg arbitrage inside one mutually exclusive event.

Kalshi flags events whose markets can't both resolve YES as `mutually_exclusive` (collateral type MECNET). In such an
event with n markets:
  * **NO side** (always valid): buying NO on any k >= 2 of its markets pays at least k - 1, whoever wins (and k if
    none of them does). One NO per leg costs no_ask + fee, so a set over the legs S pays when
    sum_{i in S} (1 - no_ask_i - fee_i) > 1, i.e. the YES bids sum to more than $1 after fees. Each leg worth
    1 - no_ask - fee > 0 adds to the margin, so S is every such leg. It holds whether or not the list is exhaustive.
  * **YES side** (only when the outcomes are exhaustive): buying YES on every market pays exactly $1, so it pays when
    sum (yes_ask_i + fee_i) < 1. Exhaustive is checked, not assumed:
      - `range`: one `less`, one `greater`, the rest `between`, contiguous at the strikes' own precision
        (temperature 63 / 63-64 / 65-66 ..., BTC 49,500 / 49,500-49,999.99 ...);
      - `game3`: a 3-market game (team A, team B, Tie / Draw).
    Candidate lists ("who will be ...") often leave people out: their YES sums under $1 are not arbitrage, so they
    are logged as `other` (NO side only).

    python bracket_logger.py --seconds 3600 --db brackets.db
    python bracket_logger.py --report --db brackets.db

Read-only: public market data, no account, key or orders (tests/test_bracket_logger.py::test_it_cannot_trade).

Polling:
  * Events: `/events?status=open&with_nested_markets=true` (200 a page, 50 tokens a page), one page per step, refreshed
    every `REFRESH_S`. Events with >= 3 active markets are kept, with 24h volume (contracts) and the series' fee
    multiplier (`/series`, refreshed daily; taker fee 0.07 x multiplier x C x P x (1-P), rounded up to $0.0001 per
    price level).
  * Books: batched `/markets/orderbooks` (repeated `tickers` param, at most 100, 10 tokens). Each step reads the most
    overdue events that fit in one call; an event with > 100 markets takes several calls in a row (`span_s`).
    Re-read interval by priority (`interval_for`): busy exhaustive sets every 20s, then 60s / 300s / 1800s by volume.
  * Rate limits: Kalshi meters tokens per IP (600; the lag bot and arb logger share the server's IP). A token bucket
    holds us to `--tokens-per-s` (default 8, i.e. under one book call a second), the headers pause us when under half
    the budget is left, and a 429 pauses 60s.
Episode: an event side profitable at two reads of that event in a row (`br_eps`, written on the 2nd read, updated as
it lasts). Reads are as frequent as the budget allows, so the gap between them is recorded (`gap_s`), not required.
Profit at the best prices (sets = thinnest best level) and walking every leg's book (CAP sets at most), fees included.
`br_sums` keeps each event's sums (at most every 2 min, every read when within 1c of paying) for the near-miss view.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import signal
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Sequence

import requests

from kalshi_client import KALSHI_API_BASE, OrderBook, parse_orderbook

log = logging.getLogger("bracket_logger")

K_RATE, FEE_TICK = 0.07, 0.0001
CAP = 1000                       # sets walked at most per episode (descriptive, not a trade size)
MAX_TICKERS = 100
REFRESH_S, SERIES_REFRESH_S = 3600.0, 86400.0
COST = {"books": 10, "events": 50, "series": 50}
SUMS_EVERY_S, NEAR = 120.0, -0.01
RANGE_TYPES = {"less", "less_or_equal", "between", "greater", "greater_or_equal"}
TIE_LABELS = {"tie", "draw"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS br_events (
    event_ticker TEXT PRIMARY KEY, series TEXT, title TEXT, category TEXT, kind TEXT, exhaustive INTEGER, n INTEGER,
    rate REAL, vol24 REAL, close_ts REAL, interval_s REAL, first_seen REAL, last_seen REAL, reads INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS br_eps (
    id INTEGER PRIMARY KEY, event_ticker TEXT NOT NULL, series TEXT, kind TEXT, exhaustive INTEGER, side TEXT,
    n_market INTEGER, n_legs INTEGER, rate REAL, interval_s REAL,
    first_ts REAL, ts REAL NOT NULL, last_ts REAL, reads INTEGER, gap_s REAL, span_s REAL,
    margin_best REAL, max_margin REAL, size_best REAL, profit_best REAL,
    n_walk REAL, cost_walk REAL, fees_walk REAL, profit_walk REAL, max_profit_walk REAL, legs TEXT
);
CREATE INDEX IF NOT EXISTS idx_br_eps_ts ON br_eps (ts);
CREATE TABLE IF NOT EXISTS br_sums (
    event_ticker TEXT, ts REAL, n INTEGER, yes_margin REAL, yes_size REAL, no_margin REAL, no_legs INTEGER, no_size REAL
);
CREATE INDEX IF NOT EXISTS idx_br_sums ON br_sums (event_ticker, ts);
CREATE TABLE IF NOT EXISTS br_status (k TEXT PRIMARY KEY, v);
"""


# -- math -----------------------------------------------------------------------------------------------------------

def fee(price: float, contracts: float, rate: float = K_RATE) -> float:
    """Kalshi taker fee for one fill: rate x C x P x (1-P), rounded up to $0.0001."""
    if contracts <= 0 or rate <= 0:
        return 0.0
    ticks = round(rate * contracts * price * (1.0 - price) / FEE_TICK, 6)
    return round(math.ceil(ticks) * FEE_TICK, 4)


def fee_pc(price: float, rate: float = K_RATE) -> float:
    return rate * price * (1.0 - price)


Levels = Sequence[tuple[float, float]]     # (price, contracts), cheapest first


@dataclass
class Walk:
    sets: float = 0.0           # sets bought
    payout: float = 0.0         # guaranteed payout of everything bought
    cost: float = 0.0           # prices x contracts
    fees: float = 0.0           # rounded per leg and price level
    legs_used: int = 0
    margin: float | None = None  # first set's margin per set (unrounded fee); None = no set is possible

    @property
    def profit(self) -> float:
        return round(self.payout - self.cost - self.fees, 4)


def walk_sets(legs: Sequence[Levels], side: str, rate: float = K_RATE, cap: float = CAP, best_only: bool = False) -> Walk:
    """Buy sets while the next one still pays (per-contract fee unrounded), then charge rounded fees per leg and level.
    side 'yes': one YES on every leg (exhaustive events only), pays $1 a set; every leg must have an ask.
    side 'no': one NO on each leg whose 1 - price - fee > 0 (at least 2), pays (legs in the set - 1)."""
    pos = [0] * len(legs)
    left = [lv[0][1] if lv else 0.0 for lv in legs]
    fills: dict[tuple[int, float], float] = {}
    w = Walk()
    if side == "yes" and (not legs or any(not lv for lv in legs)):
        return w
    while w.sets < cap:
        live = [i for i, lv in enumerate(legs) if pos[i] < len(lv) and left[i] > 0]
        px = {i: legs[i][pos[i]][0] for i in live}
        if side == "yes":
            if len(live) < len(legs):
                break
            use = live
            margin = 1.0 - sum(px[i] + fee_pc(px[i], rate) for i in use)
            pay = 1.0
        else:
            use = [i for i in live if 1.0 - px[i] - fee_pc(px[i], rate) > 1e-12]
            if len(use) < 2:
                break
            margin = sum(1.0 - px[i] - fee_pc(px[i], rate) for i in use) - 1.0
            pay = len(use) - 1.0
        if w.margin is None:
            w.margin = round(margin, 6)
            w.legs_used = len(use)
        if margin <= 1e-12:
            break
        q = min(min(left[i] for i in use), cap - w.sets)
        for i in use:
            fills[(i, px[i])] = fills.get((i, px[i]), 0.0) + q
            left[i] -= q
            if left[i] <= 1e-9:
                pos[i] += 1
                left[i] = legs[i][pos[i]][1] if pos[i] < len(legs[i]) else 0.0
        w.sets += q
        w.payout += q * pay
        if best_only:
            break
    w.cost = round(sum(p * q for (_, p), q in fills.items()), 4)
    w.fees = round(sum(fee(p, q, rate) for (_, p), q in fills.items()), 4)
    return w


def yes_levels(ob: OrderBook) -> list[tuple[float, float]]:
    return [(lv.price, float(lv.size)) for lv in ob.yes_asks]


def no_levels(ob: OrderBook) -> list[tuple[float, float]]:
    """NO asks = 1 - YES bids, cheapest first."""
    return [(round(1.0 - lv.price, 4), float(lv.size)) for lv in ob.yes_bids]


# -- events ---------------------------------------------------------------------------------------------------------

def _decimals(x: float) -> int:
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return len(s.split(".")[1]) if "." in s else 0


def range_exhaustive(markets: Sequence[dict]) -> bool:
    """One `less`, one `greater`, the rest `between`, each bracket starting where the previous ended (at the strikes'
    own precision: 63-64 then 65 for integers, 49,999.99 then 50,000, 7,499.9999 then 7,500)."""
    lo = [m for m in markets if m.get("strike_type") in ("less", "less_or_equal")]
    hi = [m for m in markets if m.get("strike_type") in ("greater", "greater_or_equal")]
    bt = [m for m in markets if m.get("strike_type") == "between"]
    if len(lo) != 1 or len(hi) != 1 or len(bt) + 2 != len(markets) or not bt:
        return False
    try:
        bt.sort(key=lambda m: float(m["floor_strike"]))
        seq = [float(lo[0]["cap_strike"])]
        for m in bt:
            seq += [float(m["floor_strike"]), float(m["cap_strike"])]
        seq.append(float(hi[0]["floor_strike"]))
    except (TypeError, ValueError, KeyError):
        return False
    step = 10.0 ** -max(_decimals(v) for v in seq)
    for k in range(0, len(seq) - 1, 2):             # (end of one bracket, start of the next)
        d = seq[k + 1] - seq[k]
        if not (-1e-9 <= d <= step + 1e-9):
            return False
    return all(seq[k] <= seq[k + 1] + 1e-9 for k in range(1, len(seq) - 1, 2))   # each between: floor <= cap


def classify(event: dict, markets: Sequence[dict]) -> tuple[str, bool]:
    if all(m.get("strike_type") in RANGE_TYPES for m in markets):
        return ("range", True) if range_exhaustive(markets) else ("range_unverified", False)
    labels = [(m.get("yes_sub_title") or "").strip().lower() for m in markets]
    if len(markets) == 3 and str(event.get("series_ticker", "")).endswith("GAME") and sum(l in TIE_LABELS for l in labels) == 1:
        return "game3", True
    return "other", False


def _num(x: Any) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def _ts(s: str | None) -> float | None:
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None
    except ValueError:
        return None


@dataclass
class BEvent:
    event_ticker: str
    series: str
    title: str
    category: str
    kind: str
    exhaustive: bool
    tickers: list[str]
    rate: float
    vol24: float
    close_ts: float | None
    interval: float = 300.0
    next_due: float = 0.0
    last_read: float | None = None


def interval_for(e: BEvent, now: float) -> float:
    """Re-read interval: busy exhaustive sets and events closing within 24h most often."""
    soon = e.close_ts is not None and e.close_ts - now < 86400
    if (e.exhaustive and (e.vol24 >= 5000 or (soon and e.vol24 >= 500))) or e.vol24 >= 100_000:
        return 20.0
    if e.vol24 >= 2000 or (e.exhaustive and e.vol24 >= 100):
        return 60.0
    if e.vol24 >= 20:
        return 300.0
    return 1800.0


def parse_event(e: dict, rates: dict[str, float], now: float, min_markets: int = 3) -> BEvent | None:
    if not e.get("mutually_exclusive"):
        return None
    ms = [m for m in e.get("markets") or [] if m.get("status") == "active"]
    if len(ms) < min_markets:
        return None
    kind, exh = classify(e, ms)
    closes = [t for t in (_ts(m.get("close_time")) for m in ms) if t]
    be = BEvent(event_ticker=e["event_ticker"], series=e.get("series_ticker") or "", title=e.get("title") or "",
                category=e.get("category") or "", kind=kind, exhaustive=exh, tickers=[m["ticker"] for m in ms],
                rate=rates.get(e.get("series_ticker") or "", K_RATE),
                vol24=sum(_num(m.get("volume_24h_fp") if m.get("volume_24h_fp") is not None else m.get("volume_24h"))
                          for m in ms),
                close_ts=min(closes) if closes else None)
    be.interval = interval_for(be, now)
    return be


def series_rates(series: Sequence[dict]) -> dict[str, float]:
    """Taker fee rate per series: 0.07 x fee_multiplier (every `quadratic*` fee type charges takers the same way)."""
    out = {}
    for s in series:
        mult = s.get("fee_multiplier")
        out[s["ticker"]] = K_RATE * (float(mult) if mult is not None else 1.0)
    return out


# -- database -------------------------------------------------------------------------------------------------------

class BracketDB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def insert(self, table: str, row: dict, replace: bool = False) -> int:
        verb = "INSERT OR REPLACE" if replace else "INSERT"
        with self.conn:
            cur = self.conn.execute(f"{verb} INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                                    list(row.values()))
        return int(cur.lastrowid)

    def update(self, table: str, where: str, args: Sequence, **kv: Any) -> None:
        with self.conn:
            self.conn.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in kv)} WHERE {where}", [*kv.values(), *args])

    def status(self, **kv: Any) -> None:
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO br_status VALUES (?, ?)", list(kv.items()))

    def close(self) -> None:
        self.conn.close()


# -- the logger -----------------------------------------------------------------------------------------------------

class TokenBucket:
    def __init__(self, rate: float, capacity: float, wall: Callable[[], float]):
        self.rate, self.cap, self.wall = rate, capacity, wall
        self.tokens, self.t, self.pause_until = capacity, wall(), -1e18

    def _fill(self) -> None:
        now = self.wall()
        self.tokens = min(self.cap, self.tokens + (now - self.t) * self.rate)
        self.t = now

    def can(self, cost: float) -> bool:
        self._fill()
        return self.wall() >= self.pause_until and self.tokens >= cost

    def take(self, cost: float) -> None:
        self._fill()
        self.tokens -= cost


class BracketLogger:
    def __init__(self, db: BracketDB, session: requests.Session | None = None, tokens_per_s: float = 8.0,
                 wall: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep,
                 min_markets: int = 3, series: Sequence[str] | None = None):
        self.db, self.wall, self.sleep = db, wall, sleep
        self.session = session or requests.Session()
        self.bucket = TokenBucket(tokens_per_s, max(60.0, 10 * tokens_per_s), wall)
        self.min_markets, self.only_series = min_markets, set(series or [])
        self.events: dict[str, BEvent] = {}
        self.rates: dict[str, float] = {}
        self.streak: dict[tuple[str, str], dict] = {}
        self._sums_last: dict[str, float] = {}
        self._pending: dict[str, BEvent] = {}
        self._cursor: str | None = None
        self._refreshing = False
        self._refreshed = self._series_at = -1e18
        self.calls = {"books": 0, "events": 0, "series": 0}
        self.reads = self.episodes = self.errors = self.limited = 0

    # -- http -----------------------------------------------------------------------------------------------------
    def get(self, path: str, kind: str, **params: Any) -> Any:
        """Public Kalshi GET within the token budget. Pauses when the headers show under half the budget left
        (shared IP) and 60s after a 429."""
        self.bucket.take(COST[kind])
        self.calls[kind] += 1
        r = self.session.get(KALSHI_API_BASE + path, params={k: v for k, v in params.items() if v is not None}, timeout=20)
        h = {k.lower(): v for k, v in (r.headers or {}).items()}
        try:
            if float(h["x-ratelimit-remaining"]) < 0.5 * float(h["x-ratelimit-limit"]):
                self.bucket.pause_until = self.wall() + float(h.get("x-ratelimit-reset") or 5) + 1
        except (KeyError, ValueError):
            pass
        if r.status_code == 429:
            self.limited += 1
            self.bucket.pause_until = self.wall() + 60
            log.warning("Kalshi rate limit: pausing 60s")
        r.raise_for_status()
        return r.json()

    # -- discovery ------------------------------------------------------------------------------------------------
    def refresh_series(self) -> None:
        d = self.get("/series", "series")
        self.rates = series_rates(d.get("series") or [])
        self._series_at = self.wall()
        for e in self.events.values():
            e.rate = self.rates.get(e.series, K_RATE)

    def load_events(self, events: Sequence[dict]) -> None:
        """Start from a saved /events dump (with nested markets) instead of paging the API first; the hourly refresh
        replaces it. For a laptop sharing its IP with a heavy fetch."""
        self._refreshing, self._cursor, self._pending = True, None, {}
        self._finish_refresh(events)

    def refresh_page(self) -> None:
        """One /events page; when the last page is in, swap the event set (keeping each event's schedule)."""
        if not self._refreshing:
            self._refreshing, self._cursor, self._pending = True, None, {}
        d = self.get("/events", "events", status="open", limit=200, with_nested_markets="true", cursor=self._cursor)
        self._cursor = d.get("cursor") or None
        self._finish_refresh(d.get("events") or [])

    def _finish_refresh(self, events: Sequence[dict]) -> None:
        now = self.wall()
        for e in events:
            if self.only_series and e.get("series_ticker") not in self.only_series:
                continue
            be = parse_event(e, self.rates, now, self.min_markets)
            if be is not None:
                self._pending[be.event_ticker] = be
        if self._cursor:
            return
        old = self.events
        for et, be in self._pending.items():
            if et in old:
                be.next_due, be.last_read = old[et].next_due, old[et].last_read
            else:
                be.next_due = now
        self.events, self._pending, self._refreshing, self._refreshed = self._pending, {}, False, now
        with self.db.conn:
            self.db.conn.executemany(
                "INSERT INTO br_events (event_ticker, series, title, category, kind, exhaustive, n, rate, vol24, close_ts,"
                " interval_s, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(event_ticker) DO UPDATE"
                " SET n=excluded.n, vol24=excluded.vol24, interval_s=excluded.interval_s, kind=excluded.kind,"
                " exhaustive=excluded.exhaustive, rate=excluded.rate, last_seen=excluded.last_seen",
                [(e.event_ticker, e.series, e.title, e.category, e.kind, int(e.exhaustive), len(e.tickers), e.rate,
                  e.vol24, e.close_ts, e.interval, now, now) for e in self.events.values()])
        for key in [k for k in self.streak if k[0] not in self.events]:
            self.close(key)
        load = sum(math.ceil(len(e.tickers) / MAX_TICKERS) * COST["books"] / e.interval for e in self.events.values())
        log.info("%d bracket events (%d exhaustive), %d markets; book reads want %.1f tokens/s of %.1f",
                 len(self.events), sum(e.exhaustive for e in self.events.values()),
                 sum(len(e.tickers) for e in self.events.values()), load, self.bucket.rate)

    # -- books ----------------------------------------------------------------------------------------------------
    def pick(self, now: float) -> list[BEvent]:
        """The most overdue events that fit in one batched read (or one event too big for a single call)."""
        # most late relative to its own interval first: when the budget can't cover every interval, each event is still
        # read about in proportion to 1 / interval
        due = sorted((e for e in self.events.values() if e.next_due <= now),
                     key=lambda e: -(now - e.next_due + e.interval) / e.interval)
        if not due:
            return []
        if len(due[0].tickers) > MAX_TICKERS:
            return [due[0]]
        out, n = [], 0
        for e in due:
            if len(e.tickers) <= MAX_TICKERS - n:
                out.append(e)
                n += len(e.tickers)
        return out

    def books(self, tickers: Sequence[str]) -> tuple[dict[str, OrderBook], float]:
        out: dict[str, OrderBook] = {}
        t0 = self.wall()
        for i in range(0, len(tickers), MAX_TICKERS):
            while not self.bucket.can(COST["books"]):
                self.sleep(0.2)
            d = self.get("/markets/orderbooks", "books", tickers=list(tickers[i:i + MAX_TICKERS]))   # repeated param
            for row in d.get("orderbooks") or []:
                out[row["ticker"]] = parse_orderbook(row["ticker"], row)
        return out, self.wall() - t0

    def read_due(self) -> int:
        now = self.wall()
        evs = self.pick(now)
        if not evs:
            return 0
        try:
            got, span = self.books([t for e in evs for t in e.tickers])
        except Exception as exc:  # noqa: BLE001 - a failed read must not stop the log
            self.errors += 1
            log.debug("books failed: %s", str(exc)[:120])
            for e in evs:
                e.next_due = now + min(e.interval, 30.0)
            return 0
        t = self.wall()
        new = 0
        for e in evs:
            e.next_due = t + e.interval
            new += self.evaluate(e, got, t, span)
            e.last_read = t
        self.reads += len(evs)
        return new

    def evaluate(self, e: BEvent, books: dict[str, OrderBook], now: float, span: float) -> int:
        if any(t not in books for t in e.tickers):
            return 0
        obs = [books[t] for t in e.tickers]
        sides = {"no": [no_levels(o) for o in obs]}
        if e.exhaustive:
            sides["yes"] = [yes_levels(o) for o in obs]
        res = {s: (walk_sets(lv, s, e.rate, best_only=True), lv) for s, lv in sides.items()}
        self.log_sums(e, now, res)
        new = 0
        for s, (best, lv) in res.items():
            key = (e.event_ticker, s)
            st = self.streak.get(key)
            if not (best.margin is not None and best.margin > 1e-12 and best.sets >= 1 and best.profit > 0):
                self.close(key)
                continue
            if st is None:
                self.streak[key] = {"first": now, "last": now, "n": 1, "max_margin": best.margin}
                continue
            gap = now - st["last"]
            st["last"], st["n"] = now, st["n"] + 1
            st["max_margin"] = max(st["max_margin"], best.margin)
            if st["n"] == 2:
                st["id"] = self.open_episode(e, s, best, lv, st, gap, span)
                new += 1
            elif st.get("id"):
                walk = walk_sets(lv, s, e.rate)
                st["max_profit_walk"] = max(st.get("max_profit_walk", 0.0), walk.profit)
                self.db.update("br_eps", "id=?", [st["id"]], last_ts=now, reads=st["n"], max_margin=st["max_margin"],
                               max_profit_walk=st["max_profit_walk"])
        return new

    def log_sums(self, e: BEvent, now: float, res: dict[str, tuple[Walk, Any]]) -> None:
        y = res.get("yes", (None, None))[0]
        n = res["no"][0]
        near = any(w is not None and w.margin is not None and w.margin > NEAR for w in (y, n))
        if not near and now - self._sums_last.get(e.event_ticker, -1e18) < SUMS_EVERY_S:
            return
        self._sums_last[e.event_ticker] = now
        self.db.insert("br_sums", dict(event_ticker=e.event_ticker, ts=now, n=len(e.tickers),
                                       yes_margin=y.margin if y else None, yes_size=y.sets if y else None,
                                       no_margin=n.margin, no_legs=n.legs_used, no_size=n.sets))

    def open_episode(self, e: BEvent, side: str, best: Walk, lv: list[Levels], st: dict, gap: float, span: float) -> int:
        self.episodes += 1
        walk = walk_sets(lv, side, e.rate)
        st["max_profit_walk"] = walk.profit
        legs = [{"t": t, "px": l[0][0], "sz": l[0][1]} for t, l in zip(e.tickers, lv) if l]
        row = dict(event_ticker=e.event_ticker, series=e.series, kind=e.kind, exhaustive=int(e.exhaustive), side=side,
                   n_market=len(e.tickers), n_legs=best.legs_used, rate=e.rate, interval_s=e.interval,
                   first_ts=st["first"], ts=st["last"], last_ts=st["last"], reads=st["n"], gap_s=round(gap, 2),
                   span_s=round(span, 2), margin_best=best.margin, max_margin=st["max_margin"], size_best=best.sets,
                   profit_best=best.profit, n_walk=walk.sets, cost_walk=walk.cost, fees_walk=walk.fees,
                   profit_walk=walk.profit, max_profit_walk=walk.profit, legs=json.dumps(legs))
        log.info("episode %s %s: %d legs, %.2fc a set, %g sets at best ($%.2f), walk %g sets ($%.2f)", e.event_ticker,
                 side, best.legs_used, 100 * best.margin, best.sets, best.profit, walk.sets, walk.profit)
        return self.db.insert("br_eps", row)

    def close(self, key: tuple) -> None:
        st = self.streak.pop(key, None)
        if st and st.get("id"):
            self.db.update("br_eps", "id=?", [st["id"]], last_ts=st["last"], reads=st["n"], max_margin=st["max_margin"])

    # -- loop -----------------------------------------------------------------------------------------------------
    def heartbeat(self, note: str = "") -> None:
        self.db.status(updated_ts=self.wall(), events=len(self.events), reads=self.reads, episodes=self.episodes,
                       book_calls=self.calls["books"], event_calls=self.calls["events"], limited=self.limited,
                       errors=self.errors, note=note)

    def step(self) -> None:
        now = self.wall()
        if now - self._series_at >= SERIES_REFRESH_S and self.bucket.can(COST["series"]):
            try:
                self.refresh_series()
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                self._series_at = now - SERIES_REFRESH_S + 300
                log.warning("series failed: %s", str(exc)[:120])
            return
        if (self._refreshing or now - self._refreshed >= REFRESH_S) and self.bucket.can(COST["events"]) \
                and (not self.events or self.bucket.tokens >= COST["events"] + COST["books"]):
            try:
                self.refresh_page()
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                log.warning("events page failed: %s", str(exc)[:120])
            return
        if self.events and self.bucket.can(COST["books"]):
            self.read_due()

    def run(self, seconds: float) -> None:
        end = self.wall() + seconds
        beat = -1e18
        self.heartbeat("starting")
        while self.wall() < end:
            t = self.wall()
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                if self.errors <= 10 or self.errors % 100 == 0:
                    log.warning("step failed (%d so far): %s", self.errors, str(exc)[:200])
            if t - beat >= 30:
                beat = t
                self.heartbeat()
            self.sleep(max(0.05, 0.25 - (self.wall() - t)))
        for key in list(self.streak):
            self.close(key)


def report(db_path: str, since_ts: float = 0.0) -> str:
    """Episodes by series and side; near misses from br_sums."""
    import pandas as pd
    from contextlib import closing
    with closing(sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)) as c:
        e = pd.read_sql_query("SELECT * FROM br_eps WHERE ts >= ?", c, params=[since_ts])
        s = pd.read_sql_query("SELECT s.*, b.series, b.kind, b.exhaustive FROM br_sums s JOIN br_events b USING (event_ticker)"
                              " WHERE s.ts >= ?", c, params=[since_ts])
        ev = pd.read_sql_query("SELECT kind, exhaustive, COUNT(*) n, SUM(n) markets, SUM(vol24) vol24 FROM br_events"
                               " GROUP BY kind, exhaustive", c)
    out = ["events seen (kind, exhaustive, events, markets, 24h contracts):"]
    out += [f"  {r.kind:17s} {r.exhaustive} {r.n:6d} {r.markets:7d} {r.vol24:12,.0f}" for r in ev.itertuples()]
    if s.empty:
        return "\n".join(out + ["no reads yet"])
    hours = max((s.ts.max() - s.ts.min()) / 3600, 1 / 60)
    out.append(f"{hours:.2f} h of reads, {s.event_ticker.nunique()} events in br_sums")
    for side, col in (("yes", "yes_margin"), ("no", "no_margin")):
        x = s[s[col].notna()]
        if side == "yes":
            x = x[x.exhaustive == 1]
        if x.empty:
            continue
        best = x.groupby("event_ticker")[col].max()
        out.append(f"{side}: best margin per event (c): p50 {100*best.median():.2f}, p90 {100*best.quantile(.9):.2f}, "
                   f"max {100*best.max():.2f}; events ever within 1c {int((best > -0.01).sum())}, ever > 0 {int((best > 0).sum())}"
                   f" of {len(best)}")
    if e.empty:
        return "\n".join(out + ["no episodes yet"])
    e["dur"] = e.last_ts - e.first_ts
    out.append(f"{len(e)} episodes on {e.event_ticker.nunique()} events ({len(e)/hours:.2f} an hour)")
    out.append("series               side kind              eps  events  margin(c) dur(s)  sets@best  $best/ep  $walk/ep")
    for (ser, side, kind), x in e.groupby(["series", "side", "kind"]):
        out.append(f"{ser:20s} {side:4s} {kind:16s} {len(x):5d} {x.event_ticker.nunique():6d} {100*x.margin_best.median():9.2f}"
                   f" {x.dur.median():7.0f} {x.size_best.median():9.0f} {x.profit_best.mean():9.3f} {x.profit_walk.mean():9.3f}")
    out.append(f"all: median margin {100*e.margin_best.median():.2f}c, median $best {e.profit_best.median():.3f}, "
               f"mean $walk {e.profit_walk.mean():.3f}, $/day (walk, upper bound) {e.profit_walk.sum()/hours*24:.1f}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="brackets.db")
    p.add_argument("--seconds", type=float, default=3600)
    p.add_argument("--tokens-per-s", type=float, default=8.0)
    p.add_argument("--series", nargs="*", help="only these series (default: every mutually exclusive event)")
    p.add_argument("--events-json", help="start from a saved /events dump (nested markets) instead of paging first")
    p.add_argument("--report", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.report:
        print(report(args.db))
        return 0
    db = BracketDB(args.db)
    lg = BracketLogger(db, tokens_per_s=args.tokens_per_s, series=args.series)
    if args.events_json:
        with open(args.events_json) as f:
            lg.load_events(json.load(f))

    def stop(*_: Any) -> None:
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        lg.run(args.seconds)
    except KeyboardInterrupt:
        pass
    lg.heartbeat("stopped")
    db.close()
    print(report(args.db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
