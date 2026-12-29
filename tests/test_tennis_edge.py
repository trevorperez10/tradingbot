import json
import shutil
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

R = Path(__file__).resolve().parents[1] / "research"
sys.path[:0] = [str(R / "tennis_edge"), str(R / "triangulation")]
import maker as Q  # noqa: E402
import net as N  # noqa: E402
import tennis_study as S  # noqa: E402

M = N.M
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


def test_c_engine_equals_net_py_on_random_markets(built):
    for seed in range(12):
        r = np.random.default_rng(seed)
        n = 400
        mid = np.clip(50 + np.cumsum(r.integers(-1, 2, n)), 20, 80) / 100
        ts = np.sort(r.uniform(0, 4000, n)).round(3)
        lv = lambda m, s: [[round(m + s * .01 * (i + .5) + s * .005, 2), float(r.integers(1, 40))] for i in range(5)]
        bids, asks = [lv(m, -1) for m in mid], [lv(m, 1) for m in mid]
        b = np.array([[t, 1] + [x[0] for x in p] + [x[1] for x in p] + [x[0] for x in q] + [x[1] for x in q] for t, p, q in zip(ts, bids, asks)])
        us = pd.DataFrame(dict(ts=ts, state="MARKET_STATE_OPEN", bids=[json.dumps(x) for x in bids], asks=[json.dumps(x) for x in asks]))
        tt = np.sort(r.uniform(0, 4000, 300))
        buy = r.random(300) < .5
        px = np.array([mid[max(np.searchsorted(ts, t) - 1, 0)] for t in tt]) + np.where(buy, 1, -1) * r.integers(0, 7, 300) / 100
        t = np.column_stack([tt, px.round(2), r.integers(1, 60, 300), buy]).astype(float)
        tr = pd.DataFrame(t[:, :3], columns=["ts", "price", "qty"]).assign(taker_side=np.where(buy, "ORDER_SIDE_BUY", "ORDER_SIDE_SELL"))
        g = pd.DataFrame(dict(ts=ts, bid=(mid - .01).round(2), ask=(mid + .01).round(2)))
        m = M.Match("x", 0, 0, 0.0, {0: g, 1: pd.DataFrame(dict(ts=ts, bid=(1 - g.ask).round(2), ask=(1 - g.bid).round(2)))}, us, tr, [(0.0, float("inf"))])
        want = N.simulate(m, .03, .25, band=.01, max_net=20, skew=.01, strict=True)
        got, _ = Q.engine(np.column_stack([ts + .25, mid - .03, 1 - mid - .03]), b, t)
        assert len(want) > 3
        assert got[:, 3].sum() == pytest.approx(sum(f["contracts"] for f in want))
        assert [(int(j), round(p, 2)) for _, j, p, _ in got] == [(f["team"], f["price"]) for f in want]


def market():
    k = np.array([[0.0, .49, 5, .51, 5], [100.0, .49, 5, .51, 5], [200.0, .55, 5, .57, 5]])
    flip = np.column_stack([k[:, 0], 1 - k[:, 3], k[:, 4], 1 - k[:, 1], k[:, 2]])
    row = lambda t, b, a: [t, 1, b] + [nan] * 4 + [9] + [nan] * 4 + [a] + [nan] * 4 + [9] + [nan] * 4
    return dict(k0=k, k1=flip, us=np.array([row(0.0, .50, .51), row(150.0, .50, .51), row(300.0, .55, .57)]), tr=np.empty((0, 4)), start=50.0, pay=1.0, ev="e", tour="T", slug="s")


def test_quotes_sit_under_the_lower_venue_and_stop_when_they_disagree():
    x = Q.Book(market(), [(0.0, float("inf"))])
    e = pd.DataFrame(Q.quotes(x, S.RULE | dict(every=1)), columns=["t", "a", "b"]).set_index("t").round(4)
    assert np.isnan(e.loc[.25, "a"])                                         # before the start
    assert e.loc[100.25].tolist() == [.46, .455]                             # 4c under the lower mid for each player: 0.50 and 1 - 0.505
    assert np.isnan(e.loc[200.25, "a"])                                      # Kalshi 0.56, Polymarket US 0.505: more than 1c apart
    assert e.loc[300.25].tolist() == [.52, .40]


def fills(r, cells=S.CELLS):
    n = 100
    pay = np.tile([.5 + r + .05, .5 + r - .05], n // 2)
    return pd.concat([pd.DataFrame(dict(ev=[f"m{i}" for i in range(n)], start=range(n), contracts=1.0, price=.5, m1800=pay, payout=pay, cell=c)) for c in cells])


def test_verdict_follows_the_written_rule():
    assert S.verdict(fills(.05))[0] == "PASS"
    assert S.verdict(fills(-.01))[0] == "FAIL"
    assert S.verdict(fills(.006))[0] == "INCONCLUSIVE"
    f = fills(.05)
    f.loc[f.cell == "1s delay", "payout"] = .4
    assert S.verdict(f)[0] == "INCONCLUSIVE"
