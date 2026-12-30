"""research/soccer_alpha: nothing looks ahead, fills need a real trade past the price, the safe side really is safe, and the accounting is right."""
import importlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

D = Path(__file__).resolve().parents[1] / "research" / "soccer_alpha"
NAMES = ["build", "fetch", "mine", "quote", "fair", "early", "dips", "ledger", "tape", "study", "boost", "placebo", "safe", "tapes", "kalshi_fetch", "deep_build", "deep_model"]


@pytest.fixture(scope="module")
def lib():
    """import the study's modules without leaving their common names behind for other studies' tests"""
    old, path = {n: sys.modules.pop(n, None) for n in NAMES}, list(sys.path)
    sys.path.insert(0, str(D))
    out = {}
    try:
        for n in ("build", "mine", "quote", "fair", "dips", "ledger", "tape", "study", "boost"):
            out[n] = importlib.import_module(n)
        yield type("Lib", (), out)
    finally:
        sys.path[:] = path
        for n in NAMES:
            sys.modules.pop(n, None)
            if old[n] is not None:
                sys.modules[n] = old[n]


KO = 1_796_000_400                                                             # a whole minute
M = "26DEC01AAABBB"


def market(kind, end, strike=np.nan, result="no"):
    return dict(ticker=f"KXT{kind}-{M}-{end}", kind=kind, strike=strike, result=result, match=M, ko=float(KO), end=float(KO + 110 * 60), open=KO - 90000.0, fee=0.0, league="KXTGAME", volume=100.0)


MK = pd.DataFrame([market("GAME", "AAA", result="yes"), market("GAME", "BBB"), market("GAME", "TIE"), market("TOTAL", "3", 2.5), market("TOTAL", "2", 1.5, "yes")])


def bars(seed=0, late=None):
    """one-minute bars of five markets from 30 minutes before kick-off to the end; `late` = everything after that minute is changed"""
    r, rows = np.random.default_rng(seed), []
    for i, m in enumerate(MK["ticker"]):
        mid = np.clip(.4 + .02 * i + np.cumsum(r.normal(0, .006, 141)), .1, .9)
        for k in range(141):
            b = round(float(mid[k]) - .01, 2)
            if late is not None and k - 30 > late:
                b = .5
            rows.append((m, KO + 60 * (k - 30), b, b, b, b, b + .02, b + .02, b + .02, b + .02, b, b + .02, b, b, b + .01, 20.0, 100.0 + k))
    return pd.DataFrame(rows, columns=["ticker", "t", "bo", "bh", "bl", "bc", "ao", "ah", "al", "ac", "po", "ph", "pl", "pc", "pm", "vol", "oi"])


def panel(lib, tmp_path, b):
    f = tmp_path / f"{M}.parquet"
    b.to_parquet(f)
    return lib.build.one((f, MK))


KNOWN = ["bid", "ask", "ret1", "ret5", "ret15", "vol1", "vol5", "vol30", "flow5", "flow30", "dipb", "popa", "oi", "doi5", "st", "sum3", "gjump", "goals", "lead", "sj"]


def test_features_do_not_look_ahead(lib, tmp_path):
    a, b = panel(lib, tmp_path, bars()), panel(lib, tmp_path, bars(late=60))
    a, b = (x[x["minute"] <= 60].sort_values(["ticker", "minute"]).reset_index(drop=True) for x in (a, b))
    assert len(a) == len(b) > 300
    pd.testing.assert_frame_equal(a[KNOWN], b[KNOWN])
    assert not np.allclose(a["m60"], b["m60"])                                  # the later prices do change


def test_what_happens_next_is_the_next_minute(lib, tmp_path):
    raw = bars()
    p = panel(lib, tmp_path, raw)
    t = MK["ticker"][3]
    x, y = p[(p["ticker"] == t)].set_index("minute"), raw[raw["ticker"] == t].set_index("t")
    n = y.loc[KO + 60 * 21]
    assert x.loc[20, "bid1"] == pytest.approx(n["bc"], abs=1e-6) and x.loc[20, "ask1"] == pytest.approx(n["ac"], abs=1e-6)
    assert x.loc[20, "lo1"] == pytest.approx(n["pl"], abs=1e-6) and x.loc[20, "hi1"] == pytest.approx(n["ph"], abs=1e-6) and x.loc[20, "nv"] == 20
    z = y.loc[KO + 60 * 26]
    assert x.loc[20, "m5"] == pytest.approx((z["bc"] + z["ac"]) / 2, abs=1e-6)                 # five minutes after the fill minute
    assert (p.loc[p["minute"] > 100, "m60"] == p.loc[p["minute"] > 100, "pay"]).all()           # past the end: the result


def test_teams_and_draws_are_separate_groups(lib, tmp_path):
    p = panel(lib, tmp_path, bars())
    for c, v in (("league", "KXTGAME"), ("strike", 0.0), ("fee", 0.0), ("volume", 1.0), ("ko", float(KO))):
        p[c] = v
    p["kind"] = p["ticker"].map(MK.set_index("ticker")["kind"])
    for c in ("match", "ticker", "kind", "league"):
        p[c] = p[c].astype("category")
    p.to_parquet(tmp_path / "panel_x.parquet")
    d = lib.mine.read(tmp_path, "x")
    got = d.groupby(d["ticker"].astype(str))["g"].first().astype(str)
    assert got[MK["ticker"][0]] == got[MK["ticker"][1]] == "team" and got[MK["ticker"][2]] == "draw" and got[MK["ticker"][3]] == "total"


def test_the_safe_side_is_safe(lib):
    F, t = lib.fair, dict(over=("tot", 2.5, 0), draw=("res", -1, 0), btts=("btts", 0, 0), score=("score", 1, 1), first=("res", 0, 0))
    move = lambda k, h, a: (F.surface(t[k], h + 1, a) - F.surface(t[k], h, a), F.surface(t[k], h, a + 1) - F.surface(t[k], h, a))
    assert all((x >= -1e-6).all() for x in move("over", 1, 0)) and all((x >= -1e-6).all() for x in move("btts", 0, 0))
    assert all((x <= 1e-6).all() for x in move("score", 1, 1))                                 # the current score can only be spoiled
    a, b = move("first", 0, 0)
    assert (a > 0).any() and (b < 0).any()                                                     # a team's own market can go both ways
    a, b = move("draw", 1, 0)
    assert (b > 0).any() and (a < 0).any()                                                     # a draw is not safe to sell once somebody leads


def row(**k):
    d = dict(match="A", ticker="T-1", m=0, g="total", league="L", bid=.40, ask=.42, spr=2.0, fair=.41, dn=.1, up=.3, sj=30, lo1=np.nan, hi1=np.nan, nv=100.0, fee=0.0, minute=20, ko=float(KO), m1=.4, m5=.41, m15=.42, m60=.5, pay=1.0, bh1=np.nan, al1=np.nan)
    return d | k


def test_orders_need_a_trade_past_the_price_on_the_safe_side(lib):
    f = lambda *r, **k: lib.dips.orders(pd.DataFrame(r), .05, .02, **k)
    assert len(f(row(lo1=.35))) == 0                                                           # at our price: not a fill
    x = f(row(lo1=.34))
    assert len(x) == 1 and x["px"].iat[0] == pytest.approx(.35) and x["side"].iat[0] == 1 and x["qty"].iat[0] == 10 and x["p_m5"].iat[0] == pytest.approx(.06) and x["p_pay"].iat[0] == pytest.approx(.65)
    assert len(f(row(lo1=.34), tick=.01)) == 0 and len(f(row(lo1=.33), tick=.01)) == 1
    assert len(f(row(lo1=.34, sj=5))) == 0 and len(f(row(lo1=.34, sj=6))) == 1                 # a jump in the last five minutes: no order
    assert len(f(row(lo1=.34, dn=-.02))) == 0                                                  # a goal could hurt it
    assert len(f(row(lo1=.34, dn=-.2), unsafe=True)) == 1
    assert len(f(row(lo1=.34, fair=.36))) == 0                                                 # not cheap enough against the model
    s = f(row(hi1=.48, dn=-.4, up=-.1, fair=.41, m5=.44, pay=0.0, fee=.0175))
    assert len(s) == 1 and s["side"].iat[0] == -1 and s["px"].iat[0] == pytest.approx(.47) and s["cost"].iat[0] == pytest.approx(.53)
    assert s["p_m5"].iat[0] == pytest.approx(.47 - .44 - .0175 * .47 * .53) and s["p_pay"].iat[0] == pytest.approx(.47 - .0175 * .47 * .53)


def test_the_tape_check_counts_only_our_side(lib, tmp_path):
    p, k = tmp_path / "t.json", f"T-1|{KO + 1200}"
    p.write_text(json.dumps({k: [[5.0, .34, 7.0, False], [9.0, .33, 6.0, True], [20.0, .35, 50.0, False], [30.0, .30, 4.0, False]]}))
    f = lib.dips.orders(pd.DataFrame([row(lo1=.30)]), .05, .02)
    x = lib.tape.fetch(f, p)
    assert x["past"].iat[0] == 11 and x["past_any"].iat[0] == 17 and x["first"].iat[0] == 5 and x["sweep"].iat[0] == 7


def test_longshot_offers_by_hand(lib):
    r = lambda **k: row(**(dict(g="team", bid=.08, ask=.11, spr=3.0, mid=.095, hi1=.12, pay=0.0, m15=.09) | k))
    f = lambda *x, **k: lib.study.longshot(pd.DataFrame(x), **k)
    x = f(r())
    assert len(x) == 1 and x["px"].iat[0] == pytest.approx(.11) and x["cost"].iat[0] == pytest.approx(.89) and x["p_pay"].iat[0] == pytest.approx(.11) and x["p_m15"].iat[0] == pytest.approx(.02)
    assert f(r(pay=1.0, fee=.0175))["p_pay"].iat[0] == pytest.approx(-.89 - .0175 * .11 * .89)
    assert len(f(r(hi1=.11))) == 0                                                             # a trade at our price is not a fill
    assert len(f(r(spr=1.0))) == 0 and len(f(r(mid=.16))) == 0 and len(f(r(g="draw"))) == 0 and len(f(r(minute=-1))) == 0
    assert len(f(r(), tick=.01)) == 0 and len(f(r(hi1=.13), tick=.01)) == 1
    y = f(r(hi1=np.nan, nv=0.0, bh1=.11))                                                       # a goal, the bid leaps to our price, nobody trades: we would have been hit
    assert len(y) == 1 and y["qty"].iat[0] == 10 and len(f(r(hi1=np.nan, nv=0.0, bh1=.10))) == 0 and len(f(r(hi1=np.nan, nv=0.0, bh1=.11), cross=False)) == 0
    b = lib.study.dip(pd.DataFrame([row(fit=.01, al1=.35, nv=0.0)]))
    assert len(b) == 1 and b["px"].iat[0] == pytest.approx(.35) and b["qty"].iat[0] == 10


def test_the_next_minutes_extremes(lib, tmp_path):
    p, raw = panel(lib, tmp_path, bars()), bars()
    raw.loc[raw["t"] == KO + 60 * 21, "bh"] += .05
    p = panel(lib, tmp_path, raw)
    p["ticker"] = p["ticker"].astype("category")
    p.to_parquet(tmp_path / "p.parquet")
    p["bh1"], p["al1"] = lib.quote.crossed(tmp_path / "p.parquet")
    x, y = p[p["ticker"].astype(str) == MK["ticker"][3]].set_index("minute"), raw[raw["ticker"] == MK["ticker"][3]].set_index("t")
    assert x.loc[20, "bh1"] == pytest.approx(y.loc[KO + 60 * 21, "bh"], abs=1e-6) and x.loc[20, "al1"] == pytest.approx(y.loc[KO + 60 * 21, "al"], abs=1e-6) and np.isnan(x["bh1"].iloc[-1])


def test_holm(lib):
    h = lib.study.holm(dict(A=.01, B=.04))
    assert h["A"] == pytest.approx(.02) and h["B"] == pytest.approx(.04)
    h = lib.study.holm(dict(A=.03, B=1.0))
    assert h["A"] == pytest.approx(.06) and h["B"] == 1.0


def test_ledger_by_hand(lib):
    z = pd.DataFrame(dict(match=["A", "A", "B"], ticker=["1", "2", "3"], league=["L", "L", "K"], kind="total", minute=[0, 10, 0], ko=[0.0, 0.0, 3600.0], side=1, cost=[.5, .4, .2], qty=[10.0, 10.0, 10.0], fees=[.01, 0, 0],
                          payout=[1.0, 0.0, 1.0], spr=2.0, end=[7200.0, 7200.0, 10800.0]))
    s = lib.ledger.summary(z, 2)
    assert s["gross"] == pytest.approx(5 - 4 + 8) and s["fees"] == pytest.approx(.1) and s["net"] == pytest.approx(8.9) and s["bought"] == pytest.approx(11) and s["roi"] == pytest.approx(8.9 / 11)
    r = 8.9 / 11
    assert s["se"] == pytest.approx(np.sqrt((.9 - r * 9) ** 2 + (8 - r * 2) ** 2) / 11)
    assert s["peak_capital"] == pytest.approx(11) and s["win_rate"] == pytest.approx(2 / 3) and s["profit_factor"] == pytest.approx(12.9 / 4) and s["drawdown"] == pytest.approx(4) and s["hours_held"] == pytest.approx(2)


def test_cell_errors_are_by_match(lib):
    r = np.random.default_rng(1)
    m, x = r.integers(0, 40, 2000), r.normal(.01, .1, 2000)
    c = lib.mine.cells(np.zeros(2000, int), 1, m, x, (m > 20).astype(int))
    e = pd.Series(x - x.mean()).groupby(m).sum()
    assert c["mean"][0] == pytest.approx(100 * x.mean()) and c["t"][0] == pytest.approx(x.mean() / (np.sqrt((e ** 2).sum()) / 2000)) and c["matches"][0] == len(set(m))


def test_trees_find_a_step(lib):
    r = np.random.default_rng(2)
    X = r.uniform(-1, 1, (20000, 3)).astype("float32")
    y = np.where((X[:, 1] > .2) & (X[:, 0] < 0), 1.0, 0.0) + r.normal(0, .3, 20000)
    t = lib.boost.Trees(n=60).fit(X[:15000], y[:15000])
    p = t.predict(X[15000:])
    assert np.corrcoef(p, y[15000:])[0, 1] > .75 and t.gain[2] < .05 * t.gain[:2].min()


def test_nothing_here_can_trade():
    for f in D.glob("*.py"):
        s = f.read_text()
        assert "executor" not in s and "requests.post" not in s and "portfolio" not in s



@pytest.fixture(scope="module")
def fwd(lib):
    """dip_forward.py and stress.py, on the same copies of the study's modules"""
    names = ["build", "fair", "quote", "study", "dip_forward", "stress"]
    old, path = {n: sys.modules.get(n) for n in names}, list(sys.path)
    sys.path.insert(0, str(D))
    try:
        sys.modules.update({n: getattr(lib, n) for n in names[:4]})
        for n in names[4:]:
            sys.modules.pop(n, None)
        yield importlib.import_module("dip_forward"), importlib.import_module("stress")
    finally:
        sys.path[:] = path
        for n in names:
            sys.modules.pop(n, None)
            if old[n] is not None:
                sys.modules[n] = old[n]


def test_late_orders(fwd):
    S = fwd[1]
    d = pd.DataFrame([row(minute=m, lo1=.30 + .01 * m) for m in range(20)])
    d["ticker"] = d["ticker"].astype("category")
    assert list(S.later(d, 6)[:3]) == [6, 7, 8] and S.later(d, 6)[-1] == -1
    assert S.late(d)["lo1"].iat[3] == pytest.approx(.34) and np.isnan(S.late(d)["lo1"].iat[-1])


def test_fills_are_closed_at_the_real_quote(fwd, tmp_path):
    F = fwd[0]
    (tmp_path / "m").mkdir()
    # quotes at minutes 0, 24 and 30; the 24 one is 30c wide and still the price we would have had to take
    pd.DataFrame(dict(ticker="T-1", t=[KO, KO + 60 * 24, KO + 60 * 30], bc=[.40, .20, .60], ac=[.42, .50, .62])).to_parquet(tmp_path / "m" / "A.parquet")
    f = pd.DataFrame([dict(match="A", ticker="T-1", minute=20, ko=float(KO), side=s, px=.35, pay=1.0, mf=.001) for s in (1, -1)] + [dict(match="A", ticker="T-1", minute=88, ko=float(KO), side=1, px=.35, pay=1.0, mf=0.0)])
    x = F.closed(tmp_path, f, {"A": KO + 60 * 90})
    assert x[0] == pytest.approx(.20 - .35 - .07 * .2 * .8 - .001) and x[1] == pytest.approx(.35 - .50 - .07 * .25 - .001) and x[2] == pytest.approx(.65)


def dips_(n, gain=.03, held=.05, t0=None, wait=3600):
    t0 = 1798658100.0 if t0 is None else t0
    return pd.DataFrame([dict(match=f"M{t0}{i}", ko=t0 + wait * i, qty=10.0, sold=gain + .02 * (-1) ** i, held=held) for i in range(n)])


def test_the_forward_rule_is_frozen(fwd):
    import hashlib
    import inspect
    F = fwd[0]
    assert (F.FROM, F.LAST, F.LOOK, F.LEAST, F.WAIT, F.DEPTH, F.MINUTES, F.BAR, F.U.EDGE, F.U.SIZE, F.U.D.FIT, F.U.D.QUIET, F.U.D.HURT) == (1798658100.0, 1803859200.0, 200, 120, 172800, .08, 5, 2.0, .02, 10.0, .025, 5, .005)
    src = "".join(inspect.getsource(x) for x in (F.closed, F.verdict, F.window, F.fills, F.U.dip, F.U.halves, F.U.D.orders, F.Q.crossed, F.Q.panel, F.Q.stat, F.B.cube, F.B.one, F.B.main, F.B.deep.table, F.B.score.score, F.B.score.filled, F.M.one, F.M.surface,
                                                 F.M.main, F.M.M.terms, F.M.M.pays, F.P.row, F.P.frame, F.P.batch, F.P.single))
    assert hashlib.sha256(src.encode()).hexdigest()[:12] == "3114a07a50a1"


def test_nothing_but_the_count_before_the_look(fwd):
    F = fwd[0]
    late = F.LAST + F.WAIT
    assert F.verdict(dips_(199), F.FROM + 90 * 86400 - 3e6) == ("collecting: 199 of 200 matches with a fill", {})
    assert F.verdict(dips_(300, t0=F.FROM - 5e6), F.FROM + 1e6)[0].startswith("collecting: 0 of")                          # kicked off before the start
    assert F.verdict(dips_(200), F.FROM + 199 * 3600 + F.WAIT - 1)[0].startswith("collecting: 199")                        # the last one is not 48 hours old
    assert F.verdict(dips_(119), late)[0].startswith("no verdict: only 119") and F.verdict(dips_(120), late)[0] == "PASS"
    s, n = F.verdict(pd.concat([dips_(200), dips_(50, gain=-.9, t0=F.FROM + 201 * 3600)]), F.FROM + 3e6)
    assert s == "PASS" and n["matches"] == 200 and n["sold"] == pytest.approx(3)                                           # only the first 200 count


def test_every_condition_of_the_forward_rule(fwd):
    F, now = fwd[0], 1798658100.0 + 3e6
    assert F.verdict(dips_(200, gain=.001), now)[0] == "FAIL" and F.verdict(dips_(200, held=-.01), now)[0] == "FAIL"
    x = dips_(200)
    x.loc[x.index[100:], "sold"] = -.001
    assert F.verdict(x, now)[0] == "FAIL"                                                                                  # second half below zero
    x = dips_(200, gain=-.002)
    x.loc[[1, 50, 110, 150, 190], "sold"] = .9
    assert F.verdict(x, now)[0] == "FAIL"                                                                                  # five matches carry it
