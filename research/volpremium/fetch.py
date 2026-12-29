"""Daily prices for the volatility-premium study (free, no key), cut at END before anything is stored or shown.

    python research/volpremium/fetch.py OUT 2025-05-30    # the paper's own sample only
    python research/volpremium/fetch.py OUT 2026-12-24    # later prices: only after study.py's rule was fixed

Yahoo: SPY, VXX, SVXY, VIXY, ^VIX3M. Cboe: VIX, VIX3M, SHORTVOL (-1x short-term VIX futures), LONGVOL (+1x)."""

from __future__ import annotations

import io
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0"}


def get(url: str, **params) -> requests.Response:
    for k in range(4):
        try:
            r = requests.get(url, params=params or None, headers=UA, timeout=40)
            r.raise_for_status()
            return r
        except requests.RequestException:
            if k == 3:
                raise
            time.sleep(1 + 2 * k)
    raise AssertionError


def yahoo(sym: str, end: str) -> pd.DataFrame:
    p2 = int((pd.Timestamp(end) + pd.Timedelta(days=1) - pd.Timestamp(0)).total_seconds())
    j = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}", period1=0, period2=p2, interval="1d",
            events="div,split").json()["chart"]["result"][0]
    q = j["indicators"]["quote"][0]
    day = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
    f = pd.DataFrame({"open": q["open"], "close": q["close"], "adj": j["indicators"]["adjclose"][0]["adjclose"]}, index=day)
    f = f[~f.index.duplicated(keep="last")]
    return f[f.index <= end]


def cboe(name: str, end: str) -> pd.DataFrame:
    f = pd.read_csv(io.StringIO(get(f"https://cdn.cboe.com/api/global/us_indices/daily_prices/{name}_History.csv").text))
    f.index = pd.to_datetime(f.pop("DATE"))
    f = pd.DataFrame({"close": f["CLOSE"] if "CLOSE" in f else f.iloc[:, 0]})
    return f[f.index <= end]


def main() -> None:
    out, end = Path(sys.argv[1]), sys.argv[2]
    out.mkdir(parents=True, exist_ok=True)
    jobs = {k: (yahoo, s) for k, s in {"SPY": "SPY", "VXX": "VXX", "SVXY": "SVXY", "VIXY": "VIXY", "Y3M": "^VIX3M"}.items()}
    jobs |= {k: (cboe, k) for k in ("VIX", "VIX3M", "SHORTVOL", "LONGVOL")}
    with ThreadPoolExecutor(5) as ex:
        for k, j in {k: ex.submit(fn, s, end) for k, (fn, s) in jobs.items()}.items():
            f = j.result()
            f.to_csv(out / f"{k}_{end}.csv")
            print(k, len(f), f.index[0].date(), f.index[-1].date(), "missing", int(f.close.isna().sum()))


if __name__ == "__main__":
    main()
