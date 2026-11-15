"""Demo-exchange executor: sends the lag bot's shadow orders to Kalshi's DEMO exchange (fake money).

This is the only module in the repo that may place orders, and it can only reach Kalshi's demo hosts
(`DEMO_HOSTS`): any other base URL raises at construction. Going live would need a separate, deliberate change by
the user (CLAUDE.md, "Rules"). Credentials are demo-only environment variables, never the production key:

    KALSHI_DEMO_API_KEY            the demo API key id (created at https://demo.kalshi.co, separate from production)
    KALSHI_DEMO_PRIVATE_KEY_PATH   its PEM file (or KALSHI_DEMO_PRIVATE_KEY with the PEM text)

    python executor.py check                       # signed read: demo balance (no order)
    python executor.py smoke TICKER                # one 1-contract IOC bid at $0.01 on demo (won't fill): order path
    python executor.py reconcile [--db lag_trades.db]   # demo fills vs what demo_orders recorded
    python lagtrader.py --shadow --demo ...        # the bot: every shadow "would_send" is also sent to demo

How it decides: `ShadowExecutor` (shadow.py) makes every decision with the live limits. For each `would_send` this
sends the same Create Order (V2) body (IOC bid, `client_order_id` "demo-..."), and logs the HTTP status, order id,
fill_count / remaining_count, average price and fee, and latency in `demo_orders`.

Safety, on top of the shadow limits:
  * stop file: if `stop_file` exists, nothing is sent (logged as `stopped`); `touch` it to halt at once.
  * daily cap: at most `max_orders_per_day` sends per UTC day.
  * error breaker: `max_consecutive_errors` failed sends in a row halt sending for the session.
  * no automatic resend of a POST. A timeout or 5xx is logged as `error` (the order's fate is unknown, and a resend
    could double it); `reconcile` finds any that actually filled.

Demo's order books are mostly empty (3 of 100 CS2 books had orders, Nov 15 2026), so most IOCs fill nothing. This
stage tests the plumbing (signing, payloads, responses, errors, rate limits, reconciliation), not fills or P&L; the
shadow log keeps measuring those against production books.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

import requests

from database import TradeDB
from kalshi_client import KalshiAuth, KalshiAuthError, KalshiRestClient
from shadow import ShadowExecutor

log = logging.getLogger(__name__)

DEMO_BASE = "https://external-api.demo.kalshi.co/trade-api/v2"
DEMO_HOSTS = frozenset({"external-api.demo.kalshi.co", "demo-api.kalshi.co"})
ORDER_PATH = "/portfolio/events/orders"          # Create Order (V2); the v1 /portfolio/orders writes return 410


class NotDemoError(RuntimeError):
    """Raised for any base URL that isn't Kalshi's demo exchange."""


def demo_auth_from_env() -> KalshiAuth:
    key_id = os.environ.get("KALSHI_DEMO_API_KEY", "")
    path = os.environ.get("KALSHI_DEMO_PRIVATE_KEY_PATH", "")
    pem = os.environ.get("KALSHI_DEMO_PRIVATE_KEY", "")
    if not key_id or not (path or pem):
        raise KalshiAuthError("set KALSHI_DEMO_API_KEY and KALSHI_DEMO_PRIVATE_KEY_PATH (demo credentials, from "
                              "https://demo.kalshi.co; production keys don't work there)")
    return KalshiAuth.from_pem(key_id, Path(path).expanduser().read_bytes() if path else pem)


def require_demo(base_url: str) -> str:
    host = urlparse(base_url).hostname or ""
    if urlparse(base_url).scheme != "https" or host not in DEMO_HOSTS:
        raise NotDemoError(f"refusing {base_url!r}: executor.py only sends to Kalshi's demo exchange {sorted(DEMO_HOSTS)}")
    return base_url.rstrip("/")


class DemoTrader:
    """Signed demo-exchange calls: one order write (IOC create) and reads (balance, fills)."""

    def __init__(self, auth: KalshiAuth, base_url: str = DEMO_BASE, session: requests.Session | None = None,
                 timeout: float = 5.0):
        self.base_url = require_demo(base_url)
        self.base_path = urlparse(self.base_url).path
        self.auth, self.timeout = auth, timeout
        self.session = session or requests.Session()
        self.reader = KalshiRestClient(auth=auth, base_url=self.base_url, session=self.session)

    def create_order(self, body: dict) -> tuple[int | None, dict]:
        """POST one order. Returns (HTTP status or None on a transport error, parsed body or {"error": ...}).
        Never retried here: a lost response doesn't mean a lost order."""
        headers = {**self.auth.headers("POST", self.base_path + ORDER_PATH), "Content-Type": "application/json"}
        try:
            resp = self.session.post(self.base_url + ORDER_PATH, data=json.dumps(body), headers=headers,
                                     timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            return None, {"error": f"{type(exc).__name__}: {exc}"}
        try:
            data = resp.json()
        except ValueError:
            data = {"error": (resp.text or "")[:500]}
        return resp.status_code, data if isinstance(data, dict) else {"error": str(data)[:500]}

    def balance(self) -> float:
        return self.reader.get_balance()

    def fills(self, min_ts: int | None = None) -> list[dict[str, Any]]:
        return self.reader._paginate("/portfolio/fills", "fills", auth_required=True, min_ts=min_ts, limit=1000)


@dataclass(frozen=True)
class DemoLimits:
    max_orders_per_day: int = 300
    max_consecutive_errors: int = 5
    stop_file: str = "/var/lib/tradingbot/DEMO_STOP"


class DemoExecutor:
    """PaperTrader `on_execute` hook: the shadow decision first, then the same order on demo."""

    def __init__(self, shadow: ShadowExecutor, trader: DemoTrader, db: TradeDB, limits: DemoLimits = DemoLimits(),
                 clock: Callable[[], float] = time.time):
        self.shadow, self.trader, self.db, self.limits, self.clock = shadow, trader, db, limits, clock
        self.errors_in_row = 0
        self.halted: str | None = None
        self.counts: dict[str, int] = {}

    def sent_today(self) -> int:
        day = datetime.fromtimestamp(self.clock(), timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        return self.db.demo_orders_sent_since(day.timestamp())

    def on_execute(self, sig, book_after) -> dict:
        row = self.shadow.on_execute(sig, book_after)
        if row.get("status") != "would_send":
            return row
        body = json.loads(row["payload"])
        body["client_order_id"] = f"demo-{row['run_id']}-{row['order_id'][:12]}"
        rec = {"demo_id": uuid.uuid4().hex, "shadow_order_id": row["order_id"], "run_id": row["run_id"],
               "created_ts": self.clock(), "ticker": body["ticker"], "client_order_id": body["client_order_id"],
               "price": float(body["price"]), "count": float(body["count"]), "request": json.dumps(body)}
        reason = self._blocked()
        if reason:
            rec.update(status="stopped", error=reason)
            return self._save(rec, row)
        t0 = time.perf_counter()
        http, data = self.trader.create_order(body)
        rec["latency_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        rec["http_status"] = http
        rec["response"] = json.dumps(data)[:2000]
        if http == 201:
            self.errors_in_row = 0
            rec.update(status="accepted", order_id=data.get("order_id"),
                       fill_count=_num(data.get("fill_count")), remaining_count=_num(data.get("remaining_count")),
                       avg_fill_price=_num(data.get("average_fill_price")), avg_fee=_num(data.get("average_fee_paid")))
        else:
            self.errors_in_row += 1
            err = data.get("error")
            rec.update(status="error", error=json.dumps(err)[:500] if not isinstance(err, str) else err[:500])
            if self.errors_in_row >= self.limits.max_consecutive_errors:
                self.halted = f"{self.errors_in_row} failed sends in a row (last: HTTP {http})"
                log.error("demo sending halted: %s", self.halted)
        return self._save(rec, row)

    def _blocked(self) -> str | None:
        if self.halted:
            return f"halted: {self.halted}"
        if os.path.exists(self.limits.stop_file):
            return f"stop file {self.limits.stop_file}"
        if self.sent_today() >= self.limits.max_orders_per_day:
            return f"daily cap {self.limits.max_orders_per_day}"
        return None

    def _save(self, rec: dict, shadow_row: dict) -> dict:
        self.db.insert_demo_order(rec)
        self.counts[rec["status"]] = self.counts.get(rec["status"], 0) + 1
        return {**shadow_row, "demo": rec}


def _num(x) -> float | None:
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def reconcile(db: TradeDB, trader: DemoTrader, since_ts: float | None = None) -> dict:
    """Demo fills vs demo_orders: per order, contracts the exchange says filled vs what the create response said.
    Also finds fills for orders logged as `error` (a lost response whose order did go through)."""
    orders = db.demo_orders_df()
    if since_ts is not None:
        orders = orders[orders.created_ts >= since_ts]
    start = int(orders.created_ts.min()) - 60 if len(orders) else None
    fills = trader.fills(min_ts=start)
    by_order: dict[str, float] = {}
    for f in fills:
        n = _num(f.get("count_fp")) or 0.0
        by_order[f["order_id"]] = by_order.get(f["order_id"], 0.0) + n
    known = set(orders.order_id.dropna())
    mismatched = []
    for r in orders[orders.status == "accepted"].itertuples():
        got = by_order.get(r.order_id, 0.0)
        if abs(got - (r.fill_count or 0.0)) > 1e-6:
            mismatched.append({"order_id": r.order_id, "ticker": r.ticker, "response_fill": r.fill_count, "fills": got})
    unknown = {oid: n for oid, n in by_order.items() if oid not in known}
    return {"orders": len(orders), "accepted": int((orders.status == "accepted").sum()),
            "errors": int((orders.status == "error").sum()), "stopped": int((orders.status == "stopped").sum()),
            "fills_on_exchange": len(fills), "contracts_filled": sum(by_order.values()),
            "mismatched": mismatched, "fills_for_unlogged_orders": unknown}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["check", "smoke", "reconcile"])
    p.add_argument("ticker", nargs="?")
    p.add_argument("--db", default="lag_trades.db")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    trader = DemoTrader(demo_auth_from_env())
    if args.cmd == "check":
        print(f"demo exchange: signed request OK, balance ${trader.balance():,.2f} (fake money)")
        return 0
    if args.cmd == "smoke":
        if not args.ticker:
            p.error("smoke needs a demo market ticker")
        body = {"ticker": args.ticker, "client_order_id": f"demo-smoke-{uuid.uuid4().hex[:12]}", "side": "bid",
                "count": "1.00", "price": "0.0100", "time_in_force": "immediate_or_cancel",
                "self_trade_prevention_type": "taker_at_cross", "post_only": False, "cancel_order_on_pause": True,
                "reduce_only": False}
        http, data = trader.create_order(body)
        print(f"HTTP {http}: {json.dumps(data)}")
        return 0 if http == 201 else 1
    with TradeDB(args.db) as db:
        print(json.dumps(reconcile(db, trader), indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
