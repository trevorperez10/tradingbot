"""Sharp odds feed: the OddsClient interface, a mock, and The Odds API client.

paper_trader depends only on the OddsClient protocol. Every client returns
SharpMarket objects and they are interchangeable. ChainedOddsClient falls back
across sources if The Odds API lacks esports coverage.

Check esports coverage (the /sports endpoint does not cost quota):
    ODDS_API_KEY=... python odds_client.py --list-sports
"""

from __future__ import annotations

import argparse
import logging
import math
import os
import sys
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Protocol, Sequence

import numpy as np
import requests
from pydantic import BaseModel, ConfigDict, model_validator

import engine
from games import detect_game
from mock_world import MockWorld

log = logging.getLogger(__name__)


class SourceExhausted(RuntimeError):
    """A sharp source refuses further requests (quota used up or a local cap). Halts BudgetedOddsClient."""


class SharpMarket(BaseModel):
    """One moneyline market from a sharp book, in decimal odds."""
    model_config = ConfigDict(frozen=True)

    event_id: str
    sport: str
    league: str = ""
    sport_key: str = ""                 # source-specific key, e.g. an Odds API sport key
    outcomes: tuple[str, ...]
    decimal_odds: tuple[float, ...]
    book: str
    timestamp: datetime                 # when the price was last updated
    start_time: datetime | None = None  # scheduled match start, when the source gives it
    sharp_source: str = "pinnacle"      # "pinnacle" | "fallback" (median of other books) | "mock"
    book_lines: tuple[tuple[str, tuple[float, ...]], ...] = ()  # (book, odds) behind a combined line

    @model_validator(mode="after")
    def _check_shape(self) -> SharpMarket:
        if len(self.outcomes) < 2 or len(self.outcomes) != len(self.decimal_odds):
            raise ValueError("need >= 2 outcomes with one decimal price each")
        if any(o <= 1.0 for o in self.decimal_odds):
            raise ValueError(f"decimal odds must be > 1.0, got {self.decimal_odds}")
        return self

    @property
    def fair_probs(self) -> list[float]:
        return engine.devig_multiplicative(self.decimal_odds)

    @property
    def overround(self) -> float:
        return engine.overround(self.decimal_odds)


class OddsClient(Protocol):
    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]: ...


# --------------------------------------------------------------------------
# Mock
# --------------------------------------------------------------------------

class MockOddsClient:
    """Quotes MockWorld's true probabilities with multiplicative vig.

    `quote_noise` adds fresh log-odds noise to each quote, so the "sharp"
    book is not a perfect oracle. Leave it at 0 to test the pipeline, and
    raise it to stress-test how robust the edge is.
    """

    def __init__(self, world: MockWorld, book: str = "mock_sharp", quote_noise: float = 0.0, seed: int = 1):
        self.world = world
        self.book = book
        self.quote_noise = quote_noise
        self._rng = np.random.default_rng(seed)

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        self.world.advance_to()
        now = datetime.now(timezone.utc)
        markets = []
        for ev in self.world.events.values():
            if sports is not None and ev.sport not in sports:
                continue
            logit = ev.logit
            if self.quote_noise:
                logit += float(self._rng.normal(0.0, self.quote_noise))
            p = 1.0 / (1.0 + math.exp(-logit))
            odds = tuple(max(1.001, round(1.0 / (q * (1.0 + ev.margin)), 3)) for q in (p, 1.0 - p))
            markets.append(SharpMarket(
                event_id=ev.event_id, sport=ev.sport, league=ev.league,
                outcomes=ev.outcomes, decimal_odds=odds, book=self.book, timestamp=now, sharp_source="mock",
            ))
        return markets


class ChainedOddsClient:
    """Tries each source in order and returns the first non-empty, non-failing result.

    Use it to put an alternate sharp source behind The Odds API (or vice versa).
    The error from each failed source is kept in `last_errors` for logging.
    """

    def __init__(self, *clients: OddsClient):
        if not clients:
            raise ValueError("need at least one OddsClient")
        self.clients = clients
        self.last_errors: list[tuple[str, Exception]] = []

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        self.last_errors = []
        for client in self.clients:
            try:
                markets = client.get_markets(sports)
            except Exception as exc:  # one dead source shouldn't stop the loop
                self.last_errors.append((type(client).__name__, exc))
                continue
            if markets:
                return markets
        return []


def combine_lines(
    primary: SharpMarket | None,
    fallbacks: Sequence[SharpMarket],
    min_fallback_books: int = 2,
    max_spread: float = 0.08,
) -> SharpMarket | None:
    """Pinnacle when it has a line, otherwise the median of the other books' devigged prices.

    Each fallback book is devigged on its own before taking the median. Returns None with
    fewer than `min_fallback_books` lines, or when the books disagree on any outcome by
    more than `max_spread` (one of them is probably stale, and that is no fair value).
    """
    if primary is not None:
        return primary.model_copy(update={"sharp_source": "pinnacle",
                                          "book_lines": ((primary.book, primary.decimal_odds),)})
    if len(fallbacks) < min_fallback_books:
        return None
    fair = np.array([m.fair_probs for m in fallbacks])
    if (fair.max(axis=0) - fair.min(axis=0)).max() > max_spread:
        return None
    median = np.median(fair, axis=0)
    median = median / median.sum()
    return fallbacks[0].model_copy(update={
        "decimal_odds": tuple(float(1.0 / p) for p in median),  # zero-vig: already fair
        "book": "fallback:" + "+".join(sorted(m.book for m in fallbacks)),
        "timestamp": max(m.timestamp for m in fallbacks),
        "sharp_source": "fallback",
        "book_lines": tuple((m.book, m.decimal_odds) for m in sorted(fallbacks, key=lambda m: m.book)),
    })


class CompositeOddsClient:
    """Pinnacle first, then the median of fallback sources, per event.

    Sources must share event ids and outcome order. A failing source is skipped and
    recorded in `last_errors`, so one bad book can't take the feed down.
    """

    def __init__(self, primary: OddsClient, fallbacks: Sequence[OddsClient], min_fallback_books: int = 2,
                 max_spread: float = 0.08):
        self.primary, self.fallbacks = primary, list(fallbacks)
        self.min_fallback_books, self.max_spread = min_fallback_books, max_spread
        self.last_errors: list[tuple[str, Exception]] = []

    def _read(self, client: OddsClient, sports: Sequence[str] | None) -> list[SharpMarket]:
        try:
            return client.get_markets(sports)
        except SourceExhausted:
            raise
        except Exception as exc:
            self.last_errors.append((type(client).__name__, exc))
            return []

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        self.last_errors = []
        primary = {m.event_id: m for m in self._read(self.primary, sports)}
        others: dict[str, list[SharpMarket]] = {}
        for client in self.fallbacks:
            for m in self._read(client, sports):
                others.setdefault(m.event_id, []).append(m)
        combined = (combine_lines(primary.get(e), others.get(e, []), self.min_fallback_books, self.max_spread)
                    for e in [*primary, *(k for k in others if k not in primary)])
        return [m for m in combined if m is not None]


# --------------------------------------------------------------------------
# Budgeted polling: slow, quota-guarded sharp fetches behind a fast trading loop
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FeedStatus:
    source: str
    halted: bool
    halt_reason: str | None
    fetches: int
    errors: int
    last_fetch_at: datetime | None       # wall time of the last successful fetch
    cache_age_s: float | None            # seconds since that fetch
    next_fetch_in_s: float | None        # None once halted
    quota_remaining: int | None
    cached_markets: int
    last_error: str | None

    def as_row(self) -> dict[str, Any]:
        row = asdict(self)
        row["last_fetch_at"] = self.last_fetch_at.isoformat() if self.last_fetch_at else None
        row["halted"] = int(self.halted)
        return row


class BudgetedOddsClient:
    """Rate-limits an expensive sharp source for a fast trading loop.

    * The source is called at most once per `min_interval_s` (default 7.5 min).
      Between fetches, the cached markets and devigged fair probabilities are served.
    * Before each fetch, `quota_remaining()` (e.g. OddsPapi's unmetered /account)
      is checked. Below `min_quota` the feed halts for good and logs a warning,
      and so does a `SourceExhausted` from the source or `max_fetches` being used up.
    * Cached prices older than `max_staleness_s` are withheld (get_markets returns
      []), so a halted or failing feed stops trading instead of trading stale lines.
    * `before_fetch` runs right before each fetch. The live loop uses it to retarget
      the source at matches inside the trading window.
    """

    def __init__(
        self,
        source: OddsClient,
        *,
        source_name: str = "sharp",
        min_interval_s: float = 450.0,
        max_staleness_s: float | None = None,
        max_fetches: int | None = None,
        quota_remaining: Callable[[], int | None] | None = None,
        min_quota: int = 10,
        before_fetch: Callable[[], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ):
        self.source = source
        self.source_name = source_name
        self.min_interval_s = min_interval_s
        self.max_staleness_s = max_staleness_s if max_staleness_s is not None else 2 * min_interval_s
        self.max_fetches = max_fetches
        self.quota_remaining = quota_remaining
        self.min_quota = min_quota
        self.before_fetch = before_fetch
        self.clock, self.now = clock, now
        self.fetches = 0
        self.errors = 0
        self.halted = False
        self.halt_reason: str | None = None
        self.last_error: str | None = None
        self.quota: int | None = None
        self._markets: list[SharpMarket] = []
        self._fair: dict[str, tuple[float, ...]] = {}
        self._fetched_at: float | None = None
        self._fetched_wall: datetime | None = None
        self._last_attempt: float | None = None

    # -- OddsClient --------------------------------------------------------

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        if self._due():
            self.refresh(sports)
        if self._fetched_at is None or self.clock() - self._fetched_at > self.max_staleness_s:
            return []
        if sports is None:
            return list(self._markets)
        return [m for m in self._markets if m.sport in sports]

    def fair_probs(self, event_id: str) -> tuple[float, ...] | None:
        """Devigged fair probabilities from the last fetch (computed once per fetch)."""
        return self._fair.get(event_id)

    # -- budget ------------------------------------------------------------

    def _due(self) -> bool:
        return not self.halted and (self._last_attempt is None
                                    or self.clock() - self._last_attempt >= self.min_interval_s)

    def halt(self, reason: str) -> None:
        if not self.halted:
            log.warning("%s feed halted: %s", self.source_name, reason)
        self.halted, self.halt_reason = True, reason

    def refresh(self, sports: Sequence[str] | None = None) -> bool:
        """One guarded fetch attempt. Returns True if the cache was updated."""
        self._last_attempt = self.clock()
        if self.max_fetches is not None and self.fetches >= self.max_fetches:
            self.halt(f"session budget of {self.max_fetches} sharp fetches used")
            return False
        if self.quota_remaining is not None:
            try:
                self.quota = self.quota_remaining()
            except Exception as exc:  # can't verify quota -> don't spend it
                self._error(f"quota check failed: {exc}")
                return False
            if self.quota is not None and self.quota < self.min_quota:
                self.halt(f"quota remaining {self.quota} < {self.min_quota}")
                return False
        try:
            if self.before_fetch is not None:
                self.before_fetch()
            markets = self.source.get_markets(sports)
        except SourceExhausted as exc:
            self.halt(str(exc))
            return False
        except Exception as exc:
            self._error(f"{type(exc).__name__}: {exc}")
            return False
        self._markets = list(markets)
        self._fair = {m.event_id: tuple(m.fair_probs) for m in self._markets}
        self._fetched_at, self._fetched_wall = self.clock(), self.now()
        self.fetches += 1
        self.last_error = None
        return True

    def _error(self, message: str) -> None:
        self.errors += 1
        self.last_error = message
        log.warning("%s feed error: %s", self.source_name, message)

    def status(self) -> FeedStatus:
        now = self.clock()
        next_in = None
        if not self.halted:
            next_in = 0.0 if self._last_attempt is None else max(0.0, self.min_interval_s - (now - self._last_attempt))
        return FeedStatus(
            source=self.source_name, halted=self.halted, halt_reason=self.halt_reason,
            fetches=self.fetches, errors=self.errors, last_fetch_at=self._fetched_wall,
            cache_age_s=None if self._fetched_at is None else now - self._fetched_at,
            next_fetch_in_s=next_in, quota_remaining=self.quota, cached_markets=len(self._markets),
            last_error=self.last_error,
        )


# --------------------------------------------------------------------------
# The Odds API (https://the-odds-api.com). Polling only: there is no WebSocket feed.
# --------------------------------------------------------------------------

ODDS_API_BASE = "https://api.the-odds-api.com/v4"


class OddsApiError(RuntimeError):
    pass


class NoEsportsCoverage(OddsApiError):
    """The Odds API returned no active esports sport keys for this account."""


@dataclass(frozen=True)
class SportInfo:
    key: str
    group: str
    title: str
    active: bool
    has_outrights: bool = False

    @property
    def is_esports(self) -> bool:
        return "esport" in self.group.lower() or self.key.lower().startswith("esports")

    @property
    def game(self) -> str | None:
        return detect_game(self.key, self.title)


def parse_sports(payload: list[dict[str, Any]]) -> list[SportInfo]:
    return [SportInfo(key=s["key"], group=s.get("group", ""), title=s.get("title", ""),
                      active=bool(s.get("active", False)), has_outrights=bool(s.get("has_outrights", False)))
            for s in payload]


def _parse_ts(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def parse_odds_api_events(
    events: list[dict[str, Any]], sport: str, bookmaker: str = "pinnacle"
) -> list[SharpMarket]:
    """Turn a /v4/sports/{key}/odds response into SharpMarkets.

    Skips events that don't have the requested bookmaker or an h2h market.
    """
    markets = []
    for ev in events:
        book = next((b for b in ev.get("bookmakers", []) if b.get("key") == bookmaker), None)
        if book is None:
            continue
        h2h = next((m for m in book.get("markets", []) if m.get("key") == "h2h"), None)
        if h2h is None or len(h2h.get("outcomes", [])) < 2:
            continue
        ts = book.get("last_update") or h2h.get("last_update") or ev.get("commence_time")
        markets.append(SharpMarket(
            event_id=ev["id"],
            sport=sport,
            league=ev.get("sport_title", ev.get("sport_key", "")),
            sport_key=ev.get("sport_key", ""),
            outcomes=tuple(o["name"] for o in h2h["outcomes"]),
            decimal_odds=tuple(float(o["price"]) for o in h2h["outcomes"]),
            book=bookmaker,
            timestamp=_parse_ts(ts),
            start_time=_parse_ts(ev.get("commence_time")),
        ))
    return markets


class OddsApiClient:
    """Live sharp odds from The Odds API.

    `sport_keys` maps our sport names to the API's keys, e.g.
    {"esports": ["esports_lol", ...]}. Use `from_env()` to discover active
    esports keys automatically.

    Each odds request costs quota, so responses are cached per sport key for
    `min_refresh_s`. paper_trader polls every second, and without the cache
    that would burn quota fast. Remaining quota is read from the response
    headers into `quota_remaining` / `quota_used`.
    """

    def __init__(
        self,
        api_key: str,
        sport_keys: dict[str, list[str]],
        bookmaker: str = "pinnacle",
        regions: str = "eu",
        session: requests.Session | None = None,
        timeout: float = 10.0,
        min_refresh_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        if not api_key:
            raise OddsApiError("missing Odds API key")
        self.api_key = api_key
        self.sport_keys = sport_keys
        self.bookmaker = bookmaker
        self.regions = regions
        self.session = session or requests.Session()
        self.timeout = timeout
        self.min_refresh_s = min_refresh_s
        self.clock = clock
        self.quota_remaining: int | None = None
        self.quota_used: int | None = None
        self._cache: dict[str, tuple[float, list[SharpMarket]]] = {}

    @classmethod
    def from_env(
        cls,
        sport_keys: dict[str, list[str]] | None = None,
        session: requests.Session | None = None,
        **kwargs: Any,
    ) -> OddsApiClient:
        """Build from ODDS_API_KEY. With no sport_keys, use every active esports key.

        Raises NoEsportsCoverage when discovery finds none. Fall back to another
        source with ChainedOddsClient in that case.
        """
        api_key = os.environ.get("ODDS_API_KEY", "")
        if not api_key:
            raise OddsApiError("ODDS_API_KEY is not set")
        session = session or requests.Session()
        if sport_keys is None:
            esports = [s.key for s in list_sports(api_key, session=session) if s.is_esports and s.active]
            if not esports:
                raise NoEsportsCoverage("The Odds API lists no active esports sport keys")
            sport_keys = {"esports": esports}
        return cls(api_key, sport_keys, session=session, **kwargs)

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        markets = []
        for sport, keys in self.sport_keys.items():
            if sports is not None and sport not in sports:
                continue
            for key in keys:
                markets.extend(self._markets_for(sport, key))
        return markets

    def _markets_for(self, sport: str, key: str) -> list[SharpMarket]:
        cached = self._cache.get(key)
        if cached and self.clock() - cached[0] < self.min_refresh_s:
            return cached[1]
        resp = self.session.get(
            f"{ODDS_API_BASE}/sports/{key}/odds",
            params={
                "apiKey": self.api_key, "regions": self.regions, "markets": "h2h",
                "oddsFormat": "decimal", "dateFormat": "iso", "bookmakers": self.bookmaker,
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        self._read_quota(resp)
        markets = parse_odds_api_events(resp.json(), sport, self.bookmaker)
        self._cache[key] = (self.clock(), markets)
        return markets

    def _read_quota(self, resp: Any) -> None:
        headers = getattr(resp, "headers", None) or {}
        for attr, header in (("quota_remaining", "x-requests-remaining"), ("quota_used", "x-requests-used")):
            value = headers.get(header)
            if value is not None:
                setattr(self, attr, int(float(value)))


def list_sports(
    api_key: str, session: requests.Session | None = None, include_inactive: bool = False, timeout: float = 10.0
) -> list[SportInfo]:
    """GET /v4/sports. Free (no quota cost). include_inactive adds out-of-season keys."""
    session = session or requests.Session()
    params = {"apiKey": api_key}
    if include_inactive:
        params["all"] = "true"
    resp = session.get(f"{ODDS_API_BASE}/sports", params=params, timeout=timeout)
    resp.raise_for_status()
    return parse_sports(resp.json())


def main(argv: list[str] | None = None, session: requests.Session | None = None) -> int:
    """Diagnostic CLI: show which esports keys The Odds API offers this account."""
    p = argparse.ArgumentParser(description="Inspect The Odds API sport keys (uses ODDS_API_KEY).")
    p.add_argument("--list-sports", action="store_true", help="list esports sport keys (default action)")
    p.add_argument("--all", action="store_true", help="include inactive / out-of-season keys")
    args = p.parse_args(argv)

    api_key = os.environ.get("ODDS_API_KEY", "")
    if not api_key:
        print("ODDS_API_KEY is not set", file=sys.stderr)
        return 2
    sports = list_sports(api_key, session=session, include_inactive=args.all)
    esports = [s for s in sports if s.is_esports]
    print(f"{len(sports)} sport keys returned, {len(esports)} esports")
    for s in esports:
        print(f"  {s.key:40s} {s.title:30s} game={s.game or '?':9s} {'active' if s.active else 'inactive'}")
    if not esports:
        print("No esports coverage: plug an alternate sharp source in via ChainedOddsClient.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
