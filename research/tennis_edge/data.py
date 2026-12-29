"""Tennis on Kalshi and Polymarket US, second by second (Dec 3-15 2026, mmk.db): compact files, split by match start before anything was explored.

    arch -x86_64 .venv/bin/python research/tennis_edge/data.py OUT        # OUT/dev (starts before Dec 9 00:00 UTC) and OUT/test (after)

One pickle per market: k0 / k1 = Kalshi's own market for each player (ts, bid, bid size, ask, ask size), us = Polymarket US book for player 0
(ts, open, 5 bid prices, 5 bid sizes, 5 ask prices, 5 ask sizes), tr = its trades (exchange time, price, contracts, taker bought player 0), pay = player 0's payout.
"""
import json
import pickle
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

DB = "/var/tmp/orderflow/mmk/mmk.db"
CUT = pd.Timestamp("2026-12-09", tz="UTC").timestamp()


def levels(s):
    a = np.full((5, 2), np.nan)
    for i, (p, q) in enumerate(json.loads(s or "[]")[:5]):
        a[i] = float(p), float(q)
    return np.concatenate([a[:, 0], a[:, 1]])


def one(a):
    r, out = a
    f = Path(out) / ("dev" if r["start_ts"] < CUT else "test") / f"{r['slug']}.pkl"
    if f.exists():
        return 1
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    q = lambda s, x: con.execute(s, (x,)).fetchall()
    k = [np.array(q("SELECT ts, bid, bid_size, ask, ask_size FROM mk_k WHERE ticker = ? ORDER BY ts", r[c]), float).reshape(-1, 5) for c in ("k_long", "k_short")]
    us = q("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? ORDER BY ts", r["slug"])
    tr = q("SELECT COALESCE(ex_ts, ts) t, price, qty, taker_side = 'ORDER_SIDE_BUY' FROM mm_us_trades WHERE slug = ? ORDER BY 1", r["slug"])
    con.close()
    if not len(k[0]) or not len(k[1]) or not us:
        return 0
    u = np.array([np.concatenate([[t, s == "MARKET_STATE_OPEN"], levels(b), levels(x)]) for t, s, b, x in us])
    f.write_bytes(pickle.dumps(dict(slug=r["slug"], ev=r["us_event"], tour=r["k_long"].split("-")[0][2:], start=r["start_ts"], pay=r["settlement"], names=(r["name_long"], r["name_short"]),
                                    k0=k[0], k1=k[1], us=u, tr=np.array(tr, float).reshape(-1, 4))))
    return 1


if __name__ == "__main__":
    o, t0 = Path(sys.argv[1]), time.time()
    [(o / d).mkdir(parents=True, exist_ok=True) for d in ("dev", "test")]
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    L = pd.read_sql_query("SELECT l.*, r.settlement FROM mk_links l JOIN mk_results r USING (slug) WHERE grp = 'tennis' AND start_ts IS NOT NULL", con)
    pd.read_sql_query("SELECT ts, feed, up FROM mm_conn ORDER BY ts", con).to_parquet(o / "conn.parquet")
    con.close()
    with ProcessPoolExecutor(8) as ex:
        n = sum(ex.map(one, [(d, str(o)) for d in L.sort_values("start_ts").to_dict("records")], chunksize=4))
    print(f"done: {n} of {len(L)} markets, {time.time() - t0:.0f}s", flush=True)
