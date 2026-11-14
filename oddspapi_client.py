"""OddsPapi (https://oddspapi.io): Pinnacle esports odds as SharpMarket.

The Odds API has no esports, so this is the esports sharp source. It
implements the OddsClient protocol and can drop into PaperTrader directly or
sit in a ChainedOddsClient.

Request plan per refresh (every call costs one request, whatever it returns):
  * /fixtures per game (names, start times, tournament ids): cached for
    `fixtures_refresh_s`, default 1h.
  * /odds-by-tournaments, up to 3 tournament ids per call, one bookmaker:
    cached for `odds_refresh_s`, default 5 min.
  * /account is unmetered. Use it to watch request_count / request_limit.

The free tier is about 250 requests a month. That's enough to verify the
integration, not to poll live, so set `max_requests` to cap spend per process.

The API shapes follow OddsPapi's docs and esports guide (Nov 2026). Verify the
winner market/outcome ids with `python oddspapi_client.py --sample`.

    ODDSPAPI_API_KEY=... python oddspapi_client.py            # quota only (free)
    ODDSPAPI_API_KEY=... python oddspapi_client.py --sample cs2   # costs 2 requests
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Sequence

import requests

from odds_client import SharpMarket, SourceExhausted, combine_lines

log = logging.getLogger(__name__)
ODDSPAPI_BASE = "https://api.oddspapi.io/v4"

# game -> (sportId, sport slug, match-winner marketId). From OddsPapi's esports guide.
# Outcomes are assumed to be (marketId, marketId + 1) = (participant1, participant2),
# as documented for CS2 (171 / 172).
ESPORTS = {
    "dota2": (16, "esport-dota", 161),
    "cs2": (17, "esport-counter-strike", 171),
    "lol": (18, "esport-league-of-legends", 181),
    "valorant": (61, "esport-valorant", 611),
}
MAX_TOURNAMENTS_PER_CALL = 3


class OddsPapiError(RuntimeError):
    pass


class QuotaExhausted(OddsPapiError, SourceExhausted):
    """Monthly request allowance used up (HTTP 429 REQUEST_LIMIT_EXCEEDED), or local max_requests hit."""


@dataclass(frozen=True)
class Fixture:
    fixture_id: str
    game: str
    tournament_id: int
    tournament_name: str
    participant1: str
    participant2: str
    start_time: datetime | None


def _parse_time(value: Any) -> datetime | None:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, tz=timezone.utc)
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def parse_fixtures(rows: list[dict[str, Any]], game: str, require_odds: bool = True) -> list[Fixture]:
    """Fixtures with both names, and hasOdds unless require_odds=False (lines can appear later)."""
    out = []
    for r in rows or []:
        p1, p2 = r.get("participant1Name"), r.get("participant2Name")
        if not (p1 and p2 and (r.get("hasOdds", True) or not require_odds)):
            continue
        out.append(Fixture(
            fixture_id=str(r["fixtureId"]), game=game, tournament_id=int(r["tournamentId"]),
            tournament_name=r.get("tournamentName", ""), participant1=p1, participant2=p2,
            start_time=_parse_time(r.get("startTime")),
        ))
    return out


def winner_prices(odds_row: dict[str, Any], bookmaker: str, market_id: int) -> tuple[float, float, datetime | None] | None:
    """(price1, price2, last change) from one /odds-by-tournaments fixture, or None if not quotable."""
    book = (odds_row.get("bookmakerOdds") or {}).get(bookmaker)
    if not book or book.get("suspended") or book.get("bookmakerIsActive") is False:
        return None
    market = (book.get("markets") or {}).get(str(market_id))
    if not market or market.get("marketActive") is False:
        return None
    prices, changed = [], []
    for outcome_id in (market_id, market_id + 1):
        players = ((market.get("outcomes") or {}).get(str(outcome_id)) or {}).get("players") or {}
        quote = players.get("0") or next(iter(players.values()), None)
        if not quote or quote.get("active") is False or not quote.get("price") or float(quote["price"]) <= 1.0:
            return None
        prices.append(float(quote["price"]))
        changed.append(_parse_time(quote.get("changedAt") or quote.get("bookmakerChangedAt")))
    stamps = [c for c in changed if c]
    return prices[0], prices[1], max(stamps) if stamps else None


class OddsPapiClient:
    FIXTURES_COOLDOWN_S = 2.5   # /fixtures documents a 2000ms cooldown; 1s gets HTTP 429

    def __init__(
        self,
        api_key: str,
        games: Sequence[str] = ("lol", "cs2", "dota2", "valorant"),
        bookmaker: str = "pinnacle",
        session: requests.Session | None = None,
        timeout: float = 15.0,
        odds_refresh_s: float = 300.0,
        fixtures_refresh_s: float = 3600.0,
        horizon_days: float = 3.0,
        cooldown_s: float = 1.0,        # documented per-endpoint cooldown
        max_requests: int | None = None,
        max_tournaments: int | None = None,  # cap odds calls (e.g. for a cheap sample)
        target_fixture_ids: set[str] | None = None,  # None = all fixtures; set() = fetch nothing
        require_odds: bool = True,      # False keeps fixtures whose lines aren't posted yet
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        if not api_key:
            raise OddsPapiError("missing OddsPapi API key")
        unknown = set(games) - set(ESPORTS)
        if unknown:
            raise ValueError(f"unknown games {sorted(unknown)}; choose from {sorted(ESPORTS)}")
        if not 0 < horizon_days <= 10:
            raise ValueError("horizon_days must be in (0, 10]: /fixtures caps the window at 10 days")
        self.api_key = api_key
        self.games = tuple(games)
        self.bookmaker = bookmaker
        self.session = session or requests.Session()
        self.timeout = timeout
        self.odds_refresh_s = odds_refresh_s
        self.fixtures_refresh_s = fixtures_refresh_s
        self.horizon_days = horizon_days
        self.cooldown_s = cooldown_s
        self.max_requests = max_requests
        self.max_tournaments = max_tournaments
        self.target_fixture_ids = target_fixture_ids
        self.require_odds = require_odds
        self.clock, self.sleep, self.now = clock, sleep, now
        self.requests_made = 0
        self._last_call: float | None = None
        self._fixtures: dict[str, tuple[float, dict[str, Fixture]]] = {}
        self._markets: tuple[float, list[SharpMarket]] | None = None

    @classmethod
    def from_env(cls, **kwargs: Any) -> OddsPapiClient:
        key = os.environ.get("ODDSPAPI_API_KEY", "")
        if not key:
            raise OddsPapiError("ODDSPAPI_API_KEY is not set")
        return cls(key, **kwargs)

    # -- transport ---------------------------------------------------------

    def _get(self, path: str, metered: bool = True, cooldown_s: float | None = None, **params: Any) -> Any:
        if metered and self.max_requests is not None and self.requests_made >= self.max_requests:
            raise QuotaExhausted(f"local cap of {self.max_requests} requests reached")
        if self._last_call is not None:
            wait = (self.cooldown_s if cooldown_s is None else cooldown_s) - (self.clock() - self._last_call)
            if wait > 0:
                self.sleep(wait)
        resp = self.session.get(f"{ODDSPAPI_BASE}{path}", params={"apiKey": self.api_key, **params},
                                timeout=self.timeout)
        self._last_call = self.clock()
        status = getattr(resp, "status_code", 200)
        if metered and status not in (401, 403):
            self.requests_made += 1  # 4xx/5xx are billed too, except rejected keys
        if status == 404:
            return []
        if status == 429:
            body = _safe_json(resp)
            if isinstance(body, dict) and "LIMIT" in str(body.get("code", "")).upper():
                raise QuotaExhausted("OddsPapi monthly request allowance used up")
            raise OddsPapiError("OddsPapi rate limited (429)")
        if status in (401, 403):
            raise OddsPapiError(f"OddsPapi rejected the API key (HTTP {status})")
        resp.raise_for_status()
        return resp.json()

    # -- public ------------------------------------------------------------

    def account(self) -> dict[str, Any]:
        """Unmetered: request_limit / request_count for the current period."""
        data = self._get("/account", metered=False)
        return parse_account(data, self.bookmaker)

    def fixtures(self) -> dict[str, Fixture]:
        # Cached per game: a failure on one game must not re-bill the games already fetched.
        start = self.now()
        end = start + timedelta(days=self.horizon_days)
        out: dict[str, Fixture] = {}
        for game in self.games:
            cached = self._fixtures.get(game)
            if cached is None or self.clock() - cached[0] >= self.fixtures_refresh_s:
                rows = self._get("/fixtures", cooldown_s=self.FIXTURES_COOLDOWN_S, sportId=ESPORTS[game][0],
                                 **{"from": _iso(start), "to": _iso(end)})
                cached = (self.clock(), {f.fixture_id: f for f in parse_fixtures(rows, game, self.require_odds)})
                self._fixtures[game] = cached
            out.update(cached[1])
        return out

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        if sports is not None and "esports" not in sports:
            return []
        cached = self._markets
        if cached and self.clock() - cached[0] < self.odds_refresh_s:
            return cached[1]
        fixtures = self.fixtures()
        if self.target_fixture_ids is not None:
            # Only the tournaments holding targeted matches: usually a single odds call.
            fixtures = {k: f for k, f in fixtures.items() if k in self.target_fixture_ids}
        tournaments = sorted({f.tournament_id for f in fixtures.values()})[: self.max_tournaments]
        markets: list[SharpMarket] = []
        for i in range(0, len(tournaments), MAX_TOURNAMENTS_PER_CALL):
            chunk = tournaments[i:i + MAX_TOURNAMENTS_PER_CALL]
            rows = self._get("/odds-by-tournaments", bookmaker=self.bookmaker,
                             tournamentIds=",".join(map(str, chunk)))
            for row in rows or []:
                fx = fixtures.get(str(row.get("fixtureId")))
                if fx is None:
                    continue
                quote = winner_prices(row, self.bookmaker, ESPORTS[fx.game][2])
                if quote is None:
                    continue
                p1, p2, changed = quote
                markets.append(SharpMarket(
                    event_id=f"oddspapi:{fx.fixture_id}", sport="esports", league=fx.tournament_name,
                    sport_key=ESPORTS[fx.game][1], outcomes=(fx.participant1, fx.participant2),
                    decimal_odds=(p1, p2), book=self.bookmaker, timestamp=changed or self.now(),
                    start_time=fx.start_time,
                ))
        self._markets = (self.clock(), markets)
        return markets


def latest_quote(history: dict[str, Any], book: str, market_id: int) -> tuple[float, float, datetime | None] | None:
    """(price1, price2, last change) from a /historical-odds response, or None if the book has no live line."""
    market = ((history.get("bookmakers") or {}).get(book) or {}).get("markets", {}).get(str(market_id)) or {}
    prices, stamps = [], []
    for outcome_id in (market_id, market_id + 1):
        snaps = ((market.get("outcomes") or {}).get(str(outcome_id)) or {}).get("players", {}).get("0") or []
        if not snaps:
            return None
        last = max(snaps, key=lambda s: s.get("createdAt") or "")
        if last.get("active") is False or not last.get("price") or float(last["price"]) <= 1.0:
            return None
        prices.append(float(last["price"]))
        stamps.append(_parse_time(last.get("createdAt")))
    known = [t for t in stamps if t]
    return prices[0], prices[1], max(known) if known else None


class OddsPapiHistory:
    """Prices fixtures from /historical-odds, which costs no quota: each book's latest snapshot.

    Pinnacle first; other books are only read when it has no line, then combined by
    combine_lines (median of 2+ books). A response holds 3 books at most and the endpoint
    wants about 5s between calls, so a full pass over many fixtures takes minutes.
    Implements OddsClient over the client's target_fixture_ids.
    """

    MAX_BOOKS_PER_CALL = 3

    def __init__(
        self,
        client: OddsPapiClient,
        fallback_books: Sequence[str] = ("1xbet", "cloudbet", "marathonbet", "betonline.ag", "bovada.lv"),
        min_fallback_books: int = 2,
        max_spread: float = 0.08,
        cooldown_s: float = 5.0,
    ):
        self.client = client
        self.fallback_books = list(fallback_books)
        self.min_fallback_books, self.max_spread = min_fallback_books, max_spread
        self.cooldown_s = cooldown_s
        self.last_pass: dict[str, int] = {}

    def _quotes(self, fx: Fixture) -> tuple[SharpMarket | None, list[SharpMarket]]:
        books = [self.client.bookmaker, *self.fallback_books]
        primary, others = None, []
        for i in range(0, len(books), self.MAX_BOOKS_PER_CALL):
            chunk = books[i:i + self.MAX_BOOKS_PER_CALL]
            data = self.client._get("/historical-odds", metered=False, cooldown_s=self.cooldown_s,
                                    fixtureId=fx.fixture_id, bookmakers=",".join(chunk))
            for book in chunk:
                quote = latest_quote(data if isinstance(data, dict) else {}, book, ESPORTS[fx.game][2])
                if quote is None:
                    continue
                market = self._market(fx, book, quote)
                if book == self.client.bookmaker:
                    primary = market
                else:
                    others.append(market)
            if primary is not None:
                break  # no need to read the other books
        return primary, others

    def _market(self, fx: Fixture, book: str, quote: tuple[float, float, datetime | None]) -> SharpMarket:
        p1, p2, changed = quote
        return SharpMarket(
            event_id=f"oddspapi:{fx.fixture_id}", sport="esports", league=fx.tournament_name,
            sport_key=ESPORTS[fx.game][1], outcomes=(fx.participant1, fx.participant2), decimal_odds=(p1, p2),
            book=book, timestamp=changed or self.client.now(), start_time=fx.start_time,
        )

    def price(self, fx: Fixture) -> SharpMarket | None:
        primary, others = self._quotes(fx)
        return combine_lines(primary, others, self.min_fallback_books, self.max_spread)

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        if sports is not None and "esports" not in sports:
            return []
        targets = self.client.target_fixture_ids
        fixtures = [f for k, f in self.client.fixtures().items() if targets is None or k in targets]
        markets, tally = [], {"pinnacle": 0, "fallback": 0, "unpriced": 0}
        for fx in fixtures:
            try:
                m = self.price(fx)
            except SourceExhausted:
                raise
            except Exception as exc:  # one fixture's error shouldn't lose the whole pass
                log.warning("price history for %s failed: %s", fx.fixture_id, exc)
                m = None
            tally[m.sharp_source if m else "unpriced"] += 1
            if m:
                markets.append(m)
        self.last_pass = tally
        return markets


def parse_account(data: dict[str, Any], bookmaker: str = "pinnacle") -> dict[str, Any]:
    """Quota summary from /account. Quota lives on the current subscription, not the top level.

    Only plan and quota fields are returned. The raw response also holds the
    API key and email, which should never be logged.
    """
    subs = data.get("subscriptions") or []
    current = data.get("current_subscription_id")
    sub = next((s for s in subs if s.get("subscription_id") == current), None) \
        or next((s for s in subs if s.get("is_active")), None) or {}
    limit, count = sub.get("request_limit"), sub.get("request_count")
    book = (sub.get("bookmakers") or {}).get(bookmaker) or {}
    return {
        "plan": sub.get("plan"),
        "request_limit": limit,
        "request_count": count,
        "requests_remaining": int(limit) - int(count) if limit is not None and count is not None else None,
        "websocket_access": bool(sub.get("websocket_access")),
        f"{bookmaker}_live_odds": book.get("has_live_odds"),
    }


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_json(resp: Any) -> Any:
    try:
        return resp.json()
    except Exception:
        return None


def main(argv: list[str] | None = None, client: OddsPapiClient | None = None) -> int:
    p = argparse.ArgumentParser(description="OddsPapi esports check (uses ODDSPAPI_API_KEY).")
    p.add_argument("--sample", choices=sorted(ESPORTS),
                   help="fetch fixtures + one odds call for this game (costs 2 requests)")
    args = p.parse_args(argv)
    try:
        client = client or OddsPapiClient.from_env(games=(args.sample,) if args.sample else ("cs2",),
                                                   max_requests=2, max_tournaments=MAX_TOURNAMENTS_PER_CALL)
    except OddsPapiError as exc:
        print(exc, file=sys.stderr)
        return 2
    acct = client.account()
    print("account:", acct)
    if not args.sample:
        return 0
    fixtures = client.fixtures()
    print(f"{len(fixtures)} {args.sample} fixtures with odds in the next {client.horizon_days:g} days")
    if not fixtures:
        return 1
    markets = client.get_markets()
    print(f"{len(markets)} Pinnacle match-winner markets (first {client.max_tournaments} tournaments):")
    for m in markets[:15]:
        print(f"  {m.league[:30]:30s} {m.outcomes[0]:>20s} {m.decimal_odds[0]:6.3f} | "
              f"{m.decimal_odds[1]:6.3f} {m.outcomes[1]:20s} vig={m.overround:.3f} start={m.start_time}")
    print(f"requests used this run: {client.requests_made}")
    return 0 if markets else 1


if __name__ == "__main__":
    sys.exit(main())
