import pickle
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

R = Path(__file__).resolve().parents[1] / "research"
sys.path[:0] = [str(R / "tennis_edge"), str(R / "triangulation")]
import esports as E  # noqa: E402
import maker as Q  # noqa: E402
import ratings as G  # noqa: E402
import timing_study as T  # noqa: E402

nan = np.nan


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    if not shutil.which("clang"):
        pytest.skip("no C compiler")
    old, Q.LIB = Q.LIB, str(tmp_path_factory.mktemp("lib") / "engine.dylib")
    Q.lib.__dict__.pop("l", None)
    Q.build_lib()
    yield
    Q.LIB = old
    Q.lib.__dict__.pop("l", None)


def match(tmp_path, trade_at, thin=False):
    """Global 0.49-0.51, falling 3c at t = 200. A sale reaches our bid at `trade_at`. thin: the US book loses 90% of its size at t = 150."""
    t = np.arange(0.0, 400.0, 1.0)
    m = np.where(t < 200, .50, .47)
    g0 = np.column_stack([t, m - .01, m + .01])
    size = np.where(thin & (t >= 150), 5.0, 50.0)
    row = lambda x, p, q: [x, 1, p - .01] + [nan] * 4 + [q] + [nan] * 4 + [p + .01] + [nan] * 4 + [q] + [nan] * 4
    d = dict(ev="e", tour="cs2", start=0.0, pay=1.0, g0=g0, g1=np.column_stack([t, 1 - g0[:, 2], 1 - g0[:, 1]]), us=np.array([row(*x) for x in zip(t, m, size)]),
             tr=np.array([[trade_at, .40, 30.0, 0.0]]), up=[(0.0, float("inf"))])
    f = tmp_path / "e.pkl"
    f.write_bytes(pickle.dumps(d))
    return f


def filled(f, **c):
    return bool(E.work((f, {"x": c})))


def test_the_pause_stands_aside_for_two_seconds_after_a_jump_only(built, tmp_path):
    for at, want in ((190.0, True), (201.0, False), (203.0, True)):
        assert filled(match(tmp_path, at), pause=E.BOTH) is want
        assert filled(match(tmp_path, at))


def test_a_thin_book_pulls_the_quotes(built, tmp_path):
    assert not filled(match(tmp_path, 160.0, thin=True), deep=.5)
    assert filled(match(tmp_path, 160.0, thin=True))
    assert filled(match(tmp_path, 140.0, thin=True), deep=.5)


def test_difference_is_measured_on_the_same_matches():
    f = pd.DataFrame(dict(ev=["a", "b"] * 2, contracts=1.0, price=.5, payout=[.5, .6, .55, .65], cell=["the rule"] * 2 + ["v"] * 2))
    d, se = E.versus(f, "v")
    assert d == pytest.approx(.1) and se == pytest.approx(0, abs=1e-9)       # both matches gain exactly the same


def test_holm_and_the_result_check_decide_the_verdict():
    v = T.verdicts({"A": ((3., 1.), (1., 1.)), "B": ((3., 1.), (-1., 1.)), "C": ((1.7, 1.), (1., 1.)), "D": ((1.7, 1.), (1., 1.))})
    assert [v[k][1] for k in "ABCD"] == ["PASS", "FAIL", "FAIL", "FAIL"]
    assert v["C"][0] == pytest.approx(2 * .0446, abs=1e-3)


def test_ratings_use_only_earlier_matches():
    m = pd.DataFrame(dict(pa=["x", "x", "y"], pb=["y", "y", "x"], y=[1.0, 1.0, 0.0], t=[1.0, 2.0, 3.0]))
    e = G.elo(m, 100, .25)
    assert e[0, 0] == .5 and e[1, 0] > .5 and e[2, 0] < 1 - e[1, 0]
    m.loc[2, "y"] = 1.0
    assert (G.elo(m, 100, .25)[:, 0] == e[:, 0]).all()                       # the last result changes nothing before it
