import json
from datetime import datetime, timezone

import pytest

from paper_trader import SimClock
from polymarket_client import PolymarketClient, parse_event, parse_trade, parse_winner
from tests.test_odds_client import FakeResponse, RecordingSession


def gamma_event(eid="1", prices=("1", "0"), closed=True, mtype="moneyline", start="2026-11-06 11:00:00+00"):
    """Shape of a Gamma /events row (trimmed), as seen live Nov 2026."""
    return {
        "id": eid, "slug": f"cs2-a-b-{eid}", "title": "Counter-Strike: FURIA vs BetBoom Team (BO3) - IEM",
        "closed": closed, "startTime": "2026-11-06T11:00:00Z",
        "eventMetadata": {"league": "IEM", "serie": "Chengdu", "tournament": "Playoffs"},
        "markets": [
            {"sportsMarketType": "child_moneyline", "conditionId": "0xmap1", "outcomes": '["FURIA", "BetBoom Team"]',
             "clobTokenIds": '["t1", "t2"]', "outcomePrices": '["0", "1"]'},
            {"sportsMarketType": mtype, "conditionId": f"0xc{eid}", "outcomes": '["FURIA", "BetBoom Team"]',
             "clobTokenIds": '["tok0", "tok1"]', "outcomePrices": json.dumps(list(prices)), "closed": closed,
             "gameStartTime": start, "volume": "3789834.5"},
        ],
    }


def trade_row(wallet="0xABC", side="BUY", price=0.4, size=100.0, ts=1_700_000_000, outcome=0, tx="0xt", cid="0xc1"):
    return {"proxy_wallet": wallet, "side": side, "token_id": f"tok{outcome}", "condition_id": cid, "size": size,
            "price": price, "timestamp": ts, "outcome": "FURIA", "outcome_index": outcome, "name": "",
            "pseudonym": "Flimsy-Team", "transaction_hash": tx}


def test_parse_event_picks_moneyline_and_winner():
    m = parse_event(gamma_event(prices=("0", "1")), "cs2")
    assert m.condition_id == "0xc1" and m.outcomes == ("FURIA", "BetBoom Team") and m.token_ids == ("tok0", "tok1")
    assert m.winner == 1 and m.closed and m.volume == pytest.approx(3789834.5)
    assert m.start_time == datetime(2026, 11, 6, 11, tzinfo=timezone.utc)
    assert m.league == "IEM Chengdu Playoffs"


def test_parse_event_voided_open_and_no_moneyline():
    assert parse_event(gamma_event(prices=("0.5", "0.5")), "cs2").winner is None
    assert parse_event(gamma_event(prices=("0.62", "0.38"), closed=False), "cs2").winner is None
    assert parse_event(gamma_event(mtype="totals"), "cs2") is None
    assert parse_winner(["1", "0"]) == 0 and parse_winner(["0.999", "0.001"]) is None


def test_parse_trade_lowercases_wallet_and_builds_unique_key():
    t = parse_trade(trade_row())
    assert t.wallet == "0xabc" and t.name == "Flimsy-Team" and t.ts == 1_700_000_000
    maker = parse_trade(trade_row(side="SELL", wallet="0xdef"))
    assert t.trade_key != maker.trade_key  # one fill, two rows (taker + maker)


def page(rows, cursor=None):
    return {"data": rows, "pagination": {"has_more": cursor is not None, "next_cursor": cursor}}


def client_for(payloads):
    clock = SimClock()
    session = RecordingSession(payloads)
    return PolymarketClient(session=session, clock=clock, sleep=clock.sleep), session, clock


def test_iter_trades_follows_cursor_and_resends_filters():
    c, session, _ = client_for([page([trade_row(tx="a")], "CUR"), page([trade_row(tx="b")])])
    out = list(c.iter_trades(["0xc1"]))
    assert [t.trade_key.split(":")[0] for t in out] == ["a", "b"]
    first, second = session.calls[0][1], session.calls[1][1]
    assert session.calls[0][0].endswith("/v2/trades")
    assert first["condition"] == "0xc1" and first["taker_only"] == "false" and "cursor" not in first
    assert second["condition"] == "0xc1" and second["cursor"] == "CUR"


def test_iter_trades_limits_condition_ids():
    c, _, _ = client_for([])
    with pytest.raises(ValueError):
        list(c.iter_trades([f"0x{i}" for i in range(21)]))


def test_trades_since_stops_at_first_older_fill():
    rows = [trade_row(ts=200, tx="new"), trade_row(ts=150, tx="mid"), trade_row(ts=90, tx="old")]
    c, session, _ = client_for([page(rows, "MORE")])
    out = c.trades_since(["0xc1"], since_ts=100)
    assert [t.ts for t in out] == [200, 150] and len(session.calls) == 1


def test_retries_429_using_retry_after():
    c, session, clock = client_for([FakeResponse({}, 429, {"Retry-After": "7"}), page([])])
    assert list(c.iter_trades(["0xc1"])) == []
    assert len(session.calls) == 2 and clock() >= 7


def test_matches_pages_gamma_and_filters_window():
    old = gamma_event("9", start="2026-10-01 10:00:00+00")
    fresh = [gamma_event(str(i)) for i in range(100)]
    c, session, _ = client_for([fresh, [old] * 3])
    ms = c.matches("cs2", closed=True, since=datetime(2026, 11, 1, tzinfo=timezone.utc), min_volume=1000)
    assert len(ms) == 100
    assert [call[1]["offset"] for call in session.calls] == [0, 100]
    assert session.calls[0][1]["series_id"] == 10310


def test_tracks_server_clock_offset_from_date_header(monkeypatch):
    import polymarket_client
    monkeypatch.setattr(polymarket_client.time, "time", lambda: 1_794_000_000.0)
    server = "Sat, 07 Nov 2026 22:43:20 GMT"   # 1_794_091_400: local clock ~25 min slow
    c, _, _ = client_for([FakeResponse(page([]), headers={"Date": server})])
    list(c.iter_trades(["0xc1"]))
    assert c.server_offset_s == pytest.approx(91_400)
    assert c.server_time() == pytest.approx(1_794_091_400)


def test_trades_since_busts_cdn_cache_with_end_and_small_pages():
    c, session, _ = client_for([page([]), page([])])
    c.trades_since(["0xc1"], since_ts=100)
    params = session.calls[0][1]
    assert params["limit"] == 200 and params["end"] > 0 and params["condition"] == "0xc1"


def test_server_clock_adds_cdn_age(monkeypatch):
    import polymarket_client
    monkeypatch.setattr(polymarket_client.time, "time", lambda: 1_794_091_700.0)
    cached = FakeResponse(page([]), headers={"Date": "Sat, 07 Nov 2026 22:43:20 GMT", "Age": "300"})
    c, _, _ = client_for([cached])
    list(c.iter_trades(["0xc1"]))
    assert c.server_offset_s == pytest.approx(0.0)   # 300s-old cached Date is not clock skew


def test_iter_events_restarts_by_start_date_past_offset_cap():
    def ev(i, day):
        return gamma_event(str(i)) | {"startDate": f"2026-08-{day:02d}T00:00:00Z"}
    pages = [[ev(1000 - i, 30) for i in range(100)] for _ in range(21)]       # offsets 0..2000
    pages[-1] = [ev(800 - i, 20) for i in range(100)]
    restart = [ev(700 - i, 10) for i in range(50)] + [ev(800, 20)]            # one overlap row
    c, session, _ = client_for(pages + [restart])
    ids = [e["id"] for e in c.iter_events("cs2", closed=True)]
    assert len(ids) == len(set(ids))
    last = session.calls[-1][1]
    assert last["offset"] == 0 and last["start_date_max"] == "2026-08-20T00:00:00Z"
    assert session.calls[-2][1]["offset"] == 2000 and "start_date_max" not in session.calls[0][1]


def test_iter_trades_can_ask_for_taker_rows_only():
    c, session, _ = client_for([page([trade_row()])])
    list(c.iter_trades(["0xc1"], taker_only=True))
    assert session.calls[0][1]["taker_only"] == "true"
