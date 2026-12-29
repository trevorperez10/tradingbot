"""The volatility-premium study (research/volpremium): signals, drifting weights by hand, no look-ahead, verdict."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def mods():
    names = ("fetch", "vol", "study")
    keep = {n: sys.modules.pop(n) for n in names if n in sys.modules}
    sys.path.insert(0, str(ROOT / "research" / "volpremium"))
    import study
    import vol
    yield vol, study
    sys.path.remove(str(ROOT / "research" / "volpremium"))
    for n in names:
        sys.modules.pop(n, None)
    sys.modules.update(keep)


def world(n=400, seed=3):
    r = np.random.default_rng(seed)
    idx = pd.bdate_range("2024-01-01", periods=n)
    v = 18 + 6 * np.sin(np.arange(n) / 9) + r.normal(0, 1, n)
    return pd.DataFrame({"spy_px": r.normal(0, .011, n), "vix": v, "vix3m": 19 + r.normal(0, 2, n), "short": r.normal(0, .04, n),
                         "long": r.normal(0, .04, n)}, idx)


def test_the_four_states(mods):
    v, _ = mods
    f = world(14)
    f["spy_px"] = np.tile([.01, -.01], 7)  # about 16.7 points a year
    f["vix"], f["vix3m"] = 20.0, 25.0
    assert v.signals(f).sized.iloc[-1] == pytest.approx(.20)
    f["vix"] = 10.0
    assert v.signals(f).sized.iloc[-1] == pytest.approx(.05)
    f["vix3m"] = 9.0
    assert v.signals(f).sized.iloc[-1] == pytest.approx(-.10)
    f["vix"], f["vix3m"] = 30.0, 28.0
    assert v.signals(f).sized.iloc[-1] == 0


def test_run_by_hand(mods):
    v, _ = mods
    idx = pd.bdate_range("2024-01-01", periods=4)
    z = pd.Series(0.0, idx)
    s = pd.Series([.5, .10, -.5, .5], idx)
    r = v.run(pd.Series([.2, .2, 0, 0], idx), s, z, cost=.001)
    assert r.ret.tolist() == pytest.approx([-.0002, .02, -.5 * .22 / 1.02 - .001 * (.11 / 1.02) / (1 - .11 / 1.02), 0])
    assert r.pos.tolist() == pytest.approx([.2, .22 / 1.02, 0, 0])  # 21.6% is inside the 2-point band
    lev = v.run(pd.Series([.2, .2, .2, .2], idx), s / 2, z, cost=0, mult=2)
    assert lev.ret.iloc[1] == pytest.approx(.02)


def test_long_side(mods):
    v, _ = mods
    idx = pd.bdate_range("2024-01-01", periods=2)
    r = v.run(pd.Series([-.3, -.3], idx), pd.Series(.9, idx), pd.Series(.1, idx), cost=0)
    assert r.ret.tolist() == pytest.approx([0, .03])


def test_no_look_ahead(mods):
    v, _ = mods
    f = world()
    a = v.run(v.signals(f).sized, f.short, f.long)
    for cut in (120, 250):
        h = f.copy()
        h.iloc[cut + 1:] = h.iloc[cut + 1:] * 1.7 + .01
        b = v.run(v.signals(h).sized, h.short, h.long)
        pd.testing.assert_frame_equal(a.iloc[:cut + 1], b.iloc[:cut + 1])


def test_alpha_finds_beta(mods):
    v, _ = mods
    m = pd.Series(np.random.default_rng(0).normal(0, .01, 2000))
    a, _, b = v.alpha(.5 * m + .0002, m)
    assert (a, b) == (pytest.approx(252 * .0002), pytest.approx(.5))


def test_verdict_branches(mods):
    _, y = mods
    idx = pd.bdate_range(y.FROM, periods=394)
    e = pd.Series(np.tile([.005, -.005], 197), idx)
    m = pd.Series(np.tile([.01, .01, -.01, -.01], 99)[:394], idx)
    good = e + .001
    assert y.verdict(good, m, good, good)[0] == "PASS"
    assert y.verdict(good, m, good, -good)[0] == "INCONCLUSIVE"
    assert y.verdict(e - .001, m, good, good)[0] == "FAIL"
    up = m + .002
    assert y.verdict(.5 * up + e / 100 - .0002, up, good, good)[0] == "FAIL"  # positive, but only stock-market risk
    assert (y.COST, y.STRESS, y.T_PASS, y.FROM, y.TO) == (5e-4, 2e-3, 1.65, "2025-06-02", "2026-12-24")
