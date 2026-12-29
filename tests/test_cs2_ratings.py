"""CS2 ratings study: nothing from the future gets into a forecast, bets and fees are right, the rule is frozen."""
import importlib.util
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

DIR = Path(__file__).resolve().parents[1] / "research" / "cs2_ratings"


def load(name):
    """Load by path: other studies also have a study.py."""
    spec = importlib.util.spec_from_file_location(f"cs2_{name}", DIR / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def mods():
    keep = {k: sys.modules.pop(k, None) for k in ("ratings", "study", "fetch")}
    path = list(sys.path)
    sys.path.insert(0, str(DIR))
    out = {n: load(n) for n in ("ratings", "fetch", "study")}
    sys.path[:] = path
    for k, v in keep.items():
        sys.modules.pop(k, None)
        if v is not None:
            sys.modules[k] = v
    return out


def raw(rows):
    """rows: (event, name, team id, result, open, close, start)"""
    return pd.DataFrame([dict(series=e.split("-")[0], event=e, ticker=f"{e}-{n}", team=i, name=n, result=r, open=o, close=c, start=s, tournament="T") for e, n, i, r, o, c, s in rows])


def fake(n=400, teams=12, seed=0):
    rng = np.random.default_rng(seed)
    a = rng.integers(0, teams, n)
    b = (a + rng.integers(1, teams, n)) % teams
    start = np.sort(rng.uniform(0, 100, n)) * 86400 + 1.79e9
    return pd.DataFrame(dict(event=[f"KXCS2GAME-{i}" for i in range(n)], a=[f"t{i}" for i in a], b=[f"t{i}" for i in b], y=(rng.random(n) < 1 / (1 + np.exp((a - b) / 4))).astype(float),
                             ma=0, mb=0, start=start, at=start - 600, close=start + 7200))


def test_names_and_ids_become_one_team_but_academies_stay_apart(mods):
    t = "2026-05-01T00:00:00Z"
    d = raw([("KXCS2GAME-1", n, i, "yes", t, t, 0) for n, i in (("BetBoom", "x"), ("BetBoom Team", "x"), ("BB Team", "y"), ("betboom team", "y"), ("BESTIA", "z"), ("BESTIA Academy", "z"))])
    k = mods["ratings"].team_keys(d)
    assert k["betboom"] == k["betboom team"] == k["bb team"]
    assert k["bestia"] != k["bestia academy"]


def test_matches_reads_winner_maps_and_voids(mods):
    o, c = "2026-05-01T00:00:00Z", "2026-05-02T03:00:00Z"
    d = raw([("KXCS2GAME-A", "One", "1", "yes", o, c, 1.0e9), ("KXCS2GAME-A", "Two", "2", "no", o, c, 1.0e9), ("KXCS2GAME-B", "One", "1", "scalar", o, c, 1.1e9), ("KXCS2GAME-B", "Two", "2", "scalar", o, c, 1.1e9)]
            + [(f"KXCS2MAP-A-{i}", n, dict(One="1", Two="2")[n], r, o, c, 1.0e9) for i, w in ((1, "One"), (2, "Two"), (3, "One")) for n, r in (("One", "yes" if w == "One" else "no"), ("Two", "yes" if w == "Two" else "no"))])
    m = mods["ratings"].matches(d).set_index("event")
    assert (m.y["KXCS2GAME-A"], m.ma["KXCS2GAME-A"], m.mb["KXCS2GAME-A"]) == (1, 2, 1)
    assert np.isnan(m.y["KXCS2GAME-B"])
    assert m["at"]["KXCS2GAME-A"] == 1.0e9 - 600
    assert mods["ratings"].share(m.loc[["KXCS2GAME-A"]], .8)[0] == pytest.approx(.2 + .8 * 2 / 3)


@pytest.mark.parametrize("kind", ["elo", "paired"])
def test_a_forecast_never_uses_a_later_result(mods, kind):
    r, m = mods["ratings"], fake()
    f = (lambda x: r.elo(x, 1.0, .2, .5)) if kind == "elo" else (lambda x: r.paired(x, 480, .1, .8, first=float(m["at"].min())))
    base, cut = f(m), 250
    flip = m.copy()
    late = flip.close >= m["at"][cut]                    # every result not yet known when match `cut` is forecast
    flip.loc[late, "y"] = 1 - flip.y[late]
    new = f(flip)
    assert np.allclose(base[:cut + 1], new[:cut + 1], equal_nan=True)
    assert not np.allclose(base[-20:], new[-20:])


@pytest.mark.parametrize("kind", ["elo", "paired"])
def test_ratings_find_the_stronger_team(mods, kind):
    r, m = mods["ratings"], fake(1500, 8, 3)
    e = r.elo(m, 1.0, .2, 0.) if kind == "elo" else r.paired(m, 480, .1, 0., first=float(m["at"].min()))
    gap = m.a.str[1:].astype(int) - m.b.str[1:].astype(int)
    assert np.corrcoef(e[-300:, 0], gap[-300:])[0, 1] < -.75          # in fake() the lower number wins more


def test_start_time_and_tournament_come_from_the_rules_text(mods):
    f = mods["fetch"]
    x = "If Young27 wins the CyberClash 2026: LUNTIKI vs. Young27 CS2 match originally scheduled for Dec 27, 2026 at 11:30 AM EST, then the market resolves to Yes."
    assert f.start_of(x) == pd.Timestamp("2026-12-27T16:30:00Z").timestamp()
    assert f.start_of(x.replace("Dec 27", "Jul 5").replace("EST", "EDT")) == pd.Timestamp("2026-07-05T15:30:00Z").timestamp()
    assert f.start_of("no date") is None
    assert f.TITLE.search(x)[1] == "CyberClash 2026"


def test_quote_is_the_last_candle_ended_by_then(mods):
    q = mods["fetch"].quote
    c = [dict(end_period_ts=t, yes_bid=dict(close=str(b)), yes_ask=dict(close_dollars=str(b + .02))) for t, b in ((100, .40), (160, .45), (220, .60))]
    assert q(c, 160) == pytest.approx((.45, .47))
    assert q(c, 219) == pytest.approx((.45, .47))
    assert np.isnan(q(c, 99)[0])


def test_bets_take_the_better_side_and_pay_the_fee(mods):
    s = mods["study"]
    d = pd.DataFrame(dict(event=["buy a", "buy b", "none"], start=0.0, bid=[.48, .60, .50], ask=[.50, .62, .52], pay=[1.0, 0.0, 1.0]))
    b = s.bets(d, np.array([.60, .50, .51])).set_index("event")
    assert list(b.index) == ["buy a", "buy b"]
    assert b.px["buy a"] == .50 and b.roi["buy a"] == pytest.approx(1 / (.50 + .07 * .25) - 1)
    assert b.px["buy b"] == pytest.approx(.40) and b.claimed["buy b"] == pytest.approx(.50 - .40 - .07 * .24)
    assert b.won["buy b"] == 1
    v = s.bets(d.assign(pay=.5), np.array([.60, .50, .51])).set_index("event")
    assert v.roi["buy a"] == pytest.approx(.5 / .5175 - 1)               # a void pays the settlement value


def test_errors_are_clustered_by_day(mods):
    f = mods["study"].by_day
    x = np.random.default_rng(0).normal(0, 1, 200)
    alone = f(x, np.arange(200))[1]
    assert alone == pytest.approx(x.std(ddof=1) / 200 ** .5)
    assert f(np.repeat(x, 5), np.repeat(np.arange(200), 5))[1] == pytest.approx(alone)


def test_verdict(mods):
    s = mods["study"]
    st = np.linspace(s.ts(s.TEST[0]), s.ts(s.TEST[1]) - 1, 300)
    b = lambda mean, n=300: pd.DataFrame(dict(start=st[:n], day=np.floor(st[:n] / 86400), roi=mean + np.tile([-.5, .5], 150)[:n]))
    assert s.verdict((.01, .002), b(.2))[0] == "PASS"
    assert s.verdict((.001, .002), b(.2))[0] == "LEAD"
    assert s.verdict((.01, .002), b(.001))[0] == "LEAD"
    assert s.verdict((.01, .002), b(-.05))[0] == "NOT SUPPORTED"
    assert s.verdict((.001, .002), b(.001))[0] == "NOT SUPPORTED"
    assert s.verdict((.01, .002), b(.2, 90))[0] == "LEAD"
    assert s.verdict((.01, .002), b(.2, 0))[0] == "NOT SUPPORTED"


def test_rule_constants_are_frozen(mods):
    s = mods["study"]
    assert (s.RATING, s.FIT, s.TEST, s.N_FIT, s.MAX_SPREAD, s.BAR) == (dict(half=480.0, ridge=0.1, use_maps=0.8), ("2026-07-01", "2026-10-01"), ("2026-10-01", "2026-12-28"), 1200, 0.10, 0.02)
    assert mods["ratings"].MIN_GAMES == 5 and mods["ratings"].LEAD == 600


def test_nothing_here_can_trade():
    for f in DIR.glob("*.py"):
        assert not re.search(r"executor|requests\.(post|put|delete)|\.post\(", f.read_text())
