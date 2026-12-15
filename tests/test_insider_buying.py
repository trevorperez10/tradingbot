"""research/insider_buying.py: frozen constants and hand-checked pieces (classifier, identity check, split un-adjustment)."""

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "research" / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


ib = load("insider_buying")
fetch = load("insider_fetch")


def test_rule_constants_are_frozen():
    assert (ib.FIRST_YEAR, ib.EVENT_END, ib.TRAIN_END, ib.HOLD) == (2010, "2026-11-30", "2017-12-31", 21)
    assert (ib.MIN_PRICE, ib.COST_BIG, ib.COST_SMALL) == (5.0, 0.0020, 0.0050)
    assert (ib.ID_TOL, ib.ID_SHARE, ib.SHARES_MIN_AGE, ib.SHARES_MAX_AGE, ib.READ_T) == (0.15, 0.60, 14, 400, 2.0)


def test_nothing_here_can_trade():
    for f in ("insider_buying.py", "insider_fetch.py"):
        src = (ROOT / "research" / f).read_text()
        assert "executor" not in src and "post(" not in src.lower()


def test_fetch_refuses_without_a_contact(monkeypatch):
    monkeypatch.delenv("SEC_CONTACT", raising=False)
    with pytest.raises(SystemExit):
        fetch.Sec()


def trades(rows):
    """rows: (owner, date) -> owners + trades frames, one accession each."""
    o = pd.DataFrame({"accession": [f"a{i}" for i in range(len(rows))], "owner_cik": [r[0] for r in rows]})
    t = pd.DataFrame({"accession": o["accession"], "trans_date": pd.to_datetime([r[1] for r in rows]), "code": "P", "shares": 1.0})
    return o, t


def test_classifier_by_hand():
    o, t = trades([("R", "2007-03-05"), ("R", "2008-03-20"), ("R", "2009-03-01"),        # March every year -> routine in 2010
                   ("O", "2007-01-05"), ("O", "2008-06-20"), ("O", "2009-11-01"),        # every year, no common month -> opportunistic
                   ("N", "2007-01-05"), ("N", "2009-01-05")])                            # misses 2008 -> unclassified
    c = ib.classify(o, t).set_index(["owner_cik", "year"])["cls"]
    assert c[("R", 2010)] == "routine" and c[("O", 2010)] == "opportunistic"
    assert ("N", 2010) not in c.index and ("R", 2011) not in c.index                    # 2011 needs 2008-2010


def test_split_unadjustment_and_identity(tmp_path):
    (tmp_path / "prices").mkdir()
    d = pd.DataFrame({"date": pd.to_datetime(["2015-01-02", "2015-01-05", "2015-06-01"]), "open": [10.0, 10.0, 21.0],
                      "close": [10.0, 10.5, 21.0], "adjclose": [10.0, 10.5, 21.0], "volume": 1})
    d.to_parquet(tmp_path / "prices" / "ABC.parquet")
    splits = pd.DataFrame({"ticker": ["ABC"], "date": pd.to_datetime(["2015-03-01"]), "ratio": [2.0]})
    px = ib.raw_prices(tmp_path, "ABC", splits)
    assert px["raw_close"].tolist() == [20.0, 21.0, 21.0]          # before the 2:1 split Yahoo shows half the real price
    fl = pd.DataFrame({"trans_date": pd.to_datetime(["2015-01-05", "2015-01-07", "2015-06-03"]), "price": [21.0, 20.5, 40.0]})
    ok, med, share = ib.identity_ok(px, fl)                         # ratios 1.0, 21/20.5, 21/40: two of three within 15%, median 1.0
    assert share == pytest.approx(2 / 3) and med == pytest.approx(1.0) and ok
    fl2 = fl.assign(price=[42.0, 41.0, 40.0])                       # a different company's prices
    assert not ib.identity_ok(px, fl2)[0]


def test_reading_follows_the_rule():
    idx = pd.period_range("2018-01", periods=20, freq="M")
    good = pd.DataFrame({"spread": np.r_[[0.02, 0.01] * 10]}, index=idx)
    assert ib.reading(good, good)[0].startswith("consistent")
    bad_half = pd.DataFrame({"spread": np.r_[[0.02] * 10, [-0.001] * 10]}, index=idx)
    assert ib.reading(bad_half, bad_half)[0] == "no sign"
