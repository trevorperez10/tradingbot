import json
import math
from datetime import datetime, timezone

import pandas as pd
import pytest

import metrics
from database import TradeDB
from tests.test_database import T0, make_trade


def test_max_drawdown_known_path():
    # equity 100 -> 110 -> 80 -> 85 -> 75 -> 115: peak 110, trough 75
    dollars, frac = metrics.max_drawdown([10, -30, 5, -10, 40], 100)
    assert dollars == pytest.approx(35) and frac == pytest.approx(35 / 110)


@pytest.mark.parametrize("pnls", [[], [5, 5, 10]])
def test_max_drawdown_zero_without_losses(pnls):
    assert metrics.max_drawdown(pnls, 100) == (0.0, 0.0)


def test_max_drawdown_counts_loss_from_starting_bankroll():
    assert metrics.max_drawdown([-20, 5], 100) == (pytest.approx(20), pytest.approx(0.2))


@pytest.fixture
def trades():
    with TradeDB(":memory:") as db:
        a = make_trade(contracts=40, total_cost=20.0, fair_prob=0.6, edge=0.1, latency_s=1.0)
        b = make_trade(contracts=10, total_cost=6.0, fair_prob=0.5, edge=0.2, latency_s=1.4, sport="esports")
        c = make_trade(contracts=10, total_cost=4.0, latency_s=1.2)  # stays open
        for t in (a, b, c):
            db.insert(t)
        db.settle(a.trade_id, True, T0)
        db.settle(b.trade_id, False, T0)
        yield db.trades_df()


def test_summarize(trades):
    s = metrics.summarize(trades, bankroll=100)
    assert (s["trades"], s["settled"], s["contracts"]) == (3, 2, 60)
    assert s["win_rate"] == pytest.approx(0.5)
    assert s["exp_win_rate"] == pytest.approx(0.55)
    assert s["pnl"] == pytest.approx((40 - 20) + (-6))           # open trade excluded
    assert s["exp_pnl"] == pytest.approx(0.1 * 20 + 0.2 * 6)
    assert s["roi"] == pytest.approx(14 / 26)
    assert s["exp_roi"] == pytest.approx(3.2 / 26)
    assert s["return"] == pytest.approx(0.14)
    assert s["cost"] == pytest.approx(30.0)
    assert s["avg_latency"] == pytest.approx(1.2)


def test_summarize_nothing_settled(trades):
    s = metrics.summarize(trades[trades["status"] == "open"])
    assert math.isnan(s["win_rate"]) and math.isnan(s["roi"]) and s["pnl"] == 0


def test_distribution_known_values():
    d = metrics.distribution([0.1, -0.1, 0.3])
    assert d["mean"] == pytest.approx(0.1)
    assert d["std"] == pytest.approx(0.2)
    assert d["var"] == pytest.approx(0.04)
    assert (d["min"], d["median"], d["max"]) == pytest.approx((-0.1, 0.1, 0.3))
    assert d["pct_positive"] == pytest.approx(2 / 3)
    assert d["t_stat"] == pytest.approx(0.1 / (0.2 / math.sqrt(3)))


def test_distribution_single_run_has_no_spread():
    d = metrics.distribution([0.05])
    assert d["mean"] == pytest.approx(0.05) and math.isnan(d["std"]) and math.isnan(d["t_stat"])


def test_per_run_joins_metadata_and_keeps_empty_runs(trades):
    runs = pd.DataFrame([
        {"run_id": "r1", "seed": 3, "started_ts": "2026-11-03T12:00:00+00:00", "bankroll": 100.0,
         "signals": 10, "fills": 4, "skips_json": json.dumps({"after_latency:no_depth": 6, "no_edge": 50})},
        {"run_id": "r9", "seed": 4, "started_ts": "2026-11-03T13:00:00+00:00", "bankroll": 100.0,
         "signals": 0, "fills": 0, "skips_json": "{}"},
    ])
    df = metrics.per_run(trades, runs).set_index("run_id")
    assert df.loc["r1", "seed"] == 3
    assert df.loc["r1", "fill_rate"] == pytest.approx(0.4)
    assert df.loc["r1", "lost_after_latency"] == 6
    assert df.loc["r1", "return"] == pytest.approx(0.14)
    assert df.loc["r9", "trades"] == 0 and df.loc["r9", "return"] == 0.0


def test_per_run_without_runs_table_uses_default_bankroll(trades):
    df = metrics.per_run(trades, pd.DataFrame())
    assert len(df) == 1 and df.iloc[0]["return"] == pytest.approx(14 / metrics.DEFAULT_BANKROLL)
