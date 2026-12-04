import json
import math
import sqlite3
from pathlib import Path

import pandas as pd

import mm_logger as L
import mm_sim as S

T = 1_800_000_000.0
UP = [(T - 1000, math.inf)]


def logger():
    lg = L.MmLogger(db=None, links_fn=lambda: [], us_headers=lambda: {}, wall=lambda: T)
    lg.set_links([dict(cid="c1", slug="aec-cs2-a-b", game="cs2", side0=0, tok0="111", tok1="222", start_ts=T, name0="A", name1="B")])
    return lg


def test_neither_module_can_trade():
    src = "".join(Path(m.__file__).read_text() for m in (L, S))
    assert ".post(" not in src and "/orders" not in src and "portfolio" not in src and "PmusTrader" not in src and "KALSHI" not in src


def test_rule_constants_are_frozen():
    assert S.K_GRID == (0.01, 0.02, 0.03, 0.04) and S.LAT_GRID == (0.1, 0.25, 0.5, 1.5) and S.PRIMARY_LAT == 0.25
    assert (S.MAX_G_SPREAD, S.MIN_FAIR, S.LO, S.HI, S.QUOTE_SIZE, S.MAX_TEAM) == (0.04, 0.35, 0.05, 0.95, 10, 50)
    assert S.HORIZONS == (10, 60, 300) and (S.LOOK_DAYS, S.MIN_FIRST_LOOK, S.MIN_TRAIN) == ((7, 14, 21), 100, 30)
    assert (S.T_HELD, S.T_MARK, S.MIN_PER_DAY, S.VOID_PAYOUT) == (2.5, 3.0, 10.0, 0.5)


def test_global_messages_keep_best_prices_once_per_change_and_trades():
    lg = logger()
    lg.on_global(json.dumps({"event_type": "book", "asset_id": "111", "timestamp": "1800000000000",
                             "bids": [{"price": "0.40", "size": "5"}, {"price": "0.45", "size": "1"}], "asks": [{"price": "0.48", "size": "2"}]}), T)
    lg.on_global(json.dumps({"event_type": "price_change", "timestamp": "1800000000500", "price_changes": [
        {"asset_id": "111", "price": "0.3", "size": "1", "side": "BUY", "best_bid": "0.45", "best_ask": "0.48"},     # unchanged
        {"asset_id": "222", "price": "0.5", "size": "1", "side": "SELL", "best_bid": "0.52", "best_ask": "0.55"},
        {"asset_id": "999", "price": "0.5", "size": "1", "side": "SELL", "best_bid": "0.1", "best_ask": "0.2"}]}), T + 1)
    lg.on_global(json.dumps({"event_type": "last_trade_price", "asset_id": "222", "price": "0.55", "size": "10", "side": "BUY",
                             "timestamp": "1800000001000"}), T + 2)
    lg.on_global("PONG", T + 3)
    assert lg.buf["mm_g"] == [(T, T, "c1", 0, 0.45, 0.48), (T + 1, T + 0.5, "c1", 1, 0.52, 0.55)]
    assert lg.buf["mm_g_trades"] == [(T + 2, T + 1, "c1", 1, 0.55, 10.0, "BUY")]


def test_us_messages_keep_top_levels_on_change_and_every_trade():
    lg = logger()
    md = {"marketData": {"marketSlug": "aec-cs2-a-b", "state": "MARKET_STATE_OPEN", "transactTime": "2027-01-15T08:00:00.500000000Z",
                         "bids": [{"px": {"value": "0.5800"}, "qty": "20"}] * 7, "offers": [{"px": {"value": "0.6000"}, "qty": "3.5"}]}}
    lg.on_us(json.dumps(md), T)
    lg.on_us(json.dumps(md), T + 1)                                 # same book: not written again
    lg.on_us(json.dumps({"trade": {"id": "X1", "marketSlug": "aec-cs2-a-b", "price": {"value": "0.5800"}, "quantity": {"value": "4"},
                                   "tradeTime": "2027-01-15T08:00:01Z", "taker": {"side": "ORDER_SIDE_SELL", "intent": "ORDER_INTENT_SELL_LONG"},
                                   "maker": {"side": "ORDER_SIDE_BUY"}}}), T + 2)
    assert len(lg.buf["mm_us"]) == 1
    row = lg.buf["mm_us"][0]
    assert json.loads(row[4]) == [[0.58, 20.0]] * 5 and json.loads(row[5]) == [[0.6, 3.5]] and abs(row[1] - (L.iso_ts("2027-01-15T08:00:00Z") + 0.5)) < 1e-6
    assert lg.buf["mm_us_trades"][0][:8] == ("X1", T + 2, L.iso_ts("2027-01-15T08:00:01Z"), "aec-cs2-a-b", 0.58, 4.0, "ORDER_SIDE_SELL", "ORDER_SIDE_BUY")


def test_links_changing_bumps_the_version_so_sockets_resubscribe():
    lg = logger()
    v = lg.version
    assert not lg.set_links(list(lg.links)) and lg.version == v
    assert lg.set_links([]) and lg.version == v + 1


def test_up_intervals_need_both_feeds():
    conn = pd.DataFrame([dict(ts=1, feed="global", up=1), dict(ts=2, feed="us", up=1), dict(ts=5, feed="us", up=0), dict(ts=6, feed="us", up=1)])
    iv = S.up_intervals(conn)
    assert iv == [(2, 5), (6, math.inf)] and S.is_up(iv, 3) and not S.is_up(iv, 5.5) and not S.is_up(iv, 1.5)


# -- the simulation --------------------------------------------------------------------------------

def book(bids, asks, state="MARKET_STATE_OPEN"):
    return dict(state=state, bids=json.dumps(bids), asks=json.dumps(asks))


def match(g0, us, trades, side0=0, result=0):
    """g0: [(t, bid, ask)] for global outcome 0 (outcome 1 mirrored); us: [(t, book)]; trades: [(t, price, qty, taker)]"""
    g = {0: pd.DataFrame([dict(ts=T + t, bid=b, ask=a) for t, b, a in g0]),
         1: pd.DataFrame([dict(ts=T + t, bid=round(1 - a, 4), ask=round(1 - b, 4)) for t, b, a in g0])}
    usdf = pd.DataFrame([dict(ts=T + t, **b) for t, b in us])
    tr = pd.DataFrame([dict(ts=T + t, price=p, qty=q, taker_side=s) for t, p, q, s in trades], columns=["ts", "price", "qty", "taker_side"])
    return S.Match("c1", side0, result, T, g, usdf, tr, UP)


def test_quote_joins_the_queue_then_fills_and_a_trade_through_fills_the_rest():
    m = match([(0, 0.59, 0.61)], [(-1, book([[0.58, 20], [0.57, 50]], [[0.62, 10]]))],
              [(5, 0.58, 25, "ORDER_SIDE_SELL"), (6, 0.58, 1, "ORDER_SIDE_BUY"), (7, 0.57, 3, "ORDER_SIDE_SELL")])
    f = S.simulate(m, 0.02, 0.25)
    assert [(x["team"], x["price"], x["contracts"]) for x in f] == [(0, 0.58, 5), (0, 0.58, 5)]
    d = S.score(m, f)
    assert d["pnl"].sum() == 10 * (1 - 0.58) and abs(d["mark10"].sum() - 10 * (0.60 - 0.58)) < 1e-9


def test_a_fast_reaction_pulls_the_bid_before_a_stale_fill_and_a_slow_one_does_not():
    g = [(0, 0.59, 0.61), (10, 0.49, 0.51)]
    us = [(-1, book([[0.57, 5]], [[0.62, 10]]))]
    tr = [(10.3, 0.58, 10, "ORDER_SIDE_SELL")]          # a seller hits a 58c bid 0.3s after global fell 10c
    fast, slow = S.simulate(match(g, us, tr, result=1), 0.02, 0.1), S.simulate(match(g, us, tr, result=1), 0.02, 0.5)
    assert fast == [] and [(x["price"], x["contracts"]) for x in slow] == [(0.58, 10)]
    d = S.score(match(g, us, tr, result=1), slow)
    assert abs(d["mark10"].sum() - 10 * (0.50 - 0.58)) < 1e-9 and d["pnl"].sum() == -5.8


def test_a_short_team_rests_as_an_offer_on_the_long_book():
    # Global outcome 0 is US short (side0 = 1): our 58c bid for it is a long offer at 42c, filled by takers buying long.
    m = match([(0, 0.59, 0.61)], [(-1, book([[0.38, 10]], [[0.42, 4], [0.43, 9]]))],
              [(2, 0.42, 3, "ORDER_SIDE_BUY"), (3, 0.42, 6, "ORDER_SIDE_BUY"), (4, 0.42, 6, "ORDER_SIDE_SELL")], side0=1)
    f = S.simulate(m, 0.02, 0.25)
    assert [(x["team"], x["price"], x["contracts"]) for x in f] == [(0, 0.58, 5)]


def test_no_quote_when_it_would_cross_the_ask_or_the_side_is_an_underdog():
    cross = match([(0, 0.59, 0.61)], [(-1, book([[0.55, 5]], [[0.57, 10]]))], [(2, 0.55, 5, "ORDER_SIDE_SELL")])
    assert [x for x in S.simulate(cross, 0.02, 0.25) if x["team"] == 0] == []
    dog = match([(0, 0.29, 0.31)], [(-1, book([[0.27, 0]], [[0.33, 10]]))], [(2, 0.20, 5, "ORDER_SIDE_SELL")])
    assert [x for x in S.simulate(dog, 0.02, 0.25) if x["team"] == 0] == []


def test_once_a_team_fills_the_other_is_never_quoted_and_the_cap_holds():
    trades = [(t, 0.50, 100, "ORDER_SIDE_SELL") for t in range(1, 20)] + [(t + 0.5, 0.52, 100, "ORDER_SIDE_BUY") for t in range(1, 20)]
    g = [(t, 0.59, 0.61) if t % 2 else (t, 0.585, 0.605) for t in range(0, 20)]
    m = match(g, [(-1, book([[0.55, 0]], [[0.62, 10]]))], trades)
    f = S.simulate(m, 0.02, 0.25)
    assert {x["team"] for x in f} == {0} and sum(x["contracts"] for x in f) == S.MAX_TEAM


def test_verdict_collects_until_the_first_look():
    assert S.verdict({}, T, T + 3 * 86400)["verdict"] == "collecting"


# -- stored scoring and the dashboard tab -----------------------------------------------------------

def logged_db(tmp_path, result=0):
    """mm.db with one settled match whose 58c bid fills, and pmus.db with its result."""
    import sqlite3
    import pmus_logger
    db, pdb = str(tmp_path / "mm.db"), str(tmp_path / "pmus.db")
    m = L.MmDB(db)
    m.upsert_links([dict(cid="c1", slug="aec-cs2-a-b", game="cs2", side0=0, tok0="111", tok1="222", start_ts=T, name0="A", name1="B")], T)
    m.write({"mm_conn": [(T - 100, "global", 1, ""), (T - 100, "us", 1, "")],
             "mm_g": [(T, T, "c1", 0, 0.59, 0.61), (T, T, "c1", 1, 0.39, 0.41)],
             "mm_us": [(T - 1, None, "aec-cs2-a-b", "MARKET_STATE_OPEN", json.dumps([[0.58, 0]]), json.dumps([[0.62, 10]]))],
             "mm_us_trades": [("X1", T + 5, None, "aec-cs2-a-b", 0.57, 50.0, "ORDER_SIDE_SELL", "ORDER_SIDE_BUY", "", "")]})
    m.set_status(started_ts=T - 100, updated_ts=__import__("time").time(), links=1, g_msgs=2, us_msgs=2, g_rows=2, us_rows=1, us_trades=1, errors=0)
    m.close()
    con = sqlite3.connect(pdb)
    con.executescript(pmus_logger.SCHEMA)
    con.execute("INSERT INTO pmus_matches (cid, slug, game, side0, start_ts, result) VALUES ('c1', 'aec-cs2-a-b', 'cs2', 0, ?, ?)", (T, result))
    con.commit()
    con.close()
    return db, pdb


def test_update_scores_each_settled_match_once_into_stored_fills(tmp_path):
    db, pdb = logged_db(tmp_path)
    assert S.update(db, pdb) == 1 and S.update(db, pdb) == 0
    cells = S.stored_cells(db)
    f = cells[(0.02, 0.25)]
    assert len(f) == 1 and f["price"].iloc[0] == 0.58 and f["contracts"].iloc[0] == 10 and abs(f["pnl"].iloc[0] - 4.2) < 1e-9
    assert cells[(0.01, 0.25)]["price"].iloc[0] == 0.59
    # 57c / 56c sit below the only level the book shows: by the rule they fill only on trades through them, and 57c isn't
    assert len(cells[(0.03, 0.25)]) == 0 and len(cells[(0.04, 0.25)]) == 0
    assert S.scored_matches(db) == 1 and "1 settled matches scored" in S.report(db, pdb)


def test_unsettled_matches_show_as_pending_and_move_to_scored_once_settled(tmp_path, monkeypatch):
    db, pdb = logged_db(tmp_path, result=None)
    assert S.update(db, pdb) == 0 and not any(len(f) for f in S.stored_cells(db).values())
    p = S.stored_pending(db).set_index(["k", "lat"])
    assert len(p) == 16 and p.loc[(0.02, 0.25), "fills"] == 1 and p.loc[(0.02, 0.25), "cost"] == 5.8
    assert p.loc[(0.03, 0.25), "fills"] == 0
    con = sqlite3.connect(pdb)
    with con:
        con.execute("UPDATE pmus_matches SET result = 0")
    con.close()
    assert S.update(db, pdb) == 1
    assert S.stored_pending(db)["fills"].sum() == 0 and len(S.stored_cells(db)[(0.02, 0.25)]) == 1


def test_maker_tab_shows_fills_waiting_for_results(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    db, pdb = logged_db(tmp_path, result=None)
    S.update(db, pdb)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DASHBOARD_DB", str(tmp_path / "lag.db"))
    monkeypatch.setenv("DASHBOARD_MM_DB", db)
    monkeypatch.setenv("DASHBOARD_READONLY", "1")
    monkeypatch.delenv("ODDSPAPI_API_KEY", raising=False)
    at = AppTest.from_file(str(Path(__file__).parent.parent / "dashboard.py"), default_timeout=60).run()
    assert not at.exception
    assert any("Waiting for results at 0.25s" in m.value for m in at.markdown)
    w = next(d.value for d in at.dataframe if "Markout 60s so far" in d.value.columns)
    assert list(w["Fills"]) == [1, 1, 0, 0] and w["Bought"].iloc[1] == 5.8


def test_maker_tab_shows_the_log_and_the_cells(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    db, pdb = logged_db(tmp_path)
    S.update(db, pdb)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DASHBOARD_DB", str(tmp_path / "lag.db"))
    monkeypatch.setenv("DASHBOARD_MM_DB", db)
    monkeypatch.setenv("DASHBOARD_READONLY", "1")   # as on the server; the sidebar sim form is not under test
    monkeypatch.delenv("ODDSPAPI_API_KEY", raising=False)
    at = AppTest.from_file(str(Path(__file__).parent.parent / "dashboard.py"), default_timeout=60).run()
    assert not at.exception and "Maker test" in [t.label for t in at.tabs]
    assert any("Logging" in s.value for s in at.success)
    labels = {m.label for m in at.metric}
    assert "Settled matches scored" in labels and "Best K so far at 0.25s (in-sample)" in labels
    assert all(f"K = {k}c held ROI" in labels for k in (1, 2, 3, 4))
    roi = {m.label: m.value for m in at.metric}
    assert roi["K = 3c held ROI"] == "—" and roi["K = 1c held ROI"] != "—"
    assert {"Held ROI", "Markout 300s"} <= set(at.dataframe[0].value.columns)
    grid = next(d.value for d in at.dataframe if "Markout 300s" in d.value.columns)
    assert len(grid) == 16 and grid["Fills"].sum() == 8           # K 1c and 2c fill at every latency
    assert {Path(o).name for o in at.sidebar.selectbox[0].options} == {"lag.db"} or not at.sidebar.selectbox
    exp = next(t for t in at.table if "Experiment" in str(t.value.index.name))
    assert "Polymarket US resting orders, pulled within 0.25s (simulated)" in exp.value.index
