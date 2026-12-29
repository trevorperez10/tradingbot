"""Kalshi's public trades (exact times) for a random sample of tennis matches: tape.py OUT PART N. Complete tapes only; a market that fails is reported, never kept in part."""
import pickle
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

o, part, n = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
import sqlite3
con = sqlite3.connect("file:/var/tmp/orderflow/mmk/mmk.db?mode=ro", uri=True)
K = {s: (a, b) for s, a, b in con.execute("SELECT slug, k_long, k_short FROM mk_links WHERE grp = 'tennis'")}
fs = sorted(p.stem for p in (o / part).glob("*.pkl"))
pick = list(np.random.default_rng(7).permutation(fs)[:n])
(o / "tape").mkdir(exist_ok=True)
gap, nxt, S, pages = threading.Lock(), [0.0], requests.Session(), [0]


def get(p):
    for i in range(8):
        with gap:
            w = max(0, nxt[0] - time.time())
            nxt[0] = max(nxt[0], time.time()) + 0.24
        time.sleep(w)
        r = S.get("https://api.elections.kalshi.com/trade-api/v2/markets/trades", params=p, timeout=20)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(1.5 * (i + 1))
            continue
        r.raise_for_status()
        pages[0] += 1
        return r.json()
    raise RuntimeError("gave up")


def one(a):
    slug, j = a
    f = o / "tape" / f"{slug}.{j}.parquet"
    if f.exists():
        return 0
    rows, c = [], None
    while True:
        r = get(dict(ticker=K[slug][j], limit=1000) | ({"cursor": c} if c else {}))
        rows += [(t["created_time"], float(t.get("yes_price_dollars") or t["yes_price"] / 100), float(t.get("count_fp") or t["count"]), t["taker_side"] == "yes") for t in r["trades"]]
        c = r.get("cursor")
        if not c or not r["trades"]:
            break
    d = pd.DataFrame(rows, columns=["t", "p", "q", "yes"])
    d["ts"] = (pd.to_datetime(d["t"], utc=True, format="ISO8601") - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    d.drop(columns="t").sort_values("ts", kind="stable").to_parquet(f)
    return len(d)


t0, bad = time.time(), []
with ThreadPoolExecutor(4) as ex:
    def safe(a):
        try:
            return one(a)
        except Exception as e:
            bad.append((a, repr(e)[:80]))
            return 0
    got = sum(ex.map(safe, [(s, j) for s in pick for j in (0, 1)]))
print(f"done: {got:,} trades, {pages[0]} pages, {len(bad)} failed {bad[:2]}, {time.time() - t0:.0f}s")
