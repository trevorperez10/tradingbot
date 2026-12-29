"""Public Kalshi data for the order-flow study: trade tapes of the logged sports markets, and a cross-category sample
(1-minute bid / ask candles + trade tapes). Read-only, no keys, resumable.

    python research/orderflow/fetch_kalshi.py cats OUT             # choose the cross-category sample (random, seed 0)
    python research/orderflow/fetch_kalshi.py cat_data OUT         # its candles and trades
    python research/orderflow/fetch_kalshi.py tapes OUT MINUTES    # tapes for OUT/mmk/mmk.db's Kalshi markets

Sampling: whole events in random order (seed 0). `tapes` stops at a time budget fixed in advance: what is on disk is then
a random prefix, never a set shaped by which requests failed; a failure is recorded and must be zero before analysis.
Cross-category: settled markets closing Nov 16 - Dec 25 2026, volume >= 1,000 contracts (needed for any flow to exist; it says
nothing about direction), per category series in random order, <= 6 events a series, <= 2 random markets an event, <= 60
events a category. Candles and trades: the last 72 hours before the close."""

from __future__ import annotations

import json
import random
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

B = "https://api.elections.kalshi.com/trade-api/v2"
S = requests.Session()
S.headers["User-Agent"] = "research-client"
T0, T1 = (int(datetime(2026, m, d, tzinfo=timezone.utc).timestamp()) for m, d in ((11, 16), (12, 25)))
N_429 = 0


def get(path: str, params: dict, tries: int = 12) -> dict:
    global N_429
    for i in range(tries):
        try:
            r = S.get(B + path, params={k: v for k, v in params.items() if v is not None}, timeout=30)
        except requests.RequestException:
            time.sleep(1 + i)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            N_429 += r.status_code == 429
            time.sleep(min(20, 1 + i))
            continue
        r.raise_for_status()
        rem = r.headers.get("x-ratelimit-remaining")
        if rem is not None and float(rem) < 120:
            time.sleep(0.4)
        return r.json()
    raise RuntimeError(f"failed {path} {params}")


def ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def tape(ticker: str, a: float, b: float) -> pd.DataFrame:
    rows, cur = [], None
    while True:
        j = get("/markets/trades", dict(ticker=ticker, limit=1000, cursor=cur, min_ts=int(a), max_ts=int(b)))
        rows += [(ts(t["created_time"]), float(t["yes_price_dollars"]), float(t["count_fp"]), 1 if t["taker_side"] == "yes" else -1)
                 for t in j.get("trades", []) if not t.get("is_block_trade")]
        cur = j.get("cursor")
        if not cur or not j.get("trades"):
            return pd.DataFrame(rows, columns=["ts", "price", "qty", "sign"]).sort_values("ts", kind="stable")


def cats(out: Path) -> None:
    by, fail = {}, []
    for s in get("/series", {})["series"]:
        by.setdefault(s.get("category") or "none", []).append(s["ticker"])

    def one(cat):
        rng, rows, n, tried = random.Random(f"0 {cat}"), [], 0, 0
        tick = sorted(by[cat])
        rng.shuffle(tick)
        for s in tick:
            if n >= 60 or tried >= 400:
                break
            tried += 1
            try:
                ms = get("/markets", dict(series_ticker=s, status="settled", min_close_ts=T0, max_close_ts=T1, limit=1000)).get("markets", [])
            except Exception as e:  # noqa: BLE001
                fail.append([s, str(e)])
                continue
            ev = {}
            for m in ms:
                if float(m.get("volume_fp") or 0) >= 1000 and m.get("result") in ("yes", "no"):
                    ev.setdefault(m["event_ticker"], []).append(m)
            names = sorted(ev)
            rng.shuffle(names)
            for e in names[:min(6, 60 - n)]:
                for m in rng.sample(ev[e], min(2, len(ev[e]))):
                    rows.append(dict(cat=cat, series=s, event=e, ticker=m["ticker"], result=m["result"], close=ts(m["close_time"]),
                                     open=ts(m["open_time"]), volume=float(m["volume_fp"])))
                n += 1
        print(cat, "series tried", tried, "of", len(tick), "events", n, flush=True)
        return rows

    with ThreadPoolExecutor(4) as ex:
        rows = [r for x in ex.map(one, sorted(by)) for r in x]
    pd.DataFrame(rows).to_parquet(out / "cats.parquet")
    print("CATS DONE", len(rows), "markets; failed series", fail, "429s", N_429, flush=True)


def cat_data(out: Path) -> None:
    d = out / "cat"
    d.mkdir(exist_ok=True)
    C, fail = pd.read_parquet(out / "cats.parquet").sample(frac=1, random_state=0), []
    px = lambda x: float(x["close_dollars"]) if x and x.get("close_dollars") is not None else None

    def one(r):
        if (d / f"{r.ticker}.t.parquet").exists():
            return
        try:
            a = max(r.open, r.close - 72 * 3600)
            j = get(f"/series/{r.series}/markets/{r.ticker}/candlesticks", dict(start_ts=int(a), end_ts=int(r.close), period_interval=1))
            c = [(x["end_period_ts"], px(x.get("yes_bid")), px(x.get("yes_ask")), float(x.get("volume_fp") or 0)) for x in j.get("candlesticks", [])]
            pd.DataFrame(c, columns=["ts", "bid", "ask", "vol"]).to_parquet(d / f"{r.ticker}.c.parquet")
            tape(r.ticker, a, r.close).to_parquet(d / f"{r.ticker}.t.parquet")
        except Exception as e:  # noqa: BLE001
            fail.append([r.ticker, str(e)])

    with ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(one, C.itertuples())):
            if i % 100 == 0:
                print(i, "of", len(C), "failed", len(fail), "429s", N_429, flush=True)
    (out / "cat_failures.json").write_text(json.dumps(fail))
    print("CAT DONE failed", len(fail), fail[:3], flush=True)


def tapes(out: Path, minutes: float) -> None:
    d = out / "tape"
    d.mkdir(exist_ok=True)
    con = sqlite3.connect(f"file:{out}/mmk/mmk.db?mode=ro", uri=True)
    L = pd.read_sql_query("SELECT us_event, grp, start_ts, k_long FROM mk_links ORDER BY us_event, k_long", con)
    L = L[(L["start_ts"] >= 1796256000) & (L["start_ts"] < 1797339600)]
    lists = {g: list(x["us_event"].drop_duplicates().sample(frac=1, random_state=0)) for g, x in L.groupby("grp")}
    order = [lists[g][i] for i in range(max(map(len, lists.values()))) for g in sorted(lists) if i < len(lists[g])]   # round robin
    by, end, fail, n = dict(tuple(L.groupby("us_event"))), time.time() + 60 * minutes, [], [0, 0]
    done = open(out / "tape_events.txt", "a")

    def one(e):
        if time.time() > end:
            return
        try:
            for r in by[e].itertuples():
                p = d / f"{r.k_long}.parquet"
                if not p.exists():
                    x = tape(r.k_long, r.start_ts - 7200, r.start_ts + 6 * 3600)
                    x.to_parquet(p)
                    n[1] += len(x)
            done.write(e + "\n")
            done.flush()
            n[0] += 1
            if n[0] % 25 == 0:
                print(n[0], "of", len(order), "events", f"{n[1]:,} trades, failed {len(fail)}, 429s {N_429}", flush=True)
        except Exception as ex:  # noqa: BLE001
            fail.append([e, str(ex)])

    with ThreadPoolExecutor(4) as ex:                            # every event started before the budget ends is finished
        list(ex.map(one, order))
    (out / "tape_failures.json").write_text(json.dumps(fail))
    print("TAPES DONE", n[0], "events, failed", len(fail), fail[:3], flush=True)


if __name__ == "__main__":
    o = Path(sys.argv[2])
    {"cats": cats, "cat_data": cat_data}.get(sys.argv[1], lambda p: tapes(p, float(sys.argv[3])))(o)
