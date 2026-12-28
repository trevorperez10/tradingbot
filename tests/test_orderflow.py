import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "research" / "orderflow"))
import flow as F  # noqa: E402


def book(rows, result=np.nan, end=np.inf):
    ts, b, a = zip(*rows)
    bp, bq = F.parse_levels([json.dumps(x) for x in b])
    ap, aq = F.parse_levels([json.dumps(x) for x in a])
    return F.Book(np.array(ts, float), bp, bq, ap, aq, np.ones(len(ts), bool), result, end)


def tape(rows):
    x = np.array(rows, float).reshape(-1, 4)
    return F.Tape(x[:, 0], x[:, 1], x[:, 2], x[:, 3])          # ts, sign, qty, price


def random_market(seed):
    r = np.random.default_rng(seed)
    t = np.sort(r.uniform(0, 2000, 1500))
    m = np.clip(50 + np.cumsum(r.integers(-1, 2, 1500)), 10, 90)
    q = r.integers(1, 200, (1500, 6))
    rows = [(a, [[(c - 1 - k) / 100, int(q[i, k])] for k in range(3)], [[(c + 1 + k) / 100, int(q[i, 3 + k])] for k in range(3)])
            for i, (a, c) in enumerate(zip(t, m))]
    u = np.sort(r.uniform(0, 2000, 400))
    tr = [(x, r.choice([-1, 1]), int(r.integers(1, 50)), .5) for x in u]
    return rows, tr


@pytest.mark.parametrize("seed", range(4))
def test_no_signal_uses_the_future(seed):
    (rows, tr), (o, _) = random_market(seed), random_market(seed + 100)
    for cut in (400.0, 1111.0, 1700.0):
        t = np.arange(100.0, cut + 1, 10)
        full = F.features(book(rows), tape(tr), t, book(o))
        past = F.features(book([x for x in rows if x[0] <= cut]), tape([x for x in tr if x[0] <= cut]), t, book([x for x in o if x[0] <= cut]))
        for k in F.SIGNALS + F.BASE:
            assert np.allclose(full[k], past[k], equal_nan=True), k


def test_ofi_by_hand():
    b = book([(0, [[.50, 10]], [[.52, 20]]), (1, [[.50, 25]], [[.52, 20]]), (2, [[.51, 5]], [[.52, 12]]), (3, [[.49, 7]], [[.53, 9]])])
    # +15 bid added; bid up adds 5 and 8 asks cancelled; bid down removes 5, ask up releases 12
    assert np.diff(b.ofi()).tolist() == [15, 5 + 8, -5 + 12]


def test_imbalance_and_signed_flow_directions():
    b = book([(0, [[.50, 90]], [[.52, 10]]), (95, [[.50, 90]], [[.52, 10]])])
    f = F.features(b, tape([(90, 1, 30, .52), (92, 1, 30, .52), (94, -1, 20, .5)]), np.array([100.0]), None)
    assert f["imb1"][0] == pytest.approx(.8) and f["tfi60"][0] == pytest.approx(.5) and f["run"][0] == -1
    assert f["micro"][0] == pytest.approx(.008) and f["absorbed"][0] == pytest.approx(.5) and f["moved"][0] == 0


def test_a_flash_order_counts_as_fleeting_not_aged():
    b = book([(0, [[.50, 10]], [[.52, 10]]), (99, [[.50, 500]], [[.52, 10]])])
    f = F.features(b, tape([]), np.array([100.0, 115.0]), None)
    assert f["imb1"][0] > .9 and f["imb_aged"][0] == pytest.approx(0) and f["imb_fleeting"][0] == pytest.approx(1)
    assert f["imb_aged"][1] > .9


def test_resting_order_waits_for_the_queue_and_a_touch_is_not_a_fill():
    b = book([(0, [[.50, 40]], [[.52, 40]])])
    go = lambda tr: F.resting(b, tape(tr), np.array([10.0]), np.array([.50]), np.array([.52]))
    assert go([(15, -1, 40, .50)])["p_buy_n"][0] == 0                      # only the queue ahead of us traded
    r = go([(15, -1, 40, .50), (20, -1, 4, .50)])
    assert r["p_buy_n"][0] == 4 and r["p_buy_t"][0] == pytest.approx(10)    # partial
    assert go([(15, -1, 1, .49)])["p_buy_n"][0] == F.SIZE                   # traded through us
    assert go([(15, 1, 500, .50)])["p_buy_n"][0] == 0                       # buyers don't fill a bid
    assert go([(10.5, -1, 500, .50)])["p_buy_n"][0] == 0                    # before our order arrived
    assert go([(50, -1, 500, .50)])["p_buy_n"][0] == 0                      # after it expired


def test_post_only_and_labels_at_the_end():
    b = book([(0, [[.50, 1]], [[.52, 1]]), (10.3, [[.48, 1]], [[.50, 1]]), (50, [[.97, 5]], [])], result=1.0, end=80.0)
    assert F.resting(b, tape([(12, -1, 99, .4)]), np.array([10.0]), np.array([.50]), np.array([.52]))["p_buy_n"][0] == 0
    y = F.labels(b, np.array([5.0]), np.array([.51]))
    assert y["y15"][0] == pytest.approx(.49 - .51) and y["y60"][0] == pytest.approx(.985 - .51) and y["y300"][0] == pytest.approx(.49)
