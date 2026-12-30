"""research/soccer_deep: score read from prices, the goals model, buying a minute later, outright locks, and the already-scored study."""
import importlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

R = Path(__file__).resolve().parents[1] / "research"


def load(*names):
    """Import this study's modules without clashing with other studies' build.py, fetch.py and so on."""
    every = [*names, "fetch", "kalshi_fetch"]
    keep, path = {n: sys.modules.pop(n) for n in every if n in sys.modules}, list(sys.path)
    sys.path[:0] = [str(R / "soccer_deep"), str(R / "soccer")]
    try:
        return [importlib.import_module(n) for n in names]
    finally:
        sys.path[:] = path
        for n in every:
            sys.modules.pop(n, None)
        sys.modules.update(keep)


B, M, SS, T = load("build", "model", "scored_study", "trades")


def test_score_is_read_from_the_totals_ladder_and_a_goal_can_be_taken_back():
    n = 40
    mid = np.tile(np.array([[.9], [.7], [.4], [.2]]), n)
    mid[:, 10:] = [[1.0], [.9], [.7], [.4]]                       # goal at 10: the ladder adds up to 0.8 more
    mid[:, 20:] = [[1.0], [1.0], [.9], [.7]]                      # goal at 20
    mid[:, 25:] = [[1.0], [.9], [.7], [.4]]                       # ruled out at 25
    win = np.zeros((2, n))
    win[0], win[1] = .4, .3
    win[0, 10:], win[1, 10:] = .7, .1
    win[0, 20:], win[1, 20:] = .4, .3
    win[0, 25:], win[1, 25:] = .7, .1
    g, lead = B.score(mid - .005, mid + .005, win, n)
    assert g[[9, 10, 19, 20, 25, 39]].tolist() == [0, 1, 1, 2, 1, 1]
    assert lead[[9, 10, 20, 25]].tolist() == [0, 1, 0, 1]


def test_an_emptied_book_keeps_its_last_price():
    assert B.filled(np.array([.96, 0.0, 0.0]), np.array([.98, 1.0, 1.0])).tolist() == pytest.approx([.97] * 3)


def snapshot(lh, la, sh=0, sa=0, kinds=True):
    """A match quoted exactly at the model's own prices, 1c wide."""
    h, a = (x.ravel() for x in np.meshgrid(M.G, M.G, indexing="ij"))
    p = (np.exp(-lh) * lh ** M.G / M.FACT)[:, None] * (np.exp(-la) * la ** M.G / M.FACT)[None, :]
    mk = [("GAME", "S-M-AAA", None), ("GAME", "S-M-BBB", None), ("GAME", "S-M-TIE", None), ("TOTAL", "T-M-2", 1.5), ("TOTAL", "T-M-3", 2.5), ("TOTAL", "T-M-5", 4.5), ("BTTS", "B-M-BTTS", None), ("SCORE", "C-M-AAA2BBB1", None),
          ("SCORE", "C-M-BBB1AAA1", None), ("SPREAD", "D-M-AAA2", 1.5), ("TEAMTOTAL", "E-M-BBB2", 1.5)]
    d = pd.DataFrame([dict(match="M", minute=30, kind=k, ticker=t, strike=s, first={"S-M-AAA": 1.0, "S-M-BBB": 0.0}.get(t), goals=sh + sa, lead=sh - sa, result="no") for k, t, s in mk])
    T_ = M.terms(d)
    q = np.array([(p.ravel() * M.pays(T_[t], h + sh, a + sa)).sum() for t in d["ticker"]])
    return d.assign(bid=q - .005, ask=q + .005), T_, q


def test_the_model_recovers_every_market_from_winner_and_totals_prices():
    for s in ((0, 0), (1, 0), (1, 2)):
        d, t, q = snapshot(M.LAM[20], M.LAM[12], *s)
        assert t["C-M-BBB1AAA1"] == ("score", 1, 1) and t["D-M-AAA2"] == ("spr", 0, 1.5) and t["E-M-BBB2"] == ("team", 1, 1.5)
        f = M.fair(d, t)
        assert f["fair"].to_numpy() == pytest.approx(q, abs=2e-3) and f["fit"].iloc[0] < 2e-3


def test_buying_needs_the_price_to_still_be_there_and_pays_the_fee():
    d = pd.DataFrame([dict(match="M", result="yes", bid=.38, ask=.40, bid1=.38, ask1=a1) for a1 in (.40, .41, .39)])
    z = M.buys(d)
    y = z[z["side"] == "yes"]
    assert len(y) == 2 and y["cost"].iloc[0] == pytest.approx(.40 + .07 * .4 * .6) and (z["side"] == "no").sum() == 3


def test_locks_need_both_moments_and_pay_at_least_a_dollar():
    r = lambda t, s, b, a, res: dict(match="M", minute=5, kind="TOTAL", ticker=t, strike=s, bid=b, ask=a, bid1=b, ask1=a, result=res)
    d = pd.DataFrame([r("x-1", 1.5, .48, .50, "yes"), r("x-2", 2.5, .60, .62, "no")])
    L = M.locks(d)
    assert len(L) == 1 and L["paid"].iloc[0] == 2 and L["profit"].iloc[0] == pytest.approx(1 - .5 - .4 - .07 * .25 - .07 * .24)
    assert M.locks(d.assign(bid1=[.48, .50])).empty


def test_entries_wait_for_the_review_and_stop_at_the_cap():
    x = np.array([[0, .99, 5, 1], [100, .30, 1, 1], [110, .96, 10, 1], [150, .97, 10, 1], [171, .97, 150, 1], [172, .97, 9, 0], [173, .98, 100, 1], [174, .98, 100, 1],
                  [200, .50, 5, 0], [201, .97, 5, 1]], float)
    e = SS.entries(x, 50.0, 60)
    assert e.tolist() == [[171, .97, 150], [173, .98, 50]]           # before kick-off, inside a minute, sales, past 200 and right after a collapse don't count
    assert len(SS.entries(x[:3], 50.0, 60)) == 0


def test_exact_limit_and_verdict():
    assert SS.upper(0, 300) == pytest.approx(1 - .025 ** (1 / 300), abs=1e-6)
    mk = lambda n, lose=0, px=.97: pd.DataFrame([dict(ts=float(i), price=px, qty=10.0 + i % 3, ticker=f"t{i}", ev=f"e{i}", win=float(i % (n // lose) != 0) if lose else 1.0) for i in range(n)])
    assert SS.verdict(mk(400), mk(400))[0] == "PASS"
    assert SS.verdict(mk(200), mk(200))[0] == "FAIL" and SS.verdict(mk(400, 10), mk(400, 10))[0] == "FAIL"
    assert SS.verdict(mk(400, 0, .99), mk(400, 0, .99))[1]["loss limit"]


def test_the_resting_side_is_the_takers_mirror():
    x = pd.DataFrame(dict(w=[1.0, 1.0], pnl=[.1, -.1], price=[.5, .5], match=["a", "b"], qty=[1.0, 1.0]))
    assert "+0.00c" in T.line(x)
