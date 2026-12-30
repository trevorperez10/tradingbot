"""research/soccer_stats: ratings use only the past, the corner forecast, the event clock, and the fouls rule."""
import importlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

D = Path(__file__).resolve().parents[1] / "research" / "soccer_stats"
NAMES = ["stats", "market", "corners", "quotes", "versus", "events", "panel", "press", "corners_live", "fouls_study", "fetch", "kalshi_fetch", "build"]


@pytest.fixture(scope="module")
def lib():
    """import the study's modules without leaving their common names behind for other studies' tests"""
    old, path = {n: sys.modules.pop(n, None) for n in NAMES}, list(sys.path)
    sys.path.insert(0, str(D))
    out = {}
    try:
        for n in ("stats", "corners", "versus", "panel", "press", "fouls_study"):
            out[n] = importlib.import_module(n)
        yield type("Lib", (), out)
    finally:
        sys.path[:] = path
        for n in NAMES:
            sys.modules.pop(n, None)
            if old[n] is not None:
                sys.modules[n] = old[n]


def games(n=60, seed=0):
    r = np.random.default_rng(seed)
    t = [f"T{i}" for i in range(6)]
    p = [r.choice(6, 2, replace=False) for _ in range(n)]
    return pd.DataFrame(dict(HomeTeam=[t[a] for a, _ in p], AwayTeam=[t[b] for _, b in p], season="2526", div="E0", day=pd.date_range("2025-08-01", periods=n), FTHG=[r.poisson(3 if a == 0 else 1.4) for a, _ in p],
                             FTAG=[r.poisson(3 if b == 0 else 1.1) for _, b in p]))


def test_ratings_know_only_the_past(lib):
    d = games()
    a = lib.stats.ratings(d, "goals", .05)
    e = d.copy()
    e.loc[40:, ["FTHG", "FTAG"]] = 9
    b = lib.stats.ratings(e, "goals", .05)
    # match 40's own rating may not change; the division average of the first 100 matches is only a starting level (column 3)
    assert np.allclose(a[:1, :2], b[:1, :2]) and a[0, 0] == 0
    long = pd.concat([games(100), games(60, 1)], ignore_index=True)
    x = lib.stats.ratings(long, "goals", .05)
    long.loc[130:, ["FTHG", "FTAG"]] = 9
    y = lib.stats.ratings(long, "goals", .05)
    assert np.allclose(x[:131], y[:131]) and not np.allclose(x[131:], y[131:])


def test_the_strong_team_is_rated_strong(lib):
    d = games(400)
    r = lib.stats.ratings(d, "goals", .05)[300:]
    h = d.HomeTeam[300:].to_numpy() == "T0"
    a = d.AwayTeam[300:].to_numpy() == "T0"
    assert (r[h, 0] - r[h, 1]).mean() > .4 and (r[a, 0] - r[a, 1]).mean() < -.4


def test_devig_logit_and_clustered_error(lib):
    assert np.allclose(lib.stats.devig(np.array([2.0]), np.array([2.0])), .5)
    r = np.random.default_rng(1)
    x = r.normal(size=20000)
    y = (r.random(20000) < lib.stats.sig(.3 + .8 * x)) * 1.0
    b, se = lib.stats.logit(y, np.column_stack([np.ones(len(x)), x]))
    assert b == pytest.approx([.3, .8], abs=.07)
    m, e = lib.stats.by(np.repeat([1.0, -1.0], 50), np.repeat([0, 1], 50))
    assert m == 0 and e > .9                                                 # two groups, not a hundred independent rows


def test_negative_binomial_tail(lib):
    f = lib.corners.at_least
    assert f(0, 5, .1) == 1 and f(3, 5, .1) > f(4, 5, .1)
    r = np.random.default_rng(2)
    n = r.poisson(10 * r.gamma(10, .1, 200000))
    assert f(11, 10, .1) == pytest.approx((n >= 11).mean(), abs=.005)


def feed(tmp_path, events, stamp=None):
    x = dict(id="i", live=dict(last_play=stamp or {}), pbp=dict(periods=[dict(period_number=h, events=[dict(clock=c, event_type=t, competitor=s, description=d) for hh, c, t, s, d in events if hh == h]) for h in (1, 2)]))
    f = tmp_path / "m.json"
    f.write_text(json.dumps(x))
    return f


def test_event_clock_and_no_look_ahead(lib, tmp_path):
    c = lib.panel.clock
    assert c(dict(clock="85:30")) == 85.5 and c(dict(clock="45+3")) == 48 and c(dict(clock="")) is None
    e = [(1, "10:00", "foul", "home", ""), (1, "20:00", "shot_off_target", "home", ""), (1, "30:00", "shot_blocked", "away", ""), (1, "45+1", "shot_off_target", "home", ""), (2, "50:00", "foul", "away", ""),
         (2, "60:00", "score_change", "home", "")]
    f = feed(tmp_path, e)
    r = {x["minute"]: x for x in lib.panel.one(("m", f, 0, [10, 13, 14, 60, 71, 100], []))}
    assert r[13]["foul_h"] == 0 and r[14]["foul_h"] == 1                      # clock 10, start 2 minutes late, 2 more before it counts
    assert r[60]["half"] == 1.5 and r[71]["foul_a"] == 1 and r[100]["goal_h"] == 1 and r[71]["goal_h"] == 0
    assert r[100]["shots_known"]
    # the feed's own time stamp fixes the second half's start
    g = feed(tmp_path, e, dict(description="Foul (90')", occurence_ts=60 * (67 + 44.5)))
    assert lib.panel.one(("m", g, 0, [10], []))[0]["s2"] == pytest.approx(67)


def test_fouls_rule_buys_the_line_nearest_even_a_minute_later(lib):
    F = lib.fouls_study
    s = pd.DataFrame([dict(match="M", league="L", ko=0.0, minute=50, fouls=20)])
    k = pd.DataFrame([dict(match="M", kind="TOTAL", ticker=t, result=r) for t, r in (("A", "yes"), ("B", "no"), ("C", "no"))])
    q = pd.DataFrame([("A", 2900, .80, .82), ("B", 2900, .44, .46), ("B", 3060, .40, .42), ("B", 3120, .10, .12), ("C", 2900, .48, .60)], columns=["ticker", "t", "bid", "ask"])
    d = F.buys(s, k, q)
    assert len(d) == 1 and d.mid[0] == pytest.approx(.45) and d.bid1[0] == .40 and d.y[0] == 0   # C is nearer 50c but too wide
    r, _, gain, cost = F.score(d)
    assert cost[0] == pytest.approx(.6 + .07 * .24) and gain[0] == pytest.approx(1 - cost[0]) and r == pytest.approx(gain[0] / cost[0])


def test_fouls_verdict_needs_more_than_five_matches(lib):
    r = np.random.default_rng(3)
    d = pd.DataFrame(dict(match=[f"m{i}" for i in range(200)], ko=np.arange(200.0), bid1=.5, y=(r.random(200) < .30) * 1.0))
    assert lib.fouls_study.verdict(d)[0] == "SUPPORTED"
    assert lib.fouls_study.verdict(d[:60])[0] == "NOT SUPPORTED"
    d["y"] = np.arange(200) % 2 * 1.0
    assert lib.fouls_study.verdict(d)[0] == "NOT SUPPORTED"


def test_nothing_here_can_trade():
    for f in D.glob("*.py"):
        t = f.read_text()
        assert "executor" not in t and "requests.post" not in t
