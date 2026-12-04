"""Fetch data for research/kalshi_gas.py: every settled KXAAAGASD market, its hourly candles, and RBOB futures closes.
Public endpoints only, no keys.

    .venv/bin/python research/kalshi_gas_fetch.py /var/tmp/kalshi_gas
"""
from __future__ import annotations

import datetime as dt
import sys
import time
from pathlib import Path

import pandas as pd
import requests

B = "https://api.elections.kalshi.com/trade-api/v2"
S = requests.Session()
S.headers["User-Agent"] = "research-client"


def get(path, params=None, tries=6):
    for i in range(tries):
        r = S.get(B + path, params=params, timeout=30)
        if r.status_code == 429:
            time.sleep(2 + 2 * i)
            continue
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"429s on {path}")


def ts(s):
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def markets():
    rows, seen = [], set()
    for path, extra in (("/historical/markets", {}), ("/markets", {"status": "settled"})):
        cur = None
        while True:
            j = get(path, dict(series_ticker="KXAAAGASD", limit=1000, cursor=cur, **extra))
            for m in j.get("markets", []):
                if m["ticker"] in seen or m.get("result") not in ("yes", "no") or m.get("strike_type") != "greater":
                    continue
                seen.add(m["ticker"])
                ev = m["event_ticker"].split("-")[1]
                rows.append(dict(ticker=m["ticker"], event=m["event_ticker"],
                                 day=dt.datetime.strptime(ev, "%y%b%d").date().isoformat(),
                                 strike=float(m["floor_strike"]), result=m["result"],
                                 expiration_value=float(m["expiration_value"]), open_ts=ts(m["open_time"]),
                                 close_ts=ts(m["close_time"]), volume=float(m.get("volume_fp") or m.get("volume") or 0),
                                 hist=path.startswith("/historical")))
            cur = j.get("cursor")
            if not cur:
                break
            time.sleep(0.3)
    return pd.DataFrame(rows)


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def candles(M: pd.DataFrame, out: Path):
    done = set()
    parts = sorted(out.glob("candles_*.parquet"))
    for p in parts:
        done |= set(pd.read_parquet(p, columns=["ticker"]).ticker)
    todo = M[~M.ticker.isin(done) & (M.volume > 0)]
    print(f"candles: {len(todo)} markets to fetch ({len(done)} done)", flush=True)
    buf, failed = [], []
    for i, m in enumerate(todo.itertuples()):
        path = (f"/historical/markets/{m.ticker}/candlesticks" if m.hist
                else f"/series/KXAAAGASD/markets/{m.ticker}/candlesticks")
        try:
            j = get(path, dict(start_ts=m.open_ts, end_ts=m.close_ts, period_interval=60))
        except Exception as e:  # noqa: BLE001
            failed.append(m.ticker)
            print("fail", m.ticker, e, flush=True)
            continue
        for k in (j or {}).get("candlesticks", []):
            yb, ya = k.get("yes_bid", {}), k.get("yes_ask", {})
            bid = num(yb.get("close_dollars", yb.get("close")))
            ask = num(ya.get("close_dollars", ya.get("close")))
            buf.append(dict(ticker=m.ticker, end_ts=int(k["end_period_ts"]), bid=bid, ask=ask,
                            volume=num(k.get("volume_fp", k.get("volume"))) or 0.0))
        if (i + 1) % 300 == 0 or i + 1 == len(todo):
            if buf:
                pd.DataFrame(buf).to_parquet(out / f"candles_{int(time.time())}_{i}.parquet")
                buf = []
            print(f"  {i + 1}/{len(todo)}", flush=True)
        time.sleep(0.25)
    if buf:
        pd.DataFrame(buf).to_parquet(out / f"candles_{int(time.time())}_end.parquet")
    C = pd.concat([pd.read_parquet(p) for p in sorted(out.glob("candles_*.parquet"))], ignore_index=True)
    C = C.drop_duplicates(["ticker", "end_ts"])
    C.to_parquet(out / "candles.parquet")
    print(f"candles: {len(C)} rows on {C.ticker.nunique()} markets; failed {len(failed)}", flush=True)


def rbob(out: Path, start: str):
    t0 = int(pd.Timestamp(start).timestamp()) - 40 * 86400
    r = requests.get("https://query1.finance.yahoo.com/v8/finance/chart/RB=F",
                     params=dict(period1=t0, period2=int(time.time()), interval="1d"),
                     headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    res = r.json()["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    df = pd.DataFrame({"date": pd.to_datetime(res["timestamp"], unit="s").normalize(), "close": q["close"]}).dropna()
    df = df.drop_duplicates("date", keep="last")
    df.to_parquet(out / "rbob.parquet")
    print(f"rbob: {len(df)} closes {df.date.min().date()} .. {df.date.max().date()}", flush=True)


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    if (out / "markets.parquet").exists():
        M = pd.read_parquet(out / "markets.parquet")
    else:
        M = markets()
        M.to_parquet(out / "markets.parquet")
    print(f"markets: {len(M)} on {M.event.nunique()} events, {M.day.min()} .. {M.day.max()}; "
          f"{(M.volume > 0).sum()} traded", flush=True)
    rbob(out, M.day.min())
    candles(M, out)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "/var/tmp/kalshi_gas"))
