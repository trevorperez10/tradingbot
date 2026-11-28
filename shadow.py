"""Shadow mode: what a live Kalshi bot would do with the lag bot's signals, without sending anything.

For every paper signal, at the moment its order would reach Kalshi (after the simulated latency), the executor:

  1. applies live-trading limits sized for a small first account: bankroll, per-order / per-match / total-open caps,
     a daily loss stop, a stale-price guard and a per-market cooldown (no double orders);
  2. sizes the order with the same quarter-Kelly engine as the paper bot, on the shadow bankroll;
  3. builds the exact Create Order (V2) request a live bot would send: an immediate-or-cancel limit **bid** on the
     market's YES book at the signal's worst acceptable price (checked against docs.kalshi.com, Nov 13 2026; the old
     /portfolio/orders write endpoints return 410);
  4. simulates that IOC order against the order book actually read at that moment: it takes asks at or below the
     limit, up to the count, and the rest is cancelled. Taker fees are rounded up per fill, as Kalshi does;
  5. logs the decision, the request body and the simulated fill to `shadow_orders`.

There is deliberately no network code in this module: nothing here can place an order. Kalshi access in this project
stays read-only (CLAUDE.md). A live executor would be a separate, opt-in module that sends `payload` as built here.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

import engine
from database import TradeDB
from engine import BookLevel, SizingConfig
from kalshi_client import OrderBook, result_payout

# Documentation only: the request a live bot would make with `payload`. Nothing in this project calls it.
LIVE_ENDPOINT = "POST /trade-api/v2/portfolio/events/orders"


@dataclass(frozen=True)
class ShadowLimits:
    bankroll: float = 150.0
    kelly: float = 0.25
    min_edge: float = 0.01
    max_order_usd: float = 5.0        # per order, fees included
    max_match_usd: float = 20.0       # both teams of one match together
    max_open_usd: float = 100.0       # everything not yet settled
    max_daily_loss: float = 20.0      # settled shadow P&L since 00:00 UTC; at or below -this, stop for the day
    max_fair_age_s: float = 5.0       # the Polymarket price behind the signal must be this fresh when the order goes
    ticker_cooldown_s: float = 10.0   # no second order on the same market within this
    open_refresh_s: float = 60.0      # re-read open positions from shadow_orders, so settled ones free up room


def order_payload(ticker: str, count: int, limit_price: float, client_order_id: str) -> dict:
    """Create Order (V2) body for buying YES: a bid on the market's single book, IOC, dollar strings."""
    return {
        "ticker": ticker,
        "client_order_id": client_order_id,
        "side": "bid",
        "count": f"{count}.00",
        "price": f"{limit_price:.4f}",
        "time_in_force": "immediate_or_cancel",
        "self_trade_prevention_type": "taker_at_cross",
        "post_only": False,
        "cancel_order_on_pause": True,
        "reduce_only": False,
    }


def simulate_ioc(asks: tuple[BookLevel, ...] | list[BookLevel], limit_price: float, count: int,
                 fee_rate: float = engine.KALSHI_TAKER_FEE_RATE) -> tuple[int, float, float]:
    """Fill an IOC bid against `asks`: cheapest first, only at or below the limit, up to `count`.
    Returns (contracts, stake, fee). The fee is rounded up per price level, like each Kalshi fill."""
    filled, stake, fee = 0, 0.0, 0.0
    for lvl in sorted(asks, key=lambda l: l.price):
        if lvl.price > limit_price + 1e-9 or filled >= count:
            break
        n = min(int(lvl.size), count - filled)
        if n <= 0:
            continue
        filled += n
        stake += n * lvl.price
        fee += engine.kalshi_taker_fee(lvl.price, n, fee_rate)
    return filled, round(stake, 6), round(fee, 4)


class ShadowExecutor:
    """PaperTrader `on_execute` observer. Open cost per market and match comes from `shadow_orders`: loaded on
    start (a restart doesn't reset the limits) and re-read every `open_refresh_s`, because settlement runs in another
    process (the hourly timer). Before Nov 20 2026 it was only loaded on start, so settled orders never freed room
    and a busy session filled the $100 open cap with settled orders and blocked every signal for 14 hours."""

    def __init__(self, db: TradeDB, run_id: str, limits: ShadowLimits = ShadowLimits(),
                 clock: Callable[[], float] = time.time):
        self.db, self.run_id, self.limits, self.clock = db, run_id, limits, clock
        self.open_by_ticker: dict[str, float] = {}
        self.open_by_match: dict[str, float] = {}
        self.last_order: dict[str, float] = {}
        self.counts: dict[str, int] = {}
        self._load_open()

    def _load_open(self) -> None:
        by_ticker: dict[str, float] = {}
        by_match: dict[str, float] = {}
        for r in self.db.shadow_open_positions():
            by_ticker[r["ticker"]] = by_ticker.get(r["ticker"], 0.0) + r["cost"]
            by_match[r["event_id"]] = by_match.get(r["event_id"], 0.0) + r["cost"]
        self.open_by_ticker, self.open_by_match = by_ticker, by_match
        self._open_loaded_at = self.clock()

    @property
    def open_usd(self) -> float:
        return sum(self.open_by_ticker.values())

    def cash(self) -> float:
        return self.limits.bankroll + self.db.shadow_settled_pnl() - self.open_usd

    def on_execute(self, sig, book_after: OrderBook | None) -> dict:
        now = self.clock()
        m = sig.market
        lim = self.limits
        if now - self._open_loaded_at >= lim.open_refresh_s:
            self._load_open()
        row = {"order_id": uuid.uuid4().hex, "run_id": self.run_id, "created_ts": now, "ticker": m.ticker,
               "event_id": m.event_id, "outcome_index": m.outcome_index, "side_name": sig.sharp.outcomes[m.outcome_index],
               "fair": sig.fair_prob, "signal_ask": sig.book.best_ask}

        def blocked(reason: str) -> dict:
            row.update(status="blocked", block_reason=reason)
            return self._save(row)

        day_start = datetime.fromtimestamp(now, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        if self.db.shadow_settled_pnl(since_ts=day_start.timestamp()) <= -lim.max_daily_loss + 1e-9:
            return blocked("daily_loss_stop")
        fair_age = now - sig.sharp.timestamp.timestamp()
        if fair_age > lim.max_fair_age_s:
            return blocked("stale_fair")
        if now - self.last_order.get(m.ticker, -1e18) < lim.ticker_cooldown_s:
            return blocked("cooldown")
        if book_after is None:
            return blocked("no_book")
        room = min(lim.max_order_usd, lim.max_match_usd - self.open_by_match.get(m.event_id, 0.0),
                   lim.max_open_usd - self.open_usd, self.cash())
        if room < 0.01:
            reason = ("match_cap" if lim.max_match_usd - self.open_by_match.get(m.event_id, 0.0) < 0.01 else
                      "open_cap" if lim.max_open_usd - self.open_usd < 0.01 else "no_cash")
            return blocked(reason)
        cfg = SizingConfig(kelly_multiplier=lim.kelly, max_stake=room, min_edge=lim.min_edge)
        order = engine.size_order(sig.fair_prob, sig.book.yes_asks, self.cash(), cfg,
                                  existing_cost=self.open_by_ticker.get(m.ticker, 0.0))
        if not order.should_trade:
            return blocked(f"size:{order.reason}")
        limit_price = max(p for p, _ in order.fills)
        cid = f"shadow-{self.run_id}-{row['order_id'][:12]}"
        row.update(status="would_send", limit_price=limit_price, intended_count=order.contracts, edge=order.edge,
                   payload=json.dumps(order_payload(m.ticker, order.contracts, limit_price, cid)))
        n, stake, fee = simulate_ioc(book_after.yes_asks, limit_price, order.contracts)
        self.last_order[m.ticker] = now
        if n:
            cost = round(stake + fee, 4)
            row.update(filled_count=n, avg_price=stake / n, fee=fee, cost=cost)
            self.open_by_ticker[m.ticker] = self.open_by_ticker.get(m.ticker, 0.0) + cost
            self.open_by_match[m.event_id] = self.open_by_match.get(m.event_id, 0.0) + cost
        else:
            row.update(filled_count=0, cost=0.0, fee=0.0)
        return self._save(row)

    def _save(self, row: dict) -> dict:
        self.db.insert_shadow_order(row)
        key = row["status"] if row["status"] == "would_send" else f"blocked:{row['block_reason']}"
        self.counts[key] = self.counts.get(key, 0) + 1
        return row


def settle_shadow(db: TradeDB, results: dict[str, str | None], now: Callable[[], float] = time.time) -> tuple[int, float]:
    """Settle filled, unsettled shadow orders whose market has a result (yes / no / "scalar:<value>" for a voided
    market, paid at that value a contract). Returns (settled, P&L)."""
    n, pnl = 0, 0.0
    for r in db.shadow_unsettled():
        res = results.get(r["ticker"])
        pay = result_payout(res)
        if pay is None:
            continue
        p = r["filled_count"] * pay - r["cost"]
        db.settle_shadow_order(r["order_id"], res, round(p, 2), now())
        n, pnl = n + 1, pnl + p
    return n, round(pnl, 2)
