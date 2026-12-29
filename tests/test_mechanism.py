import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "mechanism"))
import why as W  # noqa: E402


def test_panel_sees_each_trade_from_the_makers_side():
    g = {0: pd.DataFrame(dict(ts=[0.0, 95.0, 400.0], bid=[0.59, 0.57, 0.61], ask=[0.61, 0.59, 0.63])), 1: pd.DataFrame(dict(ts=[0.0, 95.0, 400.0], bid=[0.39, 0.41, 0.37], ask=[0.41, 0.43, 0.39]))}
    tr = pd.DataFrame(dict(ts=[100.0, 100.0, 200.0], price=[0.55, 0.54, 0.63], qty=[3.0, 20.0, 5.0], taker_side=["ORDER_SIDE_SELL"] * 2 + ["ORDER_SIDE_BUY"]))
    p = W.panel(tr, g, 0, {0: 1.0, 1: 0.0}).round(4)
    assert p[["team", "px", "prices", "order", "lead", "before", "m300", "m1800"]].values.tolist() == [
        [0, 0.55, 2, 23, 0.58, 0.60, 0.62, 1.0], [0, 0.54, 2, 23, 0.58, 0.60, 0.62, 1.0], [1, 0.37, 1, 5, 0.42, 0.42, 0.0, 0.0]]      # the log ends at 400: the third is marked at the result
    d = W.deep(p.assign(ev=["a", "a", "b"]))
    assert d["n"].tolist() == [3, 10, 5]                                     # 3c, 4c and 5c under; at most 10 a trade
    assert W.kept(d)["r"] == pytest.approx((3 * 7 + 10 * 8 - 5 * 37) / 18)


def test_the_difference_is_the_gap_between_the_two_groups():
    x = pd.DataFrame(dict(ev=list("aabbcc"), n=1.0, px=0.5, m300=[0.53, 0.51, 0.55, 0.51, 0.52, 0.51]))
    a, b, d, se = W.diff(x, pd.Series([True, False] * 3))
    assert d == pytest.approx(7 / 3) and a["r"] == pytest.approx(10 / 3) and se > 0
