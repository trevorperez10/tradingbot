import importlib.util
from datetime import datetime, timezone
from pathlib import Path

from database import TradeDB

spec = importlib.util.spec_from_file_location("merge_db", Path(__file__).parent.parent / "deploy" / "merge_db.py")
merge_db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(merge_db)


def quotes(run, n):
    return [dict(run_id=run, ts=float(k), ticker="KX-A", event_id="poly:a", outcome_index=0, in_play=1, fair_prob=0.5)
            for k in range(n)]


def test_merge_copies_new_sessions_once_and_keys_the_rest(tmp_path):
    src, dst = str(tmp_path / "laptop.db"), str(tmp_path / "server.db")
    with TradeDB(src) as db:
        db.insert_lag_quotes(quotes("laptop-1", 5) + quotes("shared", 2))
        db.upsert_results({"KX-A": "yes"}, 1.0)
        db.record_run("laptop-1", seed=None, started_ts=datetime(2026, 11, 9, tzinfo=timezone.utc), duration_s=60,
                      simulated=False, bankroll=1000, signals=1, fills=0, skips={}, config={})
    with TradeDB(dst) as db:
        db.insert_lag_quotes(quotes("shared", 3) + quotes("server-1", 4))
    first = merge_db.merge(src, dst)
    assert first["sessions"] == 1 and first["lag_quotes"] == 5 and first["runs"] == 1 and first["market_results"] == 1
    second = merge_db.merge(src, dst)
    assert second["sessions"] == 0 and second["lag_quotes"] == 0
    with TradeDB(dst) as db:
        counts = db.lag_quotes_df().groupby("run_id").size().to_dict()
        assert counts == {"laptop-1": 5, "shared": 3, "server-1": 4}     # the target's own copy of "shared" wins
        assert db.results() == {"KX-A": "yes"} and len(db.runs_df()) == 1
