"""Polymarket US trader: the logger's gap signal turned into orders. SHADOW by default (decides and logs the exact order a
real bot would send, with a simulated fill); real money only with --real-money and the user's own API key.

    python pmus_trader.py --db pmus.db --seconds 86400             # the logger, plus shadow orders (replaces pmus_logger.py's run)
    python pmus_trader.py --db pmus.db --report                    # shadow / real orders, fills, P&L
    python pmus_trader.py --db pmus.db --real-money ...            # REAL MONEY (needs PMUS_LIVE_KEY_ID + PMUS_LIVE_SECRET_PATH)

Built Nov 27 2026, before any verdict, so the plumbing is ready if the paper tests pass. Going live is the user's decision
(CLAUDE.md "Rules"), as is every number in `PmusLimits`.

Signal: exactly the frozen logger rule (`pmus_score.match_signals` on this poll's row: live, global spread <= 4c, side fair
>= 35%, US spread <= 6c, ask 5-95c, edge >= 4% after the rebated fee), on MAIN_GAMES only, at most one order per side per
5 minutes and 20 a side. The order: an IOC limit at the highest price that still clears the 4% edge, no more than 2c over
the ask seen, sized to `order_usd` at the un-rebated fee (the 70% rebate is paid weekly). Buying the second team is an
ASK on the YES book at 1 - that price. A side whose other team we already hold is skipped (`holds_other_side`): Polymarket
US nets the two, which the paper account doesn't model.

Shadow fill: the first poll 1-8s later; it fills if that ask is no worse than the limit, at that ask, up to the contracts
on offer when a book was read in the last 10s (else the whole order). Settled from Polymarket US's own settlement price.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import os
import signal
import sqlite3
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable

import pandas as pd
import requests

import pmus_logger as L
import pmus_score as S
from polymarket_us import POLY_US_BASE

log = logging.getLogger(__name__)
TICK = 0.01            # valid on every market (0.001-tick markets accept 0.01 multiples)
MAX_OVER_ASK = 0.02
SCHEMA = """
CREATE TABLE IF NOT EXISTS pmus_orders (
    id INTEGER PRIMARY KEY, mode TEXT NOT NULL, ts REAL NOT NULL, cid TEXT NOT NULL, slug TEXT, game TEXT, side INTEGER,
    us_side INTEGER, fair REAL, ask REAL, edge REAL, limit_cost REAL, yes_px REAL, qty REAL, status TEXT NOT NULL,
    block_reason TEXT, client_id TEXT, http INTEGER, order_id TEXT, fill_qty REAL, fill_px REAL, fee REAL, cost REAL,
    latency_ms REAL, request TEXT, response TEXT, settlement REAL, payout REAL, pnl REAL, settled_ts REAL);
CREATE INDEX IF NOT EXISTS idx_pmus_orders ON pmus_orders (mode, status);
"""
OPEN = ("filled",)          # rows holding a position until settled


@dataclass(frozen=True)
class PmusLimits:
    """Caps for the real-money stage, applied to shadow too, so shadow shows what live would do. Set by the user's
    decisions on Nov 28 2026 (stage 2 from 21:55 UTC: $5 a match, a fresh $150 stop, sizing on the real balance) and
    Nov 30 2026 (sizing "first": 1% of equity on the first gap of each match); raising any of them needs another
    explicit decision."""
    # Sizing (`sizing`):
    #   "first" (since Nov 30 2026, user's decision, from research/pmus_sizing_study.py): `first_frac` of equity per match,
    #           bought at the first gap; if the book fills only part of it, later gaps in the match top up to the target
    #           (user's decision, from Nov 30 19:08 UTC; the study assumed full fills). The edge sits in the first gap (+6.5%, t 3.4 on
    #           history; later gaps +1-3%), and bigger apparent gaps don't earn more, so Kelly on the gap mis-sizes.
    #   "kelly" (Nov 28-30): quarter Kelly on the apparent edge, whole match position.   "flat": `order_usd` an order.
    sizing: str = "first"
    first_frac: float = 0.01
    order_usd: float = 5.0             # per order, at the un-rebated fee (a cap on top of any sizing)
    # Quarter Kelly on the whole position in a match (Nov 28 2026, user's decision, after flat $5 orders lost $42 in the
    # first real session): f* = (fair - cost) / (1 - cost) at the limit price with the rebated fee, times `kelly`, times
    # equity, minus what this side of the match already holds. 0 = flat order_usd. Live equity is the account's actual
    # cash balance (read from Polymarket US every few minutes) plus the bot's open positions at cost; shadow uses
    # `bankroll` plus its own settled P&L since `stage_start`.
    kelly: float = 0.25
    bankroll: float = 67.20            # the account at the stage-2 restart: $63.99 cash + $3.21 open (shadow, and live fallback)
    stage_start: float = 1795902900.0  # 2026-11-28 21:55 UTC: the loss stop counts orders sent from here (stage 1 lost $50.91)
    max_match_usd: float = 5.0         # open on one match, both teams ($20 in stage 1)
    max_open_usd: float = 100.0        # everything not yet settled (+ orders whose fate is unknown, for 24h)
    max_daily_loss: float = 20.0       # settled P&L since 00:00 UTC
    max_total_loss: float = 150.0      # settled P&L of orders sent since stage_start at or below -this stops for good; new
                                       # orders also need that P&L minus everything open (at cost) to stay above -this
                                       # ($25 in stage 1, counted from the first real order)
    max_orders_per_day: int = 200
    max_consecutive_errors: int = 3
    max_quote_age_s: float = 3.0       # the poll behind the signal must be this fresh when the order goes
    cooldown_s: float = S.COOLDOWN_S
    max_per_side: int = S.MAX_FILLS
    market_pause_s: float = 300.0
    stop_file: str = "/var/lib/tradingbot/PMUS_STOP"
    # The signal and limit price assume the 70% API taker rebate, which Polymarket pays through Dec 31 2026. Real orders
    # stop when it ends; carrying on past it needs a confirmed extension and the user's decision (fixed Nov 28 2026).
    rebate_until: float = datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()


def fee(p: float, rate: float = S.FULL_FEE) -> float:
    return rate * p * (1 - p)


def limit_cost(fair: float, ask: float) -> float | None:
    """Highest price (on TICK) a contract may cost before fees and still clear MIN_EDGE at the rebated fee, capped at the
    ask + MAX_OVER_ASK. None if even the ask doesn't clear it."""
    top = math.floor(min(ask + MAX_OVER_ASK, 0.95) / TICK + 1e-9) * TICK
    p = top
    while p + 1e-9 >= ask:
        if fair / S.cost_of(p) - 1 >= S.MIN_EDGE:
            return round(p, 4)
        p = round(p - TICK, 4)
    return None


def order_body(slug: str, us_side: int, cost_px: float, qty: int) -> tuple[dict, float]:
    """Create Order v2 body. Long side: BID YES at cost_px. Short side: ASK YES at 1 - cost_px (its cost is 1 - price)."""
    yes_px = round(cost_px if us_side == 0 else 1 - cost_px, 4)
    return ({"marketSlug": slug, "side": "BID" if us_side == 0 else "ASK", "price": {"value": f"{yes_px:.2f}", "currency": "USD"},
             "quantity": str(int(qty)), "time_in_force": "TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"}, yes_px)


class OrderDB:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        conn.executescript(SCHEMA)

    def insert(self, r: dict) -> int:
        cols = [k for k in r if k != "id"]
        with self.conn:
            cur = self.conn.execute(f"INSERT INTO pmus_orders ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                    [json.dumps(r[k]) if isinstance(r[k], (dict, list)) else r[k] for k in cols])
        return int(cur.lastrowid)

    def update(self, oid: int, **kw: Any) -> None:
        with self.conn:
            self.conn.execute(f"UPDATE pmus_orders SET {', '.join(k + ' = ?' for k in kw)} WHERE id = ?",
                              [json.dumps(v) if isinstance(v, (dict, list)) else v for v in kw.values()] + [oid])

    def frame(self, mode: str | None = None) -> pd.DataFrame:
        q, a = "SELECT * FROM pmus_orders", ()
        if mode:
            q, a = q + " WHERE mode = ?", (mode,)
        return pd.read_sql_query(q + " ORDER BY id", self.conn, params=a)

    def open_cost(self, mode: str, now: float) -> tuple[float, dict[str, float], dict[str, int]]:
        """(open dollars, by match, us_side held by match). Unknown-fate orders count at their full size for 24h."""
        rows = self.conn.execute("SELECT cid, us_side, status, cost, qty, limit_cost, ts FROM pmus_orders WHERE mode = ? AND "
                                 "((status = 'filled' AND settled_ts IS NULL) OR (status IN ('error', 'pending') AND ts > ?))", (mode, now - 86400)).fetchall()
        tot, by, held = 0.0, {}, {}
        for cid, us, st, cost, qty, lc, _ in rows:
            c = cost if st == "filled" else (qty or 0) * ((lc or 0) + fee(lc or 0))
            tot += c or 0
            by[cid] = by.get(cid, 0.0) + (c or 0)
            if st in ("filled", "pending"):          # an order still awaiting its fill may become a position
                held[cid] = us
        return tot, by, held

    def pnl(self, mode: str, since: float = 0.0, sent_since: float = 0.0) -> tuple[float, int]:
        """Settled P&L (and count) of orders settled at or after `since` and sent at or after `sent_since`."""
        r = self.conn.execute("SELECT COALESCE(SUM(pnl), 0), COUNT(*) FROM pmus_orders WHERE mode = ? AND settled_ts IS NOT NULL "
                              "AND settled_ts >= ? AND ts >= ?", (mode, since, sent_since)).fetchone()
        return float(r[0]), int(r[1])

    def sent_since(self, mode: str, since: float) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM pmus_orders WHERE mode = ? AND ts >= ? AND status NOT IN ('blocked')",
                                     (mode, since)).fetchone()[0])

    def side_history(self, mode: str, cid: str, us_side: int) -> tuple[float, int]:
        """(last attempt on this side, blocked ones included, so a blocked signal isn't re-logged every poll; orders sent)."""
        r = self.conn.execute("SELECT MAX(ts), SUM(status != 'blocked') FROM pmus_orders WHERE mode = ? AND cid = ? AND us_side = ?",
                              (mode, cid, us_side)).fetchone()
        return (r[0] or -1e18), int(r[1] or 0)

    def unsettled(self) -> list[tuple]:
        return self.conn.execute("SELECT id, mode, slug, us_side, fill_qty, cost FROM pmus_orders WHERE status = 'filled' AND settled_ts IS NULL").fetchall()


class PmusTraderHook:
    """Called by PmusLogger after every poll. Decides with `PmusLimits`; shadow rows always, and the same order sent for real
    when `trader` (an executor.PmusTrader) is given."""

    def __init__(self, db: L.PmusDB, limits: PmusLimits = PmusLimits(), trader: Any = None, wall: Callable[[], float] = time.time,
                 session: requests.Session | None = None, settle_every_s: float = 300.0):
        self.db, self.orders, self.limits, self.trader, self.wall = db, OrderDB(db.conn), limits, trader, wall
        self.session = session or requests.Session()
        self.pending: list[tuple[int, float, float]] = []      # (shadow order id, sent ts, limit cost) awaiting the next poll
        self.errors_in_row, self.halted = 0, None
        self.paused: dict[str, float] = {}
        self.unsaved: dict[int, dict] = {}                     # order row -> the exchange's answer, when it couldn't be written
        self.settle_every_s, self._settled = settle_every_s, -1e18
        self.resolve_every_s, self._resolved = 30.0, -1e18
        self.balance_every_s, self._balance_ts, self.balance = 300.0, -1e18, None   # live Kelly equity: cash on the exchange
        self.modes = ("shadow", "live") if trader is not None else ("shadow",)

    # -- the hook --------------------------------------------------------------------------------
    def __call__(self, rows: list[tuple], links: dict[str, dict]) -> None:
        now = self.wall()
        self.save_waiting()
        by_cid = {m["cid"]: (s, m) for s, m in links.items()}
        self._fill_pending(rows, by_cid, now)
        for ts, _, cid, live, b, a, gb, ga in rows:
            if cid not in by_cid or None in (b, a, gb, ga):
                continue
            slug, m = by_cid[cid]
            if m.get("game") not in L.MAIN_GAMES:
                continue
            x = pd.DataFrame([dict(ts=ts, live=live, us_bid=b, us_ask=a, g_bid=gb, g_ask=ga)])
            for sig in S.match_signals(x, m["side0"], None, m.get("start_ts") or 0.0).itertuples():
                self._signal(now, ts, cid, slug, m, int(sig.side), float(sig.fair), float(sig.ask))
        if self.trader is not None and now - self._resolved >= self.resolve_every_s:
            self._resolved = now
            self.resolve_pending()
        if self.trader is not None and now - self._balance_ts >= self.balance_every_s:
            self._balance_ts = now
            self.refresh_balance()
        if now - self._settled >= self.settle_every_s:
            self._settled = now
            self.settle()

    def _signal(self, now: float, ts: float, cid: str, slug: str, m: dict, side: int, fair: float, ask: float) -> None:
        us_side = m["side0"] if side == 0 else 1 - m["side0"]
        lc = limit_cost(fair, ask)
        base = dict(ts=now, cid=cid, slug=slug, game=m.get("game"), side=side, us_side=us_side, fair=fair, ask=ask,
                    edge=fair / S.cost_of(ask) - 1, limit_cost=lc)
        for mode in self.modes:
            last, n = self.orders.side_history(mode, cid, us_side)
            if now - last < self.limits.cooldown_s or n >= self.limits.max_per_side:
                continue                                      # not an attempt (the rule's own cooldown), not logged
            reason = None if lc is not None else "no_limit"
            qty = self._size(mode, now, cid, fair, lc) if lc else 0
            reason = reason or (None if qty >= 1 else self._why_zero(mode, now, cid)) or \
                self._blocked(mode, now, ts, cid, us_side, qty * (lc + fee(lc)))
            body, yes_px = order_body(slug, us_side, lc, qty) if lc else ({}, None)
            row = {**base, "mode": mode, "yes_px": yes_px, "qty": qty, "request": body}
            if reason:
                self.orders.insert({**row, "status": "blocked", "block_reason": reason})
            elif mode == "shadow":
                oid = self.orders.insert({**row, "status": "pending"})
                self.pending.append((oid, ts, lc))
            else:
                self._send(row, body)

    def refresh_balance(self) -> None:
        """Cash on the account, for live Kelly sizing. A failed read keeps the last value."""
        try:
            b = float(self.trader.balance().get("currentBalance"))
            self.balance = b
        except Exception as exc:
            log.warning("Polymarket US balance read failed: %s", exc)

    def equity(self, mode: str, now: float) -> float:
        """With real money on (a balance has been read): the account's cash plus the bot's live open positions at cost,
        for live and shadow alike. Otherwise (shadow only, or before the first read): `bankroll` plus that mode's settled
        P&L of orders sent since `stage_start`."""
        if self.balance is not None:
            # Live, and shadow too while live is on: shadow is the yardstick for real money, so it sizes from the same
            # equity (until Nov 30 2026 18:48 UTC shadow used `bankroll` and sized ~3x smaller than live).
            return self.balance + self.orders.open_cost("live", now)[0]
        return self.limits.bankroll + self.orders.pnl(mode, sent_since=self.limits.stage_start)[0]

    def _size(self, mode: str, now: float, cid: str, fair: float, lc: float) -> int:
        """Whole contracts for this order by `PmusLimits.sizing` (first gap / quarter Kelly / flat), never more than
        `order_usd`. Cost per contract at the un-rebated fee, as charged."""
        each = lc + fee(lc)
        usd = self.limits.order_usd
        if self.limits.sizing == "first":
            held = self.orders.open_cost(mode, now)[1].get(cid, 0.0)
            usd = min(usd, self.limits.first_frac * self.equity(mode, now) - held)   # top up a partial fill to the target
        elif self.limits.sizing == "kelly":
            c = S.cost_of(lc)                                   # rebated: what a contract really costs over the week
            fstar = max((fair - c) / (1 - c), 0.0)
            equity = self.equity(mode, now)
            held = self.orders.open_cost(mode, now)[1].get(cid, 0.0)
            usd = min(usd, self.limits.kelly * fstar * equity - held)
        return int(max(usd, 0.0) // each)

    def _has_position(self, mode: str, now: float, cid: str) -> bool:
        """This match already holds something (filled, or an order whose fill is pending / unknown)."""
        return self.orders.open_cost(mode, now)[1].get(cid, 0.0) > 0

    def _why_zero(self, mode: str, now: float, cid: str) -> str:
        if self.limits.sizing == "first":
            return "at 1% target" if self._has_position(mode, now, cid) else "size"
        return "kelly" if self.limits.sizing == "kelly" else "size"

    def _blocked(self, mode: str, now: float, ts: float, cid: str, us_side: int, worst: float) -> str | None:
        L_ = self.limits
        if mode == "live":
            if self.halted:
                return f"halted: {self.halted}"
            if os.path.exists(L_.stop_file):
                return "stop file"
            if self.unsaved:
                return "answer not saved yet"
            if self.paused.get(cid, -1e18) > now:
                return "market paused"
            if now >= L_.rebate_until:
                return "rebate ended"
        if now - ts > L_.max_quote_age_s:
            return f"quote {now - ts:.1f}s old"
        total, n = self.orders.pnl(mode, sent_since=L_.stage_start)
        if n and total <= -L_.max_total_loss:
            if mode == "live":
                self.halted = f"settled P&L ${total:+.2f} since the stage start reached -${L_.max_total_loss:.0f}"
            return f"total loss ${-total:.2f}"
        day0 = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        if self.orders.pnl(mode, day0)[0] <= -L_.max_daily_loss:
            return "daily loss"
        if self.orders.sent_since(mode, day0) >= L_.max_orders_per_day:
            return "daily order cap"
        open_usd, by, held = self.orders.open_cost(mode, now)
        if held.get(cid, us_side) != us_side:
            return "holds_other_side"
        if by.get(cid, 0.0) + worst > L_.max_match_usd:
            return "match cap"
        # The total-loss stop counts what is still open as if it were lost: settled P&L - open cost - this order must
        # stay above -max_total_loss. Until Nov 28 2026 it counted settled P&L only, and the first real session lost
        # $42 against a $25 stop because $68 was open across six matches when the stop tripped.
        if total - open_usd - worst < -L_.max_total_loss - 1e-9:
            return "total loss room"
        if open_usd + worst > L_.max_open_usd:
            return "open cap"
        return None

    # -- shadow fills ----------------------------------------------------------------------------
    def _fill_pending(self, rows: list[tuple], by_cid: dict, now: float) -> None:
        quotes = {r[2]: r for r in rows}
        keep = []
        for oid, sent, lc in self.pending:
            o = self.orders.conn.execute("SELECT cid, us_side, qty FROM pmus_orders WHERE id = ?", (oid,)).fetchone()
            q = quotes.get(o[0])
            if now - sent > S.ARRIVE_MAX_S:
                self.orders.update(oid, status="unfilled", block_reason="no poll in time")
                continue
            if q is None or q[0] - sent < S.ARRIVE_S:
                keep.append((oid, sent, lc))
                continue
            ask = q[5] if o[1] == 0 else (1 - q[4] if q[4] is not None else None)
            if not q[3] or ask is None or ask > lc + 1e-9:
                self.orders.update(oid, status="unfilled")
                continue
            offer = self._on_offer(o[0], o[1], q[0])
            qty = min(o[2], math.floor(offer + 1e-9)) if offer is not None else o[2]     # whole contracts
            if qty < 1:
                self.orders.update(oid, status="unfilled", block_reason="under 1 contract on offer")
                continue
            cost = qty * (ask + fee(ask))
            self.orders.update(oid, status="filled", fill_qty=qty, fill_px=ask, fee=round(qty * fee(ask), 4), cost=round(cost, 4))
        self.pending = keep

    def _on_offer(self, cid: str, us_side: int, ts: float) -> float | None:
        r = self.orders.conn.execute("SELECT ask_size, bid_size FROM pmus_sizes WHERE cid = ? AND ts BETWEEN ? AND ? ORDER BY ts DESC LIMIT 1",
                                     (cid, ts - 10, ts + 5)).fetchone()
        return None if r is None else (r[0] if us_side == 0 else r[1])

    # -- real money ------------------------------------------------------------------------------
    def _send(self, row: dict, body: dict) -> None:
        """Save the order, send it, then save the answer. Saved first as `pending`, which every limit counts at full size:
        if that write fails (a full disk, Dec 15 2026) nothing is sent, and if the process dies or the answer can't be
        saved, the order still counts. A `pending` row without an order id means "sent, outcome not recorded"."""
        cid = f"pmus-{uuid.uuid4().hex[:16]}"
        try:
            oid = self.orders.insert({**row, "status": "pending", "client_id": cid})
        except sqlite3.Error as exc:
            log.error("Polymarket US order NOT sent: it couldn't be saved first (%s)", exc)
            return
        t0 = time.time()
        try:
            http, data = self.trader.create_order(body, cid)
        except Exception as exc:                      # whatever went wrong, the order may have reached the exchange
            http, data = None, {"error": f"{type(exc).__name__}: {exc}"}
        rec = {"http": http, "latency_ms": round((time.time() - t0) * 1000, 1), "response": data, "order_id": data.get("id")}
        if http is not None and 400 <= http < 500:
            self._save_answer(oid, {**rec, "status": "rejected"})
            self.paused[row["cid"]] = self.wall() + self.limits.market_pause_s   # nothing was placed; don't trip the breaker
            return
        if http == 200:
            try:
                ans = {"status": "pending"} if data.get("pending") else self._fill_of(data, row["us_side"])   # pending: looked up by id
            except Exception as exc:
                log.error("Polymarket US order %s: unreadable answer (%s)", data.get("id"), exc)
            else:
                self._save_answer(oid, {**rec, **ans})
                self.errors_in_row = 0
                return
        self._save_answer(oid, {**rec, "status": "error"})
        self.errors_in_row += 1
        if self.errors_in_row >= self.limits.max_consecutive_errors:
            self.halted = f"{self.errors_in_row} failed sends in a row (last: HTTP {http})"
            log.error("Polymarket US live sending halted: %s", self.halted)

    @staticmethod
    def _fill_of(data: dict, us_side: int) -> dict:
        from executor import pmus_fills
        f = pmus_fills(data)
        own = None if f["yes_px"] is None else (f["yes_px"] if us_side == 0 else 1 - f["yes_px"])
        return {"status": "filled" if f["filled"] > 0 else "unfilled", "fill_qty": f["filled"], "fill_px": own, "fee": round(f["fee"], 4),
                "cost": round(f["filled"] * (own or 0) + f["fee"], 4) if f["filled"] else 0.0}

    def _save_answer(self, oid: int, rec: dict) -> None:
        """Record an answer, or keep it and retry at every poll; nothing more is sent while one is waiting."""
        try:
            self.orders.update(oid, **rec)
        except sqlite3.Error as exc:
            self.unsaved[oid] = rec
            log.error("Polymarket US answer not saved (%s); live sending paused until it is. order row %d: %s", exc, oid, json.dumps(rec))

    def save_waiting(self) -> None:
        for oid, rec in list(self.unsaved.items()):
            try:
                self.orders.update(oid, **rec)
            except sqlite3.Error:
                return
            del self.unsaved[oid]
            log.warning("Polymarket US answer for order row %d saved late", oid)

    def resolve_pending(self) -> int:
        """Look up live orders the exchange accepted without a final answer (`pending`, with an order id) and record their
        fills once final. Orders with no id (a lost response or 503 ORDER_OUTCOME_UNKNOWN) stay `error`, count at their
        full size for 24h, and show up in `executor.py pmus-reconcile` if they did fill."""
        from executor import pmus_order_fill
        n = 0
        for oid, order_id, us_side in self.orders.conn.execute(
                "SELECT id, order_id, us_side FROM pmus_orders WHERE mode = 'live' AND status = 'pending' AND order_id IS NOT NULL").fetchall():
            try:
                f = pmus_order_fill(self.trader.order(order_id))
            except Exception as exc:                  # a read; try again next round
                log.warning("Polymarket US order lookup %s failed: %s", order_id, exc)
                continue
            if f is None:
                continue
            own = None if f["yes_px"] is None else (f["yes_px"] if us_side == 0 else 1 - f["yes_px"])
            self.orders.update(oid, status="filled" if f["filled"] > 0 else "unfilled", fill_qty=f["filled"], fill_px=own,
                               fee=round(f["fee"], 4), cost=round(f["filled"] * (own or 0) + f["fee"], 4) if f["filled"] else 0.0)
            n += 1
        return n

    # -- settlement ------------------------------------------------------------------------------
    def settle(self, limit: int = 20) -> int:
        """Settle filled orders from Polymarket US's own settlement price (1 = long side won). Shadow and live alike."""
        n, seen = 0, {}
        for oid, mode, slug, us_side, qty, cost in self.orders.unsettled()[:200]:
            if slug not in seen:
                if len(seen) >= limit:
                    break
                seen[slug] = market_settlement(self.session, slug)
            s = seen[slug]
            if s is None:
                continue
            pay = (s if us_side == 0 else 1 - s) * (qty or 0)
            self.orders.update(oid, settlement=s, payout=round(pay, 4), pnl=round(pay - (cost or 0), 4), settled_ts=self.wall())
            n += 1
        return n


def market_settlement(session: requests.Session, slug: str) -> float | None:
    """Long side's settlement price (1, 0, or a void value), None while open. Public endpoint."""
    try:
        r = session.get(f"{POLY_US_BASE}/v1/markets/{slug}/settlement", timeout=8)
        if r.status_code != 200:
            return None
        v = r.json().get("settlement")
        return None if v is None else float(v)
    except (requests.RequestException, ValueError, TypeError):
        return None


def sizing_label(lim: "PmusLimits" = None) -> str:
    lim = lim or PmusLimits()
    return {"first": f"{lim.first_frac:.0%} of equity per match, bought at its first gap (topped up if partly filled)",
            "kelly": f"quarter Kelly on the match position", "flat": f"${lim.order_usd:.0f} an order"}.get(lim.sizing, lim.sizing)


def roi_by_match(o: pd.DataFrame) -> dict:
    """Pooled ROI of settled fills, error clustered by match (never one vote per match)."""
    s = o[(o["status"] == "filled") & o["settled_ts"].notna()]
    by = s.groupby("cid")[["pnl", "cost"]].sum()
    n, cost = len(by), float(by["cost"].sum())
    roi = float(by["pnl"].sum()) / cost if cost else float("nan")
    se = float((((by["pnl"] - roi * by["cost"]) ** 2).sum() * n / (n - 1)) ** 0.5 / cost) if cost and n > 1 else float("nan")
    return {"matches": n, "roi": roi, "se": se, "fill_rate": float((o["status"] == "filled").sum() / max((o["status"] != "blocked").sum(), 1))}


def live_vs_shadow(o: pd.DataFrame, since: float = 0.0) -> str | None:
    """The fixed stop rule's comparison (CLAUDE.md): real vs shadow since the first real order (at or after `since`; the
    report and dashboard pass the current stage's start), same measure."""
    o = o[o["ts"] >= since]
    live = o[o["mode"] == "live"]
    if live.empty or not (live["status"] != "blocked").any():
        return None
    t0 = float(live.loc[live["status"] != "blocked", "ts"].min())
    r, sh = roi_by_match(live), roi_by_match(o[(o["mode"] == "shadow") & (o["ts"] >= t0)])
    if r["matches"] < 2:
        return (f"real vs shadow since the first real order: {r['matches']} real match(es) settled, so nothing to compare yet "
                f"(checked from {STOP_CHECK_MATCHES}); fills so far real {r['fill_rate']:.0%}, shadow {sh['fill_rate']:.0%}")
    gap = r["roi"] - sh["roi"]
    se = (r["se"] ** 2 + sh["se"] ** 2) ** 0.5
    z = gap / se if se and se == se else float("nan")
    flag = ""
    if r["matches"] >= STOP_CHECK_MATCHES and z <= -2:
        flag = "  ** STOP RULE MET: real trails shadow by 2+ SE; switch to shadow (deploy/disable_pmus.sh) **"
    if r["fill_rate"] < 0.5 * sh["fill_rate"]:
        flag += "  (real fill rate under half of shadow's: a finding, not a reason to loosen limits)"
    return (f"real vs shadow since the first real order: real ROI {r['roi']:+.1%} ± {r['se']:.1%} on {r['matches']} matches, fills "
            f"{r['fill_rate']:.0%}; shadow {sh['roi']:+.1%} ± {sh['se']:.1%} on {sh['matches']}, fills {sh['fill_rate']:.0%}; "
            f"gap {gap:+.1%} ({z:+.1f} SE; checked from {STOP_CHECK_MATCHES} real matches){flag}")


STOP_CHECK_MATCHES = 50


def report(db: L.PmusDB) -> str:
    o = OrderDB(db.conn).frame()
    if o.empty:
        return "Polymarket US trader: no orders yet."
    out = []
    t0 = PmusLimits().stage_start
    stage = f"since {datetime.fromtimestamp(t0, timezone.utc):%b %d %H:%M} UTC"
    old_live = o[(o["mode"] == "live") & (o["ts"] < t0)]
    o = o[(o["mode"] != "live") | (o["ts"] >= t0)]                     # real money: the current stage only
    for mode, g in o.groupby("mode"):
        if mode == "live":
            mode = f"live ({stage}: {sizing_label()} since Nov 30 18:45 UTC, ${PmusLimits().max_match_usd:.0f} a match, ${PmusLimits().max_total_loss:.0f} stop)"
        f, s = g[g.status == "filled"], g[g.settled_ts.notna()]
        blocked = g[g.status == "blocked"].block_reason.value_counts().head(4).to_dict()
        att = g[g.status != "blocked"]
        out.append(f"{mode}: {len(att)} orders, {len(f)} filled ({len(f) / max(len(att), 1):.0%}), ${f.cost.sum():,.2f} bought, "
                   f"{len(s)} settled P&L ${s.pnl.sum():+,.2f}" + (f" (ROI {s.pnl.sum() / s.cost.sum():+.1%})" if s.cost.sum() else "")
                   + f", open ${f[f.settled_ts.isna()].cost.sum():,.2f}; blocked {blocked}"
                   + (f"; fees paid ${f.fee.sum():,.2f}, 70% (${0.7 * f.fee.sum():,.2f}) comes back as the weekly rebate through Dec 31"
                      if mode.startswith("live") and len(f) else ""))
    if len(old_live):
        f1 = old_live[old_live.status == "filled"]
        out.append(f"live before that (stage 1, flat $5 orders, $20 a match): {len(f1)} fills, ${f1.cost.sum():,.2f} bought, "
                   f"settled P&L ${f1.pnl.sum():+,.2f}")
    cmp = live_vs_shadow(o, t0)
    if cmp:
        out.append(cmp)
    return "Polymarket US trader:\n  " + "\n  ".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="pmus.db")
    p.add_argument("--seconds", type=float, default=3600)
    p.add_argument("--poll", type=float, default=1.5)
    p.add_argument("--report", action="store_true")
    p.add_argument("--real-money", action="store_true", help="also send each order to Polymarket US (REAL MONEY)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with L.PmusDB(args.db) as db:
        if args.report:
            print(L.report(db, time.time()))
            print(report(db))
            return 0
        trader = None
        if args.real_money:
            from executor import PmusTrader, pmus_auth_from_env
            trader = PmusTrader(pmus_auth_from_env(), real_money=True)
            log.warning("REAL MONEY on (Polymarket US): orders within %s; balance %s; stop file %s", PmusLimits(), trader.balance(),
                        PmusLimits().stop_file)
            from executor import pmus_reconcile
            OrderDB(db.conn)                          # the table exists before the first reconcile
            try:
                r = pmus_reconcile(db.conn, trader)
                (log.warning if r["mismatched"] or r["unknown_outcome_orders"] else log.info)(
                    "Polymarket US reconcile at start: %d mismatched markets, %d orders of unknown outcome, %d other positions "
                    "on the account (not the bot's)", len(r["mismatched"]), len(r["unknown_outcome_orders"]), len(r["other_positions"]))
            except Exception as exc:
                log.warning("Polymarket US reconcile at start failed: %s", exc)
        hook = PmusTraderHook(db, trader=trader)
        db.quick_start(time.time())
        db.cut_start(time.time())
        lg = L.PmusLogger(db, L.PolymarketClient(), L.ClobBooks(), poll_s=max(1.0, args.poll), on_poll=hook)

        def stop(*_: Any) -> None:
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, stop)
        try:
            lg.run(args.seconds)
        except KeyboardInterrupt:
            pass
        lg.status("stopped")
        print(L.report(db, time.time()))
        print(report(db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
