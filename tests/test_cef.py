"""Closed-end fund study (research/cef): split scaling, bad NAVs, no look-ahead, the book by hand, verdict branches."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def mods():
    names = ("panel", "book", "study", "fetch")
    keep = {n: sys.modules.pop(n) for n in names if n in sys.modules}
    sys.path.insert(0, str(ROOT / "research" / "cef"))
    import book
    import panel
    import study
    yield panel, book, study
    sys.path.remove(str(ROOT / "research" / "cef"))
    for n in names:
        sys.modules.pop(n, None)
    sys.modules.update(keep)


def world(n=700, k=12, seed=1):
    g = np.random.default_rng(seed)
    d = pd.bdate_range("2005-01-03", periods=n)
    c = [f"F{i:02d}" for i in range(k)]
    nav = pd.DataFrame(20 * np.exp(np.cumsum(g.normal(0, .008, (n, k)), 0)), d, c)
    prem = pd.DataFrame(-.06 + .05 * np.sin(np.arange(n)[:, None] / 40 + np.arange(k)), d, c)
    z = pd.DataFrame(0.0, d, c)
    z.iloc[::21] = .1
    return {"px": nav * (1 + prem), "nav": nav, "div": z, "vol": pd.DataFrame(1e5, d, c)}


def test_rescale_each_segment(mods):
    p, _, _ = mods
    d = pd.bdate_range("2010-01-01", periods=9)
    px = pd.Series([40.] * 9, d)                                     # adjusted for both splits
    nav = pd.Series([5.2, 5.2, 5.2, 21, 21, 21, 42, 42, 42], d)        # reported: before the 1:4, before the 1:2, after
    s = pd.DataFrame({"day": [d[3], d[6]], "mult": [4., 2.]})
    assert p.rescale(px, nav, s).round(1).tolist() == [41.6] * 3 + [42.] * 6
    already = pd.Series(42., d)                                      # restated by the source: leave it alone
    assert p.rescale(px, already, s).tolist() == [42.] * 9


def test_clean_drops_only_undone_jumps(mods):
    p, _, _ = mods
    d = pd.bdate_range("2010-01-01", periods=8)
    nav = pd.DataFrame({"a": [10, 10, 16, 10, 10, 6, 6, 6.]}, d)       # a bad print, then a real fall
    out = p.clean(nav, nav * 0)
    assert np.isnan(out.a.iloc[2]) and out.a.iloc[5:].tolist() == [6, 6, 6]


def test_growth_counts_distributions(mods):
    p, _, _ = mods
    d = pd.bdate_range("2010-01-01", periods=3)
    x = p.growth(pd.DataFrame({"a": [10, 9, 9.9]}, d), pd.DataFrame({"a": [0, 1, 0.]}, d))
    assert x.a.tolist() == pytest.approx([1, 1, 1.1])


def test_no_look_ahead(mods):
    p, b, _ = mods
    w = world()
    m = p.monthly(w)
    day = w["px"].index
    cut = day[day.to_period("M") == pd.Period("2006-12")][-1]
    h = {k: v.copy() for k, v in w.items()}
    for k in ("px", "nav"):
        h[k].loc[h[k].index >= cut] *= 1.8                             # even the trading day itself must not matter
    n = p.monthly(h)
    cols = ["month", "t", "disc", "disc_avg", "disc_sd", "usd"]
    q = lambda x: x[x.month <= "2006-12"][cols].reset_index(drop=True)
    pd.testing.assert_frame_equal(q(m), q(n))


def test_late_trades_shift_both_ends(mods):
    p, _, _ = mods
    w = world()
    a, b = p.monthly(w), p.monthly(w, 5)
    g = p.growth(w["px"], w["div"]).F00
    i = [g.index[g.index.to_period("M") == k][-1] for k in (pd.Period("2006-03"), pd.Period("2006-04"))]
    j = [g.index.get_loc(x) for x in i]
    at = lambda m: m[(m.t == "F00") & (m.month == "2006-03")].fwd_px.item()
    assert at(a) == pytest.approx(g.iloc[j[1]] / g.iloc[j[0]] - 1) and at(b) == pytest.approx(g.iloc[j[1] + 5] / g.iloc[j[0] + 5] - 1)


def test_book_by_hand(mods):
    _, b, _ = mods
    k = pd.period_range("2006-01", periods=2, freq="M")
    m = pd.DataFrame({"month": [k[0], k[0], k[1], k[1]], "t": list("abab"), "fwd_px": [.1, -.1, .2, 0], "fwd_nav": [.02, .04, .1, 0]})
    r = b.run(m, {k[0]: ["a", "b"], k[1]: ["a"]}, .01)
    assert r.traded.tolist() == pytest.approx([1.0, .45 + .45])
    assert r.ret.tolist() == pytest.approx([-.01, .2 - .009]) and r.nav.tolist() == pytest.approx([.03, .1])


def test_patience(mods):
    _, b, _ = mods
    k = pd.period_range("2006-01", periods=2, freq="M")
    t = [f"F{i}" for i in range(10)]
    row = lambda q, d: pd.DataFrame({"month": q, "t": t, "disc": d, "disc_avg": 0.0, "disc_sd": .01})
    u = pd.concat([row(k[0], [-.9 + i / 10 for i in range(10)]), row(k[1], [-.7, -.9, -.8] + [-.6 + i / 10 for i in range(7)])])
    assert b.picks(u, "both", .1, .3) == {k[0]: ["F0"], k[1]: ["F0", "F1"]}
    assert b.picks(u, "both", .1, .1) == {k[0]: ["F0"], k[1]: ["F1"]}


def test_verdict(mods):
    _, _, y = mods
    e = np.tile([.01, -.01], 90)
    f = lambda a, b: pd.DataFrame({"A": e + a, "B": e + b})
    good = f(.006, .004)
    assert y.verdict(good, good, good)[0] == "PASS"
    assert y.verdict(good, f(.001, .004), good)[0] == "INCONCLUSIVE"  # double cost: A below the 1.5% hurdle
    assert y.verdict(f(.001, .004), good, good)[0] == "FAIL"
    assert y.verdict(f(.006, -.001), good, good)[0] == "FAIL"
    assert (y.KIND, y.ENTER, y.LEAVE, y.COST, y.HURDLE, y.T_PASS, y.LATE) == ("both", .1, .3, .0035, .015, 2.0, 5)
    assert y.PARTS["test"] == ("2011-12", "2026-11", "2026-12-24")
