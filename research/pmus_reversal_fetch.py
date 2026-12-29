"""Pull the in-play slice of the server's mm.db / pmus.db needed by research/pmus_reversal.py. Read-only on the server.

    python research/pmus_reversal_fetch.py root@HOST OUT                          # matches from Dec 7: OUT/{links,conn,orders,g,us,ustr}.csv.gz
    python research/pmus_reversal_fetch.py root@HOST OUT 2026-12-02 2026-12-07    # another range of start days

Runs one read-only sqlite3 query per file over ssh (nice 15) and checks each stream's row count against its last line."""

from __future__ import annotations

import gzip
import subprocess
import sys
from pathlib import Path

DAYS = sys.argv[3:5] if len(sys.argv) > 4 else ["2026-12-07", "2100-01-01"]
FROM, UNTIL = (f"strftime('%s', '{d}')" for d in DAYS)
PRE = f"""ATTACH 'file:/var/lib/tradingbot/pmus.db?mode=ro' AS p;
CREATE TEMP TABLE l AS SELECT k.cid, k.slug, k.game, k.side0, k.start_ts, m.result,
 (SELECT MIN(ts) FROM p.pmus_quotes q WHERE q.cid = k.cid AND q.live = 1) AS a,
 (SELECT MAX(ts) FROM p.pmus_quotes q WHERE q.cid = k.cid AND q.live = 1) AS b
 FROM mm_links k JOIN p.pmus_matches m ON m.cid = k.cid WHERE k.start_ts >= {FROM} AND k.start_ts < {UNTIL};
DELETE FROM l WHERE a IS NULL;"""
QUERIES = {
    "links": "SELECT * FROM l",
    "conn": "SELECT ts, feed, up FROM mm_conn ORDER BY ts",
    "orders": f"SELECT ts, cid, side, fair, ask, qty, status, fill_qty, fill_px, fee, cost, pnl, settled_ts FROM p.pmus_orders "
              f"WHERE mode = 'live' AND status IN ('filled', 'unfilled') AND ts >= {FROM} AND ts < {UNTIL}",
    "g": "SELECT g.cid, g.ts, g.j, g.bid, g.ask FROM l CROSS JOIN mm_g g ON g.cid = l.cid AND g.ts BETWEEN l.a - 60 AND l.b + 3600",
    "us": "SELECT u.slug, u.ts, u.state, u.bids, u.asks FROM l CROSS JOIN mm_us u ON u.slug = l.slug AND u.ts BETWEEN l.a - 60 AND l.b + 60",
    "ustr": "SELECT t.slug, t.ts, t.ex_ts, t.price, t.qty, t.taker_side FROM l CROSS JOIN mm_us_trades t ON t.slug = l.slug",
}


def main() -> int:
    host, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for name, q in QUERIES.items():
        sql = f".bail on\n{PRE}\n.headers on\n.mode csv\n{q};\n.print #done\n"
        path = out / f"{name}.csv.gz"
        with open(path, "wb") as f:
            subprocess.run(["ssh", host, "set -o pipefail; nice -n 15 sqlite3 'file:/var/lib/tradingbot/mm.db?mode=ro' | nice -n 15 gzip -1"],
                           input=sql.encode(), stdout=f, check=True)
        n, last = 0, ""
        with gzip.open(path, "rt") as f:
            for line in f:
                n, last = n + 1, line
        if last.strip() != "#done":
            raise SystemExit(f"{name}: truncated ({n} lines)")
        print(name, n - 2, "rows", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
