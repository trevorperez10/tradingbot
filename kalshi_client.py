"""Kalshi market data: the KalshiClient interface, a mock, and a read-only public client.

Kalshi's orderbook endpoint returns only *bids* for each side, as [price_cents, qty].
Buying YES means hitting a resting NO bid, so YES asks are derived as
(100 - no_bid) cents. All prices leave this module in dollars as engine.BookLevel.

There is deliberately no order-placement code here.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Protocol

import numpy as np
import requests
from pydantic import BaseModel, ConfigDict

from engine import BookLevel
from mock_world import MockWorld, sigmoid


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


class KalshiClient(Protocol):
    def list_markets(self) -> list[KalshiMarket]: ...
    def get_orderbook(self, ticker: str) -> OrderBook: ...


# --------------------------------------------------------------------------
# Parsing (shared by the public client and tests)
# --------------------------------------------------------------------------

def yes_asks_from_no_bids(no_bids: list[list[int]] | None) -> list[BookLevel]:
    """Convert NO bids [[cents, qty], ...] to YES asks, cheapest first."""
    levels = [BookLevel((100 - int(c)) / 100, int(q)) for c, q in (no_bids or []) if int(q) > 0]
    return sorted(levels, key=lambda lvl: lvl.price)


def parse_orderbook(ticker: str, payload: dict[str, Any]) -> OrderBook:
    """Parse GET /markets/{ticker}/orderbook. Empty sides come back as null."""
    ob = payload.get("orderbook") or {}
    yes_bids = sorted(
        (BookLevel(int(c) / 100, int(q)) for c, q in (ob.get("yes") or []) if int(q) > 0),
        key=lambda lvl: -lvl.price,
    )
    return OrderBook(
        ticker=ticker,
        yes_asks=tuple(yes_asks_from_no_bids(ob.get("no"))),
        yes_bids=tuple(yes_bids),
        timestamp=datetime.now(timezone.utc),
    )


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
# Public (unauthenticated, read-only) REST client
# --------------------------------------------------------------------------

KALSHI_API_BASE = "https://api.elections.kalshi.com/trade-api/v2"


class PublicKalshiClient:
    """Read-only Kalshi market data. Not exercised against the live API yet.

    Linking Kalshi markets to sharp events (event_id/outcome_index) is left to
    a mapping layer, since names and tickers don't line up automatically.
    """

    def __init__(
        self,
        series_tickers: list[str] | None = None,
        base_url: str = KALSHI_API_BASE,
        session: requests.Session | None = None,
        timeout: float = 10.0,
    ):
        self.series_tickers = series_tickers or []
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self.timeout = timeout

    def _get(self, path: str, **params: Any) -> dict[str, Any]:
        resp = self.session.get(f"{self.base_url}{path}", params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def list_markets(self) -> list[KalshiMarket]:
        markets: list[KalshiMarket] = []
        for series in self.series_tickers:
            cursor = None
            while True:
                params: dict[str, Any] = {"series_ticker": series, "status": "open", "limit": 200}
                if cursor:
                    params["cursor"] = cursor
                data = self._get("/markets", **params)
                markets.extend(
                    KalshiMarket(ticker=m["ticker"], title=m.get("title", ""),
                                 event_ticker=m.get("event_ticker", ""))
                    for m in data.get("markets", [])
                )
                cursor = data.get("cursor")
                if not cursor:
                    break
        return markets

    def get_orderbook(self, ticker: str) -> OrderBook:
        return parse_orderbook(ticker, self._get(f"/markets/{ticker}/orderbook"))
