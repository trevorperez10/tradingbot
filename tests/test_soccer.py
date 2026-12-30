"""research/soccer: reading goals from prices, the quiet-minute window, prices scaled to add to 1, and the study's verdict."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

R = Path(__file__).resolve().parents[1] / "research"
sys.path[:0] = [str(R / "soccer"), str(R / "tennis_edge"), str(R / "triangulation")]
import goal_study as St  # noqa: E402
import goals as G  # noqa: E402
import quotes as S  # noqa: E402


def market(steps, start=1000.0):
    """steps: (time, mid) of Kalshi's own market, 1c wide, one row a second in between."""
    ts = np.arange(0, 2000.0)
    m = np.select([ts >= t for t, _ in reversed(steps)], [p for _, p in reversed(steps)])
    k = np.column_stack([ts, m - .005, np.full(len(ts), 100.0), m + .005, np.full(len(ts), 100.0)])
    row = lambda t, p: np.r_[t, 1, p - .005, [np.nan] * 4, 50, [np.nan] * 4, p + .005, [np.nan] * 4, 50, [np.nan] * 4]
    return dict(slug="x-y-z", ev="x-y", tour="x", draw=False, start=start, pay=1.0, k0=k, k1=np.column_stack([ts, 1 - k[:, 3], k[:, 4], 1 - k[:, 1], k[:, 2]]), others=[],
                us=np.array([row(t, p) for t, p in zip(ts, m)]), tr=np.empty((0, 4)))


def test_goals_are_big_fast_moves_after_kickoff_seen_once():
    d = market([(0, .40), (500, .60), (1200, .55), (1300, .70), (1340, .80), (1600, .60)])
    assert G.goals(d).tolist() == [1300.0, 1600.0]               # before kick-off, 5c and a second move 40s later don't count
    e = market([(0, .5)])
    e["others"] = [market([(0, .30), (1500, .20)])["k0"][:, [0, 1, 3]]]
    assert G.goals(e).tolist() == [1500.0]                       # any of the three markets shows it


def test_quotes_exist_only_in_the_minute_after_a_goal():
    d = market([(0, .40), (1300, .50)])
    x = S.Book(d, [(0, 3000)])
    x.jt = G.goals(d)
    e = S.Q.quotes(x, St.MAIN["D1"])
    on = e[~np.isnan(e[:, 1])]
    assert on[0, 0] == pytest.approx(1305.25) and on[0, 1:] == pytest.approx([.46, .46])
    assert np.isnan(e[-1, 1]) and e[-1, 0] == pytest.approx(1360.25)


def test_three_way_prices_are_scaled_to_one():
    d = market([(0, .50)])
    d["others"] = [market([(0, p)])["k0"][:, [0, 1, 3]] for p in (.30, .25)]
    assert S.Book(d, [(0, 3000)]).S[-1] == pytest.approx(.5 / 1.05)
    d["others"] = d["others"][:1]
    assert np.isnan(S.Book(d, [(0, 3000)]).S).all()


def fills(n=30, m300=.55, m1800=.52, payout=.52, placebo=.50):
    r = [dict(ev=f"e{i}", start=i, cell=c, contracts=10.0, price=.5, m300=(placebo if "placebo" in c else m300) + .01 * (i % 2), m1800=m1800, payout=payout) for i in range(n) for c in St.CELLS]
    return pd.DataFrame(r)


def test_verdict_needs_every_check():
    assert {s for _, s, _, _ in St.verdict(fills()).values()} == {"PASS"}
    for bad in (dict(m300=.48), dict(m1800=.49), dict(payout=.49), dict(placebo=.60)):
        assert {s for _, s, _, _ in St.verdict(fills(**bad)).values()} == {"FAIL"}
    assert {s for _, s, _, _ in St.verdict(fills(20)).values()} == {"NO VERDICT"}


# --- Kalshi, from its public trades ---
def tape(*r):
    return np.array(r, float).reshape(-1, 4)


def test_best_prices_from_trades_need_both_sides_recent_and_uncrossed():
    import kalshi_goals as K
    ts, bid, ask, mid = K.best(tape((0, .50, 1, 1), (1, .48, 1, 0), (5, .51, 1, 1), (12, .52, 1, 1), (13, .52, 1, 0), (14, .45, 1, 0)))
    assert np.isnan(mid[0]) and mid[1:3] == pytest.approx([.49, .495])
    assert np.isnan(mid[3:]).all()                                # the last sale is 11s old; then crossed; then 7c wide


def test_kalshi_bid_waits_for_a_goal_and_fills_only_past_its_price():
    import kalshi_goals as K
    K.Q.build_lib()
    quiet = [(t, p, 1, b) for t in range(0, 100, 2) for p, b in ((.41, 1), (.40, 0))]
    after = [(t + d, p, 1, b) for t in range(100, 170, 2) for d, p, b in ((0, .51, 1), (.5, .50, 0))]
    x = [(120.7, .46, 7, 0), (130.7, .45, 7, 0), (164.7, .30, 50, 0)]            # at our price: no; past it: yes; after the window: no
    t = tape(*sorted(quiet + after + x))
    ts, bid, ask, mid = K.best(t)
    g = K.goal_times([(ts, bid, ask, mid, t[:, 1])])
    assert len(g) == 1 and 100 <= g[0] <= 101
    z, _ = K.Q.engine(K.events(ts, mid, g, dict(k=.04, window=(5, 60))), K.pseudo(ts, bid, ask), t, through=1)
    assert z.tolist() == [[130.7, 0, pytest.approx(.46), 7.0]]
    late = K.Q.engine(K.events(ts, mid, g, dict(k=.04, window=(5, 60), lat=40.0)), K.pseudo(ts, bid, ask), t, through=1)[0]
    assert late[:, 0].tolist() == [164.7]                          # arriving 40s late it misses the first sale and is still there for the collapse


def test_a_stale_kalshi_price_pulls_the_bid():
    import kalshi_goals as K
    t = tape((0, .30, 1, 1), (.1, .29, 1, 0), (11, .51, 1, 1), (11.1, .50, 1, 0), (60, .51, 1, 1))
    ts, _, _, mid = K.best(t)
    e = K.events(ts, mid, np.array([11.0]), dict(k=.04, window=(0, 60)))
    on = e[~np.isnan(e[:, 1])]
    assert len(on) == 1 and on[0, 0] == pytest.approx(11.35) and np.isnan(e[-1, 1]) and e[-1, 0] == pytest.approx(21.35)


def test_candidate_minutes_become_merged_spans():
    import kalshi_fetch as F
    c = pd.DataFrame([dict(ticker=k, t=60.0 * i, bid=p - .005, ask=p + .005) for i in range(1, 30) for k, p in (("a", .4 if i < 10 else .5), ("b", .3 if i < 11 else .2))])
    assert F.spans(c) == [[525, 725, "main"], [825, 1025, "placebo"]]


def test_kalshi_study_fills_only_past_our_price_and_charges_the_maker_fee(tmp_path):
    import kalshi_study as KS
    d = market([(0, .40), (1300, .50)])
    d["pay"] = 0.0
    f = tmp_path / "x-y-z.pkl"
    f.write_bytes(KS.pickle.dumps(d))
    KS.Q.build_lib()
    a = (f, [(0, 3000)])
    (slug, lo, hi), = KS.need(a)
    assert slug == "x-y-z" and 1303 < lo < 1306 and hi == 1361.5          # exactly the seconds a bid could rest
    # D1 bids 46c for both sides: a sale at 46c doesn't fill it, one at 45c does
    r = KS.work((*a, tape((1310, .46, 5, 0), (1311, .45, 6, 0)), .0175))
    x = r[r.cell == "D1"]
    assert x[["ts", "contracts", "price"]].to_numpy().tolist() == [[1311.0, 6.0, pytest.approx(.46)]]
    fee = .0175 * .46 * .54
    assert x.payout.iloc[0] == pytest.approx(-fee) and x.m300.iloc[0] == pytest.approx(.50 - fee)


def test_kalshi_verdict_needs_every_check():
    import kalshi_study as KS
    mk = fills
    st = lambda f: {s for _, s, _, _ in KS.verdict(f).values()}
    assert st(mk()) == {"PASS"} and st(mk(20)) == {"NO VERDICT"}
    assert all(st(mk(**b)) == {"FAIL"} for b in (dict(m300=.48), dict(m1800=.49), dict(payout=.49)))
