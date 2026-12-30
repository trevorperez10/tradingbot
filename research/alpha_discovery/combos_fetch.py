"""Random sample of Kalshi combo (parlay) trades from the public tape, with their legs and results. Public endpoints, no key.

    arch -x86_64 .venv/bin/python research/alpha_discovery/combos_fetch.py trades OUT [windows] [seconds]
    arch -x86_64 .venv/bin/python research/alpha_discovery/combos_fetch.py markets OUT

Windows are drawn at random, uniformly in time, Dec 1 - Dec 28 2026 UTC, seed fixed. Every trade inside a window is read (all pages), so the sample is complete within
each window and no busy minute is cut short. DEV = windows before Dec 17, HOLD = after: fixed before any price was compared with a result."""
from __future__ import annotations

import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import requests

B = "https://api.elections.kalshi.com/trade-api/v2"
T0, T1 = (pd.Timestamp(x, tz="UTC").timestamp() for x in ("2026-12-01", "2026-12-28"))
_lock, _next = threading.Lock(), [0.0]
S = threading.local()


def get(path, gap=0.27, **k):
    if not hasattr(S, "s"):
        S.s = requests.Session()
    for n in range(8):
        with _lock:
            w = max(0.0, _next[0] - time.time())
            _next[0] = max(_next[0], time.time()) + gap
        time.sleep(w)
        try:
            r = S.s.get(B + path, params=k, timeout=30)
        except requests.RequestException:
            time.sleep(1 + n)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code not in (429, 500, 502, 503, 504):
            raise RuntimeError(f"{r.status_code} {r.text[:200]}")
        time.sleep(1 + n)
    raise RuntimeError("gave up " + path)


def window(a):
    t, w = a
    out, cur, n = [], None, 0
    while True:
        j = get("/markets/trades", limit=1000, min_ts=int(t), max_ts=int(t + w), **({"cursor": cur} if cur else {}))
        n += len(j["trades"])
        out += [(x["trade_id"], x["created_time"], x["ticker"], x["yes_price_dollars"], x["count_fp"], x["taker_side"], x.get("is_block_trade")) for x in j["trades"] if x["ticker"].startswith("KXMVE")]
        cur = j.get("cursor")
        if not cur or not j["trades"]:
            return dict(t=int(t), w=w, all=n), out


def trades(out: Path, n=150, w=10):
    ts = np.sort(np.random.default_rng(20261229).integers(int(T0), int(T1) - w, n))
    with ThreadPoolExecutor(4) as ex:
        r = list(ex.map(window, [(t, w) for t in ts]))
    pd.DataFrame([a for a, _ in r]).to_csv(out / "combo_windows.csv", index=False)
    d = pd.DataFrame([x + (a["t"],) for a, b in r for x in b], columns="id time ticker yes qty taker block win".split())
    d.to_parquet(out / "combo_trades.parquet")
    print(len(d), "combo trades,", sum(a["all"] for a, _ in r), "of all;", d["ticker"].nunique(), "markets")


def markets(out: Path):
    tk = sorted(pd.read_parquet(out / "combo_trades.parquet")["ticker"].unique())
    parts = [tk[i:i + 50] for i in range(0, len(tk), 50)]
    with ThreadPoolExecutor(4) as ex:
        r = list(ex.map(lambda p: get("/markets", gap=0.1, tickers=",".join(p), limit=200)["markets"], parts))
    keep = ("ticker status result settlement_value_dollars created_time close_time expected_expiration_time settlement_ts allowed_leg_misses volume_fp mve_collection_ticker").split()
    d = pd.DataFrame([dict({k: m.get(k) for k in keep}, legs=json.dumps([(x["market_ticker"], x["side"]) for x in m.get("mve_selected_legs") or []])) for p in r for m in p])
    d.to_parquet(out / "combo_markets.parquet")
    print(len(tk), "asked", len(d), "found", d["status"].value_counts().to_dict(), d["result"].value_counts().to_dict())


if __name__ == "__main__":
    out = Path(sys.argv[2])
    t0 = time.time()
    trades(out, *map(int, sys.argv[3:5])) if sys.argv[1] == "trades" else markets(out)
    print(f"{time.time() - t0:.0f}s")
