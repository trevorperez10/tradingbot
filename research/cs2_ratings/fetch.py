"""Kalshi's settled CS2 markets (public API, no key), in two steps so that no price is on disk before the rule is fixed.

    arch -x86_64 .venv/bin/python research/cs2_ratings/fetch.py results OUT     # who won, when, which teams: results.parquet (no prices kept)
    arch -x86_64 .venv/bin/python research/cs2_ratings/fetch.py prices OUT      # last pre-match quote of the matches study.py asks for: prices.parquet
"""
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

B = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = ("KXCS2GAME", "KXCSGOGAME", "KXCS2MAP", "KXCSGOMAP")
START = re.compile(r"scheduled for (\w{3} \d{1,2}, \d{4}) at (\d{1,2}:\d{2} [AP]M) (E[SD]T)")
TITLE = re.compile(r"If .*? wins (?:map \d+ in )?the (.*): (.*?) vs\.? (.*?) CS2")
_local, _gate, _next = threading.local(), threading.Lock(), [0.0]


def get(path: str, gap: float = 0.0, **params):
    """GET with a shared minimum gap between calls. None on a 4xx other than 429 (reported by the callers, never silent)."""
    s = getattr(_local, "s", None) or _local.__dict__.setdefault("s", requests.Session())
    for i in range(9):
        with _gate:
            wait = max(0.0, _next[0] - time.time())
            _next[0] = time.time() + wait + gap
        time.sleep(wait)
        try:
            r = s.get(B + path, params=params, timeout=20)
        except requests.RequestException:
            time.sleep(1 + i)
            continue
        if r.status_code == 200:
            return r.json()
        if r.status_code != 429 and r.status_code < 500:
            return None
        time.sleep(1 + i)
    raise RuntimeError(f"{path} kept failing")


def start_of(rules: str) -> float | None:
    """Scheduled start in unix seconds, from the market's own rules text."""
    m = START.search(rules or "")
    if not m:
        return None
    t = pd.Timestamp(f"{m[1]} {m[2]}")
    return (t - pd.Timestamp(0)) / pd.Timedelta(seconds=1) + (5 if m[3] == "EST" else 4) * 3600


def row(series: str, m: dict) -> tuple:
    t = TITLE.search(m.get("rules_primary") or "")
    return (series, m["event_ticker"], m["ticker"], (m.get("custom_strike") or {}).get("esports_competitor"), m.get("yes_sub_title"), m.get("result"),
            m.get("open_time"), m.get("close_time"), start_of(m.get("rules_primary")), t[1] if t else None)


def results(out: Path) -> None:
    def one(job):
        series, path, extra = job
        rows, cur = [], None
        while True:
            j = get(path, .12, series_ticker=series, limit=1000, **extra, **({"cursor": cur} if cur else {}))
            rows += [row(series, m) for m in j["markets"]]
            cur = j.get("cursor")
            if not cur or not j["markets"]:
                print(series, path, len(rows), flush=True)
                return rows
    jobs = [(s, p, e) for s in SERIES for p, e in (("/historical/markets", {}), ("/markets", dict(status="settled")))]
    with ThreadPoolExecutor(4) as ex:
        rows = [r for x in ex.map(one, jobs) for r in x]
    d = pd.DataFrame(rows, columns=["series", "event", "ticker", "team", "name", "result", "open", "close", "start", "tournament"]).drop_duplicates("ticker")
    d.to_parquet(out / "results.parquet")
    print(d.groupby("series").event.nunique().to_dict())


def quote(c: list, end: float) -> tuple[float, float]:
    """(bid, ask) at the close of the last candle that ended by `end`."""
    c = [k for k in c if k["end_period_ts"] <= end]
    if not c:
        return float("nan"), float("nan")
    x = c[-1]
    v = lambda k: float((x.get(k) or {}).get("close_dollars") or (x.get(k) or {}).get("close") or "nan")
    return v("yes_bid"), v("yes_ask")


def prices(out: Path) -> None:
    """Quotes 10 minutes and 3 hours before the start for study.table's FIT and TEST matches; settlement value for voids. Resumable; missing ones are reported."""
    from study import table
    t = table(out)
    t = t[t.part != "fit_results"].sample(frac=1, random_state=2)             # random order: a partial file is a random sample
    f = out / "prices_raw.parquet"
    have = pd.read_parquet(f) if f.exists() else pd.DataFrame(columns=["event"])
    todo = t[~t.event.isin(have.event)]
    cut = pd.Timestamp(get("/historical/cutoff")["market_settled_ts"]).timestamp()
    print(len(t), "wanted,", len(todo), "to fetch", flush=True)

    def one(r):
        kw = dict(start_ts=int(r.at) - 12600, end_ts=int(r.at), period_interval=1)
        hist, live = f"/historical/markets/{r.ta}", f"/series/KXCS2GAME/markets/{r.ta}"
        order = [(hist, {}), (live, dict(include_latest_before_start="true"))]
        for base, extra in order if r.close < cut else order[::-1]:
            j = get(base + "/candlesticks", .2, **kw, **extra)
            if j is not None:
                break
        else:
            return None
        value = float("nan")
        if r.y != r.y:
            m = get(f"/historical/markets/{r.ta}", .2) or get(f"/markets/{r.ta}", .2)
            value = float(m["market"].get("settlement_value_dollars") or "nan") if m else value
        c = j.get("candlesticks") or []
        return (r.event, *quote(c, r.at), *quote(c, r.start - 3 * 3600), value, len(c))
    rows, t0, L = [], time.time(), list(todo.itertuples())
    for i in range(0, len(L), 200):
        with ThreadPoolExecutor(5) as ex:
            rows += [x for x in ex.map(one, L[i:i + 200]) if x]
        d = pd.concat([have, pd.DataFrame(rows, columns=["event", "bid", "ask", "bid3", "ask3", "value", "candles"])]) if len(have) else pd.DataFrame(rows, columns=["event", "bid", "ask", "bid3", "ask3", "value", "candles"])
        d.to_parquet(f)
        print(f"{min(i + 200, len(L))} / {len(L)}  {time.time() - t0:.0f}s", flush=True)
    miss = len(t) - d.event.nunique()
    print("missing", miss)
    if not miss:
        d.to_parquet(out / "prices.parquet")
        print("complete")


if __name__ == "__main__":
    dict(results=results, prices=prices)[sys.argv[1]](Path(sys.argv[2]))
