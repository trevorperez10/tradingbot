"""Maker pilot on Polymarket US: resting post-only bids priced off global Polymarket, the strategy mm_sim.py simulates.
SHADOW by default (decides, logs every order it would send, simulates fills from the US trade stream); real money only
with --real-money, the user's own key and their explicit decision. Nothing here places an order itself: every write goes
through executor.PmusTrader.

    python mm_live.py --db mm_live.db --pmus-db pmus.db --seconds 86400   # shadow (server: mm-live.service, not enabled)
    python mm_live.py --db mm_live.db --report                              # actions, request rate, fills, P&L by mode
    python mm_live.py --db mm_live.db --pmus-db pmus.db --probe --seconds 60   # read-only: private order stream + open orders
    python mm_live.py ... --real-money                                      # REAL MONEY (needs PMUS_LIVE_KEY_ID + secret)

    python mm_live.py --hedged --db mm_hedged.db --pmus-db pmus.db --seconds 86400   # two-sided shadow (never real money)

Two-sided mode (`--hedged`, HEDGED limits; Dec 27 2026): the rule of research/triangulation/forward.py run live. While a match is in play, a
bid of 10 on BOTH teams 3c under global, leaning up to 1c away from what is held, at most 20 contracts net a match, left alone while within 1c
of the target. All sides share one budget of 12 requests a second (at most 18 in any one second); pulls and price cuts go first, and a waiting side is re-read when its turn
comes, so only its newest price is sent. Shadow requests take effect `shadow_delay_s` after they are sent and are refused if they would
cross by then; fills count only the size that traded. It exists to show whether we keep up: ml_actions.latency_ms is the wait from global's
change to our request, ml_speed how far behind the feed we run. `--hedged --real-money` is refused.

Built Dec 10 2026 at the user's request, before any maker verdict (mm_sim / mm_forward), so the plumbing is ready. Going
live, and every number in MmLimits, is the user's decision.

Quoting (the mm_sim rule, at the cell mm_forward tests): for each linked MAIN_GAMES match and team j, fair = global mid of
team j's token when its spread <= 4c and the mid is in 5-95%; quote only sides with fair >= 35%; bid floor_cent(fair - K)
for team j, post-only, only below the US ask for team j and while the US market is open; re-priced on every global change
(no added delay: our reaction is the real latency), pulled when the fair stops being valid; once a team has a fill the
other team is never quoted (Polymarket US nets the two). Team j long = BID YES at p; short = ASK YES at 1 - p.

Caps (MmLimits, on top of the rule; shadow obeys them too so it shows what live would do): contracts a quote and a team,
sides quoted at once, open dollars (filled at cost + resting notional), daily and total loss (open positions count
against the total, and a settled loss past it stops for good), a request budget (Polymarket US allows 25 requests/s per
IP, shared with the taker trader; a move that can't be sent in time becomes a pull), both market feeds (and in live the
private order stream) connected and fresh, a stop file, and a breaker after repeated failed sends. Markets where the taker
trader (pmus_trader.py) holds a live position are skipped. On every stop, halt or exit each of OUR resting orders is
cancelled by id; nothing ever cancels by "all markets" (that would cancel the account holder's own orders too).

Fills: shadow uses mm_sim's queue model (join behind the size shown at our price, fill on trades at our price after the
queue, all at once on a trade through it). Live takes the exchange's: the private order stream for speed, and a lookup of
each resting order every LOOKUP_S as the truth (cumQuantity). Every live order keeps a record (Order, ml_orders) after its quote
is gone, and is looked up until the exchange calls it final, so a fill that races with a cancel or a re-price is still booked, once.
A place that got no answer (or whose answer we died before saving) is looked for by side, price and size, and its match isn't quoted until it is
found, or ruled out by our position there; if neither works, quoting halts until a person has looked (--checked). tests/mm_crash.py kills the
bot at every request and every database write to check all of this. Quoting halts if an order stays unconfirmed, or if a re-price comes back under a new order id (the docs don't say how fills are
counted then). Settlement from Polymarket US's own settlement price.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import signal
import sqlite3
import ssl
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import mm_logger as ML
import mm_sim as S
from pmus_logger import MAIN_GAMES

log = logging.getLogger(__name__)
EPS = 1e-9
PRIVATE_PATH = "/v1/ws/private"
LOOKUP_S = 15.0
CONFIRM_S = 3.0                    # an order no longer quoted: look it up this often until the exchange calls it final
UNCONFIRMED_S = 120.0              # still not final after this long: stop quoting until it is
KEEP_S = 3600.0                    # keep a final order's record this long, for late messages
LOOKUP_GAP_S = 0.2                 # between lookups: at most 5 a second out of the 25 all our programs share
LOOKUP_BATCH = 15
UNCONFIRMED = "orders not confirmed"
UNSAVED = "can't save orders"
CHECK = "check the account"
EXPIRE_S = 600.0                   # every resting order expires 10 min after it was placed or last moved
ORPHAN_S = 600.0                   # a fill on an id we don't know is kept this long
ARRIVE_S = 30.0                    # a place with no answer that isn't open and left no trace in our position: written off after this long
SURE_S = 10.0                      # ... and only if every look says so for this long (positions may trail fills)
TOO_OLD_S = 3600.0                 # ... but one this old when first looked at can't be ruled out: a person checks it
STOP_S = 25.0                      # at the end, keep cancelling and asking this long
FILL_TYPES = ("EXECUTION_TYPE_FILL", "EXECUTION_TYPE_PARTIAL_FILL")
FINAL = ("ORDER_STATE_FILLED", "ORDER_STATE_CANCELED", "ORDER_STATE_REJECTED", "ORDER_STATE_EXPIRED")
SCHEMA = """
CREATE TABLE IF NOT EXISTS ml_actions (id INTEGER PRIMARY KEY, ts REAL NOT NULL, mode TEXT NOT NULL, cid TEXT, slug TEXT, team INTEGER,
    kind TEXT NOT NULL, price REAL, qty INTEGER, order_id TEXT, status TEXT, http INTEGER, latency_ms REAL, note TEXT, request TEXT, response TEXT);
CREATE INDEX IF NOT EXISTS idx_ml_actions ON ml_actions (mode, ts);
CREATE TABLE IF NOT EXISTS ml_fills (id INTEGER PRIMARY KEY, ts REAL NOT NULL, mode TEXT NOT NULL, cid TEXT NOT NULL, slug TEXT NOT NULL,
    team INTEGER NOT NULL, us_side INTEGER NOT NULL, price REAL NOT NULL, qty REAL NOT NULL, cost REAL NOT NULL, order_id TEXT,
    trade_id TEXT, src TEXT, start_ts REAL, settlement REAL, payout REAL, pnl REAL, settled_ts REAL);
CREATE INDEX IF NOT EXISTS idx_ml_fills ON ml_fills (mode, settled_ts);
CREATE TABLE IF NOT EXISTS ml_orders (order_id TEXT PRIMARY KEY, mode TEXT NOT NULL, cid TEXT NOT NULL, team INTEGER NOT NULL, slug TEXT NOT NULL,
    side0 INTEGER NOT NULL, start_ts REAL, ts REAL NOT NULL, final_ts REAL);
CREATE TABLE IF NOT EXISTS ml_meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS ml_status (id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT, started_ts REAL, updated_ts REAL, links INTEGER,
    quotes INTEGER, halted TEXT, feeds TEXT, note TEXT);
CREATE TABLE IF NOT EXISTS ml_speed (ts REAL PRIMARY KEY, msgs INTEGER, lag50 REAL, lag99 REAL, loop99 REAL, waiting INTEGER, live INTEGER, quotes INTEGER);
"""


@dataclass(frozen=True)
class MmLimits:
    """Caps for a maker pilot. Defaults are a proposal, not a decision: switching real money on, and every number here,
    is the user's call. Shadow obeys the same caps."""
    k: float = 0.03                   # bid this far under global's mid (mm_forward's cell)
    quote_size: int = 5               # contracts a quote (mm_sim: 10)
    max_team: int = 10                # contracts held on one team of a match (mm_sim: 50)
    max_sides: int = 6                # sides with a resting quote at once
    max_open_usd: float = 50.0        # filled positions at cost + resting notional
    daily_loss: float = 15.0          # settled loss since 00:00 UTC: no new quotes until tomorrow
    total_loss: float = 40.0          # settled P&L minus open cost below -this: stop; settled below it: stop for good
    req_per_s: float = 8.0            # places / moves (token bucket); Polymarket US allows 25/s per IP in all
    req_burst: float = 10.0
    cancel_per_s: float = 12.0        # pulls have their own budget so they never wait on moves
    feed_quiet_s: float = 20.0        # no message on a market feed this long = down
    max_errors: int = 3               # failed sends in a row (no answer / 5xx): halt
    reject_pause_s: float = 5.0       # a 4xx on a side (e.g. post-only would cross): leave it alone this long
    stop_file: str = "/var/lib/tradingbot/MM_STOP"
    stage_start: float = 0.0          # loss stops count fills from here
    # two-sided mode only (forward.py's rule); max_team, cancel_per_s and the 35% floor don't apply there
    hedged: bool = False
    max_net: float = 20.0             # contracts of one team net of the other
    lean: float = 0.01                # bid this much lower when max_net is held, in proportion
    band: float = 0.01                # leave a quote alone while this close to its target
    min_fair: float = 0.15            # quote only while global's mid is in [min_fair, 1 - min_fair]
    shadow_delay_s: float = 0.0       # shadow: a request takes effect this long after it is sent


# Shadow caps wide enough to follow the rule on every live match. The dollar figures are placeholders, not a decision about a pilot.
# Delay: the rule's 0.25s plus the ~0.05s after which we hear of a trade.
# Requests: at most 12 + 6 = 18 in any second. 15 with a burst of 15 let 29 through, over the exchange's 25 (Dec 27 2026).
HEDGED = MmLimits(hedged=True, quote_size=10, max_sides=60, max_open_usd=400.0, daily_loss=50.0, total_loss=150.0, req_per_s=12.0, req_burst=6.0,
                  reject_pause_s=1.0, shadow_delay_s=0.30)


def floor_cent(x: float) -> float:
    return S.floor_cent(x)


def us_side_of(side0: int, j: int) -> int:
    """0 = team j is the long (YES) side of the US market."""
    return side0 if j == 0 else 1 - side0


def team_book(book: dict | None, us_side: int) -> tuple[str | None, list[tuple[float, float]], float | None]:
    """(state, team bid levels best first, team best ask) from a US book {state, bids, offers} on the long side."""
    if not book:
        return None, [], None
    bids, offers = book.get("bids") or [], book.get("offers") or []
    if us_side == 0:
        return book.get("state"), [(p, q) for p, q in bids], (offers[0][0] if offers else None)
    return book.get("state"), [(round(1 - p, 4), q) for p, q in offers], (round(1 - bids[0][0], 4) if bids else None)


def valid_fair(bid: float | None, ask: float | None) -> float | None:
    """mm_sim's fair: global mid with spread <= 4c, inside 5-95%."""
    if bid is None or ask is None or bid != bid or ask != ask:
        return None
    mid = (bid + ask) / 2
    if ask - bid > S.MAX_G_SPREAD + EPS or not S.LO <= mid <= S.HI:
        return None
    return mid


def order_body(slug: str, us_side: int, price: float, qty: int, now: float) -> dict:
    """Post-only order resting at team price `price` (Create Order v2), good till now + EXPIRE_S: if the bot dies without
    cancelling (kill -9, power), its quotes expire on their own within minutes."""
    yes = price if us_side == 0 else round(1 - price, 4)
    return {"marketSlug": slug, "side": "BID" if us_side == 0 else "ASK", "price": {"value": f"{yes:.2f}", "currency": "USD"},
            "quantity": str(int(qty)), "time_in_force": "TIME_IN_FORCE_GOOD_TILL_DATE",
            "expiration_time_ms": int((now + EXPIRE_S) * 1000), "post_only": True}


def modify_body(slug: str, us_side: int, price: float, total_qty: int, now: float) -> dict:
    """Modify Order v2: new price, new TOTAL quantity (shares already filled on this order included), expiry pushed out."""
    yes = price if us_side == 0 else round(1 - price, 4)
    return {"marketSlug": slug, "price": {"value": f"{yes:.2f}", "currency": "USD"}, "quantity": str(int(total_qty)),
            "time_in_force": "TIME_IN_FORCE_GOOD_TILL_DATE", "good_till_time_ms": int((now + EXPIRE_S) * 1000), "post_only": True}


@dataclass
class Quote:
    price: float
    left: float                        # contracts still resting (fills are fractional on this exchange)
    order_id: str | None
    filled: float = 0                  # shares filled on this order id so far (modify's quantity counts them)
    queue: float = 0.0                 # shadow only: contracts ahead of us
    ts: float = 0.0
    unsure: bool = False               # a re-price got no answer: it may rest at either price, so it must be pulled


@dataclass
class Order:
    """A live order, kept after its quote is gone. `booked` is what is in ml_fills; the stream and the lookups each give a running total,
    and only the part above `booked` is ever added, so neither can miss a fill for good or count one twice."""
    key: tuple[str, int]
    m: dict                            # its match, kept in case the link goes away
    ts: float
    booked: float = 0.0
    paid: float = 0.0                  # booked contracts x their price on the long book
    streamed: float = 0.0
    total: float = math.inf            # contracts it may fill in all (unknown for one an earlier run left)
    px: float = 1.0                    # the most a contract of it can cost
    hold: bool = False                 # may rest though we don't quote it (a place or re-price without an answer): its match waits until it is final
    checked: float = -math.inf         # last lookup
    closed: float | None = None        # when it was first seen without a quote
    final: float | None = None         # when the exchange called it final


@dataclass
class Unknown:
    """A place that got no answer. It may rest, have filled, or never have arrived: nothing is quoted on its match until we know."""
    ts: float
    key: tuple[str, int]
    m: dict
    us_side: int
    yes_px: float
    qty: float
    clean: bool | None = None          # what the last looks said: it never filled (True), or something there is unexplained (False)
    since: float = 0.0                 # ... and since when they have said so
    check: bool = False                # couldn't be explained: a person has to look (--checked)


def took(http: int | None) -> bool:
    return http is not None and 200 <= http < 300


def refused(http: int | None) -> bool:
    """The exchange looked at a request and said no. No answer, a 5xx or a timeout can mean anything."""
    return http is not None and 400 <= http < 500 and http != 408


class Bucket:
    def __init__(self, rate: float, burst: float):
        self.rate, self.burst, self.tokens, self.t = rate, burst, burst, None

    def take(self, now: float) -> bool:
        if self.t is not None:
            self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate)
        self.t = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False


@dataclass
class Engine:
    """All decisions, no I/O. `evaluate` returns the next action for a side; the runner sends it and reports back."""
    limits: MmLimits
    mode: str = "shadow"
    links: dict[str, dict] = field(default_factory=dict)          # cid -> link
    g: dict[tuple[str, int], tuple] = field(default_factory=dict)   # (cid, j) -> (bid, ask)
    us: dict[str, dict] = field(default_factory=dict)              # slug -> {state, bids, offers}
    quotes: dict[tuple[str, int], Quote] = field(default_factory=dict)
    held: dict[tuple[str, int], float] = field(default_factory=dict)
    busy: set = field(default_factory=set)
    paused: dict[tuple[str, int], float] = field(default_factory=dict)
    feeds: dict[str, bool] = field(default_factory=lambda: {"global": False, "us": False})
    blocked: set = field(default_factory=set)                     # cids the taker trader holds
    open_cost: float = 0.0                                        # filled, unsettled, at cost (this mode)
    halted: str | None = None
    errors: int = 0
    cost: dict[tuple[str, int], float] = field(default_factory=dict)       # two-sided: dollars paid per side, unsettled
    live: set | None = None                                      # cids in play; None = don't care (one-sided mode)

    def __post_init__(self) -> None:
        self.moves = Bucket(self.limits.req_per_s, self.limits.req_burst)
        self.pulls = Bucket(self.limits.cancel_per_s, self.limits.cancel_per_s)
        self.by_slug: dict[str, str] = {}
        self.by_order: dict[str, tuple[str, int]] = {}
        self.pending_usd: dict[tuple[str, int], float] = {}       # two-sided: places on their way, not yet in quotes
        self.reserved: dict[tuple[str, int], float] = {}          # live: contracts that may still fill on orders we no longer quote
        self.reserved_usd = 0.0                                   # live: what those, and places without an answer, may cost
        self.unknown: set[str] = set()                            # live: matches with a place that got no answer

    # -- state ------------------------------------------------------------------------------------
    def set_links(self, links: list[dict]) -> None:
        self.links = {m["cid"]: m for m in links}
        self.by_slug = {m["slug"]: m["cid"] for m in links}

    def resting_usd(self) -> float:
        return sum(q.price * q.left for q in self.quotes.values()) + sum(self.pending_usd.values()) + self.reserved_usd

    def feeds_ok(self) -> bool:
        return all(self.feeds.values())

    def target(self, key: tuple[str, int], now: float) -> float | None:
        """The price the rule wants resting for this side now, or None (no quote)."""
        cid, j = key
        m = self.links.get(cid)
        if m is None or self.halted or not self.feeds_ok() or cid in self.blocked or cid in self.unknown or now < self.paused.get(key, 0.0):
            return None
        bid, ask = self.g.get(key, (None, None))
        fair = valid_fair(bid, ask)
        if self.limits.hedged:
            return self._hedged_target(key, m, fair)
        if fair is None or fair < S.MIN_FAIR:
            return None
        t = floor_cent(fair - self.limits.k)
        if not S.LO <= t <= S.HI:
            return None
        state, _, us_ask = team_book(self.us.get(m["slug"]), us_side_of(m["side0"], j))
        if state != "MARKET_STATE_OPEN" or us_ask is None or t >= us_ask - EPS:
            return None
        if self.held.get((cid, 1 - j), 0) > 0 or self.held.get(key, 0) + self.reserved.get(key, 0) >= self.limits.max_team:
            return None
        return t

    # -- two-sided mode -----------------------------------------------------------------------------
    def net(self, key: tuple[str, int]) -> float:
        return self.held.get(key, 0) - self.held.get((key[0], 1 - key[1]), 0)

    def room(self, key: tuple[str, int]) -> float:
        return max(0.0, self.limits.max_net - self.net(key) - self.reserved.get(key, 0))

    def _hedged_target(self, key: tuple[str, int], m: dict, fair: float | None) -> float | None:
        lim = self.limits
        if fair is None or not lim.min_fair <= fair <= 1 - lim.min_fair or self.room(key) < 1 or (self.live is not None and key[0] not in self.live):
            return None
        if (self.us.get(m["slug"]) or {}).get("state") != "MARKET_STATE_OPEN":
            return None
        t = floor_cent(fair - lim.k - lim.lean * max(0.0, self.net(key)) / lim.max_net)
        return t if t >= 0.02 else None

    def us_ask(self, key: tuple[str, int]) -> float | None:
        m = self.links.get(key[0])
        return team_book(self.us.get(m["slug"]), us_side_of(m["side0"], key[1]))[2] if m else None

    def wanted(self, key: tuple[str, int], now: float) -> dict | None:
        """Two-sided: the request this side needs now, before the budget."""
        t, q = self.target(key, now), self.quotes.get(key)
        pull = {"kind": "pull"} if q is not None else None
        if t is None or (q is not None and q.unsure):
            return pull
        if q is not None and q.left > 0 and abs(q.price - t) <= self.limits.band + EPS:
            return None
        ask, qty = self.us_ask(key), int(min(self.limits.quote_size, self.room(key)))
        if ask is None or t >= ask - EPS:
            return pull
        extra = t * qty - (q.price * q.left if q else 0)
        if (q is None and len(self.quotes) + len(self.pending_usd) >= self.limits.max_sides) or self.open_cost + self.resting_usd() + extra > self.limits.max_open_usd + EPS:
            return pull
        return {"kind": "move" if q is not None else "place", "price": t, "qty": qty}

    def schedule(self, since: dict[tuple[str, int], float], now: float) -> list[tuple[tuple[str, int], dict, float]]:
        """Two-sided: what to send now out of the sides waiting in `since` (side -> when it changed), pulls and price cuts first, then the
        longest wait. Sides sent or needing nothing leave `since`; the rest stay and are read afresh next time."""
        ready = []
        for key in list(since):
            if key in self.busy:
                continue
            a = self.wanted(key, now)
            if a is None:
                if now >= self.paused.get(key, 0.0):
                    del since[key]
                else:
                    since[key] = self.paused[key]                 # look again when the pause ends; the pause isn't counted as our delay
                continue
            q = self.quotes.get(key)
            ready.append((not (q is not None and (a["kind"] == "pull" or a["price"] < q.price)), since[key], key, a))
        out = []
        for _, t0, key, a in sorted(ready, key=lambda x: x[:3]):
            a = self.wanted(key, now)                             # earlier sends of this round may have used up the caps
            if a is None:
                del since[key]
                continue
            if not self.moves.take(now):
                break
            del since[key]
            self.busy.add(key)
            out.append((key, a, t0))
            if a["kind"] == "place":
                self.pending_usd[key] = a["price"] * a["qty"]
        return out

    def lands(self, key: tuple[str, int], a: dict) -> bool:
        """Two-sided shadow: would the exchange take this request, arriving now?"""
        if a["kind"] == "pull":
            return True
        m, ask = self.links.get(key[0]), self.us_ask(key)
        return m is not None and ask is not None and self.us[m["slug"]].get("state") == "MARKET_STATE_OPEN" and a["price"] < ask - EPS and self.room(key) > 0

    def exposure(self) -> float:
        """Two-sided: the most the unsettled positions can still lose. A pair pays $1 whoever wins."""
        out = 0.0
        for cid in {c for c, _ in self.cost}:
            h = [self.held.get((cid, j), 0) for j in (0, 1)]
            out += max(0.0, self.cost.get((cid, 0), 0) + self.cost.get((cid, 1), 0) - min(h))
        return out

    def evaluate(self, key: tuple[str, int], now: float) -> dict | None:
        """Next action for a side: place / move / pull, or None. Applies the caps and the request budget."""
        if key in self.busy:
            return None
        want, q = self.target(key, now), self.quotes.get(key)
        if want is None or (q is not None and q.unsure):
            if q is None:
                return None
            return {"kind": "pull"} if self.pulls.take(now) else None
        qty = int(min(self.limits.quote_size, self.limits.max_team - self.held.get(key, 0) - self.reserved.get(key, 0)))
        if qty <= 0:
            return {"kind": "pull"} if q is not None and self.pulls.take(now) else None
        if q is not None and abs(q.price - want) < EPS and q.left > 0:
            return None
        if q is None:
            if len(self.quotes) >= self.limits.max_sides:
                return None
            if self.open_cost + self.resting_usd() + want * qty > self.limits.max_open_usd + EPS:
                return None
            return {"kind": "place", "price": want, "qty": qty} if self.moves.take(now) else None
        extra = want * qty - q.price * q.left
        if self.open_cost + self.resting_usd() + extra > self.limits.max_open_usd + EPS:
            return {"kind": "pull"} if self.pulls.take(now) else None
        if self.moves.take(now):
            return {"kind": "move", "price": want, "qty": qty}
        return {"kind": "pull"} if self.pulls.take(now) else None      # can't re-price in time: don't leave it stale

    def done(self, key: tuple[str, int], action: dict, ok: bool, order_id: str | None, http: int | None, now: float) -> None:
        """Result of a sent action. ok = the exchange took it (or shadow)."""
        self.busy.discard(key)
        self.pending_usd.pop(key, None)
        q = self.quotes.get(key)
        if action["kind"] == "pull":
            if ok or (refused(http) and http not in (401, 403, 429)):             # refused: it's gone already (401 / 403 / 429: never looked at)
                if q is not None:
                    self.by_order.pop(q.order_id or "", None)
                self.quotes.pop(key, None)
        elif ok:
            if action["kind"] == "place" or q is None:
                q = Quote(action["price"], action["qty"], order_id, ts=now)
            else:
                if order_id and order_id != q.order_id:
                    self.by_order.pop(q.order_id or "", None)
                    q.filled = 0
                q.price, q.left, q.order_id, q.ts = action["price"], action["qty"], order_id or q.order_id, now
            self.quotes[key] = q
            if q.order_id:
                self.by_order[q.order_id] = key
        elif refused(http):
            self.paused[key] = now + self.limits.reject_pause_s       # target() is None meanwhile, so a live quote gets pulled
        elif action["kind"] == "move" and q is not None:
            q.unsure = True
        if ok or (http is not None and http < 500):
            self.errors = 0
        else:
            self.errors += 1
            if self.errors >= self.limits.max_errors:
                self.halted = f"{self.errors} failed sends in a row"

    def fill(self, key: tuple[str, int], qty: float, price: float, order_id: str | None = None) -> None:
        """Book a fill on a side: position up, resting size down, the other team's quote pulled by the next evaluate. With an order id, only
        that order's own quote shrinks (the fill may belong to one already replaced)."""
        if qty <= 0:
            return
        self.held[key] = self.held.get(key, 0) + qty
        if self.limits.hedged:
            self.cost[key] = self.cost.get(key, 0.0) + qty * price
            self.open_cost = self.exposure()
        else:
            self.open_cost += qty * price
        q = self.quotes.get(key)
        if q is not None and order_id in (None, q.order_id):
            q.left = max(0.0, q.left - qty)
            q.filled += qty                                       # unrounded: lookup() compares it with the exchange's fractional total
            if q.left <= 1e-6:
                self.by_order.pop(q.order_id or "", None)
                self.quotes.pop(key, None)

    def shadow_trade(self, slug: str, price: float, qty: float, taker_side: str) -> list[tuple[tuple[str, int], float, float]]:
        """mm_sim's queue model on one US trade (long-book price). Returns fills (key, contracts, team price)."""
        cid = self.by_slug.get(slug)
        m = self.links.get(cid) if cid else None
        out = []
        if m is None or price is None or not qty:
            return out
        for j in (0, 1):
            key, q = (cid, j), self.quotes.get((cid, j))
            if q is None or q.left <= 0:
                continue
            long = us_side_of(m["side0"], j) == 0
            if taker_side != ("ORDER_SIDE_SELL" if long else "ORDER_SIDE_BUY"):
                continue
            p = price if long else round(1 - price, 4)
            if p > q.price + EPS:
                continue
            if p < q.price - EPS:
                got = min(q.left, qty) if self.limits.hedged else q.left
            else:
                q.queue -= qty
                got = 0 if q.queue >= 0 else min(q.left, -q.queue)
                q.queue = max(q.queue, 0.0)
            got = min(got, self.room(key)) if self.limits.hedged else int(math.floor(got))
            if got > 1e-6:
                out.append((key, got, q.price))
        return out

    def join_queue(self, key: tuple[str, int]) -> None:
        """Shadow: on (re)placing, queue behind the size the US book shows at our price."""
        q, m = self.quotes.get(key), self.links.get(key[0])
        if q is None or m is None:
            return
        _, levels, _ = team_book(self.us.get(m["slug"]), us_side_of(m["side0"], key[1]))
        q.queue = S.queue_at(levels, q.price)

    def keys(self) -> list[tuple[str, int]]:
        return [(cid, j) for cid in self.links for j in (0, 1)] + [k for k in self.quotes if k[0] not in self.links]


# -- storage ----------------------------------------------------------------------------------------
def _locked(fn: Callable) -> Callable:
    def wrapper(self: "Store", *a: Any, **kw: Any) -> Any:
        with self.lock:
            return fn(self, *a, **kw)
    wrapper.__name__, wrapper.__doc__ = fn.__name__, fn.__doc__
    return wrapper


class Store:
    """One connection shared by the event loop and the worker threads (settlement, live lookups), behind a lock."""

    def __init__(self, path: str):
        self.con = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.lock = threading.RLock()
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")             # no fsync per order; a crash of the process still loses nothing
        self.con.executescript(SCHEMA)

    @_locked
    def action(self, mode: str, ts: float, key: tuple[str, int] | None, slug: str | None, a: dict, **kw: Any) -> int:
        cols = dict(ts=ts, mode=mode, cid=key[0] if key else None, slug=slug, team=key[1] if key else None, kind=a["kind"],
                    price=a.get("price"), qty=a.get("qty"), **kw)
        with self.con:
            cur = self.con.execute(f"INSERT INTO ml_actions ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", tuple(cols.values()))
        return int(cur.lastrowid)

    @_locked
    def finish(self, row: int, **kw: Any) -> None:
        with self.con:
            self.con.execute(f"UPDATE ml_actions SET {', '.join(k + ' = ?' for k in kw)} WHERE id = ?", (*kw.values(), row))

    @_locked
    def speed(self, *row: Any) -> None:
        with self.con:
            self.con.execute("INSERT OR REPLACE INTO ml_speed VALUES (?,?,?,?,?,?,?,?)", row)

    @_locked
    def fill(self, mode: str, ts: float, key: tuple[str, int], m: dict, price: float, qty: float, order_id: str | None,
             trade_id: str | None, src: str) -> None:
        with self.con:
            self.con.execute("INSERT INTO ml_fills (ts, mode, cid, slug, team, us_side, price, qty, cost, order_id, trade_id, src, start_ts) "
                             "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (ts, mode, key[0], m["slug"], key[1], us_side_of(m["side0"], key[1]),
                                                                    price, qty, round(qty * price, 4), order_id, trade_id, src, m.get("start_ts")))

    @_locked
    def order(self, order_id: str, mode: str, o: Order) -> None:
        with self.con:
            self.con.execute("INSERT INTO ml_orders VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(order_id) DO UPDATE SET final_ts = excluded.final_ts",
                             (order_id, mode, *o.key, o.m["slug"], o.m["side0"], o.m.get("start_ts"), o.ts, o.final))

    @_locked
    def unconfirmed_orders(self, mode: str) -> dict[str, Order]:
        """Orders an earlier run left without a final answer, with what was booked on them."""
        out = {}
        for oid, cid, team, slug, side0, start, ts in self.con.execute(
                "SELECT order_id, cid, team, slug, side0, start_ts, ts FROM ml_orders WHERE mode = ? AND final_ts IS NULL", (mode,)).fetchall():
            o = Order((cid, team), dict(cid=cid, slug=slug, side0=side0, start_ts=start), ts)
            for price, qty, src in self.con.execute("SELECT price, qty, src FROM ml_fills WHERE order_id = ?", (oid,)):
                o.booked += qty
                o.paid += qty * (price if us_side_of(side0, team) == 0 else 1 - price)
                o.streamed += qty if src == "stream" else 0
            out[oid] = o
        return out

    @_locked
    def trade_ids(self, mode: str, since: float) -> set[str]:
        return {r[0] for r in self.con.execute("SELECT trade_id FROM ml_fills WHERE mode = ? AND ts >= ? AND trade_id IS NOT NULL", (mode, since))}

    @_locked
    def open_positions(self, mode: str) -> dict[tuple[str, int], tuple[float, float]]:
        out = {}
        for cid, team, q, c in self.con.execute("SELECT cid, team, SUM(qty), SUM(cost) FROM ml_fills WHERE mode = ? AND settled_ts IS NULL "
                                                "GROUP BY cid, team", (mode,)):
            out[(cid, int(team))] = (q, c)
        return out

    @_locked
    def pnl(self, mode: str, since: float) -> float:
        """P&L of fills settled since `since` (the daily stop)."""
        return float(self.con.execute("SELECT COALESCE(SUM(pnl), 0) FROM ml_fills WHERE mode = ? AND settled_ts >= ?",
                                      (mode, since)).fetchone()[0])

    @_locked
    def settled_pnl(self, mode: str, stage_start: float) -> float:
        return float(self.con.execute("SELECT COALESCE(SUM(pnl), 0) FROM ml_fills WHERE mode = ? AND settled_ts IS NOT NULL AND ts >= ?",
                                      (mode, stage_start)).fetchone()[0])

    @_locked
    def our_order_ids(self, mode: str) -> set[str]:
        return {r[0] for r in self.con.execute("SELECT order_id FROM ml_actions WHERE mode = ? AND order_id IS NOT NULL UNION "
                                               "SELECT order_id FROM ml_orders WHERE mode = ?", (mode, mode))}

    @_locked
    def unanswered(self, mode: str) -> dict[int, Unknown]:
        """Places whose answer we never got or never saved (killed in between), by action row."""
        out = {}
        for row, ts, cid, team, slug, px, qty, status, req in self.con.execute(
                "SELECT id, ts, cid, team, slug, price, qty, status, request FROM ml_actions WHERE mode = ? AND kind = 'place' AND "
                "status IN ('pending', 'unanswered', 'check')", (mode,)):
            us = 0 if json.loads(req)["side"] == "BID" else 1
            out[row] = Unknown(ts, (cid, team), dict(cid=cid, slug=slug, side0=us if team == 0 else 1 - us, start_ts=None), us,
                               px if us == 0 else round(1 - px, 4), qty, check=status == "check")
        return out

    @_locked
    def checked(self) -> int:
        with self.con:
            return self.con.execute("UPDATE ml_actions SET status = 'checked by hand' WHERE status = 'check'").rowcount

    @_locked
    def booked_net(self, mode: str, slug: str) -> float:
        """Contracts we hold on a market by our own log, long side +, short side -."""
        return float(self.con.execute("SELECT COALESCE(SUM(CASE us_side WHEN 0 THEN qty ELSE -qty END), 0) FROM ml_fills WHERE mode = ? AND slug = ? "
                                      "AND settled_ts IS NULL", (mode, slug)).fetchone()[0])

    @_locked
    def meta(self, k: str, v: str | None = None) -> str | None:
        if v is not None:
            with self.con:
                self.con.execute("INSERT INTO ml_meta VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, v))
            return v
        r = self.con.execute("SELECT v FROM ml_meta WHERE k = ?", (k,)).fetchone()
        return r[0] if r else None

    @_locked
    def settle(self, settlement: Callable[[str], float | None], now: float, limit: int = 20) -> int:
        slugs = [r[0] for r in self.con.execute("SELECT DISTINCT slug FROM ml_fills WHERE settled_ts IS NULL LIMIT ?", (limit,))]
        n = 0
        for slug in slugs:
            s = settlement(slug)
            if s is None:
                continue
            with self.con:
                for fid, us, q, cost in self.con.execute("SELECT id, us_side, qty, cost FROM ml_fills WHERE slug = ? AND settled_ts IS NULL",
                                                         (slug,)).fetchall():
                    pay = (s if us == 0 else 1 - s) * q
                    self.con.execute("UPDATE ml_fills SET settlement = ?, payout = ?, pnl = ?, settled_ts = ? WHERE id = ?",
                                     (s, round(pay, 4), round(pay - cost, 4), now, fid))
                    n += 1
        return n

    @_locked
    def status(self, **s: Any) -> None:
        cols = ", ".join(s)
        with self.con:
            self.con.execute(f"INSERT INTO ml_status (id, {cols}) VALUES (1, {', '.join('?' * len(s))}) ON CONFLICT(id) DO UPDATE SET "
                             + ", ".join(f"{k}=excluded.{k}" for k in s), tuple(s.values()))


def taker_cids(pmus_db: str) -> set[str]:
    """Matches where the taker trader (pmus_trader.py) holds or may hold a live position (read-only)."""
    try:
        con = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True, timeout=10)
        try:
            return {r[0] for r in con.execute("SELECT DISTINCT cid FROM pmus_orders WHERE mode = 'live' AND settled_ts IS NULL AND "
                                              "status IN ('filled', 'pending', 'error')")}
        finally:
            con.close()
    except sqlite3.Error:
        return set()


def live_cids(pmus_db: str, cids: list[str], now: float, max_age_s: float = 30.0) -> set[str]:
    """Matches Polymarket US marks as in play in the price log's newest row (read-only); nothing if the log is stale."""
    try:
        con = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True, timeout=10)
        try:
            out = set()
            for c in cids:
                r = con.execute("SELECT ts, live FROM pmus_quotes WHERE cid = ? ORDER BY ts DESC LIMIT 1", (c,)).fetchone()
                if r and r[1] == 1 and now - r[0] <= max_age_s:
                    out.add(c)
            return out
        finally:
            con.close()
    except sqlite3.Error:
        return set()


def parse_private(raw: str) -> list[dict]:
    """Fills in a private-stream message: [{order_id, trade_id, qty, yes_px, slug}] (orderSubscriptionUpdate executions)."""
    try:
        d = json.loads(raw)
    except ValueError:
        return []
    out = []
    for key in ("orderSubscriptionUpdate", "orderSubscriptionSnapshot"):
        body = d.get(key)
        if not isinstance(body, dict):
            continue
        execs = body.get("executions") or ([body["execution"]] if isinstance(body.get("execution"), dict) else [])
        for e in execs:
            if e.get("type") not in FILL_TYPES:
                continue
            order = e.get("order") if isinstance(e.get("order"), dict) else {}
            out.append({"order_id": order.get("id") or e.get("orderId"), "trade_id": e.get("tradeId") or e.get("id"),
                        "qty": ML.num(e.get("lastShares")) or 0.0, "yes_px": ML.num(e.get("lastPx")), "slug": order.get("marketSlug")})
    return out


# -- the runner -------------------------------------------------------------------------------------
class Maker(ML.MmLogger):
    """mm_logger's two market sockets (parsing unchanged, nothing written to mm.db) driving an Engine, plus in live mode
    the private order stream. `trader` is an executor.PmusTrader (live) or None (shadow: nothing is sent)."""

    def __init__(self, store: Store, engine: Engine, links_fn: Callable[[], list[dict]], us_headers: Callable[[str], dict[str, str]],
                 pmus_db: str, trader: Any = None, settlement: Callable[[str], float | None] | None = None,
                 wall: Callable[[], float] = time.time):
        super().__init__(None, links_fn, lambda: us_headers(ML.US_PATH), wall=wall)  # type: ignore[arg-type]
        self.store, self.engine, self.trader, self.pmus_db = store, engine, trader, pmus_db
        self.private_headers = lambda: us_headers(PRIVATE_PATH)
        self.settlement = settlement
        self.mode = engine.mode
        self.last_msg = {"global": 0.0, "us": 0.0}
        self.seen_trades: set[str] = set()
        self.dirty: set[tuple[str, int]] = set()
        self.since: dict[tuple[str, int], float] = {}             # two-sided: sides waiting to be looked at -> when they changed
        self.unsaved: list[tuple[Callable, tuple, dict]] = []     # writes the database refused, retried until they are in
        self.lags: list[float] = []
        self.connected = math.inf                                 # when the global socket last came up
        self.loops: list[float] = []
        self.unknown: dict[int, Unknown] = {}                     # live: places that got no answer, by action row
        self.sending: set[asyncio.Task] = set()
        self.started = wall()
        self.orders: dict[str, Order] = {}                        # live only: every order of ours, by exchange id
        self.early: list[tuple[float, str, float, float | None, str, str | None]] = []   # stream fills on ids we don't know (yet)
        if trader is not None:
            self.orders = store.unconfirmed_orders(self.mode)
            self.seen_trades = store.trade_ids(self.mode, self.started - 86400)
            self.unknown = store.unanswered(self.mode)
            store.con.execute("PRAGMA synchronous=FULL")          # an order is on disk before it goes out, even if the power fails next
            self.reserve()

    # mm_logger's parsers fill these buffers; the maker keeps none of it.
    def flush(self) -> None:
        self.buf = {k: [] for k in self.buf}

    def conn(self, feed: str, up: bool, note: str = "") -> None:
        self.engine.feeds[feed] = up
        if up:
            self.last_msg[feed] = self.wall()
            if feed == "global":
                self.connected = self.wall()
        else:
            (self.engine.g if feed == "global" else self.engine.us).clear()      # nobody tells us what changes now: wait for the new books
            self.dirty.update(self.engine.quotes)
        log.info("feed %s %s %s", feed, "up" if up else "down", note)

    def heard(self, feed: str, ts: float) -> None:
        """A message arrived. A feed that step() marked down for being quiet is up again: its socket never dropped, so the books held are current."""
        self.last_msg[feed] = ts
        if not self.engine.feeds.get(feed):
            self.engine.feeds[feed] = True
            self.dirty.update(self.engine.keys())
            log.info("feed %s is back", feed)

    def set_links(self, links: list[dict]) -> bool:
        changed = super().set_links(links)
        self.engine.set_links(links)
        self.dirty.update(self.engine.keys())
        return changed

    def _g_bbo(self, ts: float, ex: float | None, asset: str, bid: Any, ask: Any) -> None:
        self.last_msg["global"] = ts
        ref = self.by_tok.get(str(asset))
        if ref is None:
            return
        new = (ML.num(bid), ML.num(ask))
        if ex is not None and ex >= self.connected:               # the first books after connecting carry old timestamps
            self.lags.append(ts - ex)
        if self.engine.g.get(ref) != new:
            self.engine.g[ref] = new
            self.dirty.add(ref)
            if self.engine.limits.hedged:
                self.since.setdefault(ref, ts)

    def on_global(self, raw: str, ts: float) -> None:
        self.heard("global", ts)
        super().on_global(raw, ts)
        self.flush()

    def on_us(self, raw: str, ts: float) -> None:
        self.heard("us", ts)
        d = json.loads(raw)
        md, tr = d.get("marketData"), d.get("trade")
        if md and md.get("marketSlug"):
            lv = lambda xs: [(ML.num(l.get("px")), ML.num(l.get("qty"))) for l in (xs or [])[:ML.LEVELS]]
            self.engine.us[md["marketSlug"]] = {"state": md.get("state"), "bids": lv(md.get("bids")), "offers": lv(md.get("offers"))}
            cid = self.engine.by_slug.get(md["marketSlug"])
            if cid:
                self.dirty.update({(cid, 0), (cid, 1)})
        if tr and tr.get("id") and self.mode == "shadow" and tr["id"] not in self.seen_trades:
            self.seen_trades.add(tr["id"])
            for key, got, price in self.engine.shadow_trade(tr.get("marketSlug"), ML.num(tr.get("price")), ML.num(tr.get("quantity")) or 0,
                                                            (tr.get("taker") or {}).get("side")):
                q = self.engine.quotes.get(key)
                self.engine.fill(key, got, price)
                self.save(self.store.fill, self.mode, ts, key, self.engine.links[key[0]], price, got, q.order_id if q else None, tr["id"], "shadow")
                self.dirty.update({key, (key[0], 1 - key[1])})

    # -- saving -------------------------------------------------------------------------------------
    def save(self, fn: Callable, *a: Any, **kw: Any) -> Any:
        """Write now, or keep it, stop quoting and retry (flush_unsaved) until the database takes it."""
        try:
            if self.unsaved and not self.flush_unsaved():         # in order: "final" must never be on disk before the fills it covers
                raise sqlite3.OperationalError("earlier writes are still waiting")
            return fn(*a, **kw)
        except sqlite3.Error as exc:
            self.unsaved.append((fn, a, kw))
            self._cannot_save(exc)
            return None

    def note(self, fn: Callable, *a: Any, **kw: Any) -> None:
        """A status write: skipped, not retried, when the database refuses."""
        try:
            fn(*a, **kw)
        except sqlite3.Error as exc:
            log.warning("status not written: %s", exc)

    def _cannot_save(self, exc: Exception) -> None:
        log.error("can't save: %s", exc)
        self.engine.halted = self.engine.halted or f"{UNSAVED}: {exc}"
        self.dirty.update(self.engine.quotes)

    def flush_unsaved(self) -> bool:
        """True once everything is written. Order is kept."""
        try:
            while self.unsaved:
                fn, a, kw = self.unsaved[0]
                fn(*a, **kw)
                self.unsaved.pop(0)
            if (self.engine.halted or "").startswith(UNSAVED):
                self.store.meta("last_write_check", str(self.wall()))
                self.engine.halted = None
                self.dirty.update(self.engine.keys())
            return True
        except sqlite3.Error:
            return False

    # -- sending ------------------------------------------------------------------------------------
    def _send(self, key: tuple[str, int], a: dict) -> tuple[bool, str | None, int | None, dict, dict | None]:
        """(ok, order id, http, response, request). Shadow: nothing leaves the process."""
        m = self.engine.links.get(key[0]) or {}
        slug, us = m.get("slug"), us_side_of(m.get("side0", 0), key[1])
        q = self.engine.quotes.get(key)
        if a["kind"] == "place":
            body = order_body(slug, us, a["price"], a["qty"], self.wall())
        elif a["kind"] == "move":
            body = modify_body(slug, us, a["price"], (q.filled if q else 0) + a["qty"], self.wall())
        else:
            body = None
        if self.trader is None:
            oid = (q.order_id if q and a["kind"] != "place" else None) or f"shadow-{uuid.uuid4().hex[:12]}"
            return True, oid, None, {}, body
        if a["kind"] == "place":
            http, resp = self.trader.create_order(body, idempotency_key=f"mm-{uuid.uuid4().hex}")
            oid = resp.get("id")
            return bool(oid) and took(http), oid, http, resp, body
        if q is None or not q.order_id:
            return False, None, None, {"error": "no order id"}, body
        if a["kind"] == "move":
            a["total"] = float(body["quantity"])                  # what the exchange was told, filled shares included
            http, resp = self.trader.modify_order(q.order_id, body)
            return took(http), resp.get("id") or q.order_id, http, resp, body
        http, resp = self.trader.cancel_order(q.order_id, slug)
        return took(http), q.order_id, http, resp, body

    async def _do(self, key: tuple[str, int], a: dict, since: float | None = None) -> None:
        """Save the request, send it, book the answer. A place or move that can't be saved is never sent; a pull always is."""
        t0, sent = time.monotonic(), self.wall()
        m = self.engine.links.get(key[0]) or {}
        row = None
        us = us_side_of(m.get("side0", 0), key[1])
        before = getattr(self.engine.quotes.get(key), "order_id", None)
        note = {} if self.trader is None or a["kind"] != "place" else dict(request=json.dumps(order_body(m.get("slug"), us, a["price"], a["qty"], sent)))
        try:
            row = self.store.action(self.mode, sent, key, m.get("slug"), a, status="pending", **note)
        except sqlite3.Error as exc:
            self._cannot_save(exc)
            if a["kind"] != "pull":
                self.engine.busy.discard(key)
                self.engine.pending_usd.pop(key, None)
                return
        two_sided = self.engine.limits.hedged
        try:
            if two_sided and self.trader is None:                 # shadow: takes effect after the delay, if it still doesn't cross
                await asyncio.sleep(self.engine.limits.shadow_delay_s)
                ok, body, resp = self.engine.lands(key, a), None, None
                q = self.engine.quotes.get(key)
                oid, http = (q.order_id if q else None) or f"shadow-{uuid.uuid4().hex[:12]}", None if ok else 400
            else:
                ok, oid, http, resp, body = await asyncio.to_thread(self._send, key, a)
        except Exception as exc:                       # a bug or transport trouble: count it as a failed send
            ok, oid, http, resp, body = False, None, None, {"error": f"{type(exc).__name__}: {exc}"}, None
        now = self.wall()
        self.engine.done(key, a, ok, oid, http, now)
        if self.trader is not None:
            self.after_send(key, a, ok, oid, before, http, m)
        if self.mode == "shadow":
            if ok and a["kind"] in ("place", "move"):
                self.engine.join_queue(key)
            elif not ok and two_sided:
                self.engine.quotes.pop(key, None)                 # forward.py: a refused re-price leaves nothing resting
        lost = self.trader is not None and a["kind"] == "place" and not ok and not refused(http)
        if lost and row is not None:                              # it may rest, have filled or never have arrived: settle_unknown() finds out
            self.unknown[row] = Unknown(sent, key, m, us, a["price"] if us == 0 else round(1 - a["price"], 4), a["qty"])
        self.reserve()
        done = dict(order_id=oid, status="ok" if ok else "unanswered" if lost else "refused" if two_sided and http == 400 else "error", http=http,
                    latency_ms=round((sent - since if since is not None else time.monotonic() - t0) * 1000, 1),
                    request=json.dumps(body) if body else note.get("request"), response=json.dumps(resp)[:2000] if resp else None)
        if row is None:
            self.save(self.store.action, self.mode, sent, key, m.get("slug"), a, **done)
        else:
            self.save(self.store.finish, row, **done)
        self.dirty.add(key)

    def step(self) -> None:
        """Evaluate every side that changed (and every side while something is halted or down)."""
        now = self.wall()
        for feed in ("global", "us"):
            if self.engine.feeds.get(feed) and self.links and now - self.last_msg[feed] > self.engine.limits.feed_quiet_s:
                self.engine.feeds[feed] = False
                log.warning("feed %s quiet for %.0fs: treated as down", feed, now - self.last_msg[feed])
                self.dirty.update(self.engine.quotes)
        if Path(self.engine.limits.stop_file).exists() and not self.engine.halted:
            self.engine.halted = "stop file"
        if self.engine.halted:
            self.dirty.update(self.engine.quotes)
        if self.trader is not None:
            self.reserve()
        keys, self.dirty = self.dirty, set()
        if self.engine.limits.hedged:
            for key in keys:
                self.since.setdefault(key, now)
            for key, a, since in self.engine.schedule(self.since, now):
                self._start(self._do(key, a, since))
            return
        for key in keys:
            a = self.engine.evaluate(key, now)
            if a is None:
                if key in self.engine.quotes and key not in self.engine.busy and self.engine.target(key, now) is None:
                    self.dirty.add(key)                # a pull waiting for budget
                continue
            self.engine.busy.add(key)
            self._start(self._do(key, a))

    def _start(self, sending: Any) -> None:
        t = asyncio.get_running_loop().create_task(sending)
        self.sending.add(t)
        t.add_done_callback(self.sending.discard)

    def reserve(self) -> None:
        """Live: contracts and dollars that orders we no longer quote, and places without an answer, may still take."""
        if self.trader is None:
            return
        e, resting = self.engine, self.resting_ids()
        e.reserved, e.reserved_usd = {}, 0.0
        for oid, o in self.orders.items():
            if o.final is None and oid not in resting:
                left = max(0.0, o.total - o.booked)
                e.reserved[o.key] = e.reserved.get(o.key, 0.0) + left
                e.reserved_usd += (min(left, float(e.limits.quote_size)) if math.isinf(left) else left) * o.px
        for u in self.unknown.values():
            e.reserved_usd += u.qty * (u.yes_px if u.us_side == 0 else 1 - u.yes_px)
        e.unknown = {u.key[0] for u in self.unknown.values()} | {o.key[0] for o in self.orders.values() if o.hold and o.final is None}
        n = [u for u in self.unknown.values() if u.check]
        if n and not e.halted:
            e.halted = f"{CHECK}: {len(n)} place(s) got no answer and what we hold there isn't what we booked, first {n[0].m['slug']}; then --checked"
            log.error(e.halted)
            self.dirty.update(e.quotes)

    # -- live order stream and lookups --------------------------------------------------------------
    def order_of(self, order_id: str | None, m: dict | None = None) -> Order | None:
        """The record of one of our orders, made on first sight."""
        o = self.orders.get(order_id or "")
        key = self.engine.by_order.get(order_id or "")
        m = self.engine.links.get(key[0], m) if key is not None else None
        if o is None and key is not None and m:
            o = self.orders[order_id] = Order(key, m, self.wall())  # type: ignore[index]
            self.save(self.store.order, order_id, self.mode, o)
        return o

    def after_send(self, key: tuple[str, int], a: dict, ok: bool, oid: str | None, before: str | None, http: int | None = None,
                   m: dict | None = None) -> None:
        """Live: square the quote with fills that arrived while the request was out, and book the ones that came before its id did."""
        if a["kind"] == "move" and not ok and not refused(http) and before in self.orders:
            o = self.orders[before]                               # either version may rest
            o.total, o.px = max(o.total, a.get("total", 0.0)), max(o.px, a["price"])
            o.hold = key not in self.engine.quotes                # filled at its old size meanwhile: the new size may still rest
        if not ok or a["kind"] == "pull" or not oid:
            return
        o, q = self.order_of(oid, m), self.engine.quotes.get(key)
        if o is not None:
            o.total, o.px = a.get("total", float(a["qty"])), a["price"]
        if a["kind"] == "move" and before is not None and oid != before:
            self.engine.halted = self.engine.halted or f"a re-price changed the order id ({before} -> {oid}): how its fills are counted is unverified"
        if o is not None and q is not None:
            q.filled, q.left = o.booked, max(0.0, a.get("total", a["qty"]) - o.booked)
            if q.left <= 1e-6:
                self.engine.quotes.pop(key, None)
        mine, self.early = [e for e in self.early if e[1] == oid], [e for e in self.early if e[1] != oid]
        for _, _, qty, px, trade_id, _ in mine:
            self.live_fill(oid, qty, px, trade_id, "stream")

    def live_fill(self, order_id: str | None, qty: float, yes_px: float | None, trade_id: str | None, src: str, slug: str | None = None) -> None:
        """One trade from the private stream. An id we don't know is kept: the exchange's answer to our request may still be on its way."""
        if qty <= 0 or not order_id or trade_id in self.seen_trades:
            return
        o = self.order_of(order_id)
        if o is None:
            if trade_id and all(e[4] != trade_id for e in self.early):
                self.early.append((self.wall(), order_id, qty, yes_px, trade_id, slug))
            return
        if yes_px is None:
            return                                                # no price: the next lookup books it
        if trade_id:
            self.seen_trades.add(trade_id)
        o.streamed += qty
        self._book(order_id, o, min(qty, o.streamed - o.booked), yes_px, trade_id, src)

    def _book(self, order_id: str, o: Order, qty: float, yes_px: float, trade_id: str | None, src: str) -> None:
        if qty <= 1e-6:
            return
        o.booked, o.paid = o.booked + qty, o.paid + qty * yes_px
        price = round(yes_px if us_side_of(o.m["side0"], o.key[1]) == 0 else 1 - yes_px, 4)
        self.engine.fill(o.key, qty, price, order_id)
        self.save(self.store.fill, self.mode, self.wall(), o.key, o.m, price, qty, order_id, trade_id, src)
        self.dirty.update({o.key, (o.key[0], 1 - o.key[1])})

    async def _private(self, ssl_ctx: ssl.SSLContext | None) -> None:
        import websockets
        while True:
            slugs = sorted({m["slug"] for m in self.links})[:100]
            try:
                async with websockets.connect(ML.US_HOST + PRIVATE_PATH, additional_headers=self.private_headers(), ssl=ssl_ctx,
                                              ping_interval=20) as ws:
                    await ws.send(json.dumps({"subscribe": {"requestId": "mm-orders", "subscriptionType": "SUBSCRIPTION_TYPE_ORDER",
                                                            "marketSlugs": slugs}}))
                    self.engine.feeds["private"] = True
                    version = self.version
                    while self.version == version:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 2)
                        except asyncio.TimeoutError:
                            continue
                        for f in parse_private(raw):
                            self.live_fill(f["order_id"], f["qty"], f["yes_px"], f["trade_id"], "stream", f["slug"])
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning("private stream: %s", e)
            self.engine.feeds["private"] = False
            self.dirty.update(self.engine.quotes)
            await asyncio.sleep(3)

    def resting_ids(self) -> set[str]:
        return {q.order_id for q in self.engine.quotes.values() if q.order_id and not q.order_id.startswith("shadow-")}

    def due(self) -> list[str]:
        """Orders to look up now: those without a quote first (oldest check first) until they are final, then the resting ones."""
        now, resting = self.wall(), self.resting_ids()
        for oid in resting:
            self.order_of(oid)
        out = []
        for oid, o in list(self.orders.items()):
            if oid in resting:
                o.closed = None
            elif o.closed is None:
                o.closed = now
            if o.final is not None:
                if now - o.final > KEEP_S:
                    del self.orders[oid]
            elif o.key not in self.engine.busy and now - o.checked >= (LOOKUP_S if oid in resting else CONFIRM_S):
                out.append((oid in resting, o.checked, oid))
        return [oid for _, _, oid in sorted(out)][:LOOKUP_BATCH]

    def ask(self, ids: list[str]) -> list[tuple[str, dict]]:
        """Reads only (worker thread): the exchange's view of these orders."""
        out = []
        for i, oid in enumerate(ids):
            if i:
                time.sleep(LOOKUP_GAP_S)
            try:
                out.append((oid, self.trader.order(oid)))
            except Exception as exc:
                log.warning("order lookup %s: %s", oid, exc)
                out.append((oid, {}))
        return out

    def book_answers(self, answers: list[tuple[str, dict]]) -> list[tuple[str, str]]:
        """Book what the exchange says was filled and close final orders. Returns (id, slug) of orders still open though we no longer quote them."""
        now, resting, again = self.wall(), self.resting_ids(), []
        for oid, d in answers:
            o = self.orders.get(oid)
            if o is None:
                continue
            o.checked = now
            cum, avg = ML.num(d.get("cumQuantity")) or 0.0, ML.num(d.get("avgPx"))
            if cum > o.booked + 1e-6 and avg is not None:
                n = cum - o.booked
                self._book(oid, o, n, min(1.0, max(0.0, (avg * cum - o.paid) / n)), None, "lookup")   # the price of the missing part
            if d.get("state") in FINAL and cum <= o.booked + 1e-6:
                o.final = now
                self.save(self.store.order, oid, self.mode, o)
                q = self.engine.quotes.get(o.key)
                if q is not None and q.order_id == oid:
                    self.engine.quotes.pop(o.key, None)
                self.engine.by_order.pop(oid, None)
                self.dirty.add(o.key)
            elif d.get("state") and d["state"] not in FINAL and oid not in resting and oid not in self.resting_ids():
                again.append((oid, o.m["slug"]))
        late = [oid for oid, o in self.orders.items() if o.final is None and o.closed is not None and now - o.closed > UNCONFIRMED_S]
        if late and not self.engine.halted:
            self.engine.halted = f"{UNCONFIRMED}: {len(late)} still open or unknown, first {late[0]}"
            log.error(self.engine.halted)
        elif not late and (self.engine.halted or "").startswith(UNCONFIRMED):
            self.engine.halted = None
            self.dirty.update(self.engine.keys())
        return again

    def cancel_again(self, orders: list[tuple[str, str]]) -> None:
        for oid, slug in orders:
            try:
                http, _ = self.trader.cancel_order(oid, slug)
                log.warning("cancelled %s again: it was still open without a quote (http %s)", oid, http)
            except Exception as exc:
                log.warning("cancel %s: %s", oid, exc)

    def lookup(self) -> None:
        """The truth for live fills: each order's cumQuantity against what we booked on it. (run() does the same without blocking the loop.)"""
        self.cancel_again(self.book_answers(self.ask(self.due())))

    async def _lookups(self) -> None:
        """Beside the quoting loop, so a slow answer never holds up a re-price. Reads run in a thread, everything they change here."""
        asked = -1e18
        while True:
            try:
                ids = self.due()
                again = self.book_answers(await asyncio.to_thread(self.ask, ids))
                again = [(oid, slug) for oid, slug in again if oid not in self.resting_ids()]
                if again:
                    await asyncio.to_thread(self.cancel_again, again)
                if time.monotonic() - asked >= (CONFIRM_S if self.unknown else LOOKUP_S):
                    asked, now = time.monotonic(), self.wall()
                    self.early = [e for e in self.early if now - e[0] <= ORPHAN_S]
                    found = self.settle_unknown(await asyncio.to_thread(self.look_for, self.in_doubt()))
                    if found:
                        await asyncio.to_thread(self.cancel_again, found)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("order lookups")
            await asyncio.sleep(1)

    def in_doubt(self) -> list[tuple[str, list[str]]]:
        """Markets with a place that got no answer, and the ids of fills there that aren't on any order we know."""
        slugs = sorted({u.m["slug"] for u in self.unknown.values() if not u.check})
        return [(s, sorted({e[1] for e in self.early if e[5] == s})) for s in slugs]

    def look_for(self, doubts: list[tuple[str, list[str]]]) -> list[tuple[str, list[dict], float | None]]:
        """Reads only (worker thread): open orders on each market, orders behind the unknown fills, and our position there."""
        out = []
        for slug, ids in doubts:
            seen, position = [], None                             # a read that fails: what we did see still counts, but proves nothing gone
            try:
                seen += [dict(o) for o in self.trader.open_orders([slug])]
                for oid in ids:
                    time.sleep(LOOKUP_GAP_S)
                    seen.append(dict(self.trader.order(oid), id=oid))
                time.sleep(LOOKUP_GAP_S)
                pos = self.trader.positions().get(slug) or {}
                position = ML.num(pos.get("netPositionDecimal") or pos.get("netPosition")) or 0.0
            except Exception as exc:
                log.warning("looking for a place without an answer on %s: %s", slug, exc)
            out.append((slug, seen, position))
        return out

    def settle_unknown(self, facts: list[tuple[str, list[dict], float | None]]) -> list[tuple[str, str]]:
        """Places that got no answer. An order on that market with the same side, price and size that we don't know is ours: kept on
        record and cancelled (returned). A holder's own order matching all three would be taken too (logged). With none, once nothing of
        ours is open there and our position is what we booked, it never filled. That proves nothing if places on both teams are in doubt (two
        fills cancel out) or a fill there is on an order we don't know: then, or if the position differs, a person has to check."""
        now, found = self.wall(), []
        known = set(self.orders) | self.store.our_order_ids(self.mode) if facts else set()
        for slug, seen, position in facts:
            for row, u in list(self.unknown.items()):
                if u.m["slug"] != slug or u.check:
                    continue
                side = "BID" if u.us_side == 0 else "ASK"
                o = next((o for o in seen if o.get("id") and o["id"] not in known
                          and o.get("side") in (side, f"ORDER_SIDE_{'BUY' if side == 'BID' else 'SELL'}")
                          and abs((ML.num(o.get("price")) or -1) - u.yes_px) < EPS and abs((ML.num(o.get("quantity")) or -1) - u.qty) < EPS), None)
                if o is not None:
                    oid = str(o["id"])
                    log.warning("found a place that got no answer: %s on %s", oid, slug)
                    known.add(oid)
                    rec = self.orders[oid] = Order(u.key, self.engine.links.get(u.key[0], u.m), u.ts, total=u.qty,
                                                   px=u.yes_px if u.us_side == 0 else 1 - u.yes_px, hold=True)
                    self.save(self.store.order, oid, self.mode, rec)
                    self._settled(row, "found", oid)
                    mine, self.early = [e for e in self.early if e[1] == oid], [e for e in self.early if e[1] != oid]
                    for _, _, qty, px, trade_id, _ in mine:
                        self.live_fill(oid, qty, px, trade_id, "stream")
                    found.append((oid, slug))
                    continue
                if position is None or now - u.ts < ARRIVE_S or self.unsaved or any(o.final is None and o.m["slug"] == slug for o in self.orders.values()):
                    continue
                sides = {v.us_side for v in self.unknown.values() if v.m["slug"] == slug}
                unclear = len(sides) > 1 or any(e[5] == slug and e[1] not in known for e in self.early) or now - u.ts > TOO_OLD_S
                clean = not unclear and abs(position - self.store.booked_net(self.mode, slug)) < 1e-3
                if clean != u.clean:
                    u.clean, u.since = clean, now
                elif now - u.since >= SURE_S and clean:
                    self._settled(row, "not placed")
                elif now - u.since >= SURE_S:
                    u.check = True
                    self.save(self.store.finish, row, status="check")
        self.reserve()
        return found

    def _settled(self, row: int, status: str, oid: str | None = None) -> None:
        u = self.unknown.pop(row)
        self.save(self.store.finish, row, status=status, **({"order_id": oid} if oid else {}))
        self.dirty.update({u.key, (u.key[0], 1 - u.key[1])})

    def confirm(self, seconds: float = 10.0) -> int:
        """At the end: look up what we cancelled until it is final, and look for places that got no answer. Returns how many are left (the
        next start picks those up)."""
        end = time.monotonic() + seconds
        while True:
            for o in self.orders.values():
                o.checked = -math.inf
            self.lookup()
            self.cancel_again(self.settle_unknown(self.look_for(self.in_doubt())))
            left = sum(o.final is None for o in self.orders.values()) + sum(not u.check for u in self.unknown.values())
            if not left or time.monotonic() >= end:
                return left
            time.sleep(0.5)

    def cancel_ours(self) -> int:
        """Cancel every resting order this process placed, by id (never by market)."""
        n = 0
        for key, q in list(self.engine.quotes.items()):
            if self.trader is not None and q.order_id and not q.order_id.startswith("shadow-"):
                try:
                    http, _ = self.trader.cancel_order(q.order_id, self.engine.links.get(key[0], {}).get("slug", ""))
                    n += http == 200
                except Exception as exc:
                    log.warning("cancel %s: %s", q.order_id, exc)
            self.engine.quotes.pop(key, None)
        return n

    def refresh_limits(self) -> None:
        """Loss stops and open cost from the fills table; taker-held matches from pmus.db."""
        e, lim, now = self.engine, self.engine.limits, self.wall()
        if not self.flush_unsaved():
            return                                                # what we hold in memory is newer than the database
        pos = self.store.open_positions(self.mode)
        e.held = {k: q for k, (q, _) in pos.items()}
        e.cost = {k: c for k, (_, c) in pos.items()}
        e.open_cost = e.exposure() if lim.hedged else sum(e.cost.values())
        # the two-sided shadow sends nothing, so it needn't step aside for the taker, and skipping those matches would bias it
        e.blocked = set() if lim.hedged and self.trader is None else taker_cids(self.pmus_db)
        settled = self.store.settled_pnl(self.mode, lim.stage_start)
        day0 = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        today = self.store.pnl(self.mode, day0)
        if self.store.meta(f"{self.mode}:stopped"):
            e.halted = self.store.meta(f"{self.mode}:stopped")
        elif settled <= -lim.total_loss:
            e.halted = self.store.meta(f"{self.mode}:stopped", f"total loss stop: settled {settled:+.2f}")
        elif settled - e.open_cost <= -lim.total_loss:
            e.halted = f"total loss room: settled {settled:+.2f}, open {e.open_cost:.2f}"
        elif today <= -lim.daily_loss:
            e.halted = f"daily loss stop: {today:+.2f} today"
        elif e.halted and (e.halted.startswith("total loss room") or e.halted.startswith("daily loss")):
            e.halted = None

    async def _housekeeping(self, seconds: float) -> None:
        end, refreshed, slow = time.monotonic() + seconds, -1e18, -1e18
        in_play, retried, woke = -1e18, -1e18, time.monotonic()
        while time.monotonic() < end:
            now_m = time.monotonic()
            self.loops.append(now_m - woke)
            if self.unsaved or (self.engine.halted or "").startswith(UNSAVED):
                if now_m - retried >= 1:
                    retried = now_m
                    self.flush_unsaved()
            if self.engine.limits.hedged and now_m - in_play >= 5:
                in_play = now_m
                live = await asyncio.to_thread(live_cids, self.pmus_db, list(self.engine.links), self.wall())
                if live != self.engine.live:
                    self.engine.live = live
                    self.dirty.update(self.engine.keys())
            if now_m - refreshed >= self.refresh_s:
                refreshed = now_m
                try:
                    links = await asyncio.to_thread(self.links_fn)
                    self.set_links([m for m in links if m.get("game") in MAIN_GAMES])
                except Exception as e:
                    log.warning("link refresh failed: %s", e)
            if now_m - slow >= 60:
                slow = now_m
                if self.settlement is not None:
                    try:
                        await asyncio.to_thread(self.store.settle, self.settlement, self.wall())
                    except sqlite3.Error as e:
                        self._cannot_save(e)
                self.refresh_limits()
                lags, loops, (self.lags, self.loops) = sorted(self.lags), sorted(self.loops), ([], [])
                at = lambda x, p: round(x[min(len(x) - 1, int(p * len(x)))], 4) if x else None
                self.note(self.store.speed, self.wall(), len(lags), at(lags, .5), at(lags, .99), at(loops, .99), len(self.since),
                          len(self.engine.live or ()), len(self.engine.quotes))
                self.note(self.store.status, mode=self.mode, started_ts=self.started, updated_ts=self.wall(), links=len(self.links),
                                  quotes=len(self.engine.quotes), halted=self.engine.halted, feeds=json.dumps(self.engine.feeds))
            self.step()
            woke = time.monotonic()
            await asyncio.sleep(0.02 if self.engine.limits.hedged else 0.05)

    async def run(self, seconds: float, ssl_ctx: ssl.SSLContext | None = None) -> None:
        self.refresh_limits()
        tasks = [asyncio.create_task(self._global(ssl_ctx)), asyncio.create_task(self._us(ssl_ctx))]
        if self.trader is not None:
            self.engine.feeds["private"] = False
            tasks += [asyncio.create_task(self._private(ssl_ctx)), asyncio.create_task(self._lookups())]
        hk = asyncio.create_task(self._housekeeping(seconds))
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, hk.cancel)
            except (NotImplementedError, RuntimeError):
                pass
        try:
            await hk
        except asyncio.CancelledError:
            pass
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if self.trader is not None and self.sending:          # requests on their way: wait, or an order could land after we are gone
                await asyncio.wait(self.sending, timeout=STOP_S)
            n = await asyncio.to_thread(self.cancel_ours)
            log.info("stopped: cancelled %d resting orders", n)
            if self.trader is not None:
                left = await asyncio.to_thread(self.confirm, STOP_S)
                if left:
                    log.warning("%d orders without a final answer: the next start looks them up", left)
            self.flush_unsaved()
            self.note(self.store.status, mode=self.mode, updated_ts=self.wall(), quotes=0, note="stopped")


def cancel_leftovers(trader: Any, store: Store, slugs: list[str]) -> int:
    """At a live start: cancel open orders on our markets that THIS bot placed earlier (ids in ml_actions), by id."""
    if not slugs:
        return 0
    ours, n = store.our_order_ids("live"), 0
    for o in trader.open_orders(slugs):
        if o.get("id") in ours:
            http, _ = trader.cancel_order(o["id"], o.get("marketSlug", ""))
            n += http == 200
    return n


# -- report -----------------------------------------------------------------------------------------
def report(db: str) -> str:
    import pmus_paper
    import pandas as pd
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        st = con.execute("SELECT mode, updated_ts, links, quotes, halted, feeds FROM ml_status WHERE id = 1").fetchone()
        acts = pd.read_sql_query("SELECT ts, mode, kind, status, latency_ms FROM ml_actions", con)
        two_sided = con.execute("SELECT v FROM ml_meta WHERE k = 'variant'").fetchone() == ("hedged",)
        speed = pd.read_sql_query("SELECT * FROM ml_speed", con) if two_sided else pd.DataFrame()
        fills = pd.read_sql_query("SELECT * FROM ml_fills", con)
    finally:
        con.close()
    out = []
    if st:
        age = time.time() - (st[1] or 0)
        out.append(f"Maker pilot ({st[0]}; {'running' if age < 120 else f'not updating for {age / 60:.0f} min'}): {st[2]} matches linked, "
                   f"{st[3]} quotes resting, halted: {st[4] or 'no'}, feeds {st[5]}")
    for mode in ("live", "shadow"):
        a, f = acts[acts["mode"] == mode], fills[fills["mode"] == mode]
        if a.empty and f.empty:
            continue
        per_s = a.assign(s=a["ts"].astype(int)).groupby("s").size() if len(a) else pd.Series(dtype=int)
        kinds = ", ".join(f"{k} {n}" for k, n in a.groupby("kind").size().items())
        errs = int((~a["status"].isin(["ok", "refused", "pending", "found"])).sum())
        out.append(f"{mode.upper()}: actions {len(a):,} ({kinds}; {errs} failed), peak {int(per_s.max()) if len(per_s) else 0} a second")
        if two_sided and len(a):
            w = a["latency_ms"].dropna() / 1000
            out.append(f"  keeping up: wait from global's change to our request median {w.median():.2f}s, 95% under {w.quantile(.95):.2f}s, 99% under "
                       f"{w.quantile(.99):.2f}s, over 1s {(w > 1).mean():.1%}; refused on arrival {(a['status'] == 'refused').mean():.1%}")
            if speed["msgs"].sum():
                out.append(f"  feed: {speed['msgs'].sum():,.0f} global updates; behind the exchange clock median {speed['lag50'].median():.2f}s, worst minute's "
                           f"99% {speed['lag99'].max():.2f}s; live matches at once up to {speed['live'].max()}")
        if two_sided and len(f):
            n = f.groupby(["cid", "team"])["qty"].sum().unstack(fill_value=0).reindex(columns=[0, 1], fill_value=0)
            out.append(f"  paired: {2 * n.min(axis=1).sum() / n.to_numpy().sum():.0%} of contracts; largest net position {(n[0] - n[1]).abs().max():.1f}")
        if len(f):
            s = pmus_paper.stats(f.assign(status=f["settled_ts"].notna().map({True: "settled", False: "open"})))
            open_cost = f.loc[f["settled_ts"].isna(), "cost"].sum()
            roi = f"{s['roi'] * 100:+.1f}% +/- {s['se'] * 100:.1f}" if s["roi"] == s["roi"] else "n/a"
            out.append(f"  fills {len(f):,} ({f['qty'].sum():.0f} contracts, ${f['cost'].sum():.2f}) on {f['cid'].nunique()} matches; "
                       f"settled {s['matches']} matches, P&L ${s['pnl']:+.2f}, ROI {roi}; open ${open_cost:.2f}")
    return "\n".join(out) or "Maker pilot: no data yet"


async def probe(auth: Any, slugs: list[str], seconds: float, ssl_ctx: ssl.SSLContext | None) -> dict:
    """Read-only: what the private order stream sends (message keys and counts). Nothing is sent but the subscription."""
    import websockets
    counts: dict[str, int] = {}
    async with websockets.connect(ML.US_HOST + PRIVATE_PATH, additional_headers=auth.headers("GET", PRIVATE_PATH), ssl=ssl_ctx) as ws:
        await ws.send(json.dumps({"subscribe": {"requestId": "probe", "subscriptionType": "SUBSCRIPTION_TYPE_ORDER", "marketSlugs": slugs[:100]}}))
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            try:
                raw = await asyncio.wait_for(ws.recv(), 2)
            except asyncio.TimeoutError:
                continue
            d = json.loads(raw)
            k = ",".join(sorted(d)) if isinstance(d, dict) else type(d).__name__
            counts[k] = counts.get(k, 0) + 1
    return {"message_kinds": counts}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="mm_live.db")
    p.add_argument("--pmus-db", default="pmus.db")
    p.add_argument("--seconds", type=float, default=3600)
    p.add_argument("--report", action="store_true")
    p.add_argument("--probe", action="store_true", help="read-only check of the private order stream and open-order reads")
    p.add_argument("--checked", action="store_true", help="after checking the account: clear the places the bot couldn't explain")
    p.add_argument("--real-money", action="store_true", help="send the orders to Polymarket US (REAL MONEY)")
    p.add_argument("--hedged", action="store_true", help="two-sided quoting (shadow only)")
    a = p.parse_args(argv)
    if a.hedged and a.real_money:
        p.error("--hedged is shadow only: a real-money two-sided pilot hasn't been built or decided")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.report:
        print(report(a.db))
        return 0
    if a.checked:
        s = Store(a.db)
        n = s.checked()
        print(f"{n} place(s) marked as checked; their fills, if any, are not in this log")
        return 0
    from executor import pmus_auth_from_env                # the key signs the socket handshakes; writes only via PmusTrader
    from polymarket_client import ESPORTS_SERIES, PolymarketClient
    from pmus_trader import market_settlement
    import requests
    auth, poly = pmus_auth_from_env(), PolymarketClient()
    games = sorted(ESPORTS_SERIES)
    upcoming = lambda: poly.upcoming(games, datetime.now(timezone.utc), ML.AHEAD_S, ML.IN_PLAY_S)
    links_fn = lambda: ML.load_links(a.pmus_db, upcoming, time.time())
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = None
    if a.probe:
        slugs = [m["slug"] for m in links_fn() if m.get("game") in MAIN_GAMES]
        print(json.dumps(asyncio.run(probe(auth, slugs, a.seconds, ctx)), indent=1))
        return 0
    store, trader, mode = Store(a.db), None, "shadow"
    limits = HEDGED if a.hedged else MmLimits()
    variant = "hedged" if a.hedged else "one_sided"
    if (store.meta("variant") or ("one_sided" if store.con.execute("SELECT 1 FROM ml_actions LIMIT 1").fetchone() else variant)) != variant:
        p.error(f"{a.db} holds the other quoting mode: use its own --db")
    store.meta("variant", variant)
    if a.real_money:
        from executor import PmusTrader
        trader, mode = PmusTrader(pmus_auth_from_env(), real_money=True), "live"
        log.warning("REAL MONEY on (maker pilot): %s; balance %s; stop file %s", limits, trader.balance(), limits.stop_file)
        n = cancel_leftovers(trader, store, [m["slug"] for m in links_fn()])
        log.info("cancelled %d leftover orders of ours at start", n)
    session = requests.Session()
    maker = Maker(store, Engine(limits, mode=mode), links_fn, lambda path: auth.headers("GET", path), a.pmus_db, trader=trader,
                  settlement=lambda slug: market_settlement(session, slug))
    asyncio.run(maker.run(a.seconds, ctx))
    print(report(a.db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
