"""Merge one lag-test database into another: lag_quotes, paper_trades, runs and cached market_results.

    python deploy/merge_db.py SOURCE.db TARGET.db

Safe to rerun: quote sessions already in the target are skipped (lag_quotes has no primary key, so the whole run
is the unit), and trades / runs / results are keyed. Columns are matched by name, so databases from before a schema
migration merge fine (missing columns stay NULL). Waits up to 60s for a lock, so it can run next to a live bot.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from database import TradeDB  # noqa: E402  (creates / migrates the target schema)

KEYED = ("paper_trades", "runs", "market_results")


def columns(con: sqlite3.Connection, schema: str, table: str) -> list[str]:
    return [r[1] for r in con.execute(f"PRAGMA {schema}.table_info({table})")]


def merge(source: str, target: str) -> dict[str, int]:
    with TradeDB(target):                        # make sure the target has every table and column
        pass
    con = sqlite3.connect(target, timeout=60)
    con.execute("ATTACH DATABASE ? AS src", (source,))
    counts = {}
    with con:
        have = {r[0] for r in con.execute("SELECT DISTINCT run_id FROM main.lag_quotes")}
        src_tables = {r[0] for r in con.execute("SELECT name FROM src.sqlite_master WHERE type = 'table'")}
        if "lag_quotes" in src_tables:
            cols = [c for c in columns(con, "src", "lag_quotes") if c in set(columns(con, "main", "lag_quotes"))]
            runs = [r[0] for r in con.execute("SELECT DISTINCT run_id FROM src.lag_quotes") if r[0] not in have]
            n = 0
            for run in runs:
                cur = con.execute(f"INSERT INTO main.lag_quotes ({', '.join(cols)}) "
                                  f"SELECT {', '.join(cols)} FROM src.lag_quotes WHERE run_id = ?", (run,))
                n += cur.rowcount
            counts["lag_quotes"] = n
            counts["sessions"] = len(runs)
        for table in KEYED:
            if table not in src_tables:
                continue
            cols = [c for c in columns(con, "src", table) if c in set(columns(con, "main", table))]
            cur = con.execute(f"INSERT OR IGNORE INTO main.{table} ({', '.join(cols)}) "
                              f"SELECT {', '.join(cols)} FROM src.{table}")
            counts[table] = cur.rowcount
    con.execute("DETACH DATABASE src")
    con.close()
    return counts


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(merge(sys.argv[1], sys.argv[2]))
