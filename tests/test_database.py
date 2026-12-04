from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from database import PaperTrade, TradeDB

T0 = datetime(2026, 11, 3, 12, 0, tzinfo=timezone.utc)


def make_trade(**overrides) -> PaperTrade:
    base = dict(
        run_id="r1", signal_ts=T0, fill_ts=T0 + timedelta(seconds=1.2), latency_s=1.2,
        ticker="KXMOCKTEN-TEN001-A", event_id="TEN001", outcome_index=0, outcome_name="A. Varga",
        sport="tennis", sharp_book="mock_sharp", sharp_odds=1.72, fair_prob=0.56,
        signal_ask=0.50, fill_price=0.50, depth_contracts=120, depth_dollars=61.0,
        contracts=40, stake=20.0, fee=0.70, total_cost=20.70, edge=0.082, size_reason="kelly",
    )
    return PaperTrade(**(base | overrides))


@pytest.fixture
def db():
    with TradeDB(":memory:") as d:
        yield d


def test_insert_roundtrip(db):
    t = make_trade()
    db.insert(t)
    row = db.get(t.trade_id)
    assert row["ticker"] == t.ticker and row["contracts"] == 40 and row["status"] == "open"
    assert datetime.fromisoformat(row["fill_ts"]) == t.fill_ts
    assert row["won"] is None and row["pnl"] is None


def test_trade_ids_are_unique(db):
    ids = {db.insert(make_trade()) for _ in range(50)}
    assert len(ids) == 50


def test_duplicate_trade_id_rejected(db):
    t = make_trade()
    db.insert(t)
    with pytest.raises(Exception):
        db.insert(t)


@pytest.mark.parametrize("bad", [dict(contracts=0), dict(fair_prob=1.0), dict(sharp_odds=1.0), dict(depth_contracts=-1)])
def test_model_validation(bad):
    with pytest.raises(ValidationError):
        make_trade(**bad)


def test_settle_win_and_loss(db):
    win, loss = make_trade(), make_trade()
    db.insert(win); db.insert(loss)
    assert db.settle(win.trade_id, True, T0) == pytest.approx(40 - 20.70)
    assert db.settle(loss.trade_id, False, T0) == pytest.approx(-20.70)
    w, l = db.get(win.trade_id), db.get(loss.trade_id)
    assert (w["status"], w["won"], w["payout"]) == ("settled", 1, 40.0)
    assert (l["status"], l["won"], l["payout"]) == ("settled", 0, 0.0)


def test_settle_voided_at_a_payout_per_contract(db):
    t = make_trade()
    db.insert(t)
    assert db.settle(t.trade_id, None, T0, payout_per_contract=0.32) == pytest.approx(40 * 0.32 - 20.70)
    r = db.get(t.trade_id)
    assert (r["status"], r["won"], r["payout"]) == ("settled", None, pytest.approx(12.8))


def test_settle_twice_or_unknown_raises(db):
    t = make_trade()
    db.insert(t)
    db.settle(t.trade_id, True, T0)
    with pytest.raises(ValueError):
        db.settle(t.trade_id, False, T0)
    with pytest.raises(KeyError):
        db.settle("missing", True, T0)


def test_open_views_scoped_by_run(db):
    db.insert(make_trade(total_cost=10.0))
    db.insert(make_trade(total_cost=5.0))
    db.insert(make_trade(ticker="OTHER", total_cost=7.0, run_id="r2"))
    settled = make_trade(total_cost=100.0)
    db.insert(settled)
    db.settle(settled.trade_id, True, T0)
    assert db.open_exposure_by_ticker() == {"KXMOCKTEN-TEN001-A": 15.0, "OTHER": 7.0}
    assert db.open_exposure_by_ticker("r1") == {"KXMOCKTEN-TEN001-A": 15.0}
    assert len(db.open_trades()) == 3 and len(db.open_trades("r2")) == 1


def test_trades_df_and_persistence(tmp_path):
    path = str(tmp_path / "t.db")
    with TradeDB(path) as d:
        d.insert(make_trade())
        d.insert(make_trade(run_id="r2"))
    with TradeDB(path) as d:
        df = d.trades_df()
        assert len(df) == 2
        assert {"trade_id", "fair_prob", "signal_ask", "depth_contracts", "total_cost", "pnl"} <= set(df.columns)
        assert len(d.trades_df(run_id="r2")) == 1
