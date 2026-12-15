"""Data for research/funding_carry.py (rule fixed in its docstring before this ran). Public files only, no keys.

    python research/funding_fetch.py OUT [--only binance|hyperliquid|kraken|tbill]

Writes into OUT (resumable; a month already parsed is skipped):
- funding_binance.parquet   symbol, ts (settlement, unix s), rate, interval_h   (data.binance.vision fundingRate archive)
- klines/{spot|perp}_{SYMBOL}.parquet   ts (bar open, unix s), open, high, low, close   (1-minute bars)
- funding_hyperliquid.parquet  coin, ts, rate, premium   (api.hyperliquid.xyz fundingHistory, hourly)
- funding_kraken.parquet   symbol, ts, rate, rel_rate   (futures.kraken.com historical funding, about the last year)
- tbill.parquet   date, rate (DTB3, percent a year, FRED)
- fetch_report.txt   rows, first / last time and missing months per file. Prints no rates or returns.
Binance's own API refuses US IPs (451); its public archive host doesn't. Spot klines switched to microsecond times on
2025-01-01: every time column is normalised to seconds.
"""

from __future__ import annotations

import argparse
import io
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

VISION = "https://data.binance.vision/data"
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
FIRST, LAST = (2019, 9), (2026, 11)
HL = "https://api.hyperliquid.xyz/info"
KRAKEN = "https://futures.kraken.com/derivatives/api/v4/historicalfundingrates"
KRAKEN_SYMBOLS = {"BTCUSDT": "PF_XBTUSD", "ETHUSDT": "PF_ETHUSD", "SOLUSDT": "PF_SOLUSD"}
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3"
S = requests.Session()
S.headers["User-Agent"] = "research-fetch/1.0"


def months():
    y, m = FIRST
    while (y, m) <= LAST:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def get(url: str, tries: int = 4, **kw) -> requests.Response | None:
    for i in range(tries):
        try:
            r = S.get(url, timeout=60, **kw)
            if r.status_code == 404:
                return None
            if r.status_code == 200:
                return r
        except requests.RequestException:
            pass
        time.sleep(2 * (i + 1))
    raise RuntimeError(f"failed: {url}")


def to_seconds(x: pd.Series) -> pd.Series:
    """ms or us epoch -> seconds (int)."""
    x = pd.to_numeric(x, errors="coerce")
    return (x // 1_000_000).where(x > 1e14, x // 1000).astype("int64")


def read_zip_csv(content: bytes, ncols: int) -> pd.DataFrame:
    with zipfile.ZipFile(io.BytesIO(content)) as z:
        name = z.namelist()[0]
        raw = z.read(name).decode()
    first = raw.split("\n", 1)[0]
    header = 0 if any(c.isalpha() for c in first) else None
    df = pd.read_csv(io.StringIO(raw), header=header)
    df = df.iloc[:, :ncols]
    df.columns = range(df.shape[1])
    return df


def fetch_binance(out: Path) -> list[str]:
    notes = []
    cache = out / "raw"
    cache.mkdir(parents=True, exist_ok=True)
    fund = []
    for s in SYMBOLS:
        got, missing = [], []
        for y, m in months():
            f = cache / f"funding_{s}_{y}-{m:02d}.parquet"
            if not f.exists():
                r = get(f"{VISION}/futures/um/monthly/fundingRate/{s}/{s}-fundingRate-{y}-{m:02d}.zip")
                if r is None:
                    (missing if got else []).append(f"{y}-{m:02d}")
                    continue
                d = read_zip_csv(r.content, 3)
                pd.DataFrame({"symbol": s, "ts": to_seconds(d[0]), "interval_h": pd.to_numeric(d[1]),
                              "rate": pd.to_numeric(d[2])}).to_parquet(f)
            got.append(pd.read_parquet(f))
        fund += got
        notes.append(f"binance funding {s}: {len(got)} months, missing after start: {missing or 'none'}")
        for market, path in (("spot", "spot/monthly/klines"), ("perp", "futures/um/monthly/klines")):
            parts, missing = [], []
            for y, m in months():
                f = cache / f"{market}_{s}_{y}-{m:02d}.parquet"
                if not f.exists():
                    r = get(f"{VISION}/{path}/{s}/1m/{s}-1m-{y}-{m:02d}.zip")
                    if r is None and parts:     # a monthly file not published yet: the month's daily files
                        days = [get(f"{VISION}/{path.replace('monthly', 'daily')}/{s}/1m/{s}-1m-{y}-{m:02d}-{dd:02d}.zip")
                                for dd in range(1, pd.Period(f"{y}-{m:02d}").days_in_month + 1)]
                        if days and all(x is not None for x in days):
                            d = pd.concat([read_zip_csv(x.content, 5) for x in days], ignore_index=True)
                            r = True
                    if r is None:
                        (missing if parts else []).append(f"{y}-{m:02d}")
                        continue
                    if r is not True:
                        d = read_zip_csv(r.content, 5)
                    pd.DataFrame({"ts": to_seconds(d[0]), "open": d[1].astype(float), "high": d[2].astype(float),
                                  "low": d[3].astype(float), "close": d[4].astype(float)}).to_parquet(f)
                    time.sleep(0.2)
                parts.append(f)
            (out / "klines").mkdir(exist_ok=True)
            k = pd.concat([pd.read_parquet(p) for p in parts]).drop_duplicates("ts").sort_values("ts")
            k.to_parquet(out / "klines" / f"{market}_{s}.parquet", index=False)
            gaps = int((k["ts"].diff() > 60).sum())
            notes.append(f"binance {market} {s}: {len(k):,} bars {pd.to_datetime(k.ts.min(), unit='s')} .. "
                         f"{pd.to_datetime(k.ts.max(), unit='s')}, {gaps} gaps > 1 min, missing months after start: {missing or 'none'}")
            print(notes[-1], flush=True)
    f = pd.concat(fund).drop_duplicates(["symbol", "ts"]).sort_values(["symbol", "ts"])
    f.to_parquet(out / "funding_binance.parquet", index=False)
    for s, x in f.groupby("symbol"):
        notes.append(f"binance funding {s}: {len(x):,} settlements {pd.to_datetime(x.ts.min(), unit='s')} .. "
                     f"{pd.to_datetime(x.ts.max(), unit='s')}, intervals (h): {sorted(x.interval_h.dropna().unique().tolist())}")
    return notes


def fetch_hyperliquid(out: Path) -> list[str]:
    rows, notes = [], []
    end_ms = int(pd.Timestamp("2026-12-01", tz="UTC").timestamp() * 1000)
    for s in SYMBOLS:
        coin, t = s.replace("USDT", ""), int(pd.Timestamp("2023-01-01", tz="UTC").timestamp() * 1000)
        n0 = len(rows)
        while t < end_ms:
            r = S.post(HL, json={"type": "fundingHistory", "coin": coin, "startTime": t, "endTime": end_ms}, timeout=60)
            if r.status_code == 429:
                time.sleep(10)
                continue
            r.raise_for_status()
            page = r.json()
            if not page:
                break
            rows += [{"coin": coin, "ts": p["time"] // 1000, "rate": float(p["fundingRate"]), "premium": float(p["premium"])} for p in page]
            t = page[-1]["time"] + 1
            time.sleep(0.3)
        notes.append(f"hyperliquid {coin}: {len(rows) - n0:,} hourly rows")
    pd.DataFrame(rows).drop_duplicates(["coin", "ts"]).to_parquet(out / "funding_hyperliquid.parquet", index=False)
    return notes


def fetch_kraken(out: Path) -> list[str]:
    rows, notes = [], []
    for s, k in KRAKEN_SYMBOLS.items():
        r = get(KRAKEN, params={"symbol": k})
        rates = r.json().get("rates", []) if r is not None else []
        rows += [{"symbol": s, "ts": int(pd.Timestamp(x["timestamp"]).timestamp()), "rate": x["fundingRate"],
                  "rel_rate": x["relativeFundingRate"]} for x in rates]
        notes.append(f"kraken {k}: {len(rates):,} rows")
    pd.DataFrame(rows).to_parquet(out / "funding_kraken.parquet", index=False)
    return notes


def fetch_tbill(out: Path) -> list[str]:
    r = get(FRED)
    d = pd.read_csv(io.StringIO(r.text))
    d.columns = ["date", "rate"]
    d["rate"] = pd.to_numeric(d["rate"], errors="coerce")
    d.to_parquet(out / "tbill.parquet", index=False)
    return [f"tbill DTB3: {d['rate'].notna().sum():,} days to {d['date'].max()}"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--only", choices=("binance", "hyperliquid", "kraken", "tbill"))
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    notes = []
    for name, fn in (("tbill", fetch_tbill), ("kraken", fetch_kraken), ("hyperliquid", fetch_hyperliquid), ("binance", fetch_binance)):
        if a.only in (None, name):
            notes += fn(out)
            print("\n".join(notes[-3:]), flush=True)
    (out / "fetch_report.txt").write_text("\n".join(notes) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
