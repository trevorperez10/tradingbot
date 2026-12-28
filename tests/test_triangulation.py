"""research/triangulation: sides, fills, fees, and no use of later prices."""

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

spec = importlib.util.spec_from_file_location("tri_table", Path(__file__).resolve().parents[1] / "research" / "triangulation" / "table.py")
T = importlib.util.module_from_spec(spec)
spec.loader.exec_module(T)
META = dict(cid="m", game="cs2", start_ts=0.0, side0=0, result=0.0)


def polls(n=1200, us=(0.50, 0.52), g=(0.59, 0.61), dt=1.5):
    t = 1e6 + dt * np.arange(n)
    return pd.DataFrame(dict(ts=t, us_bid=us[0], us_ask=us[1], g_bid=g[0], g_ask=g[1]))


def kalshi(bid=0.58, ask=0.60, t0=1e6 - 600, n=60):
    return t0 + 60 * np.arange(n), np.full(n, bid), np.full(n, ask)


def rows(o, venue, ref, side):
    return o[(o["venue"] == venue) & (o["ref"] == ref) & (o["side"] == side)]


def test_both_references_must_call_it_cheap():
    o = T.attempts(polls(), kalshi(), META, "live")
    x = rows(o, "U", "both", 0).iloc[0]
    fee = 0.0695 * 0.52 * 0.48
    assert x["px"] == pytest.approx(0.52) and x["fee"] == pytest.approx(fee) and x["payout"] == 1
    assert x["edge"] == pytest.approx(0.59 / (0.52 + fee) - 1)            # the lower reference (Kalshi 59c), not global's 60c
    o = T.attempts(polls(), kalshi(0.50, 0.52), META, "live")             # Kalshi agrees with Polymarket US: only global says cheap
    assert rows(o, "U", "both", 0).empty and len(rows(o, "U", "global", 0))


def test_us_long_side_can_be_the_second_team():
    a = T.attempts(polls(), kalshi(), META, "live")
    b = T.attempts(polls(us=(0.48, 0.50)), kalshi(), {**META, "side0": 1}, "live")
    pd.testing.assert_frame_equal(a, b)


def test_fill_needs_the_price_to_last():
    q = polls()
    q.loc[1:, ["us_bid", "us_ask"]] = 0.58, 0.60                         # gone at the next poll
    x = rows(T.attempts(q, kalshi(), META, "live"), "U", "both", 0)
    assert len(x) == 1 and np.isnan(x["px"].iloc[0])


def test_kalshi_fill_uses_the_next_minute_close():
    kt, kb, ka = kalshi(0.48, 0.50)
    o = T.attempts(polls(us=(0.58, 0.60)), (kt, kb, ka), META, "live")
    x = rows(o, "K", "both", 0).iloc[0]
    assert x["px"] == pytest.approx(0.50) and x["fee"] == pytest.approx(0.07 * 0.25)
    after = kt > 1e6
    o = T.attempts(polls(us=(0.58, 0.60)), (kt, np.where(after, 0.56, kb), np.where(after, 0.58, ka)), META, "live")
    assert np.isnan(rows(o, "K", "both", 0).iloc[0]["px"])


def test_signals_do_not_use_later_prices():
    rng = np.random.default_rng(0)
    w = lambda n, s: 0.5 + np.cumsum(rng.normal(0, s, n)).clip(-.3, .3)
    q = polls(3000)
    g, u = w(3000, .002).round(2), w(3000, .002).round(2)
    q["g_bid"], q["g_ask"], q["us_bid"], q["us_ask"] = g - .01, g + .01, u - .01, u + .01
    kt = 1e6 - 600 + 60 * np.arange(100)
    m = w(100, .01).round(2)
    full = T.attempts(q, (kt, m - .01, m + .01), META, "live")
    cut = 1e6 + 2000
    part = T.attempts(q[q["ts"] <= cut], tuple(v[kt <= cut] for v in (kt, m - .01, m + .01)), META, "live")
    c = ["venue", "ref", "side", "ts", "ask", "G", "U", "K", "edge", "g_move"]
    pd.testing.assert_frame_equal(full[full["ts"] <= cut][c].reset_index(drop=True), part[c].reset_index(drop=True))
    assert len(part) > 5


def test_one_attempt_per_side_per_cooldown():
    x = rows(T.attempts(polls(), kalshi(n=60), META, "live"), "U", "both", 0)
    assert len(x) == 6 and np.diff(x["ts"]).min() >= 300


def test_decided_matches_keep_their_later_value():
    q = polls(400)
    q.loc[200:, ["g_bid", "us_bid"]] = np.nan                             # team 0 collapses: no bids, asks at 1c, then the log ends
    q.loc[200:, ["g_ask", "us_ask"]] = 0.01
    x = rows(T.attempts(q, kalshi(), {**META, "result": 1.0}, "live"), "U", "both", 0).iloc[0]
    assert x["m300"] == pytest.approx(0.005) and x["m1800"] == 0 and x["payout"] == 0


def test_nothing_here_can_trade():
    for p in (Path(__file__).resolve().parents[1] / "research" / "triangulation").glob("*.py"):
        assert "import executor" not in p.read_text() and ".post(" not in p.read_text()


def _net():
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "triangulation"))
    import net
    return net


def _match(N, trades, g0=(0.49, 0.51), result=0):
    t = np.arange(0, 1000, 10.0)
    g = {j: pd.DataFrame(dict(ts=t, bid=b, ask=a)) for j, (b, a) in enumerate((g0, (1 - g0[1], 1 - g0[0])))}
    us = pd.DataFrame(dict(ts=[0.0], state=["MARKET_STATE_OPEN"], bids=["[[0.48,5],[0.47,20],[0.46,5],[0.45,5],[0.44,5]]"], asks=["[[0.52,5],[0.53,30],[0.54,5],[0.55,5],[0.56,5]]"]))
    tr = pd.DataFrame(trades, columns=["ts", "price", "qty", "taker_side"])
    return N.M.Match("m", 0, result, 0.0, g, us, tr, [(-1.0, float("inf"))])


def test_hedged_quotes_queue_net_cap_and_value():
    N = _net()
    S, B = "ORDER_SIDE_SELL", "ORDER_SIDE_BUY"
    # 3c under 50c = 47c, behind 20 shown there: a 25-lot at 47c gives us 5
    f = N.simulate(_match(N, [(5.0, 0.47, 25, S)]), 0.03, 0.25)
    assert [(x["team"], x["price"], x["contracts"]) for x in f] == [(0, 0.47, 5)]
    assert N.simulate(_match(N, [(5.0, 0.47, 25, S)]), 0.03, 0.25, through=True) == []
    # trades through our price fill all 10; the net cap stops at 20 of one team
    many = [(5.0 + 10 * i, 0.46, 1, S) for i in range(6)]
    f = N.simulate(_match(N, many), 0.03, 0.25)
    assert sum(x["contracts"] for x in f) == 20
    # buying the other team frees room, and a pair pays $1 whoever wins
    f = N.simulate(_match(N, many + [(66.0, 0.54, 1, B), (76.0, 0.46, 1, S)]), 0.03, 0.25)
    n = {j: sum(x["contracts"] for x in f if x["team"] == j) for j in (0, 1)}
    assert n == {0: 30, 1: 10}
    v = N.value(_match(N, [], result=1), f)
    assert {x["team"]: x["payout"] for x in v} == {0: 0.0, 1: 1.0} and v[0]["m300"] == pytest.approx(0.5)


def test_hedged_quotes_ignore_the_price_until_the_delay_has_passed():
    N = _net()
    m = _match(N, [(10.1, 0.40, 50, "ORDER_SIDE_SELL"), (10.3, 0.40, 50, "ORDER_SIDE_SELL")])
    for j, p in ((0, 0.40), (1, 0.60)):                                    # global drops 10c at t = 10
        m.g[j].loc[1:, ["bid", "ask"]] = p - .01, p + .01
    f = N.simulate(m, 0.03, 0.25)
    assert [(x["ts"], x["price"]) for x in f] == [(10.1, 0.47)]            # still resting at the stale price at 10.1, moved by 10.25


def test_strict_fills_stop_at_the_size_that_traded_and_reject_crossing_quotes():
    N = _net()
    S_ = "ORDER_SIDE_SELL"
    m = _match(N, [(5.0, 0.46, 0.5, S_), (6.0, 0.46, 3, S_)])
    assert [x["contracts"] for x in N.simulate(m, 0.03, 0.25)] == [10]
    assert [x["contracts"] for x in N.simulate(m, 0.03, 0.25, strict=True)] == [0.5, 3]
    m.us = pd.DataFrame(dict(ts=[0.0, 0.1], state=["MARKET_STATE_OPEN"] * 2, bids=["[[0.48,5]]", "[[0.40,5]]"], asks=["[[0.52,5]]", "[[0.45,5]]"]))
    assert not N.simulate(m, 0.03, 0.25, strict=True)                      # the ask fell to 45c before our 47c bid arrived


def test_shared_budget_matches_the_plain_simulation_without_a_limit_and_waits_with_one():
    N = _net()
    import budget as B
    S_ = "ORDER_SIDE_SELL"
    m = _match(N, [(5.0, 0.46, 3, S_), (15.0, 0.46, 4, S_), (25.0, 0.47, 25, S_)])
    plain = N.simulate(m, 0.03, 0.25, skew=0.01, strict=True)
    f, _ = B.simulate_day([m], rate=1e9)
    assert [(x["ts"], x["price"], x["contracts"]) for x in f] == [(x["ts"], x["price"], x["contracts"]) for x in plain]
    moved = _match(N, [(10.5, 0.40, 50, S_)])
    for j, p in ((0, 0.40), (1, 0.60)):
        moved.g[j].loc[1:, ["bid", "ask"]] = p - .01, p + .01
    assert B.simulate_day([moved], rate=1e9)[0] == []                      # pulled down to 37c before the 40c trade
    assert [x["price"] for x in B.simulate_day([moved], rate=1e9, lat=1.0)[0]] == [0.47]      # too slow: hit at the old price
    busy = [_match(N, []) for _ in range(20)]
    assert B.simulate_day(busy, rate=1e9)[1] == 40 and B.simulate_day(busy, rate=1)[1] <= 1000 and B.simulate_day(busy[:20], rate=2)[1] == 40
    first = B.simulate_day([_match(N, [(9.0, 0.46, 3, S_)]) for _ in range(20)], rate=2)[0]
    assert len(first) < 20                                                 # with 2 a second not every quote is out before the trade


def test_forward_verdict_counts_only_unplayed_matches_and_looks_once():
    _net()
    import forward as F
    def fills(n, start, win):
        return pd.DataFrame([dict(cid=f"{start}-{i}", start_ts=start + i * 3600, team=0, price=.5, contracts=10.0, payout=float(i % 100 < win), m1800=.5 + (win - 50) / 100 + (i % 2) * .01) for i in range(n)])
    old = fills(400, F.FROM - 400 * 3600, 100)
    assert F.verdict(old, F.FROM)[0].startswith("collecting: 0")
    assert F.verdict(pd.concat([old, fills(299, F.FROM, 100)]), F.FROM)[0].startswith("collecting: 299")
    assert F.verdict(fills(320, F.FROM, 100).assign(payout=lambda d: .6 + (d.index % 2) * .1), F.FROM)[0] == "PASS"
    assert F.verdict(fills(320, F.FROM, 50), F.FROM)[0] == "FAIL"
    assert F.verdict(fills(100, F.FROM, 100), F.LAST + 2 * 86400)[0].startswith("no verdict")
