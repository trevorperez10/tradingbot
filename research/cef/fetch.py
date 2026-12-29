"""Daily share price, NAV and distributions of the funds in funds.csv, cut at END before anything is stored.

    python research/cef/fetch.py OUT 2011-12-30     # study years
    python research/cef/fetch.py OUT 2026-12-24     # test years: only after study.py's rule was fixed

Writes OUT/daily_END.parquet: t, day, px (close, split-adjusted), nav (as reported), div (per share, on the ex-date), vol; and
OUT/splits.csv: every split of these funds to date. Yahoo adjusts old share prices for every later split but not old NAVs, so even the
study years need the later split dates and ratios (never later prices) to put both on one scale."""

from __future__ import annotations

import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0"}


def chart(sym: str, end: str) -> dict | None:
    p2 = int((pd.Timestamp(end) + pd.Timedelta(days=1) - pd.Timestamp(0)).total_seconds())
    for k in range(5):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}",
                             params={"period1": 0, "period2": p2, "interval": "1d", "events": "div,split"}, headers=UA, timeout=40)
            if r.status_code in (400, 404):
                return None
            if r.status_code == 200:
                return r.json()["chart"]["result"][0]
        except requests.RequestException:
            pass
        time.sleep(2 + 3 * k)
    raise RuntimeError(sym)


def day(ts) -> pd.DatetimeIndex:
    return pd.to_datetime(list(ts), unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()


def series(j: dict, key: str) -> pd.Series:
    s = pd.Series(j["indicators"]["quote"][0].get(key), index=day(j.get("timestamp", [])), dtype=float)
    return s[~s.index.duplicated(keep="last")]


def splits(t: str) -> list[dict]:
    """Date and ratio of every split; the prices in the same answer are dropped unread."""
    j = chart(t, str(pd.Timestamp.now().date())) or {}
    return [{"t": t, "day": day([x["date"]])[0], "mult": x["denominator"] / x["numerator"]}
            for x in j.get("events", {}).get("splits", {}).values()]


def fund(t: str, end: str) -> pd.DataFrame | None:
    a, b = chart(t, end), chart(f"X{t}X", end)
    if not a or not b or not a.get("timestamp") or not b.get("timestamp"):
        return None
    f = pd.DataFrame({"px": series(a, "close"), "vol": series(a, "volume")})
    f["nav"] = series(b, "close")
    d = list(a.get("events", {}).get("dividends", {}).values())
    f["div"] = pd.Series([x["amount"] for x in d], index=day([x["date"] for x in d]), dtype=float).groupby(level=0).sum() if d else 0.0
    f["div"] = f["div"].fillna(0.0)
    f = f[f.index <= end]
    return f.assign(t=t).rename_axis("day").reset_index()


def main() -> None:
    o, end = Path(sys.argv[1]), sys.argv[2]
    ts = pd.read_csv(o / "funds.csv", keep_default_na=False)
    ts = ts[ts.nav_first <= end].t.tolist()
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda t: fund(t, end), ts))
        sp = [x for l in ex.map(splits, ts) for x in l]
    pd.DataFrame(sp, columns=["t", "day", "mult"]).to_csv(o / "splits.csv", index=False)
    d = pd.concat([g for g in got if g is not None])
    d.to_parquet(o / f"daily_{end}.parquet", index=False)
    print(len(ts), "funds,", d.t.nunique(), "with data,", len(d), "rows", d.day.min().date(), d.day.max().date())


if __name__ == "__main__":
    main()
