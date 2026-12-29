import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research"))
import mm_sim  # noqa: E402
import pmus_reversal as R  # noqa: E402
import pmus_score as S  # noqa: E402
from pmus_latency import View  # noqa: E402


def link(**k):
    return pd.Series({"cid": "c", "slug": "s", "side0": 0, "start_ts": 0.0, "result": 0, "a": 0.0, "b": 1000.0} | k)


def book(rows):
    return pd.DataFrame([{"slug": "s", "ts": t, "state": "MARKET_STATE_OPEN", "bids": json.dumps(b), "asks": json.dumps(a)}
                         for t, b, a in rows])


def glob(rows):
    return pd.DataFrame([{"cid": "c", "ts": t, "j": j, "bid": round(m - .005, 4), "ask": round(m + .005, 4)}
                         for t, x in rows for j, m in ((0, x), (1, 1 - x))])


UP = [(0.0, math.inf)]


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("side0", [0, 1])
def test_gap_starts_match_the_existing_gap_code(seed, side0):
    rng = np.random.default_rng(seed)
    t = np.sort(rng.uniform(0, 1000, 400))
    x = np.clip(.5 + np.cumsum(rng.normal(0, .01, 400)), .1, .9).round(2)
    g = glob(zip(t[::2], x[::2]))
    us = book([(a, [[round(m - .01, 2), 5]], [[round(m + .02, 2), 5]]) for a, m in
               zip(t[1::2], (x[1::2] if side0 == 0 else 1 - x[1::2]) + rng.choice([-.06, 0, 0, .06], 200))])
    up = [(0.0, 300.0), (320.0, math.inf)]
    m = mm_sim.Match("c", side0, 0, 0.0, {j: g[g["j"] == j].reset_index(drop=True) for j in (0, 1)}, us, pd.DataFrame(), up)
    n = 0
    for j in (0, 1):
        v = View(m, j, (0.0, 1000.0))
        want, on = [], False
        for s in sorted(set(v.t.g_ts) | set(v.t.us_ts) | {320.0}):
            now = v.gap(s) is not None
            if now and not on:
                want.append((s, *v.gap(s)))
            on = now
        got = R.Side(link(side0=side0), g, R.tops(us), up, j).starts()
        assert np.allclose(got.to_numpy(), np.array(want).reshape(-1, 3))
        n += len(want)
    assert n > 5


def side(us, g, j=0, **k):
    return R.Side(link(**k), g, R.tops(us), UP, j)


def test_a_us_drop_is_a_reversal_and_a_global_jump_is_not():
    drop = side(book([(1, [[.58, 9]], [[.60, 9]]), (100, [[.51, 9]], [[.53, 9]])]), glob([(1, .59)]))
    d = drop.starts()
    assert list(d["t"]) == [100] and drop.reversal(d).tolist() == [True]
    jump = side(book([(1, [[.51, 9]], [[.53, 9]])]), glob([(1, .52), (100, .59)]))
    d = jump.starts()
    assert list(d["t"]) == [100] and jump.reversal(d).tolist() == [False]


def test_fill_cost_and_markouts_by_hand():
    s = side(book([(1, [[.58, 9]], [[.60, 9]]), (100, [[.51, 9]], [[.53, 4], [.54, 2], [.60, 9]])]), glob([(1, .59), (1500, .70)]))
    d = s.starts().assign(rev=True)
    r = R.score(s, d, .7)[0]
    px = (4 * .53 + 2 * .54) / 6                     # .60 is over the limit
    fee = .0695 * px * (1 - px)
    assert r["n"] == 6 and r["price"] == pytest.approx(px) and r["cost"] == pytest.approx(6 * (px + fee))
    assert r["m60"] == pytest.approx(6 * (.59 - px - fee)) and r["m1800"] == pytest.approx(6 * (.70 - px - fee))
    assert r["held"] == pytest.approx(6 * (1 - px - fee))


def test_the_short_team_buys_from_the_long_bids_and_loses_when_the_other_wins():
    s = side(book([(1, [[.40, 9]], [[.42, 9]]), (100, [[.47, 9]], [[.49, 9]])]), glob([(1, .41)]), j=1)
    d = s.starts().assign(rev=True)
    r = R.score(s, d, .7)[0]
    assert r["price"] == pytest.approx(.53) and r["n"] == pytest.approx(9) and r["held"] == pytest.approx(-r["cost"])


def test_a_price_that_vanishes_before_the_order_is_not_filled():
    s = side(book([(1, [[.58, 9]], [[.60, 9]]), (100, [[.51, 9]], [[.53, 9]]), (100.5, [[.58, 9]], [[.60, 9]])]), glob([(1, .59)]))
    assert R.score(s, s.starts().assign(rev=True), .7)[0]["n"] == 0


def test_cooldown_and_clustered_difference():
    d = pd.DataFrame({"t": [0.0, 299, 300, 700]})
    assert R.pick(d)["t"].tolist() == [0, 300, 700]
    a = pd.DataFrame({"cid": list("abc"), "cost": [1., 1, 1], "x": [.1, .2, .3]})
    with np.errstate(invalid="ignore"):
        assert R.diff(R.ratio(a, "x"), R.ratio(a, "x"))[:2] == (0, 0)
    assert R.ratio(a, "x")["roi"] == pytest.approx(.2) and R.ratio(a, "x")["se"] == pytest.approx(.1 / 3 ** .5)


def test_rule_is_frozen():
    assert (R.LOOK, R.DROP, R.FLAT, R.DELAY, R.ORDER_USD) == (10.0, 0.02, 0.005, 0.7, 5.0)
    assert (R.MIN_MATCHES, R.T_MAIN, R.T_DIFF, R.T_CALIB, R.MIN_PER_DAY) == (100, 3.0, 2.0, -2.0, 2.0)
    assert (S.MIN_EDGE, S.FULL_FEE) == (0.04, 0.0695)
