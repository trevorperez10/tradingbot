import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "research" / "hedge_audit"), str(ROOT / "research" / "triangulation")]
import net as N  # noqa: E402
import sim as A  # noqa: E402

S, B = "ORDER_SIDE_SELL", "ORDER_SIDE_BUY"


def match(trades, mids=None, bids="[[0.48,5],[0.47,20]]"):
    t = np.arange(0, 400, 1.0)
    p = np.full(len(t), .5) if mids is None else np.array([mids(x) for x in t])
    g = {0: pd.DataFrame(dict(ts=t, bid=p - .01, ask=p + .01)), 1: pd.DataFrame(dict(ts=t, bid=1 - p - .01, ask=1 - p + .01))}
    us = pd.DataFrame(dict(ts=[0.0], state=["MARKET_STATE_OPEN"], bids=[bids], asks=["[[0.60,5],[0.61,30]]"]))
    return N.M.Match("0x00000001", 0, 0, 0.0, g, us, pd.DataFrame(trades, columns=["ts", "price", "qty", "taker_side"]), [(-1.0, float("inf"))])


def key(f):
    return [(x["ts"], x["team"], x["price"], round(x["contracts"], 6)) for x in f]


def test_base_is_the_simulator_the_reported_numbers_came_from():
    rng = np.random.default_rng(1)
    for i in range(20):
        w = np.clip(.5 + np.cumsum(rng.normal(0, .01, 400)), .1, .9).round(2)
        tr = sorted((float(rng.uniform(1, 399)), float(np.round(rng.uniform(.3, .7), 2)), float(rng.integers(1, 40)), rng.choice([S, B])) for _ in range(150))
        m = match(tr, mids=lambda x: w[int(x)])
        assert key(A.simulate(m)) == key(N.simulate(m, 0.03, 0.25, skew=0.01, strict=True))
        assert key(A.simulate(m, past=1)) == key(N.simulate(m, 0.03, 0.25, skew=0.01, strict=True, through=True))


def test_fill_ladder():
    at = [(5.0, 0.47, 25, S)]                                    # our bid is 47c behind 20 shown
    assert key(A.simulate(match(at))) == [(5.0, 0, 0.47, 5)]
    twice = [(5.0, 0.47, 15, S), (6.0, 0.47, 15, S)]             # 30 trade in all: 10 for us by time priority, none if always last
    assert sum(x["contracts"] for x in A.simulate(match(twice))) == 10 and A.simulate(match(twice), last=True) == []
    assert A.simulate(match(at), past=1) == []
    assert key(A.simulate(match([(5.0, 0.46, 4, S)]), past=1)) == [(5.0, 0, 0.47, 4)] and A.simulate(match([(5.0, 0.46, 4, S)]), past=2) == []
    assert key(A.simulate(match([(5.0, 0.45, 4, S)]), past=2, share=.5)) == [(5.0, 0, 0.47, 2)]
    assert A.simulate(match([(5.0, 0.46, 4, S)]), premium_cut=.02) == []


def test_stale_quotes_rest_during_outages_and_lost_cancels():
    drop = lambda x: .5 if x < 100 else .4                       # global falls 10c at t = 100
    hit = [(105.0, 0.40, 5, S), (150.0, 0.40, 5, S), (200.0, 0.40, 5, S)]
    assert A.simulate(match(hit, drop)) == []
    assert [x["ts"] for x in A.simulate(match(hit, drop), freeze=[(99.5, 180.0, "api")])] == [105.0, 150.0]
    assert [x["ts"] for x in A.simulate(match(hit, drop), freeze=[(99.5, 180.0, "feed")])] == [105.0]      # silent for 20s: pulled
    assert [x["contracts"] for x in A.simulate(match(hit, drop), miss=1.0)] == [5, 5]        # all 10 taken at the stale price
    late = match([(100.5, 0.40, 5, S)], drop)
    assert A.simulate(late) == [] and [x["price"] for x in A.simulate(late, lat_down=1.0)] == [0.47]
