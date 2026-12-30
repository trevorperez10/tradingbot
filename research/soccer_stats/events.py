"""Kalshi's public play-by-play for soccer (Genius Sports / Opta events), one file per match. Read-only, no key.

    arch -x86_64 .venv/bin/python research/soccer_stats/events.py OUT explore|test       # OUT/ev/<match>.json"""
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

R = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(R / "soccer_deep")]
from fetch import table, tm  # noqa: E402

B = "https://api.elections.kalshi.com/trade-api/v2/"
PART = dict(explore=("2026-11-21T00:00Z", "2026-12-11T00:00Z"), test=("2026-12-11T00:00Z", "2026-12-29T00:00Z"))
PACE, _lock, _next, HIT = .07, threading.Lock(), [0.0], [0]


def get(u, **p):
    for i in range(8):
        with _lock:
            w = max(_next[0] - time.monotonic(), 0)
            _next[0] = max(_next[0], time.monotonic()) + PACE
        time.sleep(w)
        try:
            r = requests.get(B + u, params=p, timeout=30)
        except requests.RequestException:
            time.sleep(2)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code == 404:
            return {}
        HIT[0] += r.status_code == 429
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{u} HTTP {r.status_code}")


def milestones(a, z):
    """match code -> milestone, for every soccer match starting from a on."""
    out, c = {}, None
    while True:
        d = get("milestones", limit=500, type="soccer_tournament_multi_leg", minimum_start_date=a.replace("Z", ":00Z"), **({"cursor": c} if c else {}))
        for m in d["milestones"]:
            for e in m["related_event_tickers"]:
                if e.split("-")[0].endswith("GAME"):
                    out[e.split("-", 1)[1]] = dict(id=m["id"], start=m["start_date"], title=m["title"])
        c = d.get("cursor")
        if not c or not d["milestones"] or min(m["start_date"] for m in d["milestones"]) > z:
            return out


if __name__ == "__main__":
    out, (a, z), t0 = Path(sys.argv[1]), PART[sys.argv[2]], time.time()
    (out / "ev").mkdir(exist_ok=True)
    k = table(Path("/var/tmp/soccer2"))
    k = k[(k["ko"] >= tm(a)) & (k["ko"] < tm(z))].groupby("match")["ko"].first()
    ms = milestones(a, z)
    todo = [m for m in k.index if m in ms and not (out / "ev" / f"{m}.json").exists()]
    print(len(k), "matches,", sum(m in ms for m in k.index), "with a milestone, to fetch", len(todo), f"{time.time() - t0:.0f}s", flush=True)
    bad = []

    def one(m):
        try:
            i = ms[m]["id"]
            x = dict(ms[m], live=get(f"live_data/milestone/{i}").get("live_data", {}).get("details", {}), pbp=get(f"live_data/milestone/{i}/game_stats").get("pbp", {}))
            (out / "ev" / f"{m}.json").write_text(json.dumps(x))
        except Exception as e:  # noqa: BLE001
            bad.append((m, str(e)))

    with ThreadPoolExecutor(6) as ex:
        for i, _ in enumerate(ex.map(one, todo), 1):
            if i % 200 == 0:
                print(i, "failed", len(bad), "429s", HIT[0], f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:3], "429s", HIT[0], f"{time.time() - t0:.0f}s")
