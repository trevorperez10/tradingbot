"""Data for research/insider_buying.py (rule fixed in its docstring before any price was fetched). Public data only.

    SEC_CONTACT=you@example.com python research/insider_fetch.py OUT [--only sec|shares|french|tbill|prices]

SEC asks every automated client for a contact email in the User-Agent; it is read from SEC_CONTACT at run time, sent
only to sec.gov, and never written anywhere. Requests to sec.gov stay under 5 a second (their limit is 10).
Writes into OUT (resumable):
- sec/{q}.parquet per quarter, then filings.parquet (accession, filing_date, doc_type, issuer_cik, ticker),
  owners.parquet (accession, owner_cik), trades.parquet (accession, trans_date, code, shares, price, acq)
- shares.parquet  cik, end, val   (XBRL frames dei:EntityCommonStockSharesOutstanding, quarterly instants)
- french.parquet  month, p20, p50 (NYSE ME breakpoints, $ millions)
- tbill.parquet   date, rate (DTB3)
- prices/{TICKER}.parquet  date, open, close, adjclose, volume (Yahoo chart, split-adjusted closes) and
  splits.parquet (ticker, date, ratio); missing.txt lists tickers Yahoo doesn't have.
- fetch_report.txt  counts and gaps. Prints no returns.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import time
import zipfile
from pathlib import Path

import pandas as pd
import requests

SEC_DS = "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{q}_form345.zip"
FRAMES = "https://data.sec.gov/api/xbrl/frames/dei/EntityCommonStockSharesOutstanding/shares/CY{y}Q{n}I.json"
FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/ME_Breakpoints_CSV.zip"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=DTB3"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/{t}"
P1, P2 = int(pd.Timestamp("2009-10-01").timestamp()), int(pd.Timestamp("2026-12-10").timestamp())


class Sec:
    def __init__(self):
        contact = os.environ.get("SEC_CONTACT", "").strip()
        if "@" not in contact:
            raise SystemExit("set SEC_CONTACT to a contact email (SEC requires one in the User-Agent)")
        self.s = requests.Session()
        ua = contact if " " in contact else f"tradingbot-research {contact}"     # "Name email", as SEC asks
        self.s.headers.update({"User-Agent": ua, "Accept-Encoding": "gzip, deflate"})
        self.last = 0.0

    def get(self, url: str) -> requests.Response | None:
        for i in range(6):
            wait = 0.25 - (time.time() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            try:
                r = self.s.get(url, timeout=120)
            except requests.RequestException:
                time.sleep(5 * (i + 1))
                continue
            if r.status_code == 404:
                return None
            if r.status_code == 200:
                return r
            if r.status_code in (403, 429):        # SEC's rate-limit page: back off well past its 10-minute window
                print(f"sec {r.status_code} on {url}; waiting 11 min", flush=True)
                time.sleep(660)
                continue
            time.sleep(5 * (i + 1))
        raise RuntimeError(f"failed: {url}")


def quarters():
    y, n = 2006, 3
    while (y, n) <= (2026, 4):
        yield f"{y}q{n}"
        y, n = (y + 1, 1) if n == 4 else (y, n + 1)


def read_tsv(z: zipfile.ZipFile, name: str, cols: list[str]) -> pd.DataFrame:
    match = [n for n in z.namelist() if n.upper().endswith(name)]
    with z.open(match[0]) as f:
        return pd.read_csv(f, sep="\t", usecols=lambda c: c in cols, dtype=str, quoting=3, on_bad_lines="skip")


def fetch_sec(out: Path, sec: Sec) -> list[str]:
    d = out / "sec"
    d.mkdir(parents=True, exist_ok=True)
    notes, got = [], []
    for q in quarters():
        f = d / f"{q}.parquet"
        if not f.exists():
            r = sec.get(SEC_DS.format(q=q))
            if r is None:
                notes.append(f"sec {q}: not published")
                continue
            z = zipfile.ZipFile(io.BytesIO(r.content))
            sub = read_tsv(z, "SUBMISSION.TSV", ["ACCESSION_NUMBER", "FILING_DATE", "DOCUMENT_TYPE", "ISSUERCIK", "ISSUERTRADINGSYMBOL"])
            own = read_tsv(z, "REPORTINGOWNER.TSV", ["ACCESSION_NUMBER", "RPTOWNERCIK"])
            tr = read_tsv(z, "NONDERIV_TRANS.TSV", ["ACCESSION_NUMBER", "TRANS_DATE", "TRANS_CODE", "TRANS_SHARES",
                                                    "TRANS_PRICEPERSHARE", "TRANS_ACQUIRED_DISP_CD"])
            tr = tr[tr["TRANS_CODE"].isin(["P", "S"])]
            # one file per quarter, three tables stacked with a 'table' column
            pd.concat([sub.assign(table="sub"), own.assign(table="own"), tr.assign(table="tr")], ignore_index=True).to_parquet(f)
        got.append(q)
    parts = [pd.read_parquet(d / f"{q}.parquet") for q in got]
    a = pd.concat(parts, ignore_index=True)
    sub = a[a.table == "sub"].rename(columns={"ACCESSION_NUMBER": "accession", "FILING_DATE": "filing_date", "DOCUMENT_TYPE": "doc_type",
                                              "ISSUERCIK": "issuer_cik", "ISSUERTRADINGSYMBOL": "ticker"})
    sub = sub[["accession", "filing_date", "doc_type", "issuer_cik", "ticker"]].drop_duplicates("accession")
    sub["filing_date"] = pd.to_datetime(sub["filing_date"], format="mixed", dayfirst=False, errors="coerce")
    own = a[a.table == "own"].rename(columns={"ACCESSION_NUMBER": "accession", "RPTOWNERCIK": "owner_cik"})[["accession", "owner_cik"]].drop_duplicates()
    tr = a[a.table == "tr"].rename(columns={"ACCESSION_NUMBER": "accession", "TRANS_DATE": "trans_date", "TRANS_CODE": "code",
                                            "TRANS_SHARES": "shares", "TRANS_PRICEPERSHARE": "price", "TRANS_ACQUIRED_DISP_CD": "acq"})
    tr = tr[["accession", "trans_date", "code", "shares", "price", "acq"]].copy()
    tr["trans_date"] = pd.to_datetime(tr["trans_date"], format="mixed", errors="coerce")
    tr["shares"] = pd.to_numeric(tr["shares"], errors="coerce")
    tr["price"] = pd.to_numeric(tr["price"], errors="coerce")
    sub.to_parquet(out / "filings.parquet", index=False)
    own.to_parquet(out / "owners.parquet", index=False)
    tr.to_parquet(out / "trades.parquet", index=False)
    notes.append(f"sec: {len(got)} quarters {got[0]}..{got[-1]}; {len(sub):,} filings, {len(own):,} owner rows, "
                 f"{len(tr):,} P/S rows; unparsed filing dates {int(sub.filing_date.isna().sum())}, trade dates {int(tr.trans_date.isna().sum())}")
    return notes


def fetch_shares(out: Path, sec: Sec) -> list[str]:
    rows = []
    for y in range(2009, 2027):
        for n in range(1, 5):
            r = sec.get(FRAMES.format(y=y, n=n))
            if r is None:
                continue
            for x in r.json().get("data", []):
                rows.append({"cik": str(x["cik"]), "end": x["end"], "val": x["val"]})
    s = pd.DataFrame(rows).drop_duplicates(["cik", "end"])
    s["end"] = pd.to_datetime(s["end"])
    s.to_parquet(out / "shares.parquet", index=False)
    return [f"shares: {len(s):,} rows, {s.cik.nunique():,} companies, {s.end.min().date()}..{s.end.max().date()}"]


def fetch_french(out: Path) -> list[str]:
    r = requests.get(FRENCH, timeout=120)
    r.raise_for_status()
    z = zipfile.ZipFile(io.BytesIO(r.content))
    rows = []
    for line in z.read(z.namelist()[0]).decode(errors="replace").splitlines():
        p = [x.strip() for x in line.split(",")]
        if len(p) > 12 and p[0].isdigit() and len(p[0]) == 6:
            # columns: month, count, then 5%, 10%, ..., 100% breakpoints
            rows.append({"month": pd.Timestamp(p[0][:4] + "-" + p[0][4:] + "-01"), "p20": float(p[5]), "p50": float(p[11])})
    f = pd.DataFrame(rows)
    f.to_parquet(out / "french.parquet", index=False)
    return [f"french: {len(f)} months {f.month.min().date()}..{f.month.max().date()}"]


def fetch_tbill(out: Path) -> list[str]:
    r = requests.get(FRED, timeout=60)
    d = pd.read_csv(io.StringIO(r.text))
    d.columns = ["date", "rate"]
    d["rate"] = pd.to_numeric(d["rate"], errors="coerce")
    d.to_parquet(out / "tbill.parquet", index=False)
    return [f"tbill: {d.rate.notna().sum():,} days"]


def yahoo_one(s: requests.Session, t: str) -> tuple[pd.DataFrame | None, list[dict]]:
    for i in range(5):
        try:
            r = s.get(YAHOO.format(t=t), params={"period1": P1, "period2": P2, "interval": "1d", "events": "div,split",
                                                 "includeAdjustedClose": "true"}, timeout=30)
        except requests.RequestException:
            time.sleep(3 * (i + 1))
            continue
        if r.status_code == 404:
            return None, []
        if r.status_code == 429:
            time.sleep(30 * (i + 1))
            continue
        if r.status_code != 200:
            time.sleep(3 * (i + 1))
            continue
        res = (r.json().get("chart") or {}).get("result")
        if not res or not res[0].get("timestamp"):
            return None, []
        x = res[0]
        q = x["indicators"]["quote"][0]
        adj = (x["indicators"].get("adjclose") or [{}])[0].get("adjclose")
        df = pd.DataFrame({"date": pd.to_datetime(x["timestamp"], unit="s").normalize(), "open": q["open"], "close": q["close"],
                           "adjclose": adj if adj else q["close"], "volume": q["volume"]})
        splits = [{"ticker": t, "date": pd.to_datetime(v["date"], unit="s").normalize(), "ratio": v["numerator"] / v["denominator"]}
                  for v in ((x.get("events") or {}).get("splits") or {}).values()]
        return df.dropna(subset=["close"]), splits
    raise RuntimeError(f"yahoo failed: {t}")


def fetch_prices(out: Path) -> list[str]:
    import insider_buying as ib
    tickers = sorted(set(ib.candidate_tickers(out)) | {"SPY"})
    d = out / "prices"
    d.mkdir(exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0"
    miss_f = out / "missing.txt"
    missing = set(miss_f.read_text().split()) if miss_f.exists() else set()
    spl_f = out / "splits.parquet"
    splits = pd.read_parquet(spl_f).to_dict("records") if spl_f.exists() else []
    n = 0
    for t in tickers:
        if (d / f"{t}.parquet").exists() or t in missing:
            continue
        df, sp = yahoo_one(s, t)
        if df is None:
            missing.add(t)
        else:
            df.to_parquet(d / f"{t}.parquet", index=False)
            splits += sp
        n += 1
        if n % 100 == 0:
            miss_f.write_text("\n".join(sorted(missing)))
            pd.DataFrame(splits, columns=["ticker", "date", "ratio"]).drop_duplicates().to_parquet(spl_f, index=False)
            print(f"prices: {n} fetched this run, {len(missing)} missing", flush=True)
        time.sleep(0.4)
    miss_f.write_text("\n".join(sorted(missing)))
    pd.DataFrame(splits, columns=["ticker", "date", "ratio"]).drop_duplicates().to_parquet(spl_f, index=False)
    have = len(list(d.glob("*.parquet")))
    return [f"prices: {len(tickers):,} candidate tickers, {have:,} with Yahoo data, {len(missing):,} missing"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--only", choices=("sec", "shares", "french", "tbill", "prices"))
    a = ap.parse_args(argv)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(Path(__file__).parent))
    notes = []
    sec = Sec() if a.only in (None, "sec", "shares") else None
    steps = (("sec", lambda: fetch_sec(out, sec)), ("shares", lambda: fetch_shares(out, sec)), ("french", lambda: fetch_french(out)),
             ("tbill", lambda: fetch_tbill(out)), ("prices", lambda: fetch_prices(out)))
    for name, fn in steps:
        if a.only in (None, name):
            notes += fn()
            print(notes[-1], flush=True)
    rep = out / "fetch_report.txt"
    rep.write_text((rep.read_text() if rep.exists() and a.only else "") + "\n".join(notes) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
