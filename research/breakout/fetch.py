"""Random sample of settled Kalshi markets with 1-minute bid / ask candles over their lives. Read-only, no keys, resumable.

    python research/breakout/fetch.py sample OUT     # choose the markets (seed 0) -> sample.parquet
    python research/breakout/fetch.py candles OUT    # candles/TICKER.parquet; failures.json must be empty before analysis

Frame: markets closing Oct 1 - Dec 25 2026, settled yes / no, >= 1,000 contracts traded in their life. The study only trades after
1,000 contracts have traded, so the filter drops nothing the study could have used. One random market an event in head-to-head
sports (the two sides mirror each other), else two. Strata in STRATA. Events: series in random order, then events in random
order, at most `cap` a series. Candles: the whole life up to 14 days, else the first 3 days and the last 11 (two segments).
Series too big to list in full (crypto and index ladders) are read in random close-time windows from Nov 14, plus their newest older pages, so
they are thin in October. That depends on size and date, not on results."""

from __future__ import annotations

import json
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

import pandas as pd
import requests

B = "https://api.elections.kalshi.com/trade-api/v2"
T0, T1 = (datetime(2026, m, d, tzinfo=timezone.utc).timestamp() for m, d in ((10, 1), (12, 26)))
LIVE0 = datetime(2026, 11, 14, tzinfo=timezone.utc).timestamp()    # older settled markets sit in the historical store
ESPORTS = ["KXCS2GAME", "KXLOLGAME", "KXDOTA2GAME", "KXVALORANTGAME"]
TENNIS = ["KXATPMATCH", "KXWTAMATCH", "KXATPCHALLENGERMATCH", "KXWTACHALLENGERMATCH", "KXITFMATCH", "KXITFWMATCH"]
GAMES = ["KXNBAGAME", "KXNFLGAME", "KXNHLGAME", "KXNCAAFGAME", "KXNCAAMBGAME", "KXNCAAWBGAME", "KXEPLGAME", "KXUCLGAME", "KXLALIGAGAME",
         "KXSERIEAGAME", "KXBUNDESLIGAGAME", "KXLIGUE1GAME"]
CATS = ["Politics", "Elections", "Entertainment", "Financials", "Economics", "Climate and Weather", "Mentions",
        "Science and Technology", "Crypto", "Companies", "Commodities"]
# stratum: (events wanted, events a series, markets an event)
STRATA = {"esports": (600, 400, 1), "tennis": (300, 100, 1), "games": (300, 60, 1), "sports_other": (150, 8, 2),
          **{c: (130, 10, 2) for c in CATS}}
S = requests.Session()
S.headers["User-Agent"] = "research-client"
S.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=16))
LOCK, NEXT, N429 = Lock(), [0.0], [0]


def get(path: str, params: dict, tries: int = 15) -> dict | None:
    for i in range(tries):
        with LOCK:
            now = time.monotonic()
            wait = NEXT[0] - now
            NEXT[0] = max(now, NEXT[0]) + (0.27 if "candlesticks" in path else 0.52)   # 50 / 100 tokens of about 200 a second
        time.sleep(max(wait, 0))
        try:
            r = S.get(B + path, params={k: v for k, v in params.items() if v is not None}, timeout=40)
        except requests.RequestException:
            time.sleep(1 + i)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            N429[0] += r.status_code == 429
            time.sleep(min(15, 1 + i))
            continue
        if r.status_code == 404:
            return None
        r.raise_for_status()
        rem = r.headers.get("x-ratelimit-remaining")
        if rem is not None and float(rem) < 120:
            with LOCK:
                NEXT[0] = max(NEXT[0], time.monotonic() + 0.4)
        return r.json()
    raise RuntimeError(f"failed {path} {params}")


def ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def listing(series: str, rng: random.Random) -> list[dict]:
    """Settled markets closing in the window with enough volume. A live series with over 1,000 of them (crypto and index ladders) is
    read in 24 random 2-hour windows; the historical store ignores time filters, so at most its 6 newest pages are read."""
    out, q = {}, dict(series_ticker=series, status="settled", limit=1000)
    j = get("/markets", dict(q, min_close_ts=int(T0), max_close_ts=int(T1))) or {}
    ms = j.get("markets", [])
    if j.get("cursor") and len(ms) >= 1000:
        for a in sorted(rng.uniform(LIVE0, T1 - 7200) for _ in range(24)):
            ms = (get("/markets", dict(q, min_close_ts=int(a), max_close_ts=int(a) + 7200)) or {}).get("markets", [])
            out.update({m["ticker"]: m for m in ms})
    else:
        out.update({m["ticker"]: m for m in ms})
    cur = None
    for _ in range(6):                                            # newest first; stop once a page ends before the window
        j = get("/historical/markets", dict(series_ticker=series, limit=1000, cursor=cur)) or {}
        ms = j.get("markets", [])
        out.update({m["ticker"]: m for m in ms})
        cur = j.get("cursor")
        if not cur or not ms or max(ts(m["close_time"]) for m in ms) < T0:
            break
    return [m for m in out.values() if m.get("result") in ("yes", "no") and float(m.get("volume_fp") or 0) >= 1000 and T0 <= ts(m["close_time"]) < T1]


def sample(out: Path) -> None:
    info = {s["ticker"]: s for s in get("/series", dict(include_volume="true"))["series"]}
    known = set(ESPORTS + TENNIS + GAMES)
    lists = {"esports": ESPORTS, "tennis": TENNIS, "games": GAMES}
    busy = [t for t, s in info.items() if float(s.get("volume_fp") or 0) >= 1000 and t not in known]
    lists["sports_other"] = [t for t in busy if info[t]["category"] == "Sports"]
    lists.update({c: [t for t in busy if info[t]["category"] == c] for c in CATS})
    fail = []

    (out / "sample").mkdir(exist_ok=True)

    def one(name):
        p = out / "sample" / f"{name}.parquet"
        if p.exists():
            return pd.read_parquet(p).to_dict("records")
        want, cap, per = STRATA[name]
        rng, rows, n, tried = random.Random(f"0 {name}"), [], 0, 0
        order = sorted(lists[name])
        rng.shuffle(order)
        for s in order:
            if n >= want:
                break
            tried += 1
            try:
                ms = listing(s, rng)
            except Exception as e:  # noqa: BLE001
                fail.append([s, str(e)])
                continue
            ev = {}
            for m in ms:
                ev.setdefault(m["event_ticker"], []).append(m)
            names = sorted(ev)
            rng.shuffle(names)
            for e in names[:min(cap, want - n)]:
                c = sorted(ev[e], key=lambda m: m["ticker"])
                for m in rng.sample(c, min(per, len(c))):
                    rows.append(dict(cat=name, series=s, event=e, ticker=m["ticker"], result=m["result"], open=ts(m["open_time"]), close=ts(m["close_time"]),
                                     volume=float(m["volume_fp"]), mult=float(info[s].get("fee_multiplier") or 0), fee_type=info[s].get("fee_type"),
                                     occurs=ts(m["occurrence_datetime"]) if m.get("occurrence_datetime") else None))
                n += 1
        pd.DataFrame(rows).to_parquet(p)
        print(name, "series tried", tried, "of", len(order), "events", n, "429s", N429[0], flush=True)
        return rows

    with ThreadPoolExecutor(15) as ex:
        rows = [r for x in ex.map(one, STRATA) for r in x]
    pd.DataFrame(rows).to_parquet(out / "sample.parquet")
    (out / "sample_failures.json").write_text(json.dumps(fail))
    print("SAMPLE DONE", len(rows), "markets, failed series", len(fail), fail[:3], flush=True)


def f(x, k):
    v = (x or {}).get(k + "_dollars")
    return None if v is None else float(v)


def row(c):
    b, a, p = c.get("yes_bid"), c.get("yes_ask"), c.get("price")
    return (c["end_period_ts"], f(b, "close"), f(a, "close"), f(b, "high"), f(a, "low"), f(p, "low"), f(p, "high"), float(c.get("volume_fp") or 0))


def segments(o: float, c: float) -> list[tuple[int, int]]:
    span = [(o - 60, c)] if c - o <= 14 * 86400 else [(o - 60, o + 3 * 86400), (c - 11 * 86400, c)]
    out = []
    for a, b in span:
        while a < b:
            out.append((int(a), int(min(a + 4990 * 60, b))))
            a += 4990 * 60
    return out


def candles(out: Path) -> None:
    d = out / "candles"
    d.mkdir(exist_ok=True)
    C, fail, t0 = pd.read_parquet(out / "sample.parquet").sample(frac=1, random_state=0), [], time.time()

    def one(r):
        p = d / f"{r.ticker}.parquet"
        if p.exists():
            return
        try:
            x = []
            for a, b in segments(r.open, r.close):
                q = dict(start_ts=a, end_ts=b, period_interval=1)
                j = get(f"/series/{r.series}/markets/{r.ticker}/candlesticks", q)
                if j is None:
                    j = get(f"/historical/markets/{r.ticker}/candlesticks", q)
                x += [hrow(c) for c in (j or {}).get("candlesticks", [])]
            pd.DataFrame(x, columns=["ts", "bid", "ask", "bid_hi", "ask_lo", "px_lo", "px_hi", "vol"]).drop_duplicates("ts").sort_values("ts").to_parquet(p)
        except Exception as e:  # noqa: BLE001
            fail.append([r.ticker, str(e)])

    def hrow(c):                                                  # historical candles use the same names without the suffix
        if "yes_bid" in c and c["yes_bid"] and "close_dollars" not in c["yes_bid"]:
            c = dict(c, **{k: {kk + "_dollars": vv for kk, vv in (c.get(k) or {}).items()} for k in ("yes_bid", "yes_ask", "price")},
                     volume_fp=c.get("volume_fp", c.get("volume")))
        return row(c)

    with ThreadPoolExecutor(8) as ex:
        for i, _ in enumerate(ex.map(one, C.itertuples())):
            if i % 250 == 0:
                print(i, "of", len(C), f"{time.time() - t0:.0f}s failed", len(fail), "429s", N429[0], flush=True)
    (out / "failures.json").write_text(json.dumps(fail))
    print("CANDLES DONE failed", len(fail), fail[:3], flush=True)


if __name__ == "__main__":
    {"sample": sample, "candles": candles}[sys.argv[1]](Path(sys.argv[2]))
