"""The rebalancing front-run study (research/rebalance): hand-checked weights, no look-ahead, costs, verdict."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def mods():
    names = ("data", "build", "strategy", "study")
    keep = {n: sys.modules.pop(n) for n in names if n in sys.modules}
    sys.path.insert(0, str(ROOT / "research" / "rebalance"))
    import strategy
    import study
    yield strategy, study
    sys.path.remove(str(ROOT / "research" / "rebalance"))
    for n in names:
        sys.modules.pop(n, None)
    sys.modules.update(keep)


def frame(n=700, seed=1, start="2020-01-02"):
    r = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n)
    return pd.Series(r.normal(0, .01, n), idx), pd.Series(r.normal(0, .004, n), idx)


def test_the_papers_own_example(mods):
    s, _ = mods
    assert s.drift(0.6, 0.10, 0.0) - 0.6 == pytest.approx(0.0226, abs=1e-4)  # "should increase by approximately 2.26%"


def test_threshold_resets_after_a_breach(mods):
    s, _ = mods
    rs, rb = np.array([0, .10, .01, .0]), np.zeros(4)
    out = s.threshold(rs, rb, 0.02, False)
    assert out[1] == pytest.approx(s.drift(.6, .10, 0) - .6)
    assert out[2] == pytest.approx(s.drift(.6, .01, 0) - .6)
    assert s.threshold(rs, rb, 0.02, True)[2] == 0


def test_calendar_days(mods):
    s, _ = mods
    rs, rb = frame(60)
    g = s.signals(rs, rb)
    jan = g.loc["2020-01"]
    assert (jan.w_cal.iloc[:-6] == 0).all()
    assert np.array_equal(jan.w_cal.iloc[-6:-1], -np.sign(jan.cal.iloc[-6:-1]))    # returns of the last 5 days
    assert jan.w_cal.iloc[-1] == np.sign(jan.cal.iloc[-4])                          # return of February's first day


def test_unfinished_month_counts_christmas(mods):
    s, _ = mods
    idx = pd.bdate_range("2026-12-01", "2026-12-24")
    left = s.days_to_end(idx, s.month_ends(idx))
    assert left[-1] == 4 and left[0] == left[-1] + len(idx) - 1


def test_no_look_ahead(mods):
    s, _ = mods
    rs, rb = frame()
    full = s.signals(rs, rb)
    for cut in (250, 333, 480):
        a, b = rs.copy(), rb.copy()
        a.iloc[cut + 1:] = .03
        b.iloc[cut + 1:] = -.02
        pd.testing.assert_series_equal(s.signals(a, b).w.iloc[:cut + 1], full.w.iloc[:cut + 1])


def test_pnl_and_costs_by_hand(mods):
    s, _ = mods
    idx = pd.bdate_range("2024-01-01", periods=4)
    w = pd.Series([1.0, 1.0, -1.0, 0.0], idx)
    rs, rb = pd.Series([0, .02, .01, .03], idx), pd.Series([0, .01, .0, .01], idx)
    assert s.pnl(w, rs, rb).tolist() == pytest.approx([.01, .01, -.02])
    assert s.pnl(w, rs, rb, .001).tolist() == pytest.approx([.01, .01, -.02 - .004])


def test_next_open_uses_the_night_before(mods):
    _, y = mods
    idx = pd.bdate_range("2024-01-01", periods=4)
    f = pd.DataFrame({"rs_open": [9, .02, .03, 9], "rb_open": [0, .01, 0, 0.0]}, idx)
    assert y.next_open(pd.Series([1.0, 2.0, 0, 0], idx), f, 0).iloc[0] == pytest.approx(.06)


def test_verdict_branches(mods):
    _, y = mods
    idx = pd.bdate_range("2023-03-20", periods=900)
    e = pd.Series(np.tile([.005, -.005], 450), idx)
    good = e + .0006
    assert y.verdict(good, good, good)[0] == "PASS"
    assert y.verdict(good, good, -good)[0] == "INCONCLUSIVE"
    assert y.verdict(e - .0001, good, good)[0] == "FAIL"
    assert (y.COST, y.STRESS, y.T_PASS, y.MIN_UPPER, y.FROM, y.TO) == (1e-4, 3e-4, 1.65, .05, "2023-03-20", "2026-12-24")
