"""Kalshi soccer winner markets around goals: matches, 1-minute candles, and every public trade near a big move. Read-only, no key.

    arch -x86_64 .venv/bin/python research/soccer/kalshi_fetch.py OUT START END N       # N random matches that closed in [START, END), dates UTC

Series: the 25 soccer *GAME series with the most lifetime volume that have matches in the window (World Cup and national teams left out). A match needs three markets, one ending -TIE.
A minute is a candidate when any market's mid (candle close) moved 5c+ from the minute before, in the last 2h45 before the market closed. For each, trades of all three markets from
15 s before that minute to 65 s after it, and the same span 5 minutes later (placebo). Candidates only say where to look: goals are found again from the trades themselves."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import numpy as np
import pandas as pd
import requests

B = "https://external-api.kalshi.com/trade-api/v2/"
SKIP = ("KXWC", "KXINTL", "KXMENWORLD", "KXUEFANL", "KXCONCACAFNL", "KXFIFA", "KXAFCON", "KXEURO")
PACE, _next, _lock = .27, [0.0], Lock()                            # seconds between metered calls (50 tokens each, about 200 a second come back)
tm = lambda s: pd.Timestamp(s).timestamp()


def get(u, free=False, **p):
    for i in range(8):
        if not free:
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
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{u} {p}: HTTP failed")


def matches(a, z):
    s = [x for x in get("series", category="Sports", include_volume="true")["series"] if "Soccer" in (x.get("tags") or []) and x["ticker"].endswith("GAME") and not x["ticker"].startswith(SKIP)]
    s, rows, n = sorted(s, key=lambda x: -float(x.get("volume_fp") or 0)), [], 0
    for x in s[:80]:
        c, got = None, []
        while True:
            d = get("markets", free=True, series_ticker=x["ticker"], status="settled", min_close_ts=int(a), max_close_ts=int(z), limit=1000, **({"cursor": c} if c else {}))
            got += d["markets"]
            c = d.get("cursor")
            if not c or not d["markets"]:
                break
        if not got:
            continue
        rows += [dict(series=x["ticker"], fee=.0175 * x["fee_multiplier"] if "maker" in x["fee_type"] else 0.0, ev=m["event_ticker"], ticker=m["ticker"], result=m["result"], close=tm(m["close_time"]), volume=float(m["volume_fp"])) for m in got]
        n += 1
        if n == 25:
            break
    d = pd.DataFrame(rows)
    ok = d.groupby("ev").agg(n=("ticker", "size"), tie=("ticker", lambda t: t.str.endswith("-TIE").sum()), r=("result", lambda r: sorted(r) == ["no", "no", "yes"]))
    return d[d["ev"].isin(ok.index[(ok["n"] == 3) & (ok["tie"] == 1) & ok["r"]])]


def candles(g):
    z = int(g["close"].max())
    c = {x["market_ticker"]: x["candlesticks"] for x in get("markets/candlesticks", market_tickers=",".join(g["ticker"]), start_ts=z - 9900, end_ts=z + 60, period_interval=1)["markets"]}
    f = lambda v: np.nan if v in (None, "") else float(v)
    out = [dict(ticker=t, t=k["end_period_ts"], bid=f(k["yes_bid"].get("close_dollars")), ask=f(k["yes_ask"].get("close_dollars"))) for t, x in c.items() for k in x]
    return pd.DataFrame(out)


def spans(c):
    """Candidate minutes -> merged spans of trade time to fetch: (from, to, kind)."""
    m = c.assign(mid=(c["bid"].fillna(0) + c["ask"].fillna(1)) / 2).pivot_table(index="t", columns="ticker", values="mid").sort_index()
    m = m.reindex(np.arange(m.index[0], m.index[-1] + 60, 60)).ffill()
    hit = m.index[(m.diff().abs() >= .05 - 1e-9).any(axis=1) & (m.max(axis=1) >= .15)]
    out = []
    for kind, off in (("main", 0), ("placebo", 300)):
        for t in hit:
            a, b = t - 75 + off, t + 65 + off
            if out and out[-1][2] == kind and a <= out[-1][1]:
                out[-1][1] = b
            else:
                out.append([a, b, kind])
    return out


def tape(ticker, a, b):
    rows, c = [], None
    while True:
        d = get("markets/trades", ticker=ticker, min_ts=int(a), max_ts=int(b), limit=1000, **({"cursor": c} if c else {}))
        rows += [(x["created_time"], float(x["yes_price_dollars"]), float(x["count_fp"]), x["taker_side"] == "yes") for x in d["trades"] if not x.get("is_block_trade")]
        c = d.get("cursor")
        if not c or not d["trades"]:
            return rows


def one(a):
    ev, g, o = a
    f = o / "raw" / f"{ev}.parquet"
    if f.exists():
        return None
    try:
        c = candles(g)
        if c.empty or c["ticker"].nunique() < 3:
            return f"{ev}: no candles"
        c.to_parquet(o / "candles" / f"{ev}.parquet")
        r = [(t, k, *x) for p, q, k in spans(c) for t in g["ticker"] for x in tape(t, p, q)]
        d = pd.DataFrame(r, columns=["ticker", "kind", "time", "price", "qty", "buy"])
        d["ts"] = (pd.to_datetime(d.pop("time"), format="ISO8601", utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
        d.to_parquet(f)
    except Exception as e:  # noqa: BLE001
        return f"{ev}: {e}"


if __name__ == "__main__":
    o, a, z, n, t0 = Path(sys.argv[1]), tm(sys.argv[2] + "T00:00Z"), tm(sys.argv[3] + "T00:00Z"), int(sys.argv[4]), time.time()
    [(o / d).mkdir(parents=True, exist_ok=True) for d in ("raw", "candles")]
    if not (o / "matches.parquet").exists():
        m = matches(a, z)
        ev = np.random.default_rng(0).permutation(np.sort(m["ev"].unique()))
        print(f"{len(ev)} matches in {m['series'].nunique()} series; taking {min(n, len(ev))}")
        m[m["ev"].isin(ev[:n])].to_parquet(o / "matches.parquet")
    m, bad = pd.read_parquet(o / "matches.parquet"), []
    with ThreadPoolExecutor(6) as ex:
        for i, r in enumerate(ex.map(one, [(e, g, o) for e, g in m.groupby("ev")]), 1):
            bad += [r] if r else []
            if i % 25 == 0:
                print(i, "of", m["ev"].nunique(), "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    (o / "failures.json").write_text(json.dumps(bad))
    print("DONE failed", len(bad), bad[:3], f"{time.time() - t0:.0f}s")
