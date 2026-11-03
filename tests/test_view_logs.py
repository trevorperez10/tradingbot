import pandas as pd
import pytest

import paper_trader
import view_logs
from database import TradeDB


def test_md_table_aligns_columns():
    out = view_logs.md_table(["name", "n"], [["a", "1"], ["long", "100"]])
    lines = out.splitlines()
    assert lines[0] == "| name |   n |"
    assert lines[1] == "|------|----:|"
    assert lines[3] == "| long | 100 |"
    assert len({len(line) for line in lines}) == 1


@pytest.mark.parametrize("value, kind, text", [
    (0.123, "pct", "+12.3%"), (-0.05, "pct", "-5.0%"), (0.5, "rate", "50.0%"),
    (1234.5, "usd", "$1,234.50"), (-12.0, "pnl", "-$12.00"), (3.0, "pnl", "+$3.00"),
    (float("nan"), "pct", "-"), (None, "", "-"),
])
def test_fmt(value, kind, text):
    assert view_logs.fmt(value, kind) == text


def test_empty_database_message(tmp_path):
    assert "No paper trades" in view_logs.main(["--db", str(tmp_path / "empty.db")])


@pytest.fixture(scope="module")
def multi_seed_db(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("logs") / "multi.db")
    summaries = paper_trader.main(["--seconds", "120", "--seed", "10", "--seeds", "3", "--db", path])
    return path, summaries


def test_seeds_flag_records_each_run(multi_seed_db):
    path, summaries = multi_seed_db
    with TradeDB(path) as db:
        runs, trades = db.runs_df(), db.trades_df()
    assert sorted(runs["seed"]) == [10, 11, 12]
    assert runs["run_id"].tolist() == [s.run_id for s in summaries]
    assert (runs["fills"] == [s.fills for s in summaries]).all()
    assert set(trades["run_id"]) <= set(runs["run_id"])
    assert len({s.pnl for s in summaries}) > 1  # seeds actually differ


def test_same_seed_reproduces(tmp_path):
    a = paper_trader.main(["--seconds", "60", "--seed", "5", "--db", str(tmp_path / "a.db")])[0]
    b = paper_trader.main(["--seconds", "60", "--seed", "5", "--db", str(tmp_path / "b.db")])[0]
    assert (a.fills, a.cost, a.pnl) == (b.fills, b.cost, b.pnl)


def test_report_sections_for_all_runs(multi_seed_db):
    path, summaries = multi_seed_db
    out = view_logs.main(["--db", path])
    for section in ("## Overall", "## By run", "## Return distribution", "## By sport"):
        assert section in out
    assert all(s.run_id in out for s in summaries)
    total_pnl = sum(s.pnl for s in summaries)
    assert f"${abs(total_pnl):,.2f}" in out


def test_report_filters(multi_seed_db):
    path, summaries = multi_seed_db
    one = view_logs.main(["--db", path, "--run", summaries[0].run_id])
    assert summaries[0].run_id in one and summaries[1].run_id not in one
    assert "## Return distribution" not in one
    last = view_logs.main(["--db", path, "--last", "2"])
    assert summaries[0].run_id not in last and summaries[2].run_id in last


def test_seeds_must_be_positive(tmp_path):
    with pytest.raises(SystemExit):
        paper_trader.main(["--seeds", "0", "--db", str(tmp_path / "x.db")])
