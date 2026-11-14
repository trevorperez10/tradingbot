from datetime import datetime, timezone

import pytest

import odds_client
from matcher import SharpEvent
from odds_client import (
    ChainedOddsClient, NoEsportsCoverage, OddsApiClient, OddsApiError, SharpMarket, list_sports,
    parse_odds_api_events, parse_sports,
)
from tests.test_odds_client import FakeResponse, RecordingSession

SPORTS_FIXTURE = [
    {"key": "soccer_epl", "group": "Soccer", "title": "EPL", "active": True, "has_outrights": False},
    {"key": "tennis_atp_paris", "group": "Tennis", "title": "ATP Paris", "active": True},
    {"key": "esports_lol", "group": "Esports", "title": "League of Legends", "active": True},
    {"key": "esports_cs2", "group": "Esports", "title": "Counter-Strike 2", "active": True},
    {"key": "esports_valorant", "group": "Esports", "title": "Valorant", "active": False},
]

ESPORTS_ODDS = [{
    "id": "ev-lol-1", "sport_key": "esports_lol", "sport_title": "League of Legends",
    "commence_time": "2026-11-05T09:00:00Z", "home_team": "T1", "away_team": "Gen.G",
    "bookmakers": [{"key": "pinnacle", "last_update": "2026-11-05T08:55:00Z",
                    "markets": [{"key": "h2h", "outcomes": [{"name": "T1", "price": 1.80},
                                                            {"name": "Gen.G", "price": 2.08}]}]}],
}]


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def no_env(monkeypatch):
    monkeypatch.delenv("ODDS_API_KEY", raising=False)


def test_parse_sports_flags_esports_and_game():
    sports = {s.key: s for s in parse_sports(SPORTS_FIXTURE)}
    assert [k for k, s in sports.items() if s.is_esports] == ["esports_lol", "esports_cs2", "esports_valorant"]
    assert sports["esports_lol"].game == "lol"
    assert sports["esports_cs2"].game == "cs2"
    assert sports["esports_valorant"].game == "valorant" and not sports["esports_valorant"].active
    assert sports["soccer_epl"].game is None


def test_list_sports_passes_all_flag():
    session = RecordingSession([SPORTS_FIXTURE, SPORTS_FIXTURE])
    list_sports("KEY", session=session)
    list_sports("KEY", session=session, include_inactive=True)
    assert session.calls[0][0].endswith("/v4/sports") and "all" not in session.calls[0][1]
    assert session.calls[1][1]["all"] == "true"


def test_parse_sets_start_time_and_sport_key():
    [m] = parse_odds_api_events(ESPORTS_ODDS, sport="esports")
    assert m.start_time == datetime(2026, 11, 5, 9, tzinfo=timezone.utc)
    assert m.timestamp == datetime(2026, 11, 5, 8, 55, tzinfo=timezone.utc)
    assert m.sport_key == "esports_lol" and m.sport == "esports"
    ev = SharpEvent.from_market(m)
    assert ev.game == "lol" and ev.start_time == m.start_time


def test_from_env_requires_key(no_env):
    with pytest.raises(OddsApiError, match="ODDS_API_KEY"):
        OddsApiClient.from_env()


def test_from_env_discovers_active_esports_keys(monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "secret")
    client = OddsApiClient.from_env(session=RecordingSession([SPORTS_FIXTURE]))
    assert client.sport_keys == {"esports": ["esports_lol", "esports_cs2"]}  # inactive valorant skipped


def test_from_env_without_esports_raises(monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "secret")
    with pytest.raises(NoEsportsCoverage):
        OddsApiClient.from_env(session=RecordingSession([SPORTS_FIXTURE[:2]]))


def test_from_env_explicit_keys_skip_discovery(monkeypatch):
    monkeypatch.setenv("ODDS_API_KEY", "secret")
    session = RecordingSession([])
    client = OddsApiClient.from_env(sport_keys={"esports": ["esports_lol"]}, session=session)
    assert client.sport_keys == {"esports": ["esports_lol"]} and session.calls == []


def test_odds_are_cached_between_refreshes_and_quota_read():
    clock = FakeClock()
    session = RecordingSession([
        FakeResponse(ESPORTS_ODDS, headers={"x-requests-remaining": "480", "x-requests-used": "20"}),
        FakeResponse(ESPORTS_ODDS, headers={"x-requests-remaining": "479", "x-requests-used": "21"}),
    ])
    client = OddsApiClient("KEY", {"esports": ["esports_lol"]}, session=session, min_refresh_s=30, clock=clock)
    first = client.get_markets(["esports"])
    clock.t = 29
    assert client.get_markets(["esports"]) == first and len(session.calls) == 1
    assert (client.quota_remaining, client.quota_used) == (480, 20)
    clock.t = 31
    client.get_markets(["esports"])
    assert len(session.calls) == 2 and client.quota_remaining == 479
    params = session.calls[0][1]
    assert params["bookmakers"] == "pinnacle" and params["dateFormat"] == "iso"


def test_odds_http_error_propagates():
    session = RecordingSession([FakeResponse({"message": "bad key"}, status_code=401)])
    client = OddsApiClient("KEY", {"esports": ["esports_lol"]}, session=session)
    with pytest.raises(Exception):
        client.get_markets()


def test_sport_filter_skips_requests():
    session = RecordingSession([])
    client = OddsApiClient("KEY", {"esports": ["esports_lol"]}, session=session)
    assert client.get_markets(["tennis"]) == [] and session.calls == []


class StaticClient:
    def __init__(self, result):
        self.result = result

    def get_markets(self, sports=None):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_chained_client_falls_back():
    m = parse_odds_api_events(ESPORTS_ODDS, sport="esports")
    chain = ChainedOddsClient(StaticClient(RuntimeError("down")), StaticClient([]), StaticClient(m))
    assert chain.get_markets() == m
    assert [name for name, _ in chain.last_errors] == ["StaticClient"]
    assert ChainedOddsClient(StaticClient([])).get_markets() == []
    with pytest.raises(ValueError):
        ChainedOddsClient()


def test_cli_lists_esports_without_leaking_key(monkeypatch, capsys):
    monkeypatch.setenv("ODDS_API_KEY", "super-secret-key")
    assert odds_client.main(["--list-sports"], session=RecordingSession([SPORTS_FIXTURE])) == 0
    out = capsys.readouterr().out
    assert "3 esports" in out and "esports_lol" in out and "game=lol" in out
    assert "super-secret-key" not in out


def test_cli_exit_codes(monkeypatch, capsys, no_env):
    assert odds_client.main([]) == 2
    monkeypatch.setenv("ODDS_API_KEY", "k")
    assert odds_client.main([], session=RecordingSession([SPORTS_FIXTURE[:2]])) == 1
    assert "No esports coverage" in capsys.readouterr().out
