"""Exchange executor: sends the lag bot's shadow orders to Kalshi's DEMO exchange (fake money) or, for the tiny
real-money stage, to production.

This is the only module in the repo that may place orders. `DemoTrader` can only reach Kalshi's demo hosts
(`DEMO_HOSTS`); `LiveTrader` only production (`PROD_HOSTS`), and only when constructed with `real_money=True`, which
`lagtrader.py --real-money` alone passes. The user decided on Nov 16 2026 to start a tiny real-money stage
($150 account, CLAUDE.md "Rules"); `LiveLimits` holds its hard caps. Demo credentials:

    KALSHI_DEMO_API_KEY            the demo API key id (created at https://demo.kalshi.co, separate from production)
    KALSHI_DEMO_PRIVATE_KEY_PATH   its PEM file (or KALSHI_DEMO_PRIVATE_KEY with the PEM text)

    python executor.py check                       # signed read: demo balance (no order)
    python executor.py smoke TICKER                # one 1-contract IOC bid at $0.01 on demo (won't fill): order path
    python executor.py reconcile [--db lag_trades.db]   # demo fills vs what demo_orders recorded
    python lagtrader.py --shadow --demo ...        # the bot: every shadow "would_send" is also sent to demo

Real money (production; credentials KALSHI_LIVE_API_KEY + KALSHI_LIVE_PRIVATE_KEY_PATH, installed by the user):

    python executor.py check --real-money          # signed read: real balance (no order)
    python executor.py reconcile --real-money      # real fills vs live_orders
    python executor.py pmus-check                  # Polymarket US: signed reads (balance, positions), no order
    python executor.py pmus-reconcile --db pmus.db # Polymarket US: logged live positions vs the exchange (reads only)
    python lagtrader.py --shadow --real-money ...  # every shadow "would_send" goes to production, within LiveLimits

How it decides: `ShadowExecutor` (shadow.py) makes every decision with the live limits. For each `would_send` this
sends the same Create Order (V2) body (IOC bid, `client_order_id` "demo-..."), and logs the HTTP status, order id,
fill_count / remaining_count, average price and fee, and latency in `demo_orders`.

Safety, on top of the shadow limits:
  * stop file: if `stop_file` exists, nothing is sent (logged as `stopped`); `touch` it to halt at once.
  * daily cap: at most `max_orders_per_day` sends per UTC day.
  * error breaker: `max_consecutive_errors` failed sends in a row halt sending for the session. A definite rejection
    of one market (`MARKET_REJECTIONS`, e.g. 409 `trading_is_paused`: nothing was placed) doesn't count; that market
    gets no orders for `market_pause_s` instead (logged as `stopped`).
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

import engine
from database import TradeDB
from kalshi_client import KalshiAuth, KalshiAuthError, KalshiRestClient, result_payout
from shadow import ShadowExecutor

log = logging.getLogger(__name__)

# ---- Polymarket US (CFTC DCM): real-money client for pmus_trader.py --real-money ---------------------------------------
# Checked against docs.polymarket.us Nov 27 2026. Authenticated API https://api.polymarket.us; every request carries
# X-PM-Access-Key (key id), X-PM-Timestamp (ms, within 30s of server time) and X-PM-Signature = base64(Ed25519 signature
# of timestamp + METHOD + path), the secret key being base64 whose first 32 bytes are the Ed25519 seed. Orders: POST
# /v2/orders {marketSlug, side BID|ASK on the YES (long) book, price {value, currency}, quantity, time_in_force}; 200 =
# accepted, with `executions` (fills, then the IOC's expiry) gathered for up to 5s; 400 = invalid or exchange rejection;
# 503 with reason ORDER_OUTCOME_UNKNOWN = reconcile by id before anything else. Buying the second team is an ASK (sell
# YES), fully collateralized: it costs 1 - price a contract, the same as buying. One side per market at a time: buying
# the other side nets the position down. There is no test exchange.
PMUS_BASE = "https://api.polymarket.us"
PMUS_HOSTS = frozenset({"api.polymarket.us"})
PMUS_ORDER_PATH = "/v2/orders"

DEMO_BASE = "https://external-api.demo.kalshi.co/trade-api/v2"
DEMO_HOSTS = frozenset({"external-api.demo.kalshi.co", "demo-api.kalshi.co"})
PROD_BASE = "https://api.elections.kalshi.com/trade-api/v2"
PROD_HOSTS = frozenset({"api.elections.kalshi.com"})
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


def live_auth_from_env() -> KalshiAuth:
    """Production credentials for the real-money stage. Deliberately separate names from KALSHI_API_KEY (read-only
    market data elsewhere in the repo), so a read key in the environment never becomes an order key by accident."""
    key_id = os.environ.get("KALSHI_LIVE_API_KEY", "")
    path = os.environ.get("KALSHI_LIVE_PRIVATE_KEY_PATH", "")
    pem = os.environ.get("KALSHI_LIVE_PRIVATE_KEY", "")
    if not key_id or not (path or pem):
        raise KalshiAuthError("set KALSHI_LIVE_API_KEY and KALSHI_LIVE_PRIVATE_KEY_PATH (production key from kalshi.com)")
    return KalshiAuth.from_pem(key_id, Path(path).expanduser().read_bytes() if path else pem)


def require_live(base_url: str) -> str:
    host = urlparse(base_url).hostname or ""
    if urlparse(base_url).scheme != "https" or host not in PROD_HOSTS:
        raise NotDemoError(f"refusing {base_url!r}: real-money orders go only to {sorted(PROD_HOSTS)}")
    return base_url.rstrip("/")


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
        self._setup(auth, session, timeout)

    def _setup(self, auth: KalshiAuth, session: requests.Session | None, timeout: float) -> None:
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


class LiveTrader(DemoTrader):
    """The same calls against PRODUCTION (real money). Needs `real_money=True` spelled out by the caller."""

    def __init__(self, auth: KalshiAuth, *, real_money: bool, session: requests.Session | None = None,
                 timeout: float = 5.0):
        if real_money is not True:
            raise NotDemoError("LiveTrader sends real-money orders: construct it with real_money=True")
        self.base_url = require_live(PROD_BASE)
        self._setup(auth, session, timeout)


def require_pmus(base_url: str) -> str:
    host = urlparse(base_url).hostname or ""
    if urlparse(base_url).scheme != "https" or host not in PMUS_HOSTS:
        raise NotDemoError(f"refusing {base_url!r}: Polymarket US orders go only to {sorted(PMUS_HOSTS)}")
    return base_url.rstrip("/")


class PmusAuth:
    """Polymarket US request signing (Ed25519). The secret never leaves this object."""

    def __init__(self, key_id: str, secret_b64: str):
        from cryptography.hazmat.primitives.asymmetric import ed25519
        import base64
        if not key_id or not secret_b64:
            raise KalshiAuthError("Polymarket US key id and secret are both required")
        self.key_id = key_id
        self._key = ed25519.Ed25519PrivateKey.from_private_bytes(base64.b64decode(secret_b64.strip())[:32])
        self._b64 = base64.b64encode

    def headers(self, method: str, path: str, now_ms: int | None = None) -> dict[str, str]:
        ts = str(int(time.time() * 1000) if now_ms is None else now_ms)
        sig = self._b64(self._key.sign(f"{ts}{method.upper()}{path}".encode())).decode()
        return {"X-PM-Access-Key": self.key_id, "X-PM-Timestamp": ts, "X-PM-Signature": sig}


def pmus_auth_from_env() -> PmusAuth:
    """Real-money Polymarket US credentials (key id + secret from polymarket.us/developer), installed by the user."""
    key_id = os.environ.get("PMUS_LIVE_KEY_ID", "")
    path = os.environ.get("PMUS_LIVE_SECRET_PATH", "")
    secret = os.environ.get("PMUS_LIVE_SECRET", "")
    if not key_id or not (path or secret):
        raise KalshiAuthError("set PMUS_LIVE_KEY_ID and PMUS_LIVE_SECRET_PATH (Polymarket US API key from polymarket.us/developer)")
    return PmusAuth(key_id, Path(path).expanduser().read_text() if path else secret)


class PmusTrader:
    """Signed Polymarket US calls: one order write (an IOC limit order) and reads (balances, positions, one order).
    REAL MONEY: needs `real_money=True` spelled out by the caller."""

    def __init__(self, auth: PmusAuth, *, real_money: bool, session: requests.Session | None = None, timeout: float = 6.0):
        if real_money is not True:
            raise NotDemoError("PmusTrader sends real-money orders: construct it with real_money=True")
        self.base_url = require_pmus(PMUS_BASE)
        self.auth, self.timeout = auth, timeout
        self.session = session or requests.Session()

    def _read(self, path: str, **params: Any) -> Any:
        r = self.session.get(self.base_url + path, params=params or None, headers=self.auth.headers("GET", path), timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def create_order(self, body: dict, idempotency_key: str) -> tuple[int | None, dict]:
        """POST one order. Returns (HTTP status or None on a transport error, parsed body or {"error": ...}). Never
        retried here: a lost response doesn't mean a lost order (the Idempotency-Key only helps a deliberate resend)."""
        headers = {**self.auth.headers("POST", PMUS_ORDER_PATH), "Content-Type": "application/json", "Idempotency-Key": idempotency_key}
        try:
            resp = self.session.post(self.base_url + PMUS_ORDER_PATH, data=json.dumps(body), headers=headers, timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            return None, {"error": f"{type(exc).__name__}: {exc}"}
        try:
            data = resp.json()
        except ValueError:
            data = {"error": (resp.text or "")[:500]}
        return resp.status_code, data if isinstance(data, dict) else {"error": str(data)[:500]}

    # -- resting orders (the maker pilot, mm_live.py; docs.polymarket.us checked Dec 10 2026) -------------------------
    def _write(self, path: str, body: dict, idempotency_key: str | None = None) -> tuple[int | None, dict]:
        """One signed POST. Same contract as create_order: (HTTP status or None on a transport error, parsed body),
        never retried."""
        headers = {**self.auth.headers("POST", path), "Content-Type": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        try:
            resp = self.session.post(self.base_url + path, data=json.dumps(body), headers=headers, timeout=self.timeout)
        except (requests.ConnectionError, requests.Timeout) as exc:
            return None, {"error": f"{type(exc).__name__}: {exc}"}
        try:
            data = resp.json() if resp.content else {}
        except ValueError:
            data = {"error": (resp.text or "")[:500]}
        return resp.status_code, data if isinstance(data, dict) else {"error": str(data)[:500]}

    def modify_order(self, order_id: str, body: dict) -> tuple[int | None, dict]:
        """POST /v2/order/{id}/modify: new price / total quantity (filled shares included); the side can't change. The
        answer is an acknowledgement: the order stream or a lookup confirms the final state."""
        return self._write(f"/v2/order/{order_id}/modify", body)

    def cancel_order(self, order_id: str, slug: str) -> tuple[int | None, dict]:
        """POST /v1/order/{id}/cancel (empty body on success)."""
        return self._write(f"/v1/order/{order_id}/cancel", {"marketSlug": slug})

    def cancel_open(self, slugs: list[str] | tuple[str, ...]) -> tuple[int | None, dict]:
        """POST /v1/orders/open/cancel for these markets only. An empty list would cancel EVERY open order on the account
        (the account holder's own included), so it is refused here."""
        slugs = [s for s in slugs if s]
        if not slugs:
            raise ValueError("cancel_open needs at least one market slug (an empty list cancels every open order)")
        return self._write("/v1/orders/open/cancel", {"slugs": slugs})

    def open_orders(self, slugs: list[str] | tuple[str, ...]) -> list[dict]:
        """GET /v2/orders/open for these markets (a read)."""
        return self._read("/v2/orders/open", slugs=list(slugs)).get("orders") or []

    def balance(self) -> dict:
        b = (self._read("/v1/account/balances").get("balances") or [{}])[0]
        return {k: b.get(k) for k in ("currentBalance", "buyingPower", "openOrders", "unsettledFunds", "currency")}

    def positions(self) -> dict[str, dict]:
        out, cursor = {}, None
        while True:
            d = self._read("/v1/portfolio/positions", limit=100, **({"cursor": cursor} if cursor else {}))
            out.update(d.get("positions") or {})
            cursor = d.get("nextCursor")
            if d.get("eof", True) or not cursor:
                return out

    def order(self, order_id: str) -> dict:
        """One order by exchange id. Note the path: /v2/order/{id}, singular (docs.polymarket.us, checked Nov 28 2026)."""
        return self._read(f"/v2/order/{order_id}").get("order") or {}

    def activities(self, types: tuple[str, ...] = ("ACTIVITY_TYPE_TRADE",), max_pages: int = 20) -> list[dict]:
        """Newest first. Trade rows carry no order id, side or commission (docs), so reconcile works on positions."""
        out, cursor = [], None
        for _ in range(max_pages):
            d = self._read("/v1/portfolio/activities", limit=100, types=list(types), **({"cursor": cursor} if cursor else {}))
            out += d.get("activities") or []
            cursor = d.get("nextCursor")
            if d.get("eof", True) or not cursor:
                break
        return out


def pmus_fills(data: dict) -> dict:
    """Sum an order response's fills: shares, average YES price and commission (dollars)."""
    n = px = fee = 0.0
    for e in data.get("executions") or []:
        if e.get("type") in ("EXECUTION_TYPE_FILL", "EXECUTION_TYPE_PARTIAL_FILL"):
            q = float(e.get("lastShares") or 0)
            n += q
            px += q * float((e.get("lastPx") or {}).get("value") or 0)
            fee += float((e.get("commissionNotionalCollected") or {}).get("value") or 0)
    return {"filled": n, "yes_px": px / n if n else None, "fee": fee}


# Market slugs the trader can trade (Polymarket US esports match winners: aec-cs2-..., aec-dota2-..., aec-lol-...,
# aec-valorant-...). Positions in any other market are the account holder's own and are listed, not reconciled.
PMUS_BOT_PREFIXES = ("aec-cs2-", "aec-dota2-", "aec-lol-", "aec-valorant-")
PMUS_FINAL_STATES = frozenset({"ORDER_STATE_FILLED", "ORDER_STATE_CANCELED", "ORDER_STATE_REJECTED", "ORDER_STATE_EXPIRED"})


def pmus_order_fill(order: dict) -> dict | None:
    """Fill of a looked-up order ({filled, yes_px, fee}), or None while it isn't final. IOC orders end FILLED, or
    CANCELED / EXPIRED with whatever part filled (cumQuantity)."""
    if order.get("state") not in PMUS_FINAL_STATES:
        return None
    n = float(order.get("cumQuantity") or 0)
    px = float((order.get("avgPx") or {}).get("value") or 0)
    fee = float((order.get("commissionNotionalTotalCollected") or {}).get("value") or 0)
    return {"filled": n, "yes_px": px if n else None, "fee": fee, "state": order.get("state")}


def pmus_reconcile(conn: Any, trader: "PmusTrader") -> dict:
    """Compare the trader's live log (pmus_orders, mode 'live') with the exchange. Read-only on both sides.

    Expected net position per market = contracts of live orders filled and not yet settled, long side +, short side -.
    Exchange = netPositionDecimal from /v1/portfolio/positions (expired positions skipped). Orders whose outcome is
    unknown (status error / pending) are listed, since they can explain a difference."""
    rows = conn.execute("SELECT slug, us_side, fill_qty, status, order_id, id FROM pmus_orders WHERE mode = 'live' AND "
                        "((status = 'filled' AND settled_ts IS NULL) OR status IN ('error', 'pending'))").fetchall()
    want: dict[str, float] = {}
    unknown = []
    for slug, us, q, st, oid, rid in rows:
        if st == "filled":
            want[slug] = want.get(slug, 0.0) + (q or 0) * (1 if us == 0 else -1)
        else:
            unknown.append({"id": rid, "slug": slug, "status": st, "order_id": oid})
    have = {slug: float(p.get("netPositionDecimal") or p.get("netPosition") or 0)
            for slug, p in trader.positions().items() if not p.get("expired")}
    traded = {r[0] for r in conn.execute("SELECT DISTINCT slug FROM pmus_orders WHERE mode = 'live' AND slug IS NOT NULL")}
    ours = lambda s: s in want or s in traded or s.startswith(PMUS_BOT_PREFIXES)
    diff = [{"slug": s, "logged": round(want.get(s, 0.0), 4), "exchange": round(have.get(s, 0.0), 4)}
            for s in sorted(set(want) | set(have)) if ours(s) and abs(want.get(s, 0.0) - have.get(s, 0.0)) > 1e-6]
    other = {s: q for s, q in sorted(have.items()) if not ours(s) and abs(q) > 1e-6}
    return {"live_orders_open": len(rows) - len(unknown), "markets_logged": len(want), "markets_on_exchange": len(have),
            "mismatched": diff, "unknown_outcome_orders": unknown, "other_positions": other, "balance": trader.balance()}


# Kalshi error codes that reject one market, not our orders or connection: nothing was placed. Kalshi pauses markets
# briefly during matches (3 such 409s on Nov 19 2026 tripped the live breaker for half a day).
MARKET_REJECTIONS = frozenset({"trading_is_paused", "market_inactive", "market_closed"})


def _error_code(data: dict) -> str | None:
    err = data.get("error") if isinstance(data, dict) else None
    return err.get("code") if isinstance(err, dict) else None


@dataclass(frozen=True)
class DemoLimits:
    max_orders_per_day: int = 300
    max_consecutive_errors: int = 5
    market_pause_s: float = 300.0
    stop_file: str = "/var/lib/tradingbot/DEMO_STOP"


class DemoExecutor:
    """PaperTrader `on_execute` hook: the shadow decision first, then the same order on demo."""
    prefix = "demo"

    def __init__(self, shadow: ShadowExecutor, trader: DemoTrader, db: TradeDB, limits: DemoLimits = DemoLimits(),
                 clock: Callable[[], float] = time.time):
        self.shadow, self.trader, self.db, self.limits, self.clock = shadow, trader, db, limits, clock
        self.errors_in_row = 0
        self.halted: str | None = None
        self.counts: dict[str, int] = {}
        self.paused_until: dict[str, float] = {}

    def sent_today(self) -> int:
        day = datetime.fromtimestamp(self.clock(), timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        return self.db.demo_orders_sent_since(day.timestamp())

    def on_execute(self, sig, book_after) -> dict:
        row = self.shadow.on_execute(sig, book_after)
        if row.get("status") != "would_send":
            return row
        body = json.loads(row["payload"])
        body["client_order_id"] = f"{self.prefix}-{row['run_id']}-{row['order_id'][:12]}"
        rec = {"demo_id": uuid.uuid4().hex, "shadow_order_id": row["order_id"], "run_id": row["run_id"],
               "created_ts": self.clock(), "ticker": body["ticker"], "client_order_id": body["client_order_id"],
               "price": float(body["price"]), "count": float(body["count"]), "request": json.dumps(body)}
        reason = self._blocked(body, row)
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
            rec["event_id"] = row.get("event_id")
            rec.update(fill_cost(rec))
        else:
            err = data.get("error")
            rec.update(status="error", error=json.dumps(err)[:500] if not isinstance(err, str) else err[:500])
            code = _error_code(data)
            if http is not None and 400 <= http < 500 and code in MARKET_REJECTIONS:
                self.paused_until[body["ticker"]] = self.clock() + self.limits.market_pause_s
                log.warning("%s: %s rejected (%s); no orders there for %.0fs", self.prefix, body["ticker"], code,
                            self.limits.market_pause_s)
            else:
                self.errors_in_row += 1
                if self.errors_in_row >= self.limits.max_consecutive_errors:
                    self.halted = f"{self.errors_in_row} failed sends in a row (last: HTTP {http})"
                    log.error("%s sending halted: %s", self.prefix, self.halted)
        return self._save(rec, row)

    def _blocked(self, body: dict, row: dict) -> str | None:
        if self.halted:
            return f"halted: {self.halted}"
        if os.path.exists(self.limits.stop_file):
            return f"stop file {self.limits.stop_file}"
        if self.paused_until.get(body.get("ticker"), 0.0) > self.clock():
            return "market paused"
        if self.sent_today() >= self.limits.max_orders_per_day:
            return f"daily cap {self.limits.max_orders_per_day}"
        return None

    def _save(self, rec: dict, shadow_row: dict) -> dict:
        self.db.insert_demo_order(rec)
        self.counts[rec["status"]] = self.counts.get(rec["status"], 0) + 1
        return {**shadow_row, "demo": rec}


def fill_cost(rec: dict) -> dict:
    """Dollars paid for an accepted IOC: contracts x average price, plus the fee (Kalshi's `average_fee_paid` is per
    contract; without it, the fee formula at the average price). `reconcile` checks it against the fills' fee_cost."""
    n, px = rec.get("fill_count") or 0.0, rec.get("avg_fill_price") or rec.get("price") or 0.0
    if n <= 0:
        return {"fee": 0.0, "cost": 0.0}
    fee = n * rec["avg_fee"] if rec.get("avg_fee") is not None else engine.kalshi_taker_fee(px, int(round(n)))
    return {"fee": round(fee, 4), "cost": round(n * px + fee, 4)}


@dataclass(frozen=True)
class LiveLimits:
    """Hard caps for the tiny real-money stage, checked on real fills on top of every shadow limit."""
    max_order_usd: float = 5.25        # price x count + fee of the order as sent (shadow sizes to $5)
    max_match_usd: float = 20.0        # real cost open on one match, both teams
    max_open_usd: float = 100.0        # real cost not yet settled (+ the worst case of orders whose fate is unknown)
    max_daily_loss: float = 20.0       # settled real P&L since 00:00 UTC; at or below -this, no orders until tomorrow
    max_total_loss: float = 0.0        # settled real P&L since the stage began; at or below -this, stop for good. $50 until
                                       # Nov 26 2026, when the user set the floor at the $159.98 starting balance (P&L back to $0)
    max_price: float = 0.97
    max_orders_per_day: int = 200       # 100 until Nov 23 2026; raised by the user once it bound every day
    max_consecutive_errors: int = 3
    market_pause_s: float = 300.0
    stop_file: str = "/var/lib/tradingbot/LIVE_STOP"


class LiveExecutor(DemoExecutor):
    """Real money. Same hook as DemoExecutor (the shadow decides), logged in `live_orders`, with LiveLimits checked
    against the real fills before every send."""
    prefix = "live"

    def __init__(self, shadow: ShadowExecutor, trader: LiveTrader, db: TradeDB, limits: LiveLimits = LiveLimits(),
                 clock: Callable[[], float] = time.time):
        if not isinstance(trader, LiveTrader):
            raise TypeError("LiveExecutor needs a LiveTrader")
        super().__init__(shadow, trader, db, limits, clock)

    def sent_today(self) -> int:
        return self.db.live_orders_sent_since(self._day_start())

    def _day_start(self) -> float:
        return datetime.fromtimestamp(self.clock(), timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0).timestamp()

    def _blocked(self, body: dict, row: dict) -> str | None:
        reason = super()._blocked(body, row)
        if reason:
            return reason
        L = self.limits
        total = self.db.live_settled_pnl()
        if total <= -L.max_total_loss and self.db.live_settled_count():   # a fresh account at exactly $0 hasn't fallen to it
            self.halted = f"settled P&L ${total:+.2f} reached the ${-L.max_total_loss:+.0f} floor (starting balance less ${L.max_total_loss:.0f})"
            return f"halted: {self.halted}"
        day = self.db.live_settled_pnl(since_ts=self._day_start())
        if day <= -L.max_daily_loss:
            return f"daily loss ${-day:.2f}"
        try:
            price, count = float(body["price"]), float(body["count"])
        except (KeyError, TypeError, ValueError):
            return "bad order body"
        if body.get("side") != "bid" or body.get("time_in_force") != "immediate_or_cancel" or body.get("reduce_only"):
            return "not an IOC buy"
        if not (0.01 <= price <= L.max_price) or count < 1 or count != int(count):
            return f"price {price} / count {count} out of range"
        worst = count * price + engine.fee_per_contract(price) * count + 0.01
        if worst > L.max_order_usd:
            return f"order ${worst:.2f} > ${L.max_order_usd:.2f}"
        open_usd, by_event = self.db.live_open_cost(since_ts=self.clock() - 86400)
        if open_usd + worst > L.max_open_usd:
            return f"open ${open_usd:.2f} + ${worst:.2f} > ${L.max_open_usd:.0f}"
        ev = by_event.get(row.get("event_id"), 0.0)
        if ev + worst > L.max_match_usd:
            return f"match ${ev:.2f} + ${worst:.2f} > ${L.max_match_usd:.0f}"
        return None

    def _save(self, rec: dict, shadow_row: dict) -> dict:
        rec = {"live_id": rec.pop("demo_id"), "event_id": shadow_row.get("event_id"), **rec}
        self.db.insert_live_order(rec)
        self.counts[rec["status"]] = self.counts.get(rec["status"], 0) + 1
        return {**shadow_row, "live": rec}


def settle_live_orders(db: TradeDB, results: dict[str, str | None],
                       now: Callable[[], float] = time.time) -> tuple[int, float]:
    """Settle filled real-money orders whose market has a result (yes / no / "scalar:<value>" for a voided market,
    paid at that value a contract). Returns (settled, P&L)."""
    n, pnl = 0, 0.0
    for r in db.live_unsettled():
        res = results.get(r["ticker"])
        pay = result_payout(res)
        if pay is None:
            continue
        p = r["fill_count"] * pay - (r["cost"] or 0.0)
        db.settle_live_order(r["live_id"], res, round(p, 4), now())
        n, pnl = n + 1, pnl + p
    return n, round(pnl, 2)


def _num(x) -> float | None:
    try:
        return None if x is None else float(x)
    except (TypeError, ValueError):
        return None


def reconcile(db: TradeDB, trader: DemoTrader, since_ts: float | None = None, real_money: bool = False) -> dict:
    """Exchange fills vs the order log (demo_orders, or live_orders with real_money): per order, contracts the
    exchange says filled vs what the create response said. Also finds fills for orders logged as `error` (a lost
    response whose order did go through)."""
    orders = db.live_orders_df() if real_money else db.demo_orders_df()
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
    p.add_argument("cmd", choices=["check", "smoke", "reconcile", "pmus-check", "pmus-reconcile"])
    p.add_argument("ticker", nargs="?")
    p.add_argument("--db", default="lag_trades.db")
    p.add_argument("--real-money", action="store_true", help="production account (check / reconcile only)")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.cmd == "pmus-check":                    # signed reads only, no order
        t = PmusTrader(pmus_auth_from_env(), real_money=True)
        print(f"POLYMARKET US: signed request OK, balance {t.balance()} (real money), {len(t.positions())} positions")
        return 0
    if args.cmd == "pmus-reconcile":                # signed reads only, no order
        import sqlite3
        t = PmusTrader(pmus_auth_from_env(), real_money=True)
        conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
        r = pmus_reconcile(conn, t)
        print(json.dumps(r, indent=2, default=str))
        return 1 if r["mismatched"] else 0
    if args.real_money:
        if args.cmd == "smoke":
            p.error("no smoke orders with real money")
        trader = LiveTrader(live_auth_from_env(), real_money=True)
        if args.cmd == "check":
            print(f"PRODUCTION: signed request OK, balance ${trader.balance():,.2f} (real money)")
            return 0
        with TradeDB(args.db) as db:
            print(json.dumps(reconcile(db, trader, real_money=True), indent=2, default=str))
        return 0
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
