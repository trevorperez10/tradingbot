"""research/soccer_goals: a goal is seen only from prices already shown, buys pay the quote a minute later, and the accuracy measures find a bias that is there and none that isn't."""
import importlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

D = Path(__file__).resolve().parents[1] / "research" / "soccer_goals"
NAMES = ["fetch", "table", "accuracy", "trades", "rest", "study", "build", "kalshi_fetch", "alpha_fetch", "alpha_fair", "stats_events", "stats_panel", "deep_build", "deep_model"]


@pytest.fixture(scope="module")
def lib():
    old, path = {n: sys.modules.pop(n, None) for n in NAMES}, list(sys.path)
    sys.path.insert(0, str(D))
    out = {}
    try:
        for n in ("table", "accuracy", "trades", "rest", "study"):
            sys.path.insert(0, str(D))
            out[n] = importlib.import_module(n)
        yield type("Lib", (), out)
    finally:
        sys.path[:] = path
        for n in NAMES:
            sys.modules.pop(n, None)
            if old[n] is not None:
                sys.modules[n] = old[n]


KO, M = 1_796_000_400, "26DEC01AAABBB"


def market(kind, end, strike=np.nan, result="no"):
    return dict(ticker=f"KXT{kind}-{M}-{end}", kind=kind, strike=strike, result=result, match=M, ko=float(KO), end=float(KO + 110 * 60), open=KO - 9e4, close=float(KO + 110 * 60), fee=0.0, league="KXTGAME", volume=100.0)


MK = pd.DataFrame([market("GAME", "AAA", result="yes"), market("GAME", "BBB"), market("GAME", "TIE"), market("TOTAL", "1", .5, "yes"), market("TOTAL", "2", 1.5), market("TOTAL", "3", 2.5)])


def bars(goal=40, taken=None, change=None):
    """AAA scores at `goal`; the goal is taken back at `taken`; from `change` on every price is 50c"""
    before = dict(zip(MK["ticker"], (.45, .25, .30, .85, .60, .35)))
    after = dict(zip(MK["ticker"], (.75, .08, .17, .98, .85, .62)))
    rows = []
    for t in MK["ticker"]:
        for k in range(-15, 111):
            p = after[t] if k >= goal and (taken is None or k < taken) else before[t]
            if change is not None and k >= change:
                p = .5
            b, a = round(p - .01, 2), round(p + .01, 2)
            rows.append((t, KO + 60 * k, b, b, b, b, a, a, a, a, p, a, b, p, p, 5.0, 10.0))
    return pd.DataFrame(rows, columns=["ticker", "t", "bo", "bh", "bl", "bc", "ao", "ah", "al", "ac", "po", "ph", "pl", "pc", "pm", "vol", "oi"])


def goals(lib, tmp_path, **k):
    f = tmp_path / "x.parquet"
    bars(**k).to_parquet(f)
    out, _ = lib.table.one((f, MK, None))
    return out


def test_a_goal_is_seen_when_the_totals_jump(lib, tmp_path):
    g = goals(lib, tmp_path)
    assert len(g) == 1
    r = g[0].set_index("ticker")
    a = f"KXTGAME-{M}-AAA"
    assert (r.minute == 40).all() and (r.who == 1).all() and (r.taken_back == 0).all() and r.loc[a, "b-1"] == pytest.approx(.44) and r.loc[a, "b0"] == pytest.approx(.74)
    assert r.loc[a, "hope"] > r.loc[a, "fair0"] and r.loc[a, "pay"] == 1


def test_goals_taken_back_are_kept(lib, tmp_path):
    g = goals(lib, tmp_path, taken=43)
    assert len(g) == 1 and (g[0].taken_back == 3).all()


def test_no_look_ahead(lib, tmp_path):
    a, b = goals(lib, tmp_path)[0], goals(lib, tmp_path, change=47)[0]
    same = [f"{s}{h}" for s in "ba" for h in range(-5, 7)] + ["fair0", "hope", "fit0", "fairm", "fair1", "fair5", "minute", "who", "goal", "lead0"]
    pd.testing.assert_frame_equal(a[same], b[same])


def rows(n=400, bias=0.0, seed=1):
    r = np.random.default_rng(seed)
    p = r.uniform(.2, .6, n)
    j = r.uniform(.05, .2, n)
    d = dict(match=[f"M{i}" for i in range(n)], minute=30, ticker=[f"KXTGAME-M{i}-AAA" for i in range(n)], kind="GAME", who=1, lead0=0, taken_back=0, real=None, volume=1.0, strike=np.nan, fee=0.0, league="L", ko=np.arange(n) * 1e4, fair0=np.nan, hope=np.nan, fit0=np.nan)
    for h in range(-5, 32):
        q = p + j * (h >= 0)
        d[f"b{h}"], d[f"a{h}"] = q - .01, q + .01
    for h in ("m", 1, 2, 3, 5, 10):
        d[f"fair{h}"], d[f"fit{h}"] = np.nan, np.nan
    d["pay"] = (r.uniform(size=n) < p + j * (1 + bias)).astype(float)
    return pd.DataFrame(d)


def test_the_slope_finds_a_bias_only_where_there_is_one(lib, tmp_path):
    for bias in (0.0, 1.0):
        z = pd.concat([rows(4000, bias, s).assign(match=lambda x: x.match + str(s), ticker=lambda x: x.ticker + str(s)) for s in range(4)], ignore_index=True)
        z.to_parquet(tmp_path / "goals.parquet")
        d = lib.accuracy.load(tmp_path)
        b, e = lib.accuracy.slope((d.pay - d.m3).to_numpy(), (d.m3 - d.pre).to_numpy(), d.m.to_numpy())
        assert abs(b - bias) < 3 * e and e < .15


def test_buys_pay_the_quote_a_minute_later(lib, tmp_path):
    z = rows(30)
    z["a2"], z["b2"], z["b7"] = .55, .50, .60
    z.to_parquet(tmp_path / "goals.parquet")
    d = lib.accuracy.load(tmp_path)
    x = lib.trades.buys(d, 1)
    y, n = x[x.side > 0], x[x.side < 0]
    assert np.allclose(y.px, .55) and np.allclose(n.px, .50) and np.allclose(y.hold, d.pay - .55 - .07 * .55 * .45) and np.allclose(n.hold, 1 - d.pay - .5 - .07 * .25)
    assert np.allclose(y.out5, .60 - .07 * .6 * .4 - .55 - .07 * .55 * .45)


def test_a_deep_bid_fills_only_when_the_price_reaches_it(lib, tmp_path):
    z = rows(6)
    z["kind"], z["b-4"], z["a-4"], z["b0"], z["a0"], z["fee"] = "SPREAD", .29, .31, .40, .44, 0.0
    for c, v in dict(lo=.44, hi=.44, bh=.40, al=.44).items():
        z[f"{c}0"], z[f"{c}1"] = v, v
    z.loc[1, "lo1"] = .35                                                        # a trade at our price is not past it
    z.loc[2, "lo1"] = .34
    z.loc[3, "al1"] = .35                                                        # the ask came down to us
    z["b6"], z["pay"] = .50, 1.0
    z.to_parquet(tmp_path / "goals.parquet")
    f = lib.study.orders(lib.accuracy.load(tmp_path))
    assert sorted(f["match"]) == ["M2", "M3"] and np.allclose(f["px"], .35) and np.allclose(f["hold"], .65) and np.allclose(f["sold"], .15 - .07 * .25)


def test_every_condition_of_the_rule(lib):
    def z(n=200, held=.05, sold=.02):
        return pd.DataFrame(dict(m=range(n), ko=np.arange(n) * 1.0, hold=held + .01 * (-1.0) ** np.arange(n), sold=sold + .01 * (-1.0) ** np.arange(n), v5=.01 * (-1.0) ** np.arange(n)))
    v = lambda x: lib.study.verdict(x, 99.5)[0]
    assert v(z()) == "PASS" and v(z(99)).startswith("no verdict") and v(z(held=.0005)) == "FAIL" and v(z(sold=-.001)) == "FAIL"
    x = z()
    x.loc[100:, "hold"] = -.001
    assert v(x) == "FAIL"
    x = z(held=-.002)
    x.loc[[1, 50, 110, 150, 190], "hold"] = .9
    assert v(x) == "FAIL"


def test_nothing_here_can_trade():
    for f in D.glob("*.py"):
        s = f.read_text()
        assert not any(w in s for w in ("executor", "requests.post", "/portfolio", "KALSHI_"))
