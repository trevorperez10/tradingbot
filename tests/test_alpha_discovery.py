"""research/alpha_discovery: the pieces that could quietly give a wrong answer."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

HERE = Path(__file__).resolve().parents[1] / "research" / "alpha_discovery"
NAMES = ("common", "before", "panel", "inside", "late", "hidden", "combos", "combos_fetch", "confirm", "our_fills", "predict_pro", "pregame", "combos_check", "early", "dodge_forward")


@pytest.fixture
def m(monkeypatch):
    """Other studies have modules with the same names: load ours by path and put things back."""
    old = {n: sys.modules.pop(n, None) for n in NAMES}
    monkeypatch.syspath_prepend(str(HERE))
    yield lambda n: __import__(n)
    for n in NAMES:
        sys.modules.pop(n, None)
        if old[n] is not None:
            sys.modules[n] = old[n]


def book(rows):
    a = np.array(rows, float)
    return dict(t=a[:, 0], bid=a[:, 1], ask=a[:, 2], open=np.ones(len(a)))


def prints(rows):
    a = np.array(rows, float).reshape(-1, 4)
    return dict(t=a[:, 0], px=a[:, 1], qty=a[:, 2], buy=a[:, 3] == 1)


def test_inside_fills_first_in_line_and_counts_run_overs(m):
    s = m("inside").simulate
    b = book([(0, .40, .50), (10, .40, .50), (20, .30, .41), (21, .30, .41)])
    # a seller at 0.40 hits our 0.41 bid; at t=20 the ask drops onto 0.41 and takes the rest
    r = s(b, prints([(5, .40, 4, 0)]), 0.05, 0.25)
    assert [(x[1], round(x[2], 2), x[3], x[4]) for x in r if x[1] == 1] == [(1, .41, 4, 0), (1, .41, 10, 1)]
    assert s(b, prints([(5, .40, 4, 0)]), 0.15, 0.25) == []                    # spread not wide enough: no quote
    assert not [x for x in s(b, prints([(0.1, .40, 4, 0)]), 0.05, 0.25) if x[0] < 1]      # not there yet


def test_inside_respects_the_position_cap(m):
    b = book([(0, .40, .50), (1000, .40, .50)])
    r = m("inside").simulate(b, prints([(10 * k, .40, 10, 0) for k in range(1, 20)]), 0.05, 0.25, net_cap=30)
    assert sum(x[1] * x[3] for x in r) == 30


def test_late_waits_for_the_queue(m):
    s = m("late").simulate
    z = lambda *a: [np.array(x, float) for x in a]
    t, bid, bq, ask, op = z([0, 1, 2], [.96, .96, .96], [100, 100, 100], [.97, .97, .97], [1, 1, 1])
    k = dict(lo=.95, hi=.99, cap=50, lat=.25)
    assert s(t, bid, bq, ask, op, *z([3], [.96], [90]), **k) == []             # 100 ahead of us, 90 traded
    assert s(t, bid, bq, ask, op, *z([3, 4], [.96, .96], [90, 30]), **k) == [(4.0, .96, 20.0, 0)]
    assert s(t, bid, bq, ask, op, *z([3], [.95], [1]), **k) == [(3.0, .96, 50, 1)]       # traded through: run over in full


def test_features_never_see_the_current_order(m):
    f = m("before").features
    n = 30
    base = dict(slug="a", team=0, px=.5, fair=.5, lead10=.5, best=.5, other=.51, q_own=1., q_opp=1., d_own=5., d_opp=5., la=.51, lb=.5, start_ts=0.)
    old = pd.DataFrame([dict(base, t=float(k), tc="pro" if k % 2 else "open") for k in range(n)])
    # one order, five fills a millisecond apart: whether it is a pro must not change any of its own features
    mk = lambda tc: f(pd.concat([old, pd.DataFrame([dict(base, t=100 + k / 1000, tc=tc) for k in range(5)])], ignore_index=True)).tail(5)
    c = ["since_pro", "since_ret", "pro_share_sofar"]
    a, b = mk("pro")[c], mk("open")[c]
    pd.testing.assert_frame_equal(a, b)
    assert a["pro_share_sofar"].iloc[-1] == 0.5 and a["since_pro"].iloc[0] == pytest.approx(71) and a["since_ret"].iloc[0] == pytest.approx(72)


def test_trade_id_counter_steps_by_three_inside_an_order(m):
    c = m("hidden").count
    ids = ["E5EQJM0G5689", "E5EQJM0G7688", "E5EQJM0G768B", "E5EQJM0G968A", "E5EQJM0GB689"]
    assert set(np.diff([c(i) for i in ids])) == {3}


def test_combo_fair_is_the_product_of_the_legs(m):
    C = m("combos")
    t = pd.DataFrame(dict(win=[1, 1], legs=[[("X-26DEC01AB-A", "yes"), ("Y-26DEC01CD-C", "no")], [("X-26DEC01AB-A", "yes"), ("Z-26DEC01AB-T", "yes")]]))
    q = pd.DataFrame(dict(win=[1, 1], leg=["X-26DEC01AB-A", "Y-26DEC01CD-C"], bid=[.5, .2], ask=[.6, .3]))
    r = C.fair(t, q)
    assert r["fair"].iloc[0] == pytest.approx(.55 * .75) and r["all_asks"].iloc[0] == pytest.approx(.6 * .8)
    assert np.isnan(r["fair"].iloc[1])                                         # a leg without a price: no fair value
    assert C.game("X-26DEC01AB-A") == C.game("Z-26DEC01AB-T") != C.game("Y-26DEC01CD-C")


def test_diff_matches_plain_means(m):
    r = np.random.default_rng(0)
    x = pd.DataFrame(dict(cid=np.repeat(range(40), 5), contracts=r.uniform(1, 9, 200), v=r.normal(0, .1, 200)))
    k = pd.Series(r.random(200) < .5)
    a, b, d, t = m("confirm").diff(x, k, "v")
    w = lambda y: 100 * (y["contracts"] * y["v"]).sum() / y["contracts"].sum()
    assert a == pytest.approx(w(x[k])) and d == pytest.approx(w(x[k]) - w(x[~k])) and abs(t) < 5


def test_nothing_here_can_send_an_order():
    for p in HERE.glob("*.py"):
        s = p.read_text()
        assert "import executor" not in s and ".post(" not in s and "require_live" not in s, p.name


def test_reserved_matches_are_never_read(m):
    P = m("panel")
    assert P.END == pd.Timestamp("2026-12-28", tz="UTC").timestamp() and "start_ts\"] < END" in (HERE / "panel.py").read_text()


def test_pregame_waits_behind_the_queue_and_is_run_over_in_full(m):
    s = m("pregame").simulate
    # (t, kind, side, price, qty, ask, open): side 0 best bid 0.50 x 100, side 1 not quotable
    bk = lambda t, p, q, a: (t, 1, 0, p, q, a, 1)
    tr = lambda t, p, q: (t, 0, 0, p, q, 0, 1)
    # 100 ahead of us; 90 trade (nothing), then 15 (5 for us), then a trade below our price takes the other 15
    r = s([bk(0, .50, 100, .51), bk(1, .50, 100, .51), tr(2, .50, 90), tr(3, .50, 15), tr(4, .49, 1)], "join")
    assert [(x[2], round(x[3], 6), x[4], x[5]) for x in r] == [(.50, 5, 0, 100), (.50, 15, 1, 100)]
    # people ahead cancelling moves us up: the book now shows 10, so 12 traded leaves 2 for us
    r = s([bk(0, .50, 100, .51), bk(1, .50, 10, .51), tr(2, .50, 12)], "join")
    assert [round(x[3], 6) for x in r] == [2]
    # nothing rests before LAT has passed
    assert s([bk(0, .50, 0, .51), tr(.1, .50, 50)], "join") == []


def test_pregame_stops_at_the_net_limit(m):
    s = m("pregame").simulate
    ev = [(0, 1, 0, .50, 0, .51, 1)] + [(i, 0, 0, .49, 1, 0, 1) for i in range(1, 30)]
    assert sum(x[3] for x in s(ev, "join")) == 60


def test_combo_sample_keeps_periods_apart_and_caps_the_sellers_money(m):
    c = m("combos_check")
    t = pd.DataFrame(dict(win=[c.CUT - 10, c.CUT, c.CUT], pay=[0.0, 1.0, 0.0], taker=["yes", "yes", "no"], allowed_leg_misses=[0, 0, 0], yes=[.5, .2, .2], qty=[1000, 10, 10], same=False, day="d"))
    a, b = c.sample(t, True), c.sample(t, False)
    assert len(a) == 1 and len(b) == 1 and a["w"].iloc[0] == 100 and b["pnl"].iloc[0] == pytest.approx(-.8)


def test_early_order_queue(m):
    e = m("early")
    lv = e.levels("[[0.5,10],[0.49,20],[0.47,5],[0.46,1],[0.45,2]]")
    assert (e.shown(lv, .49), e.shown(lv, .48), e.shown(lv, .44), e.shown(lv[:2], .44)) == (20, 0, np.inf, 0)
    a = lambda *x: np.array(x, float)
    bt, ask = a(0, 5, 20), a(.51, .51, .51)
    go = lambda sz, tr, ask=ask, end=100: e.rest(.49, bt, sz, ask, *(a(*c) for c in zip(*tr)), 1.0, end)
    # 20 ahead; 15 trade, then 8 (3 for us), then a trade below takes the rest
    assert go(a(20, 20, 20), [(6, .49, 15), (7, .49, 8), (8, .48, 1)]) == [(7, 3, 0), (8, 17, 1)]
    # cancellations ahead of us count, trades above our price don't, nothing after the end
    assert go(a(20, 4, 4), [(4, .50, 99), (6, .49, 6)]) == [(6, 2, 0)]
    assert go(a(20, 4, 4), [(6, .49, 6)], end=5.5) == []
    # out of view = endless until it is shown
    assert go(a(np.inf, np.inf, 0), [(6, .49, 500), (21, .49, 3)]) == [(21, 3, 0)]
    # the ask comes down onto us
    assert go(a(20, 20, 20), [(30, .49, 1)], ask=a(.51, .51, .49)) == [(20, 20, 1)]
