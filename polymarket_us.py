"""Polymarket US (CFTC-regulated DCM, polymarket.us) esports market data, read-only.

This is the US-legal Polymarket venue, separate from the global exchange the
leaders trade on. Market data is public and needs no key
(https://gateway.polymarket.us, 25 requests/s per IP).

Shapes (checked live Nov 7 2026):
  * `/v2/leagues/{cs2|lol|dota2}/events`: one event per match. The match-winner
    market has `sportsMarketType == "esports_match_winner"`. Its two
    `marketSides` are one instrument: `long: true` is the first team. No
    Valorant league yet.
  * `/v1/markets/{slug}/book`: bids and offers on the long side, prices as
    dollar strings on a 0.001 tick, fractional quantities. Buying the second
    team means selling long, so its asks are 1 - long bids, the same mapping as
    Kalshi's NO side.
  * `/v1/markets/{slug}/settlement`: `{"settlement": 1}` once long won, 0 if
    short won. HTTP error (code 5) while unsettled.

Taker fee is theta * C * p * (1 - p) with theta 0.095 below $10k trailing 30-day
taker volume (tiers effective Nov 6 2026; 0.0695 in an account's first 7 days).

This module implements the KalshiClient-shaped interface the copy loop uses:
`esports_events()` returns KalshiEvent so matcher.EventResolver can link to it,
plus `get_orderbook()` and `get_market()["result"]` for live settlement.
Order placement is deliberately absent.

    python polymarket_us.py --games cs2 dota2      # list match-winner markets with best prices
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from typing import Any, Sequence

import requests

from engine import BookLevel
from kalshi_client import KalshiEvent, KalshiOutcome, OrderBook
from polymarket_client import PolymarketClient, _parse_time

log = logging.getLogger(__name__)
POLY_US_BASE = "https://gateway.polymarket.us"
POLY_US_LEAGUES = {"cs2": "cs2", "lol": "lol", "dota2": "dota2"}  # game -> league slug
POLY_US_TAKER_FEE_RATE = 0.095          # tier 1, < $10k trailing 30-day taker volume
TICKER_PREFIX = "PMUS:"                 # PMUS:<market slug>:<side>, side 0 = long, 1 = short
MATCH_WINNER = "esports_match_winner"
MATCH_WINNER_TYPES = (MATCH_WINNER, "darts_match_winner")    # one instrument per match, long = first player/team


def side_ticker(market_slug: str, side: int) -> str:
    return f"{TICKER_PREFIX}{market_slug}:{side}"


def split_ticker(ticker: str) -> tuple[str, int]:
    if not ticker.startswith(TICKER_PREFIX):
        raise ValueError(f"not a Polymarket US ticker: {ticker}")
    slug, side = ticker[len(TICKER_PREFIX):].rsplit(":", 1)
    return slug, int(side)


def parse_us_event(event: dict[str, Any], game: str) -> KalshiEvent | None:
    """The match-winner market as a two-outcome KalshiEvent (outcome 0 = long side)."""
    market = next((m for m in event.get("markets") or [] if m.get("sportsMarketType") in MATCH_WINNER_TYPES), None)
    if market is None or market.get("closed"):
        return None
    sides = sorted(market.get("marketSides") or [], key=lambda s: not s.get("long"))
    if len(sides) != 2 or not sides[0].get("long") or sides[1].get("long"):
        return None
    labels = [((s.get("team") or {}).get("name") or s.get("description") or "").strip() for s in sides]
    if not all(labels):
        return None
    slug = market["slug"]
    return KalshiEvent(
        event_ticker=f"PMUS-{event.get('slug') or slug}", title=event.get("title", ""),
        outcomes=tuple(KalshiOutcome(side_ticker(slug, i), label) for i, label in enumerate(labels)),
        start_time=_parse_time(event.get("startTime") or market.get("gameStartTime")), game=game,
    )


def _levels(rows: Sequence[dict[str, Any]], flip: bool) -> list[BookLevel]:
    out = []
    for r in rows or []:
        px, qty = float(r["px"]["value"]), int(float(r["qty"]))   # whole contracts, like Kalshi sizes
        price = round(1.0 - px if flip else px, 4)
        if qty > 0 and 0.01 <= price <= 0.99:
            out.append(BookLevel(price, qty))
    return out


def parse_us_book(ticker: str, payload: dict[str, Any], now: datetime | None = None) -> OrderBook:
    data = payload.get("marketData") or payload
    _, side = split_ticker(ticker)
    bids, offers = data.get("bids") or [], data.get("offers") or []
    if side == 0:
        asks, yes_bids = _levels(offers, flip=False), _levels(bids, flip=False)
    else:
        asks, yes_bids = _levels(bids, flip=True), _levels(offers, flip=True)
    return OrderBook(ticker=ticker, yes_asks=tuple(sorted(asks, key=lambda l: l.price)),
                     yes_bids=tuple(sorted(yes_bids, key=lambda l: -l.price)),
                     timestamp=now or datetime.now(timezone.utc))


class PolyUsClient(PolymarketClient):
    """Read-only Polymarket US market data. Reuses PolymarketClient's throttle and 429 retry."""

    def __init__(self, games: Sequence[str] = tuple(POLY_US_LEAGUES), book_ttl_s: float = 3.0, **kwargs: Any):
        kwargs.setdefault("min_interval_s", 0.15)   # 0.05 drew 429s live
        super().__init__(**kwargs)
        self.games = tuple(g for g in games if g in POLY_US_LEAGUES)
        self.book_ttl_s = book_ttl_s
        self._books: dict[str, tuple[float, dict]] = {}
        self._book_cooldown_until = 0.0

    def esports_events(self) -> list[KalshiEvent]:
        out = []
        for game in self.games:
            offset = 0
            while True:
                page = self._get(f"{POLY_US_BASE}/v2/leagues/{POLY_US_LEAGUES[game]}/events", limit=100,
                                 offset=offset)
                events = page.get("events") or []
                out += [e for e in (parse_us_event(ev, game) for ev in events) if e is not None]
                if len(events) < 100:
                    break
                offset += 100
        return out

    def get_orderbook(self, ticker: str) -> OrderBook:
        """Both sides share one cached /book fetch per market for `book_ttl_s`.

        The book endpoint answered 429 with Retry-After 10s at ~2-4 requests/s live (Nov 7 2026),
        and sleeping on it stalled the whole copy loop. A 429 now raises (PaperTrader skips that
        book for the tick) and pauses book reads for Retry-After, serving the cached book meanwhile.
        """
        slug, _ = split_ticker(ticker)
        now = self.clock()
        cached = self._books.get(slug)
        if cached is not None and (now - cached[0] < self.book_ttl_s or now < self._book_cooldown_until):
            return parse_us_book(ticker, cached[1])
        if now < self._book_cooldown_until:
            raise RuntimeError(f"Polymarket US book reads paused after 429 ({self._book_cooldown_until - now:.0f}s left)")
        try:
            payload = self._get(f"{POLY_US_BASE}/v1/markets/{slug}/book", _retries=0)
        except requests.HTTPError as exc:
            resp = getattr(exc, "response", None)
            if resp is not None and resp.status_code == 429:
                self._book_cooldown_until = now + float(resp.headers.get("Retry-After") or 10.0)
            raise
        self._books[slug] = (now, payload)
        return parse_us_book(ticker, payload)

    def get_market(self, ticker: str) -> dict[str, Any]:
        """Kalshi-shaped result for settle_live_trades: "yes" if this side won, "no" if not, "" otherwise."""
        slug, side = split_ticker(ticker)
        try:
            settlement = self._get(f"{POLY_US_BASE}/v1/markets/{slug}/settlement").get("settlement")
        except Exception as exc:  # HTTP error while the market is unsettled
            log.debug("no settlement for %s: %s", slug, exc)
            return {"result": ""}
        if settlement in (0, 1, "0", "1"):
            won_long = int(settlement) == 1
            return {"result": "yes" if won_long == (side == 0) else "no"}
        return {"result": ""}   # voided / 50-50: leave open


def main(argv: list[str] | None = None, client: PolyUsClient | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--games", nargs="+", default=list(POLY_US_LEAGUES), choices=sorted(POLY_US_LEAGUES))
    p.add_argument("--limit", type=int, default=15)
    args = p.parse_args(argv)
    client = client or PolyUsClient(args.games)
    events = sorted(client.esports_events(), key=lambda e: e.start_time or datetime.max.replace(tzinfo=timezone.utc))
    print(f"{len(events)} open esports match-winner markets on Polymarket US")
    for e in events[:args.limit]:
        book = client.get_orderbook(e.outcomes[0].ticker)
        bid, ask = book.best_bid, book.best_ask
        print(f"  {e.start_time:%Y-%m-%d %H:%M}  {e.game:6} {e.outcomes[0].label} vs {e.outcomes[1].label}  "
              f"{e.outcomes[0].label} bid {bid or '-'} / ask {ask or '-'}  depth ${book.ask_depth_dollars:,.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
