"""Daily prices for the rebalancing study (free, no key): Yahoo chart v8 SPY, IEF, ^SP500TR; FRED DGS10.

    python research/rebalance/data.py OUT 2023-03-17     # the paper's own sample only
    python research/rebalance/data.py OUT 2026-12-24     # later prices: only after study.py's rule was fixed
"""

from __future__ import annotations

import io
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

SYMS = {"SPY": "SPY", "IEF": "IEF", "SPTR": "^SP500TR"}


def yahoo(sym: str, end: str) -> pd.DataFrame:
    p2 = int((pd.Timestamp(end) + pd.Timedelta(days=1) - pd.Timestamp(0)).total_seconds())
    r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}", timeout=40,
                     params={"period1": 0, "period2": p2, "interval": "1d", "events": "div,split"},
                     headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    j = r.json()["chart"]["result"][0]
    q = j["indicators"]["quote"][0]
    day = pd.to_datetime(j["timestamp"], unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
    f = pd.DataFrame({"open": q["open"], "close": q["close"], "adj": j["indicators"]["adjclose"][0]["adjclose"]}, index=day)
    f = f[~f.index.duplicated(keep="last")]
    return f[f.index <= end]


def fred(sid: str, end: str) -> pd.Series:
    r = requests.get("https://fred.stlouisfed.org/graph/fredgraph.csv", params={"id": sid, "coed": end}, timeout=60)
    r.raise_for_status()
    f = pd.read_csv(io.StringIO(r.text), na_values=".")
    return pd.Series(f.iloc[:, 1].to_numpy(float), index=pd.to_datetime(f.iloc[:, 0]))


def main() -> None:
    out, end = Path(sys.argv[1]), sys.argv[2]
    out.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        jobs = {k: ex.submit(yahoo, s, end) for k, s in SYMS.items()}
        y = ex.submit(fred, "DGS10", end)
        for k, j in jobs.items():
            f = j.result()
            f.to_csv(out / f"{k}_{end}.csv")
            print(k, len(f), f.index[0].date(), f.index[-1].date(), "missing closes", int(f.close.isna().sum()))
        s = y.result()
        s.to_csv(out / f"DGS10_{end}.csv")
        print("DGS10", len(s), s.index[0].date(), s.index[-1].date())


if __name__ == "__main__":
    main()
