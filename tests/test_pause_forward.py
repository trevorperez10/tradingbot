import hashlib
import inspect
import sys
from pathlib import Path

import pandas as pd
import pytest

R = Path(__file__).resolve().parents[1] / "research"
sys.path[:0] = [str(R / "tennis_edge"), str(R / "triangulation")]
import esports as E  # noqa: E402
import look  # noqa: E402
import maker as Q  # noqa: E402
import net as N  # noqa: E402
import pause_forward as P  # noqa: E402


def fills(n, gain=.03, start=None, m30=.01, held=.01):
    """n matches, one 1-contract fill at 50c in each cell; the pause gains `gain` at 5 minutes, a little noisily."""
    r = []
    for i in range(n):
        s = (P.FROM if start is None else start) + 60 * i
        r += [dict(ev=str(i), tour="cs2", start=s, cell=P.BASE, contracts=1.0, price=.5, m300=.5, m1800=.5, payout=.5, sent=1),
              dict(ev=str(i), tour="cs2", start=s, cell=P.PAUSE, contracts=1.0, price=.5, m300=.5 + gain + .01 * (i % 2), m1800=.5 + m30 + .001 * (i % 2), payout=.5 + held + .001 * (i % 2), sent=1)]
    return pd.DataFrame(r)


def test_rule_constants_are_frozen():
    assert (P.FROM, P.LAST, P.LOOK, P.LEAST) == (1798502400.0, 1801440000.0, 300, 150)
    assert P.CELLS == {"the rule": {}, "pause": dict(pause=[("us", 2), ("g", 2)])}
    assert P.CELLS[P.PAUSE]["pause"] == E.BOTH


def test_the_simulator_behind_the_rule_is_frozen():
    """The rule's text can't show a change in the code it runs. If this fails, the forward test is no longer the one that was fixed."""
    src = "".join(inspect.getsource(x) for x in (N.load, E.lv, E.build, E.fair, E.work, E.versus, look.at, Q.engine, Q.roi, P.counted, P.verdict)) + (R / "tennis_edge" / "engine.c").read_text()
    assert hashlib.sha256(src.encode()).hexdigest()[:12] == "3515ff3dd0a2"


def test_only_matches_from_the_start_date_count_and_nothing_is_shown_before_the_look():
    s, c, _ = P.verdict(fills(400, start=P.FROM - 86400 * 2), P.FROM)
    assert s == "collecting: 0 of 300 matches" and not c
    s, c, _ = P.verdict(fills(299), P.FROM + 1)
    assert s == "collecting: 299 of 300 matches" and not c
    assert P.verdict(pd.DataFrame(), P.FROM)[0] == "collecting: 0 of 300 matches"


def test_one_look_at_the_first_300_matches():
    f = pd.concat([fills(300), fills(100, gain=-.5, start=P.FROM + 86400 * 5).assign(ev=lambda x: "late" + x.ev)])
    s, c, st = P.verdict(f, P.FROM + 1)
    assert s == "PASS" and len(c) == 3 and len(st) == 300 and not st.index.str.startswith("late").any()


@pytest.mark.parametrize("bad", [dict(gain=-.03), dict(m30=-.01), dict(held=-.01)])
def test_every_condition_is_needed(bad):
    assert P.verdict(fills(300, **bad), P.FROM + 1)[0] == "FAIL"


def test_a_short_sample_at_the_end_date():
    assert P.verdict(fills(149), P.LAST + 2 * 86400)[0] == "no verdict: only 149 matches"
    assert P.verdict(fills(150), P.LAST + 2 * 86400)[0] == "PASS"
