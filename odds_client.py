"""Sharp odds feed: the OddsClient interface, a mock, and a The Odds API client.

paper_trader depends only on the OddsClient protocol. The mock and the real
API client both return SharpMarket objects and can be swapped freely.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Protocol, Sequence

import numpy as np
import requests
from pydantic import BaseModel, ConfigDict, model_validator

import engine
from mock_world import MockWorld


class SharpMarket(BaseModel):
    """One moneyline market from a sharp book, in decimal odds."""
    model_config = ConfigDict(frozen=True)

    event_id: str
    sport: str
    league: str = ""
    outcomes: tuple[str, ...]
    decimal_odds: tuple[float, ...]
    book: str
    timestamp: datetime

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
                outcomes=ev.outcomes, decimal_odds=odds, book=self.book, timestamp=now,
            ))
        return markets


# --------------------------------------------------------------------------
# The Odds API (https://the-odds-api.com), e.g. bookmaker="pinnacle"
# --------------------------------------------------------------------------

ODDS_API_BASE = "https://api.the-odds-api.com/v4"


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
            outcomes=tuple(o["name"] for o in h2h["outcomes"]),
            decimal_odds=tuple(float(o["price"]) for o in h2h["outcomes"]),
            book=bookmaker,
            timestamp=datetime.fromisoformat(ts.replace("Z", "+00:00")),
        ))
    return markets


class OddsApiClient:
    """Live sharp odds from The Odds API. Not exercised against the live API yet.

    `sport_keys` maps our sport names to the API's keys, e.g.
    {"tennis": ["tennis_atp_us_open"]}. Tennis keys are per-tournament, and
    esports coverage is limited, so check /v4/sports for what is active.
    """

    def __init__(
        self,
        api_key: str,
        sport_keys: dict[str, list[str]],
        bookmaker: str = "pinnacle",
        regions: str = "eu",
        session: requests.Session | None = None,
        timeout: float = 10.0,
    ):
        self.api_key = api_key
        self.sport_keys = sport_keys
        self.bookmaker = bookmaker
        self.regions = regions
        self.session = session or requests.Session()
        self.timeout = timeout

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        markets = []
        for sport, keys in self.sport_keys.items():
            if sports is not None and sport not in sports:
                continue
            for key in keys:
                resp = self.session.get(
                    f"{ODDS_API_BASE}/sports/{key}/odds",
                    params={
                        "apiKey": self.api_key, "regions": self.regions, "markets": "h2h",
                        "oddsFormat": "decimal", "bookmakers": self.bookmaker,
                    },
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                markets.extend(parse_odds_api_events(resp.json(), sport, self.bookmaker))
        return markets
