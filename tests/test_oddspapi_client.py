from datetime import datetime, timezone

import pytest

import oddspapi_client
from kalshi_client import parse_event
from matcher import EventResolver, SharpEvent
from oddspapi_client import (
    ESPORTS, OddsPapiClient, OddsPapiError, QuotaExhausted, parse_fixtures, winner_prices,
)
from tests.test_odds_client import FakeResponse, RecordingSession

NOW = datetime(2026, 11, 3, 12, tzinfo=timezone.utc)


def fixture_row(fid, tid, p1, p2, start="2026-11-04T09:00:00Z", **extra):
    return {"fixtureId": fid, "tournamentId": tid, "tournamentName": f"T{tid}", "hasOdds": True,
            "startTime": start, "participant1Name": p1, "participant2Name": p2, **extra}


def odds_row(fid, market_id, p1, p2, active=(True, True), book="pinnacle", **book_extra):
    def outcome(price, act):
        return {"players": {"0": {"active": act, "price": price, "changedAt": "2026-11-03T11:58:00Z",
                                  "limit": 500, "playerName": None}}}
    return {"fixtureId": fid, "bookmakerOdds": {book: {
        "bookmakerIsActive": True, "suspended": False, **book_extra,
        "markets": {str(market_id): {"marketActive": True, "outcomes": {
            str(market_id): outcome(p1, active[0]), str(market_id + 1): outcome(p2, active[1])}}}}}}


CS2_FIXTURES = [
    fixture_row("f1", 101, "Fire Flux Esports", "OldBoys"),
    fixture_row("f2", 101, "TheMongolz", "Heroic"),
    fixture_row("f3", 102, "Natus Vincere", "FaZe Clan"),
    fixture_row("f4", 103, "TBD", None),                       # no names -> dropped
    fixture_row("f5", 104, "A", "B", hasOdds=False),           # no odds -> dropped
    fixture_row("f6", 105, "BetBoom Team", "MOUZ"),
    fixture_row("f7", 106, "G2", "Vitality"),
]
CS2_ODDS_A = [odds_row("f1", 171, 1.65, 2.25), odds_row("f2", 171, 1.40, 2.95),
              odds_row("f3", 171, 1.90, 1.95, active=(True, False)),     # one side off -> skipped
              odds_row("zz", 171, 1.5, 2.6)]                             # unknown fixture -> skipped
CS2_ODDS_B = [odds_row("f6", 171, 2.10, 1.75), odds_row("f7", 171, 1.80, 2.02, book="bet365")]


def account_payload(limit=250, count=40):
    """Shape of live /account (Nov 2026): quota lives on the current subscription."""
    return {"api_key": "SECRET-KEY", "email": "someone@example.com", "current_subscription_id": "sub1",
            "subscriptions": [
                {"subscription_id": "old", "is_active": False, "request_limit": 1, "request_count": 1},
                {"subscription_id": "sub1", "is_active": True, "plan": "free", "request_limit": limit,
                 "request_count": count, "websocket_access": 0,
                 "bookmakers": {"pinnacle": {"has_live_odds": False, "has_player_props": True}}},
            ]}


def make_client(payloads, **kw):
    session = RecordingSession(payloads)
    clock = {"t": 0.0}
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        clock["t"] += s

    client = OddsPapiClient("KEY", games=("cs2",), session=session, clock=lambda: clock["t"],
                            sleep=sleep, now=lambda: NOW, **kw)
    return client, session, clock, sleeps


def test_parse_fixtures_filters_and_parses_times():
    fx = parse_fixtures(CS2_FIXTURES, "cs2")
    assert [f.fixture_id for f in fx] == ["f1", "f2", "f3", "f6", "f7"]
    assert fx[0].start_time == datetime(2026, 11, 4, 9, tzinfo=timezone.utc)
    epoch = parse_fixtures([fixture_row("e", 1, "A", "B", start=1_793_793_600)], "lol")[0]
    assert epoch.start_time == datetime.fromtimestamp(1_793_793_600, tz=timezone.utc)


def test_winner_prices_rules():
    assert winner_prices(odds_row("f", 171, 1.65, 2.25), "pinnacle", 171)[:2] == (1.65, 2.25)
    assert winner_prices(odds_row("f", 171, 1.65, 2.25), "bet365", 171) is None
    assert winner_prices(odds_row("f", 181, 1.65, 2.25), "pinnacle", 171) is None
    assert winner_prices(odds_row("f", 171, 1.65, 2.25, active=(False, True)), "pinnacle", 171) is None
    assert winner_prices(odds_row("f", 171, 1.65, 2.25, suspended=True), "pinnacle", 171) is None
    assert winner_prices(odds_row("f", 171, 1.0, 2.25), "pinnacle", 171) is None


def test_get_markets_builds_sharp_markets_with_chunked_odds_calls():
    client, session, _, sleeps = make_client([CS2_FIXTURES, CS2_ODDS_A, CS2_ODDS_B])
    markets = client.get_markets(["tennis", "esports"])
    assert {m.event_id for m in markets} == {"oddspapi:f1", "oddspapi:f2", "oddspapi:f6"}
    m = next(m for m in markets if m.event_id == "oddspapi:f1")
    assert m.outcomes == ("Fire Flux Esports", "OldBoys") and m.decimal_odds == (1.65, 2.25)
    assert (m.sport, m.book, m.sport_key) == ("esports", "pinnacle", "esport-counter-strike")
    assert m.start_time == datetime(2026, 11, 4, 9, tzinfo=timezone.utc)
    assert m.timestamp == datetime(2026, 11, 3, 11, 58, tzinfo=timezone.utc)
    assert SharpEvent.from_market(m).game == "cs2"

    fixtures_call, odds1, odds2 = session.calls
    assert fixtures_call[0].endswith("/v4/fixtures")
    assert fixtures_call[1] | {} == {"apiKey": "KEY", "sportId": 17,
                                     "from": "2026-11-03T12:00:00Z", "to": "2026-11-06T12:00:00Z"}
    assert odds1[0].endswith("/v4/odds-by-tournaments")
    assert odds1[1]["tournamentIds"] == "101,102,105" and odds1[1]["bookmaker"] == "pinnacle"
    assert odds2[1]["tournamentIds"] == "106"
    assert client.requests_made == 3
    assert sleeps == [1.0, 1.0]  # documented 1s cooldown between calls


def test_odds_and_fixtures_cached_separately():
    client, session, clock, _ = make_client([CS2_FIXTURES, CS2_ODDS_A, CS2_ODDS_B, CS2_ODDS_A, CS2_ODDS_B],
                                            odds_refresh_s=300, fixtures_refresh_s=3600)
    first = client.get_markets()
    clock["t"] += 200
    assert client.get_markets() == first and len(session.calls) == 3
    clock["t"] += 200                       # odds stale, fixtures still fresh
    client.get_markets()
    assert [c[0].rsplit("/", 1)[-1] for c in session.calls] == [
        "fixtures", "odds-by-tournaments", "odds-by-tournaments", "odds-by-tournaments", "odds-by-tournaments"]


def test_non_esports_request_costs_nothing():
    client, session, *_ = make_client([])
    assert client.get_markets(["tennis"]) == [] and session.calls == []


def test_all_games_query_their_sport_ids():
    session = RecordingSession([[], [], [], []])
    client = OddsPapiClient("KEY", session=session, sleep=lambda s: None, now=lambda: NOW)
    assert client.get_markets() == []
    assert [c[1]["sportId"] for c in session.calls] == [ESPORTS[g][0] for g in ("lol", "cs2", "dota2", "valorant")]


def test_404_means_no_fixtures():
    client, session, *_ = make_client([FakeResponse({"error": "none"}, status_code=404)])
    assert client.get_markets() == [] and client.requests_made == 1


def test_quota_exhausted_raises_without_retry():
    client, *_ = make_client([FakeResponse({"code": "REQUEST_LIMIT_EXCEEDED"}, status_code=429)])
    with pytest.raises(QuotaExhausted):
        client.get_markets()


def test_local_request_cap():
    client, session, *_ = make_client([CS2_FIXTURES, CS2_ODDS_A, CS2_ODDS_B], max_requests=2)
    with pytest.raises(QuotaExhausted, match="local cap"):
        client.get_markets()
    assert len(session.calls) == 2


def test_max_tournaments_limits_odds_calls():
    client, session, *_ = make_client([CS2_FIXTURES, CS2_ODDS_A], max_tournaments=3)
    client.get_markets()
    assert len(session.calls) == 2


def test_bad_key_and_config_errors(monkeypatch):
    client, *_ = make_client([FakeResponse({}, status_code=401)])
    with pytest.raises(OddsPapiError, match="rejected"):
        client.get_markets()
    assert client.requests_made == 0
    monkeypatch.delenv("ODDSPAPI_API_KEY", raising=False)
    with pytest.raises(OddsPapiError):
        OddsPapiClient.from_env()
    with pytest.raises(ValueError):
        OddsPapiClient("k", games=("chess",))
    with pytest.raises(ValueError):
        OddsPapiClient("k", horizon_days=11)


def test_account_is_unmetered_and_reads_current_subscription():
    client, session, *_ = make_client([account_payload()])
    acct = client.account()
    assert acct == {"plan": "free", "request_limit": 250, "request_count": 40, "requests_remaining": 210,
                    "websocket_access": False, "pinnacle_live_odds": False}
    assert client.requests_made == 0 and session.calls[0][0].endswith("/v4/account")


def test_account_never_exposes_key_or_email():
    client, *_ = make_client([account_payload()])
    out = str(client.account())
    assert "SECRET-KEY" not in out and "example.com" not in out


def test_oddspapi_markets_link_to_live_kalshi_event():
    client, *_ = make_client([CS2_FIXTURES, CS2_ODDS_A, CS2_ODDS_B])
    sharp = [SharpEvent.from_market(m) for m in client.get_markets()]
    kalshi = [parse_event({
        "event_ticker": "KXCS2GAME-26NOV040400FIREOLD", "series_ticker": "KXCS2GAME",
        "title": "Fire Flux Esports vs. OldBoys",
        "markets": [{"ticker": f"KXCS2GAME-26NOV040400FIREOLD-{t}", "yes_sub_title": n, "status": "active",
                     "occurrence_datetime": "2026-11-04T10:00:00Z"}
                    for t, n in (("OLD", "OldBoys"), ("FIRE", "Fire Flux Esports"))]})]
    r = EventResolver().resolve(sharp, kalshi)
    [m] = r.matches
    assert m.sharp_event_id == "oddspapi:f1"
    assert m.tickers == ("KXCS2GAME-26NOV040400FIREOLD-FIRE", "KXCS2GAME-26NOV040400FIREOLD-OLD")


def test_cli_quota_only_and_sample(capsys, monkeypatch):
    monkeypatch.delenv("ODDSPAPI_API_KEY", raising=False)
    assert oddspapi_client.main([]) == 2
    client, *_ = make_client([account_payload(count=3)])
    assert oddspapi_client.main([], client=client) == 0
    out = capsys.readouterr().out
    assert "'requests_remaining': 247" in out and "SECRET-KEY" not in out
    client, *_ = make_client([account_payload(count=3), CS2_FIXTURES, CS2_ODDS_A],
                             max_tournaments=3)
    assert oddspapi_client.main(["--sample", "cs2"], client=client) == 0
    out = capsys.readouterr().out
    assert "Fire Flux Esports" in out and "requests used this run: 2" in out


def test_fixtures_respect_their_longer_cooldown_between_games():
    session = RecordingSession([[], []])
    clock = {"t": 0.0}
    waits = []

    def sleep(s):
        waits.append(s)
        clock["t"] += s

    client = OddsPapiClient("KEY", games=("cs2", "dota2"), session=session, clock=lambda: clock["t"], sleep=sleep, now=lambda: NOW)
    client.fixtures()
    assert waits == [2.5]


def test_failed_game_does_not_refetch_games_already_fetched():
    session = RecordingSession([CS2_FIXTURES, FakeResponse({}, status_code=429), [fixture_row("d1", 9, "A", "B")]])
    clock = {"t": 0.0}
    client = OddsPapiClient("KEY", games=("cs2", "dota2"), session=session, clock=lambda: clock["t"],
                            sleep=lambda s: clock.__setitem__("t", clock["t"] + s), now=lambda: NOW)
    with pytest.raises(OddsPapiError, match="rate limited"):
        client.fixtures()
    assert client.requests_made == 2
    got = client.fixtures()                                  # retry: only the failed game is called again
    assert client.requests_made == 3 and "d1" in got and "f1" in got
    assert [c[1]["sportId"] for c in session.calls] == [17, 16, 16]
