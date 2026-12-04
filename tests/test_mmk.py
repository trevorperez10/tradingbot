import json
import math
import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

import arb_logger as A
import mm_sim
import mmk_logger as L
import mmk_sim as S

T = 1_800_000_000.0


def test_neither_module_can_trade():
    src = "".join(Path(m.__file__).read_text() for m in (L, S))
    for bad in (".post(", "/orders", "portfolio", "PmusTrader", "LiveTrader", "DemoTrader", "real_money", "pmus_trader"):
        assert bad not in src, bad


def test_rule_constants_are_frozen():
    assert S.K_GRID == (0.01, 0.02, 0.03, 0.04) and S.LAT_GRID == (0.25, 0.5, 1.5) and S.PRIMARY_LAT == 0.25
    assert S.HORIZONS == (10, 60, 300) and (S.LOOK_DAYS, S.MIN_FIRST_LOOK, S.MIN_TRAIN) == ((7, 14, 21), 100, 30)
    assert (S.T_HELD, S.T_MARK, S.MIN_PER_DAY) == (2.5, 3.0, 10.0) and S.CONTROL == ("esports",)
    assert S.simulate is mm_sim.simulate        # the same fill engine as the global-anchored test


def link(pairs, grp="tennis"):
    us = A.USEvent("ev-1", grp, "atp-2026", "A vs B", T, False, False, date(2027, 1, 15), [p.outcome for p in pairs], {})
    return A.Link(us, A.KEvent("KXATPMATCH-X", "KXATPMATCH", "", None, None, []), pairs, "name", 100.0)


def test_links_map_each_us_market_to_its_long_and_short_kalshi_tickers():
    two = link([A.Pair(A.USOutcome("a", ["A"], "m1", "long_ask"), "K-A", "A"),
                A.Pair(A.USOutcome("b", ["B"], "m1", "short_bid"), "K-B", "B")])
    soc = link([A.Pair(A.USOutcome("h", ["H"], "s-h", "long_ask"), "K-H", "H"), A.Pair(A.USOutcome("draw", ["Draw"], "s-draw", "long_ask"), "K-T", "Tie"),
                A.Pair(A.USOutcome("w", ["W"], "s-w", "long_ask"), "K-W", "W")], grp="soccer")
    rows = {r["slug"]: r for r in L.links_from([two, soc])}
    assert (rows["m1"]["k_long"], rows["m1"]["k_short"], rows["m1"]["us_event"]) == ("K-A", "K-B", "ev-1")
    assert (rows["s-draw"]["k_long"], rows["s-draw"]["k_short"], rows["s-draw"]["grp"]) == ("K-T", None, "soccer") and len(rows) == 4


def ob(bid, bsz, ask, asz):
    lv = lambda p, q: SimpleNamespace(price=p, size=q)
    return SimpleNamespace(yes_bids=[lv(bid, bsz)] if bid else [], yes_asks=[lv(ask, asz)] if ask else [])


def logger(start=T - 60):
    lg = L.MmkLogger(db=None, links_fn=lambda: [], us_headers=lambda: {}, wall=lambda: T)
    lg.set_links([dict(slug="m1", us_event="ev-1", grp="tennis", start_ts=start, k_long="K-A", k_short="K-B"),
                  dict(slug="m2", us_event="ev-2", grp="nba", start_ts=T + 3600, k_long="K-C", k_short=None)])
    return lg


def test_kalshi_rows_only_on_change_and_polls_at_two_speeds():
    lg = logger()
    assert lg.due(T) == ["K-A", "K-B", "K-C"]
    lg.on_kalshi({"K-A": ob(0.60, 10, 0.61, 5), "K-B": ob(0.39, 5, 0.40, 10), "K-C": ob(0.30, 1, 0.32, 1)}, T)
    lg.on_kalshi({"K-A": ob(0.60, 10, 0.61, 5), "K-B": ob(0.39, 5, 0.41, 10)}, T + 1)
    assert [r[:2] for r in lg.buf["mk_k"]] == [(T, "K-A"), (T, "K-B"), (T, "K-C"), (T + 1, "K-B")]
    assert lg.buf["mk_k"][0] == (T, "K-A", 0.60, 10.0, 0.61, 5.0)
    assert lg.due(T + 2.0) == ["K-A", "K-B"]           # in play every 1s; pre-match K-C every 5s
    assert lg.due(T + 5.0)[-1] == "K-C" and lg.due(T + 5.0) == ["K-A", "K-B", "K-C"]
    assert lg.in_play_tickers(T) == {"K-A", "K-B"}


def test_kalshi_feed_goes_down_after_three_seconds_without_a_poll():
    lg = logger()
    lg.k_health(T, True)
    lg.k_health(T + 2, False)
    lg.k_health(T + 4, False)
    assert [(r[1], r[2]) for r in lg.buf["mm_conn"]] == [("kalshi", 1), ("kalshi", 0)]


def test_complement_frame_is_the_other_sides_view():
    d = S.kalshi_frame(pd.DataFrame(dict(ts=[1.0], bid=[0.60], ask=[0.62])), complement=True)
    assert (d.loc[0, "bid"], d.loc[0, "ask"]) == (0.38, 0.40)
    assert S.payout(1.0, 0) == 1.0 and S.payout(1.0, 1) == 0.0 and S.payout(0.4, 1) == 0.6 and S.payout(None, 0) is None


def write_db(path, settlement=1.0):
    db = L.MmkDB(str(path))
    db.upsert_links([dict(slug="m1", us_event="ev-1", grp="tennis", title="A vs B", start_ts=T, k_long="K-A", k_short="K-B",
                          name_long="A", name_short="B", method="name", score=100.0)], T)
    book = lambda b, a: ("MARKET_STATE_OPEN", json.dumps(b), json.dumps(a))
    db.write({"mk_k": [(T, "K-A", 0.59, 10, 0.61, 10), (T, "K-B", 0.39, 10, 0.41, 10), (T + 400, "K-A", 0.64, 10, 0.66, 10)],
              "mm_us": [(T - 1, None, "m1") + book([[0.58, 20]], [[0.62, 10]])],
              "mm_us_trades": [("x1", T + 5, None, "m1", 0.58, 25, "ORDER_SIDE_SELL", "ORDER_SIDE_BUY", None, None)],
              "mm_conn": [(T - 10, "kalshi", 1, ""), (T - 10, "us", 1, "")]})
    db.con.executescript(S.SIM_SCHEMA)
    with db.con:
        db.con.execute("INSERT INTO mk_results VALUES ('m1', ?, ?)", (settlement, T))
    db.close()


def test_update_scores_a_settled_market_once_with_kalshi_as_the_fair(tmp_path):
    p = tmp_path / "mmk.db"
    write_db(p)
    assert S.update(str(p), now=T + 9000) == 1 and S.update(str(p), now=T + 9001) == 0
    cells = S.stored_cells(str(p))
    d = cells[(0.02, 0.25)]
    # fair 0.60 -> bid 0.58 behind 20 shown; a 25-lot sell at 0.58 fills 5. Long won: +0.42 a contract; 300s markout to 0.60.
    assert list(d["contracts"]) == [5] and d["cid"].iloc[0] == "ev-1" and abs(d["pnl"].iloc[0] - 5 * 0.42) < 1e-9
    assert abs(d["mark60"].iloc[0] - 5 * 0.02) < 1e-9
    assert S.stored_cells(str(p), control=True)[(0.02, 0.25)].empty
    assert "Leader groups" in S.report(str(p), now=T + 9000) and "collecting" in S.report(str(p), now=T + 9000)


def test_verdict_collects_until_the_first_look():
    assert S.verdict({}, T, T + 3 * 86400)["verdict"] == "collecting"


def test_us_feed_is_up_only_while_every_socket_is():
    lg = logger()
    lg._us_need, lg._us_up = {0, 1}, set()
    lg.us_mark(0, True)
    lg.us_mark(1, True)
    lg.us_mark(0, False, "drop")
    lg.us_mark(1, False)
    assert [(r[1], r[2]) for r in lg.buf["mm_conn"]] == [("us", 1), ("us", 0)]


def test_maker_tab_shows_the_kalshi_anchored_section(monkeypatch, tmp_path):
    from streamlit.testing.v1 import AppTest
    p = tmp_path / "mmk.db"
    write_db(p)
    S.update(str(p), now=T + 9000)
    db = L.MmkDB(str(p))
    db.set_status(started_ts=T, updated_ts=T, links=1, errors=0)
    db.close()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DASHBOARD_DB", str(tmp_path / "lag.db"))
    monkeypatch.setenv("DASHBOARD_MMK_DB", str(p))
    monkeypatch.delenv("DASHBOARD_MM_DB", raising=False)
    monkeypatch.setenv("DASHBOARD_READONLY", "1")
    monkeypatch.delenv("ODDSPAPI_API_KEY", raising=False)
    at = AppTest.from_file(str(Path(__file__).parent.parent / "dashboard.py"), default_timeout=60).run()
    assert not at.exception
    grid = next(d.value for d in at.dataframe if "± (by event)" in d.value.columns)
    assert len(grid) == 24 and grid[grid["Group"] == "Kalshi leads"]["Fills"].sum() > 0
    exp = next(t for t in at.table if "Experiment" in str(t.value.index.name))
    assert "Polymarket US resting orders priced off Kalshi, non-esports (simulated)" in exp.value.index
    assert "Polymarket US two-sided market making priced off Kalshi (simulated)" in exp.value.index
    assert any("Round-trip P&L" in d.value.columns for d in at.dataframe)


# -- two-sided variant ------------------------------------------------------------------------------

def two_match(g0, us_bids, us_asks, trades):
    g = {0: pd.DataFrame([dict(ts=T + t, bid=b, ask=a) for t, b, a in g0]),
         1: pd.DataFrame([dict(ts=T + t, bid=round(1 - a, 4), ask=round(1 - b, 4)) for t, b, a in g0])}
    us = pd.DataFrame([dict(ts=T - 1, state="MARKET_STATE_OPEN", bids=json.dumps(us_bids), asks=json.dumps(us_asks))])
    tr = pd.DataFrame([dict(ts=T + t, price=p, qty=q, taker_side=s) for t, p, q, s in trades], columns=["ts", "price", "qty", "taker_side"])
    return mm_sim.Match("m1", 0, None, T, g, us, tr, [(T - 1000, math.inf)])


def test_two_sided_round_trip_locks_the_spread_whoever_wins():
    m = two_match([(0, 0.59, 0.61)], [[0.58, 0]], [[0.62, 0]],
                  [(5, 0.58, 10, "ORDER_SIDE_SELL"), (6, 0.62, 10, "ORDER_SIDE_BUY")])
    f = S.simulate_two_sided(m, 0.02, 0.25)
    assert [(x["team"], x["price"], x["contracts"]) for x in f] == [(0, 0.58, 10), (1, 0.38, 10)]
    for settle in (1.0, 0.0, 0.5):
        d = S.score(m, f, settle).assign(slug="m1")
        assert abs(d["pnl"].sum() - 10 * (1 - 0.58 - 0.38)) < 1e-9
    rt = S.round_trips(S.score(m, f, 1.0).assign(slug="m1"))
    assert rt["matched_share"] == 1.0 and abs(rt["matched_pnl"] - 0.4) < 1e-9 and abs(rt["leftover_pnl"]) < 1e-9
    assert [x["team"] for x in S.simulate(m, 0.02, 0.25)] == [0]          # one-sided stops after the first fill


def test_two_sided_inventory_cap_and_underdog_quotes():
    sells = [(t, 0.58, 100, "ORDER_SIDE_SELL") for t in range(1, 30)]
    g = [(t, 0.59, 0.61) if t % 2 else (t, 0.585, 0.605) for t in range(0, 30)]
    f = S.simulate_two_sided(two_match(g, [[0.55, 0]], [[0.62, 0]], sells), 0.02, 0.25)
    assert {x["team"] for x in f} == {0} and sum(x["contracts"] for x in f) == S.MAX_NET
    dog = two_match([(0, 0.29, 0.31)], [[0.27, 0]], [[0.33, 0]], [(2, 0.28, 5, "ORDER_SIDE_SELL")])
    assert [(x["team"], x["price"]) for x in S.simulate_two_sided(dog, 0.02, 0.25)] == [(0, 0.28)]
    assert S.simulate(dog, 0.02, 0.25) == []                              # the one-sided rule skips sides under 35%


def test_update_stores_the_two_sided_fills_separately(tmp_path):
    p = tmp_path / "mmk.db"
    write_db(p)
    S.update(str(p), now=T + 9000)
    one, two = S.stored_cells(str(p))[(0.02, 0.25)], S.stored_cells(str(p), two_sided=True)[(0.02, 0.25)]
    assert len(one) == 1 and len(two) >= 1 and "verdict (two-sided)" in S.report(str(p), now=T + 9000)
