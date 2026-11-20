"""Kalshi market data: the KalshiClient interface, a mock, and live read-only clients.

Kalshi's orderbook returns only *bids* for each side. Buying YES means hitting
a resting NO bid, so YES asks are derived as 1 - no_bid. All prices leave this
module in dollars as engine.BookLevel.

Live access:
  * KalshiRestClient handles REST discovery (series -> events -> markets),
    order books, and the read-only portfolio (balance, positions). Market data
    works without credentials. Portfolio calls need KalshiAuth.
  * OrderbookStream maintains local books from the WebSocket orderbook_delta
    channel (snapshot + deltas, with a sequence-gap check).
  * KalshiAuth signs requests with RSA-PSS/SHA-256 over
    timestamp_ms + METHOD + path, the scheme Kalshi documents for API keys.

There is deliberately no order-placement code here.

Check the live esports series and ticker formats:
    python kalshi_client.py --discover
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import math
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, Sequence
from urllib.parse import urlparse

import numpy as np
import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa
from pydantic import BaseModel, ConfigDict

from engine import BookLevel
from games import KALSHI_SERIES_GAMES, detect_game
from mock_world import MockWorld, sigmoid

KALSHI_API_BASE = "https://api.elections.kalshi.com/trade-api/v2"
KALSHI_WS_URL = "wss://api.elections.kalshi.com/trade-api/ws/v2"


# --------------------------------------------------------------------------
# Data shapes
# --------------------------------------------------------------------------

class KalshiMarket(BaseModel):
    """A YES/NO market. event_id/outcome_index link it to a sharp market when known."""
    model_config = ConfigDict(frozen=True)

    ticker: str
    title: str = ""
    event_ticker: str = ""
    event_id: str | None = None
    outcome_index: int | None = None


class OrderBook(BaseModel):
    model_config = ConfigDict(frozen=True)

    ticker: str
    yes_asks: tuple[BookLevel, ...]   # ascending price
    yes_bids: tuple[BookLevel, ...]   # descending price
    timestamp: datetime

    @property
    def best_ask(self) -> float | None:
        return self.yes_asks[0].price if self.yes_asks else None

    @property
    def best_bid(self) -> float | None:
        return self.yes_bids[0].price if self.yes_bids else None

    @property
    def ask_depth_contracts(self) -> int:
        return sum(lvl.size for lvl in self.yes_asks)

    @property
    def ask_depth_dollars(self) -> float:
        return round(sum(lvl.price * lvl.size for lvl in self.yes_asks), 2)


@dataclass(frozen=True)
class KalshiOutcome:
    ticker: str
    label: str   # the side's name, e.g. Kalshi's yes_sub_title


@dataclass(frozen=True)
class KalshiEvent:
    event_ticker: str
    title: str
    outcomes: tuple[KalshiOutcome, ...]
    start_time: datetime | None = None
    game: str | None = None
    series_ticker: str = ""

    @property
    def resolved_game(self) -> str | None:
        return self.game or detect_game(self.series_ticker, self.event_ticker, self.title)


@dataclass(frozen=True)
class KalshiSeries:
    ticker: str
    title: str
    category: str = ""
    tags: tuple[str, ...] = ()

    @property
    def game(self) -> str | None:
        return detect_game(self.ticker, self.title)

    @property
    def is_esports(self) -> bool:
        # Kalshi tags esports series "Esports" (category is "Sports"). Ticker
        # substrings are not used: they produced false positives.
        return any("esport" in t.lower() for t in (self.category, *self.tags))

    @property
    def is_match_winner(self) -> bool:
        return self.ticker in KALSHI_SERIES_GAMES


@dataclass(frozen=True)
class Position:
    ticker: str
    contracts: int            # signed: + YES, - NO
    exposure_dollars: float


class KalshiClient(Protocol):
    def list_markets(self) -> list[KalshiMarket]: ...
    def get_orderbook(self, ticker: str) -> OrderBook: ...


# --------------------------------------------------------------------------
# Parsing (shared by the REST client, the stream and tests)
# --------------------------------------------------------------------------

def _qty(value: Any) -> int:
    """Contracts as an int. Live sizes are fractional strings ("994.10"); floor them (conservative)."""
    return int(float(value))


def _side_levels(ob: dict[str, Any], side: str) -> list[tuple[float, int]]:
    """[(price_dollars, qty)] for one side, whether it's quoted in cents or dollars.

    Live responses (Nov 2026) carry only `<side>_dollars`: [["0.4500", "994.10"], ...].
    Legacy cent arrays are still accepted.
    """
    dollars = ob.get(f"{side}_dollars")
    if dollars:
        return [(float(p), _qty(q)) for p, q in dollars if _qty(q) > 0]
    return [(int(c) / 100, _qty(q)) for c, q in (ob.get(side) or []) if _qty(q) > 0]


def _asks_from_no(levels: Iterable[tuple[float, int]]) -> list[BookLevel]:
    return sorted((BookLevel(round(1.0 - p, 4), q) for p, q in levels), key=lambda lvl: lvl.price)


def _bids_from_yes(levels: Iterable[tuple[float, int]]) -> list[BookLevel]:
    return sorted((BookLevel(round(p, 4), q) for p, q in levels), key=lambda lvl: -lvl.price)


def yes_asks_from_no_bids(no_bids: list[list[int]] | None) -> list[BookLevel]:
    """Convert NO bids [[cents, qty], ...] to YES asks, cheapest first."""
    return _asks_from_no(_side_levels({"no": no_bids}, "no"))


def parse_orderbook(ticker: str, payload: dict[str, Any]) -> OrderBook:
    """Parse GET /markets/{ticker}/orderbook. Empty sides come back as null.

    The live API wraps the book in "orderbook_fp". Older responses used "orderbook".
    """
    ob = payload.get("orderbook_fp") or payload.get("orderbook") or {}
    return OrderBook(
        ticker=ticker,
        yes_asks=tuple(_asks_from_no(_side_levels(ob, "no"))),
        yes_bids=tuple(_bids_from_yes(_side_levels(ob, "yes"))),
        timestamp=datetime.now(timezone.utc),
    )


def _parse_ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def parse_event(event: dict[str, Any]) -> KalshiEvent:
    """Event JSON with nested markets -> KalshiEvent (one outcome per open market).

    The side label is the market's yes_sub_title, which for match markets is the
    team name. start_time is occurrence_datetime when present, otherwise
    expected_expiration_time or close_time (those come later than the match).
    """
    markets = [m for m in event.get("markets") or [] if m.get("status", "active") in ("active", "open", "initialized")]
    times = [t for t in (_parse_ts(m.get("occurrence_datetime") or m.get("expected_expiration_time")
                                   or m.get("close_time")) for m in markets) if t]
    series = event.get("series_ticker", "")
    return KalshiEvent(
        event_ticker=event["event_ticker"],
        title=event.get("title", ""),
        outcomes=tuple(KalshiOutcome(m["ticker"], m.get("yes_sub_title") or m.get("subtitle") or m.get("title", ""))
                       for m in markets),
        start_time=min(times) if times else None,
        game=detect_game(series, event["event_ticker"], event.get("title")),
        series_ticker=series,
    )


# --------------------------------------------------------------------------
# Authentication
# --------------------------------------------------------------------------

class KalshiAuthError(RuntimeError):
    pass


class KalshiAuth:
    """Signs Kalshi requests: base64(signature over timestamp_ms + METHOD + path).

    Two key types (docs.kalshi.com, API keys): Ed25519 (Kalshi's recommended type; signs the text directly, 64-byte
    signature) or 2048-bit RSA (RSA-PSS, SHA-256, MGF1-SHA-256, salt = digest length). Kalshi verifies with the
    algorithm of the registered public key, so the type comes from the parsed key, not the PEM header.
    `path` is the URL path including /trade-api/v2 and excluding the query string.
    """

    def __init__(self, key_id: str, private_key: rsa.RSAPrivateKey | ed25519.Ed25519PrivateKey,
                 clock: Callable[[], float] = time.time):
        self.key_id = key_id
        self.private_key = private_key
        self.clock = clock

    @classmethod
    def from_pem(cls, key_id: str, pem: bytes | str, **kwargs: Any) -> KalshiAuth:
        key = serialization.load_pem_private_key(pem.encode() if isinstance(pem, str) else pem, password=None)
        if not isinstance(key, (rsa.RSAPrivateKey, ed25519.Ed25519PrivateKey)):
            raise KalshiAuthError("Kalshi private key must be Ed25519 or RSA")
        return cls(key_id, key, **kwargs)

    @classmethod
    def from_env(cls, required: bool = False) -> KalshiAuth | None:
        """KALSHI_API_KEY plus KALSHI_PRIVATE_KEY_PATH (a PEM file) or KALSHI_PRIVATE_KEY (PEM text)."""
        key_id = os.environ.get("KALSHI_API_KEY", "")
        path = os.environ.get("KALSHI_PRIVATE_KEY_PATH", "")
        pem = os.environ.get("KALSHI_PRIVATE_KEY", "")
        if not key_id or not (path or pem):
            if required:
                raise KalshiAuthError("set KALSHI_API_KEY and KALSHI_PRIVATE_KEY_PATH (or KALSHI_PRIVATE_KEY)")
            return None
        return cls.from_pem(key_id, Path(path).expanduser().read_bytes() if path else pem)

    def sign(self, timestamp_ms: str, method: str, path: str) -> str:
        message = f"{timestamp_ms}{method.upper()}{path.split('?')[0]}".encode()
        if isinstance(self.private_key, ed25519.Ed25519PrivateKey):
            return base64.b64encode(self.private_key.sign(message)).decode()
        signature = self.private_key.sign(
            message,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
        return base64.b64encode(signature).decode()

    def headers(self, method: str, path: str) -> dict[str, str]:
        ts = str(int(self.clock() * 1000))
        return {
            "KALSHI-ACCESS-KEY": self.key_id,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "KALSHI-ACCESS-SIGNATURE": self.sign(ts, method, path),
        }


# --------------------------------------------------------------------------
# REST client
# --------------------------------------------------------------------------

class KalshiApiError(RuntimeError):
    pass


class KalshiRestClient:
    """Read-only Kalshi REST client: discovery, order books, portfolio.

    `series_tickers` limits discovery to known series. If it is empty,
    `esports_events()` discovers esports series from /series first.
    Requests are signed whenever `auth` is set. Portfolio calls require it.
    """

    RETRY_STATUSES = {429, 500, 502, 503, 504}

    def __init__(
        self,
        series_tickers: list[str] | None = None,
        auth: KalshiAuth | None = None,
        base_url: str = KALSHI_API_BASE,
        session: requests.Session | None = None,
        timeout: float = 10.0,
        max_retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.series_tickers = series_tickers or []
        self.auth = auth
        self.base_url = base_url.rstrip("/")
        self._base_path = urlparse(self.base_url).path
        self.session = session or requests.Session()
        self.timeout = timeout
        self.max_retries = max_retries
        self.sleep = sleep

    @classmethod
    def from_env(cls, **kwargs: Any) -> KalshiRestClient:
        return cls(auth=KalshiAuth.from_env(), **kwargs)

    # -- transport ---------------------------------------------------------

    def _get(self, path: str, auth_required: bool = False, **params: Any) -> dict[str, Any]:
        if auth_required and self.auth is None:
            raise KalshiAuthError(f"{path} needs Kalshi credentials (KalshiAuth)")
        params = {k: v for k, v in params.items() if v is not None}
        for attempt in range(self.max_retries + 1):
            headers = self.auth.headers("GET", self._base_path + path) if self.auth else {}
            try:
                resp = self.session.get(f"{self.base_url}{path}", params=params, headers=headers,
                                        timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt >= self.max_retries:
                    raise KalshiApiError(f"GET {path}: {type(exc).__name__} after {attempt + 1} tries") from exc
                self.sleep(0.5 * 2 ** attempt)
                continue
            status = getattr(resp, "status_code", 200)
            if status in self.RETRY_STATUSES and attempt < self.max_retries:
                retry_after = (getattr(resp, "headers", None) or {}).get("Retry-After")
                self.sleep(float(retry_after) if retry_after else 0.5 * 2 ** attempt)
                continue
            if status in (401, 403):
                raise KalshiAuthError(f"Kalshi rejected credentials for {path} (HTTP {status})")
            resp.raise_for_status()
            return resp.json()
        raise KalshiApiError(f"GET {path} still failing after {self.max_retries} retries")

    def _paginate(self, path: str, key: str, auth_required: bool = False, **params: Any) -> list[dict[str, Any]]:
        items, cursor = [], None
        while True:
            data = self._get(path, auth_required=auth_required, cursor=cursor, **params)
            items.extend(data.get(key) or [])
            cursor = data.get("cursor")
            if not cursor:
                return items

    # -- discovery ---------------------------------------------------------

    def list_series(self, category: str | None = None) -> list[KalshiSeries]:
        data = self._get("/series", category=category)
        return [KalshiSeries(ticker=s["ticker"], title=s.get("title", ""), category=s.get("category", ""),
                             tags=tuple(s.get("tags") or ())) for s in data.get("series") or []]

    def discover_esports_series(self) -> list[KalshiSeries]:
        """Series that look like esports by category, tags, title or ticker."""
        return [s for s in self.list_series() if s.is_esports]

    def list_events(self, series_ticker: str, status: str = "open") -> list[KalshiEvent]:
        raw = self._paginate("/events", "events", series_ticker=series_ticker, status=status,
                             with_nested_markets="true", limit=200)
        return [parse_event(e) for e in raw]

    def esports_events(self) -> list[KalshiEvent]:
        """Open two-way match-winner events, ready for matcher.EventResolver.

        Defaults to the known match-winner series (KALSHI_SERIES_GAMES). Kalshi's
        other esports series include two-way props (spreads, first dragon) whose
        side labels contain team names. Those must never be linked to a moneyline.
        """
        series = self.series_tickers or list(KALSHI_SERIES_GAMES)
        return [e for ticker in series for e in self.list_events(ticker) if len(e.outcomes) == 2]

    def list_markets(self) -> list[KalshiMarket]:
        """Raw markets for the configured series. They are unlinked (event_id is None):
        run them through matcher.EventResolver to get tradable markets."""
        markets = []
        for series in self.series_tickers:
            markets += [KalshiMarket(ticker=m["ticker"], title=m.get("title", ""),
                                     event_ticker=m.get("event_ticker", ""))
                        for m in self._paginate("/markets", "markets", series_ticker=series,
                                                status="open", limit=200)]
        return markets

    # -- market data -------------------------------------------------------

    def get_orderbook(self, ticker: str) -> OrderBook:
        return parse_orderbook(ticker, self._get(f"/markets/{ticker}/orderbook"))

    BATCH_BOOKS = 100  # /markets/orderbooks rejects more tickers than this

    def get_orderbooks(self, tickers: Sequence[str]) -> dict[str, OrderBook]:
        """Many books in one call per 100 tickers. `tickers` must repeat as a query param:
        a comma-joined value is read as one (invalid) ticker."""
        out: dict[str, OrderBook] = {}
        for i in range(0, len(tickers), self.BATCH_BOOKS):
            data = self._get("/markets/orderbooks", tickers=list(tickers[i:i + self.BATCH_BOOKS]))
            for row in data.get("orderbooks") or []:
                out[row["ticker"]] = parse_orderbook(row["ticker"], row)
        return out

    def get_market(self, ticker: str) -> dict[str, Any]:
        """Raw market JSON (status, result, prices). result is "yes"/"no" once settled."""
        return self._get(f"/markets/{ticker}")["market"]

    # -- portfolio (read-only) ---------------------------------------------

    def get_balance(self) -> float:
        """Available cash in dollars (the API returns cents)."""
        data = self._get("/portfolio/balance", auth_required=True)
        if "balance_dollars" in data:
            return float(data["balance_dollars"])
        return data["balance"] / 100

    def get_positions(self) -> list[Position]:
        rows = self._paginate("/portfolio/positions", "market_positions", auth_required=True, limit=200)
        out = []
        for r in rows:
            contracts = int(float(r.get("position_fp", r.get("position", 0))))
            if contracts:
                out.append(Position(ticker=r["ticker"], contracts=contracts,
                                    exposure_dollars=_dollars(r, "market_exposure")))
        return out


PublicKalshiClient = KalshiRestClient  # backward-compatible name


def _dollars(row: dict[str, Any], field_name: str) -> float:
    if f"{field_name}_dollars" in row:
        return float(row[f"{field_name}_dollars"])
    return int(row.get(field_name, 0)) / 100


# --------------------------------------------------------------------------
# WebSocket order books
# --------------------------------------------------------------------------

class SequenceGap(RuntimeError):
    """A WebSocket message was skipped. Local books are stale, so resubscribe."""


@dataclass
class LocalBook:
    ticker: str
    yes: dict[int, int] = field(default_factory=dict)   # price in cents -> qty (bids)
    no: dict[int, int] = field(default_factory=dict)
    updated: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_orderbook(self) -> OrderBook:
        return OrderBook(
            ticker=self.ticker,
            yes_asks=tuple(_asks_from_no((c / 100, q) for c, q in self.no.items() if q > 0)),
            yes_bids=tuple(_bids_from_yes((c / 100, q) for c, q in self.yes.items() if q > 0)),
            timestamp=self.updated,
        )


def _cents(msg: dict[str, Any], key: str) -> int:
    if f"{key}_dollars" in msg:
        return round(float(msg[f"{key}_dollars"]) * 100)
    return int(msg[key])


class OrderbookStream:
    """Local order books fed by Kalshi's orderbook_delta WebSocket channel.

    It implements get_orderbook(), so it can stand in for the REST client's
    market data once `run()` is going in a background task. On SequenceGap,
    `run()` raises: restart it to get fresh snapshots.
    """

    WS_PATH = "/trade-api/ws/v2"

    def __init__(self, tickers: list[str], auth: KalshiAuth | None = None, url: str = KALSHI_WS_URL,
                 connect: Callable[..., Any] | None = None):
        self.tickers = list(tickers)
        self.auth = auth
        self.url = url
        self._connect = connect
        self.books: dict[str, LocalBook] = {}
        self._seq: dict[int, int] = {}

    def subscribe_message(self, msg_id: int = 1) -> dict[str, Any]:
        return {"id": msg_id, "cmd": "subscribe",
                "params": {"channels": ["orderbook_delta"], "market_tickers": self.tickers}}

    def handle(self, raw: str | bytes | dict[str, Any]) -> None:
        data = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        kind, msg = data.get("type"), data.get("msg") or {}
        if kind not in ("orderbook_snapshot", "orderbook_delta"):
            if kind == "error":
                raise KalshiApiError(f"websocket error: {msg}")
            return  # subscribed / ok / heartbeat
        self._check_seq(data)
        ticker = msg["market_ticker"]
        if kind == "orderbook_snapshot":
            book = LocalBook(ticker)
            for side in ("yes", "no"):
                for price, qty in _side_levels(msg, side):
                    getattr(book, side)[round(price * 100)] = qty
            self.books[ticker] = book
            return
        book = self.books.get(ticker)
        if book is None:
            raise SequenceGap(f"delta for {ticker} before its snapshot")
        levels = getattr(book, msg["side"])
        price = _cents(msg, "price")
        qty = levels.get(price, 0) + _qty(msg.get("delta_fp", msg.get("delta")))
        if qty > 0:
            levels[price] = qty
        else:
            levels.pop(price, None)
        book.updated = datetime.now(timezone.utc)

    def _check_seq(self, data: dict[str, Any]) -> None:
        sid, seq = data.get("sid"), data.get("seq")
        if sid is None or seq is None:
            return
        last = self._seq.get(sid)
        if last is not None and seq != last + 1:
            raise SequenceGap(f"sid {sid}: expected seq {last + 1}, got {seq}")
        self._seq[sid] = seq

    def get_orderbook(self, ticker: str) -> OrderBook:
        if ticker not in self.books:
            raise KeyError(f"no snapshot yet for {ticker}")
        return self.books[ticker].to_orderbook()

    async def run(self, stop: asyncio.Event | None = None) -> None:
        connect = self._connect
        if connect is None:
            from websockets.asyncio.client import connect as ws_connect
            connect = ws_connect
        headers = self.auth.headers("GET", self.WS_PATH) if self.auth else {}
        async with connect(self.url, additional_headers=headers) as ws:
            await ws.send(json.dumps(self.subscribe_message()))
            async for raw in ws:
                self.handle(raw)
                if stop is not None and stop.is_set():
                    return


# --------------------------------------------------------------------------
# Mock
# --------------------------------------------------------------------------

class MockKalshiClient:
    """Thin, noisy books centred on MockWorld's lagged Kalshi belief.

    One YES market per outcome, like Kalshi's per-player match markets. A
    fresh book is drawn on every call, so size and spread flicker between
    reads. That is the point of re-checking the book after the latency delay.
    """

    def __init__(
        self,
        world: MockWorld,
        seed: int = 2,
        half_spread_cents: tuple[int, int] = (1, 3),
        levels: tuple[int, int] = (1, 4),
        median_size: float = 40.0,
        empty_book_prob: float = 0.10,
    ):
        self.world = world
        self.half_spread_cents = half_spread_cents
        self.levels = levels
        self.median_size = median_size
        self.empty_book_prob = empty_book_prob
        self._rng = np.random.default_rng(seed)
        self._markets: dict[str, KalshiMarket] = {}
        for ev in world.events.values():
            for i, name in enumerate(ev.outcomes):
                ticker = f"KXMOCK{ev.sport[:3].upper()}-{ev.event_id}-{chr(65 + i)}"
                self._markets[ticker] = KalshiMarket(
                    ticker=ticker,
                    title=f"Will {name} win? ({ev.outcomes[0]} vs {ev.outcomes[1]})",
                    event_ticker=f"KXMOCK{ev.sport[:3].upper()}-{ev.event_id}",
                    event_id=ev.event_id,
                    outcome_index=i,
                )

    def list_markets(self) -> list[KalshiMarket]:
        return list(self._markets.values())

    def get_orderbook(self, ticker: str) -> OrderBook:
        market = self._markets[ticker]  # KeyError on unknown ticker, like a 404
        self.world.advance_to()
        ev = self.world.get(market.event_id)
        mid_cents = 100.0 * sigmoid(ev.kalshi_logits[market.outcome_index])

        half = int(self._rng.integers(self.half_spread_cents[0], self.half_spread_cents[1] + 1))
        ask_c = int(np.clip(math.ceil(mid_cents + half), 2, 99))
        bid_c = int(np.clip(math.floor(mid_cents - half), 1, ask_c - 1))

        return OrderBook(
            ticker=ticker,
            yes_asks=tuple(self._side(ask_c, +1, 99)),
            yes_bids=tuple(self._side(bid_c, -1, 1)),
            timestamp=datetime.now(timezone.utc),
        )

    def _side(self, best_cents: int, direction: int, bound: int) -> list[BookLevel]:
        if self._rng.random() < self.empty_book_prob:
            return []
        n = int(self._rng.integers(self.levels[0], self.levels[1] + 1))
        out, c = [], best_cents
        for _ in range(n):
            if (c - bound) * direction > 0:
                break
            size = max(1, int(self._rng.lognormal(math.log(self.median_size), 0.8)))
            out.append(BookLevel(c / 100, size))
            c += direction * int(self._rng.integers(1, 4))
        return out


# --------------------------------------------------------------------------
# Diagnostic CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None, client: KalshiRestClient | None = None) -> int:
    p = argparse.ArgumentParser(description="Inspect Kalshi esports series, events and ticker formats.")
    p.add_argument("--discover", action="store_true", help="list esports series and sample events (default)")
    p.add_argument("--all-series", action="store_true",
                   help="every Esports-tagged series, not just match-winner ones")
    p.add_argument("--series", action="append", help="inspect these series tickers instead of discovering")
    p.add_argument("--events", type=int, default=3, help="sample events to show per series")
    p.add_argument("--balance", action="store_true", help="also show portfolio balance (needs credentials)")
    args = p.parse_args(argv)

    client = client or KalshiRestClient.from_env()
    if args.series:
        series = [KalshiSeries(t, "") for t in args.series]
    else:
        series = [s for s in client.discover_esports_series() if args.all_series or s.is_match_winner]
    print(f"{len(series)} esports series")
    for s in series:
        print(f"\n{s.ticker}  {s.title!r}  category={s.category!r}  game={s.game or '?'}")
        for ev in client.list_events(s.ticker)[: args.events]:
            print(f"  {ev.event_ticker}  {ev.title!r}  game={ev.resolved_game or '?'}  start~{ev.start_time}")
            for o in ev.outcomes:
                print(f"    {o.ticker:45s} label={o.label!r}")
    if args.balance:
        print(f"\nbalance: ${client.get_balance():,.2f}")
    return 0 if series else 1


if __name__ == "__main__":
    sys.exit(main())


def market_result(market: dict[str, Any]) -> str:
    """A settled market's result as stored in `market_results`: "yes", "no", or "scalar:<value>" for a voided /
    cancelled match, which Kalshi settles at `settlement_value_dollars` a YES contract (e.g. 0.32, checked Nov 20
    2026). "" while open, and for a scalar whose value isn't known yet."""
    res = (market.get("result") or "").lower()
    if res != "scalar":
        return res
    v = market.get("settlement_value_dollars")
    if v is None and market.get("settlement_value") is not None:
        v = float(market["settlement_value"]) / 100
    return "" if v is None else f"scalar:{float(v):.4f}"


def result_payout(result: str | None) -> float | None:
    """Dollars a YES contract pays for a stored result: 1 for "yes", 0 for "no", the value for "scalar:<v>", None
    while unknown."""
    if result == "yes":
        return 1.0
    if result == "no":
        return 0.0
    if result and result.startswith("scalar:"):
        try:
            return float(result.split(":", 1)[1])
        except ValueError:
            return None
    return None
