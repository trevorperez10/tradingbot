import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "breakout"))
import bars as B  # noqa: E402
import execute as X  # noqa: E402
import signals as G  # noqa: E402


def make(mid, dt=60.0, half=0.005, vol=None, om=None, flow=None, result=1.0, **kw):
    mid = np.asarray(mid, float)
    n = len(mid)
    bid, ask = np.round(mid - half, 4), np.round(mid + half, 4)
    nxt = lambda x: np.concatenate([x[1:], [np.nan]])
    vol = np.full(n, 100.0) if vol is None else np.asarray(vol, float)
    t = np.arange(n) * dt + 1e6
    b = B.Bars(dt, t, bid, ask, vol, nxt(bid), nxt(ask), np.full(n, np.inf), np.full(n, np.inf), t[-1] + dt, result, 0.07, 0.0, cum0=5000.0,
               flow=flow, om=om, px_lo=kw.pop("px_lo", np.full(n, np.nan)), px_hi=kw.pop("px_hi", np.full(n, np.nan)), start=t[0] + 600,
               meta=dict(market="m", event="e", cat="c", open=t[0], close=t[-1], split_ts=0.0, first=True), **kw)
    return b


def walk(seed, n=9000):
    r = np.random.default_rng(seed)
    x = 0.5 + 0.01 * np.cumsum(r.choice([-1, 0, 0, 0, 0, 0, 0, 1], n))
    return np.clip(np.where(r.random(n) < 0.02, np.nan, x), 0.05, 0.95), r


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize("dt,P", [(60.0, G.KALSHI), (10.0, G.BOOKS)])
def test_no_signal_uses_the_future(seed, dt, P):
    x, r = walk(seed)
    o, v = walk(seed + 50)[0], r.poisson(3, len(x)) * 20.0
    fl = v * r.choice([-1, 1], len(x))
    full = make(x, dt, vol=v, om=o, flow=fl)
    key = lambda s: {k: s[k] for k in s if k not in ("i",)} | {"i": int(s["i"])}
    for cut in (4000, 7001):
        past = make(x[:cut], dt, vol=v[:cut], om=o[:cut], flow=fl[:cut])
        for fn in (G.opening_ranges, G.rolling_ranges):
            a = [key(s) for s in fn(full, P) if s["i"] < cut and s["kind"] != "none"]
            b = [key(s) for s in fn(past, P) if s["kind"] != "none"]
            assert len(a) == len(b) > 0
            for p, q in zip(a, b):
                assert p.keys() == q.keys() and all(p[k] == q[k] or (p[k] != p[k] and q[k] != q[k]) for k in p), (p, q)


def test_opening_range_by_hand():
    x = np.full(200, 0.50)
    x[2], x[4] = 0.52, 0.49                       # first 5 bars: 0.49 - 0.52
    x[60:63], x[63:] = 0.53, 0.55                 # breaks at bar 60 and stays
    s = [q for q in G.opening_ranges(make(x), G.KALSHI) if q["base"] == "listing:5"]
    assert [(q["trig"], q["i"], q["d"]) for q in s] == [("plain", 60, 1), ("hold", 65, 1)]
    assert s[0]["hi"] == pytest.approx(0.52) and s[0]["lo"] == pytest.approx(0.49) and s[0]["quotes"]


def test_failed_break_bets_the_other_way():
    x = np.full(400, 0.50)
    x[100:110], x[110:] = 0.53, 0.49
    s = [q for q in G.rolling_ranges(make(x), G.KALSHI) if q["base"] == "W60"]
    assert [(q["kind"], q["trig"], q["i"], q["d"]) for q in s if q["i"] < 111] == [("break", "plain", 100, 1), ("break", "hold", 105, 1), ("fail", "plain", 110, -1)]


def test_compression_is_relative_to_the_markets_own_past():
    r = np.random.default_rng(0)
    x = 0.5 + 0.01 * r.integers(-3, 4, 600)
    x[400:] = 0.50
    x[500:] = 0.52                                # a hundred still minutes after a lively past
    s = [q for q in G.rolling_ranges(make(x), G.KALSHI) if q["base"] == "W60" and q["i"] == 500]
    assert s and s[0]["compressed"] and s[0]["calm"] and s[0]["d"] == 1
    y = np.full(600, 0.50)
    y[500:] = 0.52                                # always still: nothing to compress from
    assert not any(q["compressed"] for q in G.rolling_ranges(make(y), G.KALSHI))


def sig(i, d, **k):
    return dict(dict(i=i, d=d, kind="break", hi=0.50, lo=0.48, width=0.02), **k)


def test_fills_cross_the_spread_and_pay_both_fees():
    x = np.concatenate([np.full(50, 0.50), np.full(1500, 0.60)])
    b = make(x)
    o = X.outcomes(b, [sig(60, 1), sig(60, -1), sig(49, 1)])
    fee = lambda p: 0.07 * p * (1 - p)
    assert o["price"][:2] == pytest.approx([0.605, 0.405]) and o["fee"][0] == pytest.approx(fee(0.605))
    assert o["mk60"][:2] == pytest.approx([0.60, 0.40])
    assert o["rt60"][:2] == pytest.approx([0.595 - fee(0.595), 0.395 - fee(0.395)])
    assert o["n"][2] == 0                         # price ran 10c before the order arrived
    assert o["res"].tolist() == [1, 0, 1]


def test_stop_and_target_exits():
    x = np.full(1600, 0.51)
    x[70:], y = 0.47, np.full(1600, 0.51)
    y[80:] = 0.56
    assert X.outcomes(make(x), [sig(60, 1)])["st_min"][0] == 10
    o = X.outcomes(make(y), [sig(60, 1)])
    assert o["st_min"][0] == 20 and o["st"][0] == pytest.approx(0.555 - 0.07 * 0.555 * 0.445)


def test_a_touch_does_not_fill_a_resting_order():
    x, lo = np.full(100, 0.51), np.full(100, np.nan)
    lo[65] = 0.505
    assert X.outcomes(make(x, px_lo=lo), [sig(60, 1)])["j_n"][0] == 0
    lo[66] = 0.50
    o = X.outcomes(make(x, px_lo=lo), [sig(60, 1)])
    assert o["j_n"][0] == 10 and o["j_px"][0] == pytest.approx(0.505)
    assert o["r_n"][0] == 0                       # waiting at 0.50 needs a trade below it


def test_nothing_here_can_trade():
    for p in (ROOT / "research" / "breakout").glob("*.py"):
        s = p.read_text()
        assert "import executor" not in s and "requests.post" not in s and ".post(" not in s, p


def test_kalshi_candles_become_regular_bars(tmp_path):
    import types

    import pandas as pd
    t = 1.8e9 + 60 * np.r_[0:40, 50, 60, 100]         # Kalshi leaves out minutes in which nothing changed
    c = pd.DataFrame(dict(ts=t, bid=0.50, ask=0.52, bid_hi=0.5, ask_lo=0.52, px_lo=np.nan, px_hi=np.nan, vol=30.0))
    c.loc[41, ["bid", "ask"]] = 0.55, 0.57
    c.to_parquet(tmp_path / "T.parquet")
    r = types.SimpleNamespace(ticker="T", event="E", cat="x", open=t[0] - 60, close=t[-1] + 5, result="yes", volume=1290.0, mult=0.5, fee_type="quadratic_with_maker_fees")
    b, = B.kalshi(r, tmp_path)
    assert len(b.t) == 101 and b.vol.sum() == 43 * 30 and b.vol[45] == 0 and b.vol[50] == 30
    assert b.mid[59] == pytest.approx(0.51) and b.x_ask[59] == pytest.approx(0.57) and b.mid[80] == pytest.approx(0.56)
    assert b.fee == pytest.approx(0.035) and b.maker_fee == pytest.approx(0.00875)
    r.open, r.volume = t[-1] - 20 * 86400, 5000.0     # long-lived: a second segment knows what traded before it
    b, = B.kalshi(r, tmp_path)
    assert b.cum[-1] == pytest.approx(b.cum0 + 1290)
