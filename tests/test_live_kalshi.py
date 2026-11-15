import asyncio
import base64
import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

import kalshi_client
from engine import BookLevel
from kalshi_client import (
    KALSHI_SERIES_GAMES, KalshiApiError, KalshiAuth, KalshiAuthError, KalshiRestClient, OrderbookStream, SequenceGap,
    parse_event, parse_orderbook,
)
from matcher import EventResolver, SharpEvent
from odds_client import parse_odds_api_events
from tests.test_live_odds import ESPORTS_ODDS
from tests.test_odds_client import FakeResponse, RecordingSession


@pytest.fixture(scope="module")
def rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def auth(rsa_key):
    return KalshiAuth("key-123", rsa_key, clock=lambda: 1_700_000_000.123)


def verify(public_key, signature_b64, message):
    public_key.verify(
        base64.b64decode(signature_b64), message.encode(),
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
        hashes.SHA256(),
    )


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------

def test_headers_are_signed_over_timestamp_method_path(auth, rsa_key):
    h = auth.headers("get", "/trade-api/v2/portfolio/balance?limit=5")
    assert h["KALSHI-ACCESS-KEY"] == "key-123"
    assert h["KALSHI-ACCESS-TIMESTAMP"] == "1700000000123"
    verify(rsa_key.public_key(), h["KALSHI-ACCESS-SIGNATURE"], "1700000000123GET/trade-api/v2/portfolio/balance")


def test_signature_does_not_verify_for_other_path(auth, rsa_key):
    h = auth.headers("GET", "/trade-api/v2/portfolio/balance")
    with pytest.raises(Exception):
        verify(rsa_key.public_key(), h["KALSHI-ACCESS-SIGNATURE"], "1700000000123GET/trade-api/v2/portfolio/positions")


def _pem(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def test_from_env_with_key_file(monkeypatch, tmp_path, rsa_key):
    path = tmp_path / "kalshi.pem"
    path.write_bytes(_pem(rsa_key))
    monkeypatch.setenv("KALSHI_API_KEY", "abc")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY_PATH", str(path))
    monkeypatch.delenv("KALSHI_PRIVATE_KEY", raising=False)
    a = KalshiAuth.from_env(required=True)
    assert a.key_id == "abc"
    h = a.headers("GET", "/x")
    verify(rsa_key.public_key(), h["KALSHI-ACCESS-SIGNATURE"], h["KALSHI-ACCESS-TIMESTAMP"] + "GET/x")


def test_from_env_with_inline_pem(monkeypatch, rsa_key):
    monkeypatch.setenv("KALSHI_API_KEY", "abc")
    monkeypatch.delenv("KALSHI_PRIVATE_KEY_PATH", raising=False)
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", _pem(rsa_key).decode())
    assert KalshiAuth.from_env().key_id == "abc"


def test_from_env_missing(monkeypatch):
    for var in ("KALSHI_API_KEY", "KALSHI_PRIVATE_KEY_PATH", "KALSHI_PRIVATE_KEY"):
        monkeypatch.delenv(var, raising=False)
    assert KalshiAuth.from_env() is None
    with pytest.raises(KalshiAuthError):
        KalshiAuth.from_env(required=True)


def test_non_rsa_key_rejected():
    from cryptography.hazmat.primitives.asymmetric import ec
    pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    with pytest.raises(KalshiAuthError):
        KalshiAuth.from_pem("k", pem)


# --------------------------------------------------------------------------
# REST
# --------------------------------------------------------------------------

def test_requests_signed_with_full_api_path(auth, rsa_key):
    session = RecordingSession([{"balance": 12345}])
    client = KalshiRestClient(auth=auth, session=session)
    assert client.get_balance() == pytest.approx(123.45)
    url, params, headers = session.calls[0]
    assert url == "https://api.elections.kalshi.com/trade-api/v2/portfolio/balance"
    verify(rsa_key.public_key(), headers["KALSHI-ACCESS-SIGNATURE"],
           headers["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/v2/portfolio/balance")


def test_market_data_works_without_auth():
    session = RecordingSession([{"orderbook": {"yes": [[40, 5]], "no": [[55, 7]]}}])
    book = KalshiRestClient(session=session).get_orderbook("T")
    assert book.yes_asks == (BookLevel(0.45, 7),) and session.calls[0][2] == {}


def test_portfolio_requires_auth():
    client = KalshiRestClient(session=RecordingSession([]))
    with pytest.raises(KalshiAuthError):
        client.get_balance()
    with pytest.raises(KalshiAuthError):
        client.get_positions()


def test_positions_paginate_and_skip_flat(auth):
    session = RecordingSession([
        {"market_positions": [{"ticker": "A", "position": 10, "market_exposure": 450},
                              {"ticker": "B", "position": 0, "market_exposure": 0}], "cursor": "c2"},
        {"market_positions": [{"ticker": "C", "position": -3, "market_exposure_dollars": "1.2000"}], "cursor": ""},
    ])
    positions = KalshiRestClient(auth=auth, session=session).get_positions()
    assert [(p.ticker, p.contracts, p.exposure_dollars) for p in positions] == [("A", 10, 4.5), ("C", -3, 1.2)]
    assert session.calls[1][1]["cursor"] == "c2"


def test_unauthorized_raises_auth_error(auth):
    session = RecordingSession([FakeResponse({}, status_code=401)])
    with pytest.raises(KalshiAuthError):
        KalshiRestClient(auth=auth, session=session).get_balance()


def test_retries_on_429_then_succeeds():
    sleeps = []
    session = RecordingSession([FakeResponse({}, 429, {"Retry-After": "2"}), FakeResponse({}, 503),
                                {"orderbook": {"yes": None, "no": None}}])
    client = KalshiRestClient(session=session, sleep=sleeps.append)
    assert client.get_orderbook("T").yes_asks == ()
    assert sleeps == [2.0, 1.0]  # Retry-After honoured, then exponential backoff


def test_retries_give_up():
    session = RecordingSession([FakeResponse({}, 429)] * 3)
    client = KalshiRestClient(session=session, max_retries=2, sleep=lambda s: None)
    with pytest.raises(Exception):
        client.get_orderbook("T")


# Shapes mirror live /series (Nov 2026): esports series are category "Sports" with an "Esports" tag.
SERIES_FIXTURE = {"series": [
    {"ticker": "KXLOLGAME", "title": "League of Legends Game", "category": "Sports", "tags": ["Esports"]},
    {"ticker": "KXCS2GAME", "title": "Counter-Strike 2 Game", "category": "Sports", "tags": ["Esports"]},
    {"ticker": "KXLOLFDRAGON", "title": "LOL First Dragon", "category": "Sports", "tags": ["Esports"]},
    {"ticker": "KXCS2SPREAD", "title": "CS2 Spread", "category": "Sports", "tags": ["Esports"]},
    {"ticker": "KXNBAGAME", "title": "NBA Game", "category": "Sports", "tags": ["Basketball"]},
    {"ticker": "KXUNDOTARIFFVOTE", "title": "Senators voting for the tariff rollback", "category": "Politics"},
    {"ticker": "KXENGCS2HBTTS", "title": "2nd Half BTTS", "category": "Sports", "tags": ["Soccer"]},
]}

EVENTS_PAGE_1 = {"events": [{
    "event_ticker": "KXLOLGAME-26NOV05T1GEN", "series_ticker": "KXLOLGAME", "title": "T1 vs Gen.G",
    "markets": [
        {"ticker": "KXLOLGAME-26NOV05T1GEN-T1", "yes_sub_title": "T1", "status": "active",
         "expected_expiration_time": "2026-11-05T13:00:00Z"},
        {"ticker": "KXLOLGAME-26NOV05T1GEN-GEN", "yes_sub_title": "Gen.G", "status": "active",
         "expected_expiration_time": "2026-11-05T13:00:00Z"},
    ]}], "cursor": "next"}
EVENTS_PAGE_2 = {"events": [{
    "event_ticker": "KXLOLGAME-26NOV05HLEDK", "series_ticker": "KXLOLGAME", "title": "HLE vs DK",
    "markets": [{"ticker": "KXLOLGAME-26NOV05HLEDK-HLE", "yes_sub_title": "HLE", "status": "settled"},
                {"ticker": "KXLOLGAME-26NOV05HLEDK-DK", "yes_sub_title": "DK", "status": "active"}]}],
    "cursor": None}


def test_discover_esports_series_uses_tags_not_ticker_substrings():
    client = KalshiRestClient(session=RecordingSession([SERIES_FIXTURE]))
    found = client.discover_esports_series()
    assert [s.ticker for s in found] == ["KXLOLGAME", "KXCS2GAME", "KXLOLFDRAGON", "KXCS2SPREAD"]
    assert [s.ticker for s in found if s.is_match_winner] == ["KXLOLGAME", "KXCS2GAME"]
    assert [s.game for s in found] == ["lol", "cs2", "lol", "cs2"]


def test_esports_events_default_to_match_winner_series():
    session = RecordingSession([{"events": []}] * len(KALSHI_SERIES_GAMES))
    KalshiRestClient(session=session).esports_events()
    assert [c[1]["series_ticker"] for c in session.calls] == list(KALSHI_SERIES_GAMES)
    assert all("/series" not in url for url, *_ in session.calls)


def test_list_events_paginates_with_nested_markets():
    session = RecordingSession([EVENTS_PAGE_1, EVENTS_PAGE_2])
    events = KalshiRestClient(session=session).list_events("KXLOLGAME")
    assert [e.event_ticker for e in events] == ["KXLOLGAME-26NOV05T1GEN", "KXLOLGAME-26NOV05HLEDK"]
    first_params = session.calls[0][1]
    assert first_params["with_nested_markets"] == "true" and first_params["series_ticker"] == "KXLOLGAME"
    assert "cursor" not in first_params and session.calls[1][1]["cursor"] == "next"
    e = events[0]
    assert [(o.ticker, o.label) for o in e.outcomes] == [
        ("KXLOLGAME-26NOV05T1GEN-T1", "T1"), ("KXLOLGAME-26NOV05T1GEN-GEN", "Gen.G")]
    assert e.game == "lol" and e.start_time == datetime(2026, 11, 5, 13, tzinfo=timezone.utc)
    assert len(events[1].outcomes) == 1  # settled market dropped


def test_esports_events_uses_configured_series_and_keeps_two_way():
    session = RecordingSession([EVENTS_PAGE_1, EVENTS_PAGE_2])
    events = KalshiRestClient(series_tickers=["KXLOLGAME"], session=session).esports_events()
    assert [e.event_ticker for e in events] == ["KXLOLGAME-26NOV05T1GEN"]
    assert all("/series" not in url for url, *_ in session.calls)


def test_live_shapes_resolve_end_to_end():
    """Odds API JSON + Kalshi events JSON -> matcher -> linked KalshiMarkets."""
    sharp = [SharpEvent.from_market(m) for m in parse_odds_api_events(ESPORTS_ODDS, sport="esports")]
    kalshi = [parse_event(EVENTS_PAGE_1["events"][0])]
    markets = EventResolver().resolve(sharp, kalshi).kalshi_markets()
    assert [(m.ticker, m.event_id, m.outcome_index) for m in markets] == [
        ("KXLOLGAME-26NOV05T1GEN-T1", "ev-lol-1", 0), ("KXLOLGAME-26NOV05T1GEN-GEN", "ev-lol-1", 1)]


def test_orderbook_dollar_fields_preferred():
    book = parse_orderbook("T", {"orderbook": {
        "yes": [[40, 1]], "no": [[55, 1]],
        "yes_dollars": [["0.4000", 10], ["0.3900", 2]], "no_dollars": [["0.5500", "20.00"]]}})
    assert book.yes_asks == (BookLevel(0.45, 20),)
    assert book.yes_bids == (BookLevel(0.40, 10), BookLevel(0.39, 2))


def test_cli_discover(capsys):
    session = RecordingSession([SERIES_FIXTURE, EVENTS_PAGE_1, EVENTS_PAGE_2, {"events": []}])
    assert kalshi_client.main(["--discover", "--events", "1"], client=KalshiRestClient(session=session)) == 0
    out = capsys.readouterr().out
    assert "2 esports series" in out and "KXLOLGAME-26NOV05T1GEN-T1" in out and "label='Gen.G'" in out
    assert "KXLOLFDRAGON" not in out and "KXUNDOTARIFFVOTE" not in out


def test_cli_discover_all_series(capsys):
    session = RecordingSession([SERIES_FIXTURE] + [{"events": []}] * 4)
    kalshi_client.main(["--all-series", "--events", "0"], client=KalshiRestClient(session=session))
    assert "4 esports series" in capsys.readouterr().out


# --------------------------------------------------------------------------
# WebSocket order book stream
# --------------------------------------------------------------------------

SNAPSHOT = {"type": "orderbook_snapshot", "sid": 7, "seq": 1,
            "msg": {"market_ticker": "M", "yes": [[40, 10], [38, 5]], "no": [[55, 20], [50, 4]]}}


def delta(seq, side, price, d, **extra):
    return {"type": "orderbook_delta", "sid": 7, "seq": seq,
            "msg": {"market_ticker": "M", "side": side, "price": price, "delta": d, **extra}}


def test_stream_snapshot_and_deltas():
    s = OrderbookStream(["M"])
    s.handle(json.dumps(SNAPSHOT))
    book = s.get_orderbook("M")
    assert book.yes_asks == (BookLevel(0.45, 20), BookLevel(0.50, 4))
    assert book.yes_bids == (BookLevel(0.40, 10), BookLevel(0.38, 5))

    s.handle(delta(2, "no", 55, -20))          # best NO bid pulled -> YES ask moves up
    s.handle(delta(3, "no", 57, 6))            # new better NO bid -> YES ask 0.43
    s.handle(delta(4, "yes", 40, 3))
    book = s.get_orderbook("M")
    assert book.yes_asks == (BookLevel(0.43, 6), BookLevel(0.50, 4))
    assert book.yes_bids[0] == BookLevel(0.40, 13)


def test_stream_dollar_format_delta():
    s = OrderbookStream(["M"])
    s.handle(SNAPSHOT)
    s.handle({"type": "orderbook_delta", "sid": 7, "seq": 2,
              "msg": {"market_ticker": "M", "side": "no", "price_dollars": "0.5000", "delta": -4}})
    assert s.get_orderbook("M").yes_asks == (BookLevel(0.45, 20),)


def test_stream_sequence_gap_raises():
    s = OrderbookStream(["M"])
    s.handle(SNAPSHOT)
    with pytest.raises(SequenceGap):
        s.handle(delta(3, "yes", 40, 1))


def test_stream_delta_before_snapshot_and_errors():
    s = OrderbookStream(["M"])
    with pytest.raises(SequenceGap):
        s.handle({"type": "orderbook_delta", "msg": {"market_ticker": "M", "side": "yes", "price": 1, "delta": 1}})
    with pytest.raises(KalshiApiError):
        s.handle({"type": "error", "msg": {"code": 6}})
    s.handle({"type": "subscribed", "msg": {"channel": "orderbook_delta"}})  # ignored
    with pytest.raises(KeyError):
        s.get_orderbook("M")


def test_stream_run_subscribes_with_signed_headers(auth, rsa_key):
    sent, seen = [], {}

    class FakeWS:
        async def send(self, text):
            sent.append(json.loads(text))

        def __aiter__(self):
            async def gen():
                yield json.dumps(SNAPSHOT)
                yield json.dumps(delta(2, "yes", 41, 2))
            return gen()

    @asynccontextmanager
    async def fake_connect(url, additional_headers):
        seen["url"], seen["headers"] = url, additional_headers
        yield FakeWS()

    s = OrderbookStream(["M", "N"], auth=auth, connect=fake_connect)
    asyncio.run(s.run())
    assert sent == [{"id": 1, "cmd": "subscribe",
                     "params": {"channels": ["orderbook_delta"], "market_tickers": ["M", "N"]}}]
    assert seen["url"] == "wss://api.elections.kalshi.com/trade-api/ws/v2"
    h = seen["headers"]
    verify(rsa_key.public_key(), h["KALSHI-ACCESS-SIGNATURE"], h["KALSHI-ACCESS-TIMESTAMP"] + "GET/trade-api/ws/v2")
    assert s.get_orderbook("M").yes_bids[0] == BookLevel(0.41, 2)


# --------------------------------------------------------------------------
# Live formats observed Nov 2026
# --------------------------------------------------------------------------

LIVE_ORDERBOOK = {"orderbook_fp": {
    "no_dollars": [["0.0100", "205.00"], ["0.4000", "75.00"], ["0.4100", "994.10"]],
    "yes_dollars": [["0.0200", "4.00"], ["0.3700", "12.50"]],
}}


def test_live_orderbook_fp_with_fractional_sizes():
    book = parse_orderbook("KXCS2GAME-26NOV011300FIREOLD-FIRE", LIVE_ORDERBOOK)
    assert book.yes_asks == (BookLevel(0.59, 994), BookLevel(0.60, 75), BookLevel(0.99, 205))  # sizes floored
    assert book.yes_bids == (BookLevel(0.37, 12), BookLevel(0.02, 4))


def test_live_event_uses_occurrence_datetime():
    ev = parse_event({
        "event_ticker": "KXCS2GAME-26NOV011300FIREOLD", "series_ticker": "KXCS2GAME",
        "title": "Fire Flux Esports vs. OldBoys",
        "markets": [{"ticker": f"KXCS2GAME-26NOV011300FIREOLD-{t}", "yes_sub_title": n, "status": "active",
                     "occurrence_datetime": "2026-11-01T22:00:00Z",
                     "expected_expiration_time": "2026-11-01T22:00:00Z", "close_time": "2026-11-03T18:00:00Z"}
                    for t, n in (("FIRE", "Fire Flux Esports"), ("OLD", "OldBoys"))]})
    assert ev.start_time == datetime(2026, 11, 1, 22, tzinfo=timezone.utc)
    assert ev.game == "cs2" and [o.label for o in ev.outcomes] == ["Fire Flux Esports", "OldBoys"]


def test_balance_and_positions_fixed_point_fields(auth):
    session = RecordingSession([
        {"balance_dollars": "250.1200"},
        {"market_positions": [{"ticker": "A", "position_fp": "12.00", "market_exposure_dollars": "6.6000"}]},
    ])
    client = KalshiRestClient(auth=auth, session=session)
    assert client.get_balance() == pytest.approx(250.12)
    [p] = client.get_positions()
    assert (p.contracts, p.exposure_dollars) == (12, 6.6)


def test_stream_fixed_point_snapshot_and_delta():
    s = OrderbookStream(["M"])
    s.handle({"type": "orderbook_snapshot", "sid": 1, "seq": 1,
              "msg": {"market_ticker": "M", "no_dollars": [["0.5500", "20.00"]], "yes_dollars": [["0.4000", "3.00"]]}})
    s.handle({"type": "orderbook_delta", "sid": 1, "seq": 2,
              "msg": {"market_ticker": "M", "side": "no", "price_dollars": "0.5500", "delta_fp": "-5.00"}})
    assert s.get_orderbook("M").yes_asks == (BookLevel(0.45, 15),)


# --------------------------------------------------------------------------
# Network failures (a live session died on one 10s read timeout, Nov 2026)
# --------------------------------------------------------------------------

def test_read_timeout_is_retried():
    import requests
    sleeps = []
    session = RecordingSession([requests.ReadTimeout("read timed out"), requests.ConnectionError("reset"),
                                {"orderbook_fp": {"no_dollars": [["0.5500", "10.00"]]}}])
    book = KalshiRestClient(session=session, sleep=sleeps.append).get_orderbook("T")
    assert book.yes_asks == (BookLevel(0.45, 10),) and sleeps == [0.5, 1.0]


def test_persistent_timeouts_raise_api_error():
    import requests
    session = RecordingSession([requests.ReadTimeout("x")] * 3)
    with pytest.raises(KalshiApiError, match="ReadTimeout after 3 tries"):
        KalshiRestClient(session=session, max_retries=2, sleep=lambda s: None).get_orderbook("T")


def test_ed25519_keys_sign_the_text_directly():
    """Kalshi's recommended key type (a ~119-byte PKCS#8 PEM). Signature: base64 of the 64-byte Ed25519 signature."""
    from cryptography.hazmat.primitives.asymmetric import ed25519
    key = ed25519.Ed25519PrivateKey.generate()
    pem = _pem(key)
    assert len(pem) < 130
    a = KalshiAuth.from_pem("key-ed", pem, clock=lambda: 1_700_000_000.123)
    h = a.headers("POST", "/trade-api/v2/portfolio/events/orders?x=1")
    sig = base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"])
    assert len(sig) == 64
    key.public_key().verify(sig, b"1700000000123POST/trade-api/v2/portfolio/events/orders")
    with pytest.raises(Exception):
        key.public_key().verify(sig, b"1700000000123GET/trade-api/v2/portfolio/events/orders")


def test_other_key_types_are_refused():
    from cryptography.hazmat.primitives.asymmetric import ec
    with pytest.raises(KalshiAuthError, match="Ed25519 or RSA"):
        KalshiAuth.from_pem("k", _pem(ec.generate_private_key(ec.SECP256R1())))
