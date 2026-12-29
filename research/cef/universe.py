"""Closed-end funds listed in the US today whose daily net asset value (NAV) Yahoo carries (symbol X<ticker>X).

    python research/cef/universe.py OUT

Candidates: every non-ETF listing whose name looks like a fund (Nasdaq Trader symbol files). Keeps a fund only if the NAV symbol
exists. Prints and stores names and first dates only, no prices. Funds that merged or liquidated are missing: Yahoo drops both
symbols, so this list is survivors only."""

from __future__ import annotations

import io
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

UA = {"User-Agent": "Mozilla/5.0"}
LIKE = re.compile(r"fund|trust|income|municipal|muni |opportunit|shares of beneficial|closed", re.I)
NOT = re.compile(r"warrant|preferred|\bunits?\b|\brights?\b|notes|depositary|acquisition|cumulative|bitcoin|ether", re.I)


def listed() -> pd.DataFrame:
    out = []
    for f, sym in (("otherlisted", "ACT Symbol"), ("nasdaqlisted", "Symbol")):
        t = requests.get(f"https://www.nasdaqtrader.com/dynamic/SymDir/{f}.txt", headers=UA, timeout=40).text
        d = pd.read_csv(io.StringIO(t), sep="|", keep_default_na=False)
        out.append(pd.DataFrame({"t": d[sym], "name": d["Security Name"], "etf": d["ETF"], "test": d["Test Issue"]}))
    d = pd.concat(out)
    d = d[(d.etf != "Y") & (d.test == "N") & d.t.str.fullmatch(r"[A-Z]{1,5}") & d.name.str.contains(LIKE) & ~d.name.str.contains(NOT)]
    return d.drop_duplicates("t").reset_index(drop=True)


def first(sym: str) -> tuple[str | None, str]:
    """(first trade date, instrument type) from the header of a one-day chart; no prices are read."""
    for _ in range(3):
        try:
            r = requests.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}", params={"range": "1d", "interval": "1d"}, headers=UA, timeout=20)
        except requests.RequestException:
            continue
        if r.status_code in (400, 404):
            return None, "none"
        if r.status_code == 200:
            m = r.json()["chart"]["result"][0]["meta"]
            s = m.get("firstTradeDate")
            return (str(pd.Timestamp(s, unit="s").date()) if s is not None else None), m.get("instrumentType", "")
    return None, "error"


def main() -> None:
    o = Path(sys.argv[1])
    d = listed()
    with ThreadPoolExecutor(8) as ex:
        nav = list(ex.map(lambda t: first(f"X{t}X"), d.t))
    d["nav_first"], d["nav_type"] = [n[0] for n in nav], [n[1] for n in nav]
    d.to_csv(o / "candidates.csv", index=False)
    k = d[d.nav_first.notna()]
    k.to_csv(o / "funds.csv", index=False)
    print(len(d), "candidates;", len(k), "with a NAV series; errors", int((d.nav_type == "error").sum()), d.nav_type.value_counts().to_dict())
    print("NAV starts by year", pd.to_datetime(k.nav_first).dt.year.value_counts().sort_index().to_dict())


if __name__ == "__main__":
    main()
