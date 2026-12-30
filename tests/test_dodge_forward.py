"""The connected-trader filter's forward test: its numbers, its code and its verdict logic."""
import hashlib
import inspect
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

R = Path(__file__).resolve().parents[1] / "research"
sys.path[:0] = [str(R / "alpha_discovery"), str(R / "tennis_edge"), str(R / "triangulation")]
import dodge as D  # noqa: E402
import dodge_forward as F  # noqa: E402


def fills(n, gain=.03, m30=.01, held=.01, placebo=0.0, size=1.0, start=F.FROM):
    r = []
    for i in range(n):
        for c, g, a, b, q in ((D.BASE, 0, 0, 0, 1.0), (D.DODGE, gain + .01 * (i % 2), m30 + .001 * (i % 2), held + .001 * (i % 2), size), (D.PLACEBO, placebo + .001 * (i % 2), 0, 0, 1.0)):
            r.append(dict(ev=str(i), tour="cs2", start=start + 60 * i, cell=c, contracts=q, price=.5, m300=.51 + g, m1800=.51 + a, payout=.51 + b))
    return pd.DataFrame(r)


def test_rule_numbers_and_code_are_frozen():
    assert (F.FROM, F.LAST, F.LOOK, F.LEAST, F.KEEP, F.LABELLED, D.LAT, D.OLD) == (1798675200.0, 1801440000.0, 300, 150, .8, .9, .25, .25)
    src = "".join(inspect.getsource(x) for x in (D.label, D.since, D.Match, D.score, D.shifted, D.one, F.counted, F.versus, F.verdict)) + D.MODEL.read_text()
    assert hashlib.sha256(src.encode()).hexdigest()[:12] == "e4acb928beb6"


def test_nothing_is_shown_before_the_look_and_late_matches_do_not_count():
    assert F.verdict(fills(299), F.FROM + 1)[:2] == ("collecting: 299 of 300 matches", {})
    assert F.verdict(fills(400, start=F.FROM - 864000), F.FROM)[0] == "collecting: 0 of 300 matches"
    s, c, st = F.verdict(pd.concat([fills(300), fills(50, gain=-.9, start=F.FROM + 864000).assign(ev=lambda x: "late" + x.ev)]), F.FROM + 1)
    assert s == "PASS" and len(c) == 5 and len(st) == 300


@pytest.mark.parametrize("bad", [dict(gain=-.03), dict(m30=-.01), dict(held=-.01), dict(placebo=.05), dict(size=.1)])
def test_every_condition_is_needed(bad):
    assert F.verdict(fills(300, **bad), F.FROM + 1)[0] == "FAIL"


def test_no_verdict_when_short_or_the_label_is_gone():
    assert F.verdict(fills(149), F.LAST + 172800)[0].startswith("no verdict: only 149")
    assert F.verdict(fills(150), F.LAST + 172800)[0] == "PASS"
    assert F.verdict(fills(300), F.FROM + 1, .5)[0].startswith("no verdict: only 50%")


def match(tr, pro):
    g = lambda b, a: np.array([[0, b, a], [1000, b, a]], float)
    book = lambda t: [t, 1, .49, *[np.nan] * 4, 50, *[np.nan] * 4, .51, *[np.nan] * 4, 80, *[np.nan] * 4]
    d = dict(ev="x", tour="cs2", start=0.0, pay=1.0, g0=g(.49, .51), g1=g(.49, .51), us=np.array([book(0), book(1000)]), tr=np.array(tr, float), up=[(0, 2000)])
    return D.Match(d, np.array(pro, float))


def test_features_do_not_see_the_trade_itself_or_anything_later():
    tr = [[100, .49, 5, 0], [200, .49, 5, 0], [300, .49, 5, 0]]
    a, b = match(tr, [0, 1, 0]), match(tr[:1], [0])
    t = np.array([200.0, 200.2])
    assert np.allclose(a.features(t, 0), b.features(t, 0))
    x = a.features(np.array([200.3, 200.3]), 0)[0]
    assert x[D.NAMES.index("since_pro")] == pytest.approx(np.log10(.3)) and a.features(np.array([200.3]), 1)[0][0] == 4.0
    assert x[D.NAMES.index("depth")] == pytest.approx(np.log10(130)) and x[D.NAMES.index("own_depth")] == pytest.approx(50 / 130)


def test_placebo_pulls_for_the_same_share_of_quotable_time():
    ts, live = np.arange(0, 1001.0), np.r_[np.zeros(200), np.ones(801)].astype(bool)
    v = np.where((ts >= 300) & (ts < 400), 1.0, -1.0)
    z = D.shifted(ts, v, live) > 0
    assert (z & live).sum() == pytest.approx(100, abs=2) and not (z & (v > 0)).any()


def test_a_trade_without_a_label_is_unknown_not_connected():
    T = pd.DataFrame(dict(t=[1.0, 2.0, 3.0], price=.5, qty=1.0, taker_intent=["ORDER_INTENT_UNDEFINED", "ORDER_INTENT_BUY_LONG", None]))
    r = D.label(dict(tr=np.array([[1, .5, 1, 0], [2, .5, 1, 0], [3, .5, 1, 0], [4, .5, 1, 0]], float)), T)
    assert r[:2].tolist() == [1, 0] and np.isnan(r[2:]).all()
