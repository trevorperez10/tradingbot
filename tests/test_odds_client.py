from datetime import datetime, timezone

import pytest
import requests
from pydantic import ValidationError

from mock_world import MockWorld
from odds_client import MockOddsClient, OddsApiClient, SharpMarket, parse_odds_api_events


@pytest.fixture
def world(clock):
    return MockWorld(seed=11, clock=clock)


def test_devig_recovers_true_probability(world):
    for m in MockOddsClient(world).get_markets():
        truth = world.get(m.event_id).true_probs
        assert m.fair_probs == pytest.approx(truth, abs=2e-3)  # 3-dp odds rounding


def test_overround_matches_event_margin(world):
    for m in MockOddsClient(world).get_markets():
        assert m.overround == pytest.approx(world.get(m.event_id).margin, abs=3e-3)
        assert 0.015 < m.overround < 0.05


def test_quotes_static_without_time_and_move_with_time(world, clock):
    client = MockOddsClient(world)
    a, b = client.get_markets(), client.get_markets()
    assert [m.decimal_odds for m in a] == [m.decimal_odds for m in b]
    clock.tick(60)
    c = client.get_markets()
    assert [m.decimal_odds for m in a] != [m.decimal_odds for m in c]


def test_sport_filter(world):
    markets = MockOddsClient(world).get_markets(sports=["tennis"])
    assert markets and all(m.sport == "tennis" for m in markets)


def test_odds_stay_valid_at_extreme_probabilities(clock):
    w = MockWorld(volatility=3.0, margin_range=(0.045, 0.045), clock=clock)
    client = MockOddsClient(w)
    for _ in range(100):
        clock.tick(5)
        for m in client.get_markets():
            assert all(o > 1.0 for o in m.decimal_odds)


def test_quote_noise_moves_fair_away_from_truth(world):
    markets = MockOddsClient(world, quote_noise=0.3).get_markets()
    diffs = [abs(m.fair_probs[0] - world.get(m.event_id).true_probs[0]) for m in markets]
    assert max(diffs) > 0.01


@pytest.mark.parametrize("outcomes, odds", [(("A",), (1.9,)), (("A", "B"), (1.9,)), (("A", "B"), (1.0, 2.0))])
def test_sharp_market_validation(outcomes, odds):
    with pytest.raises(ValidationError):
        SharpMarket(event_id="x", sport="tennis", outcomes=outcomes, decimal_odds=odds,
                    book="b", timestamp=datetime.now(timezone.utc))


ODDS_API_FIXTURE = [
    {
        "id": "evt1", "sport_key": "tennis_atp_mock", "sport_title": "ATP Mock",
        "commence_time": "2026-11-03T12:00:00Z", "home_team": "P One", "away_team": "P Two",
        "bookmakers": [
            {"key": "otherbook", "last_update": "2026-11-03T11:00:00Z",
             "markets": [{"key": "h2h", "outcomes": [{"name": "P One", "price": 1.5},
                                                      {"name": "P Two", "price": 2.9}]}]},
            {"key": "pinnacle", "last_update": "2026-11-03T11:05:00Z",
             "markets": [{"key": "h2h", "outcomes": [{"name": "P One", "price": 1.55},
                                                      {"name": "P Two", "price": 2.6}]}]},
        ],
    },
    {"id": "evt2", "sport_key": "tennis_atp_mock", "commence_time": "2026-11-03T13:00:00Z",
     "bookmakers": [{"key": "otherbook", "markets": [{"key": "h2h", "outcomes": []}]}]},
    {"id": "evt3", "sport_key": "tennis_atp_mock", "commence_time": "2026-11-03T14:00:00Z",
     "bookmakers": [{"key": "pinnacle", "markets": [{"key": "spreads", "outcomes": []}]}]},
]


def test_parse_odds_api_picks_requested_book_and_skips_incomplete():
    markets = parse_odds_api_events(ODDS_API_FIXTURE, sport="tennis")
    assert len(markets) == 1
    m = markets[0]
    assert (m.event_id, m.book, m.league) == ("evt1", "pinnacle", "ATP Mock")
    assert m.outcomes == ("P One", "P Two")
    assert m.decimal_odds == (1.55, 2.6)
    assert m.timestamp == datetime(2026, 11, 3, 11, 5, tzinfo=timezone.utc)


class FakeResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self.payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload


class RecordingSession:
    """Fake requests.Session: returns queued payloads (or FakeResponses) and records calls."""
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params, headers or {}))
        item = self.payloads.pop(0)
        if isinstance(item, Exception):
            raise item
        return item if isinstance(item, FakeResponse) else FakeResponse(item)


def test_odds_api_client_requests_each_sport_key():
    session = RecordingSession([ODDS_API_FIXTURE, []])
    client = OddsApiClient("KEY", {"tennis": ["tennis_a", "tennis_b"], "esports": ["x"]}, session=session)
    markets = client.get_markets(sports=["tennis"])
    assert len(markets) == 1
    assert [url.rsplit("/", 2)[-2] for url, *_ in session.calls] == ["tennis_a", "tennis_b"]
    params = session.calls[0][1]
    assert params["markets"] == "h2h" and params["oddsFormat"] == "decimal"
    assert params["bookmakers"] == "pinnacle"
