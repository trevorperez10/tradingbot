import math
from pathlib import Path

import pandas as pd

import mm_forward as F
import mm_sim as S

T = F.FORWARD_START + 3600
UP = [(T - 1000, math.inf)]


def book(bids, asks, state="MARKET_STATE_OPEN"):
    import json
    return dict(state=state, bids=json.dumps(bids), asks=json.dumps(asks))


def match(g0, us, trades, result=0, start=T, cid="c1"):
    g = {0: pd.DataFrame([dict(ts=T + t, bid=b, ask=a) for t, b, a in g0]),
         1: pd.DataFrame([dict(ts=T + t, bid=round(1 - a, 4), ask=round(1 - b, 4)) for t, b, a in g0])}
    usdf = pd.DataFrame([dict(ts=T + t, **b) for t, b in us])
    tr = pd.DataFrame([dict(ts=T + t, price=p, qty=q, taker_side=s) for t, p, q, s in trades], columns=["ts", "price", "qty", "taker_side"])
    return S.Match(cid, 0, result, start, g, usdf, tr, UP)


def test_rule_constants_are_frozen():
    assert (F.FORWARD_START, F.K, F.LAT, F.H_PRIMARY, F.H_SHORT, F.MARK_SPREAD) == (1796904000.0, 0.03, 0.25, 1800, 300, 0.04)
    assert (F.LOOKS, F.LAST_DAY, F.MIN_LAST, F.T_PASS, F.T_CALIB, F.MIN_PER_DAY) == ((150, 300), 21, 100, 3.0, -2.0, 10.0)


def test_it_cannot_trade():
    src = Path(F.__file__).read_text()
    assert ".post(" not in src and "/orders" not in src and "executor" not in src and "requests" not in src


def test_markouts_use_the_mark_30_min_later_and_the_last_mark_once_the_log_ends():
    # bid 0.57 for team 0 (fair 0.60 - 3c), filled by a taker sell; global moves to 0.70, then (spread 10c) an invalid row
    m = match([(0, 0.59, 0.61), (600, 0.69, 0.71), (1000, 0.60, 0.70)],
              [(-1, book([[0.57, 0]], [[0.62, 10]]))], [(5, 0.57, 10, "ORDER_SIDE_SELL")])
    f = S.simulate(m, F.K, F.LAT)
    assert [(x["price"], x["contracts"]) for x in f] == [(0.57, 10)]
    d = F.score(m, f)
    r = d.iloc[0]
    assert abs(r["m300"] - 10 * (0.60 - 0.57)) < 1e-9          # mark at fill + 300s: still the first row
    assert abs(r["m30"] - 10 * (0.70 - 0.57)) < 1e-9           # log ends before +1800s: last valid mark (the 10c row skipped)
    assert abs(r["pnl"] - 10 * (1 - 0.57)) < 1e-9 and abs(r["r"] - (r["pnl"] - r["m30"])) < 1e-9


def test_matches_before_the_forward_start_are_ignored():
    early = match([(0, 0.59, 0.61)], [(-1, book([[0.57, 0]], [[0.62, 10]]))], [(5, 0.57, 10, "ORDER_SIDE_SELL")],
                  start=F.FORWARD_START - 1)
    assert F.fills([early]).empty


def frame(n, m30, held, start0=T):
    rows = []
    for i in range(n):
        rows.append(dict(cid=f"c{i}", team=0, ts=start0 + i * 600, price=0.5, contracts=10, cost=5.0, start_ts=start0 + i * 600,
                         status="settled", pnl=held(i), m30=m30(i), m300=m30(i) / 2, mclose=held(i), r=held(i) - m30(i)))
    return pd.DataFrame(rows)


def test_verdict_collects_before_150_and_passes_on_a_clear_markout_edge():
    m30 = lambda i: 0.10 + (0.4 if i % 2 else -0.4) * 0.2      # mean +0.10 on $5 (2%), noisy
    held = lambda i: m30(i) + (2.5 if i % 2 else -2.5)          # outcome noise, mean 0
    assert F.verdict(frame(149, m30, held), T)["verdict"] == "collecting"
    v = F.verdict(frame(150, m30, held, start0=F.FORWARD_START - 86400 * 30), F.FORWARD_START + 86400 * 2)
    assert v["look"] == 150 and v["stats"]["m30"]["t"] > 3 and v["verdict"] == "PASS"


def test_verdict_fails_when_results_run_well_below_the_markouts():
    m30 = lambda i: 0.10 + (0.02 if i % 2 else -0.02)
    held = lambda i: -0.5 + (0.1 if i % 2 else -0.1)
    v = F.verdict(frame(160, m30, held), T + 86400)
    assert v["verdict"] == "FAIL" and v["stats"]["r"]["t"] <= -2


def test_day_21_with_too_few_matches_fails():
    m30 = lambda i: 0.1
    v = F.verdict(frame(50, m30, m30), F.FORWARD_START + 22 * 86400)
    assert v["verdict"] == "FAIL" and "fewer than" in v["note"]
