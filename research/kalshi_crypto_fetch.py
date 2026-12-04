"""Download the data for research/kalshi_crypto.py (research only, public endpoints, read-only).

    .venv/bin/python research/kalshi_crypto_fetch.py OUT_DIR [--start 2026-10-31] [--end 2026-11-30]

Writes into OUT_DIR (all parquet, a few hundred MB at most):
  markets.parquet   every settled market of KXBTC15M, KXETH15M (all) and KXBTCD, KXETHD (hourly above/below) that
                    closed in [start, end): ticker, series, asset, event, strike, open/close ts, result, expiration_value.
  candles.parquet   1-minute candles (yes bid / ask close, volume) for every 15M market, and for every hourly market
                    whose strike was within 2% of Binance spot at the event's open (selection uses only the open
                    price, never the outcome).
  prints.parquet    every Kalshi trade print for a 15% random sample of the 15M markets (sha1 of the ticker), so
                    the sample can't correlate with outcomes or with download failures.
  spot_BTC.parquet / spot_ETH.parquet   Binance BTCUSDT / ETHUSDT 1-second closes (data.binance.vision daily zips).
  failures.json     anything that failed after retries. The analysis refuses to run unless it is empty.
Resumable: each part is skipped when its file exists.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

B = "https://api.elections.kalshi.com/trade-api/v2"
S15 = {"KXBTC15M": "BTC", "KXETH15M": "ETH"}
SHR = {"KXBTCD": "BTC", "KXETHD": "ETH"}
BIN = {"BTC": "BTCUSDT", "ETH": "ETHUSDT"}
SESSION = requests.Session()
FAIL: list[str] = []


def get(path: str, **params):
    for attempt in range(6):
        try:
            r = SESSION.get(B + path, params=params, timeout=30)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(1.5 * (attempt + 1))
                continue
            r.raise_for_status()
            time.sleep(0.12)
            return r.json()
        except requests.RequestException:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"GET {path} {params} failed")


def ts(s: str | None) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else float("nan")


def fetch_markets(out: Path, start: float, end: float) -> pd.DataFrame:
    f = out / "markets.parquet"
    if f.exists():
        return pd.read_parquet(f)
    rows = []
    for series, asset in {**S15, **SHR}.items():
        cursor = None
        limit = 200 if series in S15 else 12
        while True:
            p = dict(series_ticker=series, status="settled", with_nested_markets="true", limit=limit,
                     min_close_ts=int(start))
            if cursor:
                p["cursor"] = cursor
            j = get("/events", **p)
            for e in j.get("events", []):
                for m in e.get("markets", []):
                    c = ts(m["close_time"])
                    if not (start <= c < end) or m.get("result") not in ("yes", "no"):
                        continue
                    if series in SHR and m.get("strike_type") != "greater":
                        continue
                    ev = m.get("expiration_value")
                    rows.append(dict(ticker=m["ticker"], series=series, asset=asset, event=e["event_ticker"],
                                     strike_type=m.get("strike_type"), strike=float(m["floor_strike"]),
                                     open_ts=ts(m["open_time"]), close_ts=c, result=m["result"],
                                     expiration_value=float(ev) if ev not in (None, "") else np.nan,
                                     volume=float(m.get("volume_fp") or 0)))
            cursor = j.get("cursor")
            print(series, len(rows), flush=True)
            if not cursor or not j.get("events"):
                break
    df = pd.DataFrame(rows).drop_duplicates("ticker")
    df.to_parquet(f)
    return df


def fetch_spot(out: Path, asset: str, start: float, end: float) -> pd.Series:
    f = out / f"spot_{asset}.parquet"
    if f.exists():
        return pd.read_parquet(f)["close"]
    parts = []
    d = datetime.fromtimestamp(start, timezone.utc).date() - timedelta(days=1)
    last = datetime.fromtimestamp(end, timezone.utc).date()
    while d <= last:
        sym = BIN[asset]
        url = f"https://data.binance.vision/data/spot/daily/klines/{sym}/1s/{sym}-1s-{d.isoformat()}.zip"
        for attempt in range(4):
            try:
                r = requests.get(url, timeout=60)
                if r.status_code == 404:
                    print("missing", url, flush=True)
                    if d < last:  # the end day may not be published yet
                        FAIL.append(url)
                    break
                r.raise_for_status()
                with zipfile.ZipFile(io.BytesIO(r.content)) as z:
                    raw = pd.read_csv(z.open(z.namelist()[0]), header=None, usecols=[0, 4])
                t = raw[0].astype("int64")
                t = np.where(t > 1e14, t // 1_000_000, t // 1000)  # micro- or milliseconds -> seconds (open time)
                parts.append(pd.Series(raw[4].astype("float64").to_numpy(), index=t + 1))  # label = close second
                break
            except Exception as exc:  # noqa: BLE001
                if attempt == 3:
                    FAIL.append(f"{url} {exc}")
                time.sleep(3)
        d += timedelta(days=1)
    s = pd.concat(parts).sort_index()
    s = s[~s.index.duplicated()]
    pd.DataFrame({"close": s}).to_parquet(f)
    return s


def spot_at(s: pd.Series, t: float) -> float:
    i = s.index.searchsorted(int(t), side="right") - 1
    return float(s.iloc[i]) if i >= 0 else float("nan")


def fetch_candles(out: Path, mk: pd.DataFrame, spot: dict[str, pd.Series]) -> None:
    f = out / "candles.parquet"
    if f.exists():
        return
    want = []
    m15 = mk[mk.series.isin(S15)]
    for _, r in m15.iterrows():
        want.append(r)
    hr = mk[mk.series.isin(SHR)]
    for ev, g in hr.groupby("event"):
        o = g.open_ts.min()
        s0 = spot_at(spot[g.asset.iloc[0]], o)
        g = g[(g.strike / s0 - 1).abs() <= 0.02]
        want.extend(r for _, r in g.iterrows())
    want = pd.DataFrame(want)
    print("candle markets", len(want), flush=True)
    rows = []
    # The endpoint caps a call at 10,000 candles counted as markets x window minutes, so pack markets of one
    # series in close order while n x span stays under 9,500.
    batches = []
    for series, g in want.sort_values("close_ts").groupby("series"):
        cur = []
        for _, r in g.iterrows():
            trial = cur + [r]
            lo = min(x.open_ts for x in trial) - 60
            hi = max(x.close_ts for x in trial) + 60
            if cur and len(trial) * ((hi - lo) / 60 + 1) > 9500 or len(trial) > 100:
                batches.append(cur)
                trial = [r]
            cur = trial
        if cur:
            batches.append(cur)
    print("candle calls", len(batches), flush=True)
    for n, batch in enumerate(batches):
        chunk = [x.ticker for x in batch]
        lo = int(min(x.open_ts for x in batch)) - 60
        hi = int(max(x.close_ts for x in batch)) + 60
        try:
            j = get("/markets/candlesticks", market_tickers=",".join(chunk), start_ts=lo, end_ts=hi,
                    period_interval=1)
        except RuntimeError as exc:
            FAIL.append(str(exc))
            continue
        got = {m["market_ticker"] for m in j.get("markets", [])}
        for missing in set(chunk) - got:
            FAIL.append(f"candles {missing}")
        for m in j.get("markets", []):
            for c in m["candlesticks"]:
                a, b = c.get("yes_ask") or {}, c.get("yes_bid") or {}
                rows.append((m["market_ticker"], c["end_period_ts"],
                             float(a.get("close_dollars") or "nan"), float(b.get("close_dollars") or "nan"),
                             float(c.get("volume_fp") or 0)))
        if n % 100 == 0:
            print("candle call", n, len(batches), len(rows), flush=True)
    df = pd.DataFrame(rows, columns=["ticker", "t", "ask", "bid", "volume"])
    df.to_parquet(f)
    print("candles", len(df), flush=True)


def in_sample(ticker: str, frac: float = 0.15) -> bool:
    return int(hashlib.sha1(ticker.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF < frac


def fetch_prints(out: Path, mk: pd.DataFrame) -> None:
    f = out / "prints.parquet"
    if f.exists():
        return
    chunks_dir = out / "prints_chunks"
    chunks_dir.mkdir(exist_ok=True)
    sample = mk[mk.series.isin(S15) & mk.ticker.map(in_sample)]
    print("print markets", len(sample), flush=True)
    for n, tk in enumerate(sample.ticker):
        cf = chunks_dir / f"{tk}.parquet"
        if cf.exists():
            continue
        rows, cursor = [], None
        try:
            while True:
                p = dict(ticker=tk, limit=1000)
                if cursor:
                    p["cursor"] = cursor
                j = get("/markets/trades", **p)
                for t in j.get("trades", []):
                    rows.append((ts(t["created_time"]), float(t["yes_price_dollars"]), float(t["count_fp"]),
                                 1 if t["taker_side"] == "yes" else 0))
                cursor = j.get("cursor")
                if not cursor or not j.get("trades"):
                    break
        except RuntimeError as exc:
            FAIL.append(str(exc))
            continue
        pd.DataFrame(rows, columns=["t", "yes_price", "count", "taker_yes"]).assign(ticker=tk).to_parquet(cf)
        if n % 50 == 0:
            print("prints", n, len(sample), flush=True)
    files = sorted(chunks_dir.glob("*.parquet"))
    pd.concat([pd.read_parquet(x) for x in files]).to_parquet(f)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--start", default="2026-10-31")
    ap.add_argument("--end", default="2026-11-30")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    start = datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc).timestamp()
    end = datetime.fromisoformat(a.end).replace(tzinfo=timezone.utc).timestamp()
    spot = {asset: fetch_spot(out, asset, start, end) for asset in BIN}
    mk = fetch_markets(out, start, end)
    print(mk.groupby("series").size(), flush=True)
    fetch_candles(out, mk, spot)
    fetch_prints(out, mk)
    (out / "failures.json").write_text(json.dumps(FAIL, indent=1))
    print("failures", len(FAIL), flush=True)


if __name__ == "__main__":
    main()
