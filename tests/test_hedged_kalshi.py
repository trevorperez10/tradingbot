import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "research" / "triangulation"))
import kalshi as K  # noqa: E402

T = 1_796_300_000.0
NAN = float("nan")


def match(sales0=(), sales1=(), bid0=(0.50, 30), result=0):
    """Global 60 / 40 the whole time: bids belong at 57c and 37c. `sales` = (time, YES price, size, sign) in each team's own market."""
    ts = [T, T + 100, T + 5000]
    g = {0: pd.DataFrame(dict(ts=ts, bid=0.59, ask=0.61)), 1: pd.DataFrame(dict(ts=ts, bid=0.39, ask=0.41))}
    b = [pd.DataFrame(dict(ts=[T - 10], bid=[bid0[0]], bid_size=[bid0[1]], ask=[0.62])), pd.DataFrame(dict(ts=[T - 10], bid=[0.30], bid_size=[5.0], ask=[0.42]))]
    t = [pd.DataFrame(list(s), columns=["ts", "price", "qty", "sign"]) for s in (sales0, sales1)]
    return K.M.Match("c", 0, result, T, g, b, K.tapes(*t), [(T - 100, float("inf"))])


def run(m, name="the rule"):
    return [(r["team"], r["price"], round(r["contracts"], 6)) for r in K.work(([m], name))[0]]


def test_each_team_is_filled_only_by_sales_in_its_own_market():
    assert run(match(sales0=[(T + 10, 0.57, 4, -1), (T + 11, 0.57, 4, 1)], sales1=[(T + 12, 0.36, 3, -1)])) == [(0, 0.57, 4), (1, 0.37, 3)]


def test_queue_at_the_best_price_and_last_in_line_below_it():
    assert run(match(sales0=[(T + 10, 0.57, 32, -1)], bid0=(0.57, 30))) == [(0, 0.57, 2)]            # 30 ahead of us
    assert run(match(sales0=[(T + 10, 0.57, 500, -1)], bid0=(0.58, 30))) == []                       # under the best level: size unknown
    assert run(match(sales0=[(T + 10, 0.56, 4, -1)], bid0=(0.58, 30))) == [(0, 0.57, 4)]             # past us: up to the trade's size


def test_only_past_our_price_and_the_landing_delay():
    m = match(sales0=[(T + 0.5, 0.50, 3, -1), (T + 10, 0.57, 4, -1), (T + 11, 0.56, 4, -1)])
    assert run(m) == [(0, 0.57, 3), (0, 0.57, 4), (0, 0.57, 3)]                                     # 10 in all
    assert run(m, "only trades past our price") == [(0, 0.57, 3), (0, 0.57, 4)]
    assert run(m, "1s delay") == [(0, 0.57, 4), (0, 0.57, 4)]


def test_post_only_against_the_teams_own_ask():
    m = match(sales0=[(T + 10, 0.50, 4, -1)])
    m.us[0]["ask"] = 0.57
    assert run(m) == []
    m.us[0]["ask"] = NAN
    assert run(m) == []


def test_payout_and_verdict():
    assert [K.payout(x) for x in (["finalized", "yes", "1.0"], ["finalized", "no", "0"], ["finalized", "scalar", "0.4200"], ["active", "", None], None)] == [1, 0, 0.42, None, None]
    n = 200
    f = pd.DataFrame(dict(cid=[str(i) for i in range(n)], start_ts=[T + i for i in range(n)], ts=T, team=0, contracts=100.0, price=0.5, payout=[0.52 + 0.01 * (i % 2) for i in range(n)],
                          m1800=[0.52 + 0.01 * (i % 2) for i in range(n)]))
    d = pd.concat([f.assign(run=r) for r in K.RUNS])
    assert all(K.verdict(d, 12).values())
    d.loc[d["run"] == "1s delay", "payout"] = 0.4
    assert sum(not v for v in K.verdict(d, 12).values()) == 1
    assert not all(K.verdict(d[d["cid"].astype(int) < 100].assign(payout=0.6), 12).values())         # too few matches
