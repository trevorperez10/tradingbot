"""The real trades behind simulated fills: did somebody trade past our price in that minute, when, how much, and on the right side? Read-only, no key.

`fetch(f, path)` adds to a table of fills (ticker, ko, minute, side, px): past = contracts traded strictly past our price by takers hitting our side, first = seconds into the minute of the first one, at = contracts at our price
or past it, sweep = contracts of the order (same instant) that first went past us."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "soccer"))
import kalshi_fetch as F  # noqa: E402

CUT = F.tm("2026-11-23T00:00Z")


def one(t, a):
    """trades of the minute (a, a + 60]"""
    old, out, c = a < CUT - 86400, [], None
    for _ in range(6):
        d = F.get("historical/trades" if old else "markets/trades", ticker=t, min_ts=int(a), max_ts=int(a) + 61, limit=1000, **({"cursor": c} if c else {}))
        out += [(F.tm(x["created_time"]) - a, float(x["yes_price_dollars"]), float(x["count_fp"]), x["taker_side"] == "yes") for x in d["trades"] if not x.get("is_block_trade")]
        c = d.get("cursor")
        if not c or not d["trades"]:
            break
    return [x for x in out if 0 <= x[0] <= 60]


def fetch(f, path):
    path = Path(path)
    have = json.loads(path.read_text()) if path.exists() else {}
    key = [f"{t}|{int(k + 60 * m)}" for t, k, m in zip(f["ticker"].astype(str), f["ko"], f["minute"])]
    todo, bad, t0 = sorted(set(key) - set(have)), [], time.time()
    F.PACE = .06 if len(f) and f["ko"].max() < CUT - 2 * 86400 else .27

    def get(k):
        t, a = k.split("|")
        try:
            have[k] = one(t, int(a))
        except Exception as e:  # noqa: BLE001
            bad.append((k, str(e)))

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(get, todo))
    path.write_text(json.dumps(have))
    if todo:
        print(f"trades of {len(todo)} minutes, failed {len(bad)} {bad[:1]}, {time.time() - t0:.0f}s", flush=True)
    r = []
    for k, s, p in zip(key, f["side"], f["px"]):
        x = have.get(k, [])
        hit = [y for y in x if y[3] == (s < 0) and ((y[1] < p - 1e-6) if s > 0 else (y[1] > p + 1e-6))]
        any_ = [y for y in x if ((y[1] < p - 1e-6) if s > 0 else (y[1] > p + 1e-6))]
        t = min((y[0] for y in hit), default=np.nan)
        r.append((sum(y[2] for y in hit), sum(y[2] for y in any_), t, sum(y[2] for y in x if y[3] == (s < 0) and abs(y[0] - t) < 1e-3) if hit else 0.0, len(x)))
    return f.assign(**dict(zip(("past", "past_any", "first", "sweep", "prints"), map(np.array, zip(*r)))))
