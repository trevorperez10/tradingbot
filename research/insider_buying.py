"""Insider buying (Cohen, Malloy & Pomorski 2012, "Decoding Inside Information", NBER w16454): do open-market purchases
by "opportunistic" insiders still predict returns in 2010-2026, net of costs, entered only after the Form 4 was public?
Research only: reads files on disk, no keys, no orders, no broker account.

    SEC_CONTACT=you@example.com python research/insider_fetch.py OUT   # SEC data sets, XBRL shares, NYSE breakpoints, prices
    python research/insider_buying.py run OUT                           # the fixed reading below -> OUT/report.txt

RULE (fixed Dec 10 2026, before any stock price was downloaded. Seen before fixing: that Yahoo has no history for
delisted companies and hands reused tickers to the new company (probe of ~15 tickers, no returns computed), the
published CMP result (82 bp a month value-weighted, 1986-2007) and the design E1 in
reports/Small quant trading opportunities.md. The user chose this free, survivors-only version on Dec 10 2026 knowing
it can't give a verdict. Don't change this text after looking at results: a deliberate change goes in experiments.toml
`changes` with a new fingerprint.)

STATUS: DESCRIPTIVE, NEVER PASS / FAIL. Prices come from Yahoo's chart API, which has no delisted companies, so every
stock in the sample is a survivor (still listed under the same ticker in Dec 2026). Returns against SPY are biased
upward by construction. The opportunistic minus routine spread compares two groups of survivors and shares most of the
bias, so it is the main reading. The only decision this informs is whether survivorship-free data is worth buying
(the user's call).

- Filings: SEC Insider Transactions Data Sets, 2006q3 to the latest quarter published. Form 4 only (DOCUMENT_TYPE
  "4", amendments excluded). Trades: non-derivative rows with TRANS_CODE P (open-market purchase) or S (open-market
  sale), shares > 0. Insider = RPTOWNERCIK.
- Classifier (CMP, applied per calendar year Y using only trade dates in Y-3, Y-2, Y-1, any issuer, P or S): an
  insider is classified only if they traded in each of those three years. Routine: some calendar month has a trade in
  all three years. Opportunistic: classified and not routine. Unclassified insiders are dropped. First year 2010.
- Events: a Form 4 filed in 2010-01-01 .. 2026-11-30 with at least one P row by a classified insider. A filing
  counts for the opportunistic class if an opportunistic owner on it has a P row, and for the routine class likewise
  (it can count for both). Event date = FILING_DATE.
- Ticker and identity: ISSUERTRADINGSYMBOL on that filing (upper case, "." -> "-"). An issuer-ticker pair is kept
  only if Yahoo's split-unadjusted close on the purchase date (or the nearest earlier session within 5 days) agrees
  with the filing's share-weighted P price within 15% on at least 60% of that issuer's P filings with a price, and
  the median ratio is within [0.85, 1.15]. This drops tickers now used by another company. Pairs with no Yahoo data
  or failing the check are excluded and counted.
- Entry: the open of the first session after FILING_DATE (EDGAR dates a filing accepted after 17:30 ET as the next
  business day, so this is always after the filing was public). Exit: the close of the 21st session (entry day = 1).
  One position per issuer and class: an event opens a position only when that class holds none in that issuer.
- Filters at entry, using only data before the entry session: split-unadjusted close of the previous session >= $5;
  market cap = that close x the latest dei:EntityCommonStockSharesOutstanding (XBRL frames) with period end between
  400 and 14 days before entry, >= the NYSE 20th percentile (Kenneth French ME breakpoints, latest month end before
  entry). No shares figure -> excluded and counted. "Small" = below the NYSE median.
- Return: entry day open -> close (split-unadjusted), then adjusted-close ratios to the exit close (dividends
  included). Costs one way: 20 bp at or above the NYSE median, 50 bp small, on entry and on exit. A 2x-cost run is
  reported beside it.
- Portfolio, per class: each session, the equal-weight mean return of the live positions. Monthly value = sum over
  the month's sessions of (portfolio - SPY total return) on sessions with at least one live position (0 otherwise).
  Spread = opportunistic - routine, summed over sessions where both hold positions.
- Periods: train = events filed 2010-01 .. 2017-12, test = 2018-01 .. 2026-11 (positions are assigned to the month
  of each session they are live). Statistics: mean monthly value, SE and t with one observation per calendar month;
  test halves split at the median test month.
- Reading, fixed now (a description, not a PASS): "consistent with the CMP effect surviving among survivors" if the
  test spread is positive with t >= 2, positive in both test halves, and still positive at 2x cost; "no sign" if the
  test spread's t < 1 or either half is negative; otherwise "inconclusive". Excess over SPY is printed but never read
  as evidence (survivorship).
- Reported alongside: coverage by year (P filings by classified insiders; with a ticker; found on Yahoo; passing the
  identity check; passing the filters), by size group, each class's level vs SPY, and the number of positions.
END RULE
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

FIRST_YEAR = 2010
EVENT_END = "2026-11-30"
TRAIN_END = "2017-12-31"
HOLD = 21
MIN_PRICE = 5.0
COST_BIG, COST_SMALL = 0.0020, 0.0050
ID_TOL, ID_SHARE = 0.15, 0.60
SHARES_MIN_AGE, SHARES_MAX_AGE = 14, 400
READ_T = 2.0


# ---------------------------------------------------------------------------------------------------------------------
# Implementation notes (not part of the rule): tickers are normalised as in the rule; the routine / opportunistic year
# of an event is its filing year; an event without 21 sessions of data after entry (or a stock row on its entry and
# exit sessions) is skipped and counted.

def norm_ticker(t) -> str | None:
    if not isinstance(t, str):
        return None
    t = t.strip().upper().strip("()\"'*[] ")
    for sep in (",", ";", " "):                        # several tickers listed: the first
        t = t.split(sep)[0]
    t = t.strip("()\"'*[] ").replace(".", "-").replace("/", "-")
    return t if t and t not in ("NONE", "N/A", "NA") and len(t) <= 8 and t.replace("-", "").isalnum() else None


def load(out: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    f = pd.read_parquet(out / "filings.parquet")
    o = pd.read_parquet(out / "owners.parquet")
    t = pd.read_parquet(out / "trades.parquet")
    f = f[f["doc_type"].astype(str).str.strip() == "4"].copy()
    f["issuer_cik"] = f["issuer_cik"].astype(str).str.lstrip("0")
    f["ticker"] = f["ticker"].map(norm_ticker)
    o["owner_cik"] = o["owner_cik"].astype(str).str.lstrip("0")
    t = t[(t["shares"] > 0) & t["trans_date"].between("2000-01-01", "2026-12-31")]
    return f, o, t


def purchase_filings(f: pd.DataFrame, t: pd.DataFrame) -> pd.DataFrame:
    """One row per Form 4 with at least one P row: share-weighted P price, first P trade date."""
    p = t[(t["code"] == "P")]
    p = p.assign(px_sh=p["price"].where(p["price"] > 0) * p["shares"], sh_px=p["shares"].where(p["price"] > 0))
    g = p.groupby("accession").agg(trans_date=("trans_date", "min"), px_sh=("px_sh", "sum"), sh_px=("sh_px", "sum"))
    g["price"] = g["px_sh"] / g["sh_px"]
    return f.merge(g[["trans_date", "price"]], left_on="accession", right_index=True)


def classified_events(f: pd.DataFrame, o: pd.DataFrame, t: pd.DataFrame, pf: pd.DataFrame) -> pd.DataFrame:
    """P filings in the event window, one row per (filing, class) of a classified owner with a P row on it."""
    ev = pf[pf["filing_date"].between(f"{FIRST_YEAR}-01-01", EVENT_END)]
    p_owner = t[t["code"] == "P"][["accession"]].drop_duplicates().merge(o, on="accession")
    ev_o = ev[["accession", "filing_date"]].merge(p_owner, on="accession").assign(year=lambda d: d["filing_date"].dt.year)
    ev_o = ev_o.merge(classify(o, t), on=["owner_cik", "year"])
    return ev_o[["accession", "cls"]].drop_duplicates().merge(ev, on="accession")


def candidate_tickers(out: Path) -> list[str]:
    f, o, t = load(out)
    return sorted(classified_events(f, o, t, purchase_filings(f, t))["ticker"].dropna().unique())


def classify(o: pd.DataFrame, t: pd.DataFrame) -> pd.DataFrame:
    """CMP classes per (owner_cik, year) for years FIRST_YEAR..2026, from P and S trade dates in the 3 prior years.
    Each trade year y counts toward Y = y+1..y+3; classified when all three prior years are present, routine when one
    calendar month is present in all three."""
    x = t[["accession", "trans_date"]].merge(o, on="accession")
    x = pd.DataFrame({"owner_cik": x["owner_cik"].values, "y": x["trans_date"].dt.year.values, "m": x["trans_date"].dt.month.values}).drop_duplicates()
    spread = lambda d: pd.concat([d.assign(Y=d["y"] + k) for k in (1, 2, 3)], ignore_index=True)
    oy = spread(x[["owner_cik", "y"]].drop_duplicates())
    n_years = oy.groupby(["owner_cik", "Y"])["y"].nunique()
    classified = n_years[n_years == 3].reset_index()[["owner_cik", "Y"]]
    om = spread(x)
    n_month = om.groupby(["owner_cik", "Y", "m"])["y"].nunique()
    routine = n_month[n_month == 3].reset_index()[["owner_cik", "Y"]].drop_duplicates().assign(r=True)
    c = classified.merge(routine, on=["owner_cik", "Y"], how="left")
    c = c[c["Y"].between(FIRST_YEAR, 2026)]
    return pd.DataFrame({"owner_cik": c["owner_cik"].values, "year": c["Y"].values,
                         "cls": np.where(c["r"].fillna(False).astype(bool), "routine", "opportunistic")})


def raw_prices(out: Path, ticker: str, splits: pd.DataFrame) -> pd.DataFrame | None:
    p = out / "prices" / f"{ticker}.parquet"
    if not p.exists():
        return None
    d = pd.read_parquet(p).dropna(subset=["open", "close"]).sort_values("date").drop_duplicates("date")
    s = splits[splits["ticker"] == ticker]
    factor = np.ones(len(d))
    for sd, r in zip(s["date"], s["ratio"]):
        factor = factor * np.where(d["date"].values < np.datetime64(sd), r, 1.0)
    return d.assign(raw_open=d["open"] * factor, raw_close=d["close"] * factor).reset_index(drop=True)


def identity_ok(px: pd.DataFrame, fl: pd.DataFrame) -> tuple[bool, float, float]:
    """Rule's ticker identity check over one issuer-ticker pair's P filings with a price."""
    fl = fl.dropna(subset=["price", "trans_date"])
    fl = fl[fl["price"] > 0]
    if fl.empty:
        return False, math.nan, math.nan
    idx = np.searchsorted(px["date"].values, fl["trans_date"].values.astype("datetime64[ns]"), side="right") - 1
    ok_idx = idx >= 0
    gap = np.full(len(fl), np.inf)
    gap[ok_idx] = (fl["trans_date"].values[ok_idx] - px["date"].values[idx[ok_idx]]) / np.timedelta64(1, "D")
    use = ok_idx & (gap <= 5)
    if not use.any():
        return False, math.nan, 0.0
    ratio = np.full(len(fl), np.nan)
    ratio[use] = px["raw_close"].values[idx[use]] / fl["price"].values[use]
    within = np.abs(ratio - 1) <= ID_TOL
    share = float(np.nansum(within) / len(fl))
    med = float(np.nanmedian(ratio))
    return (share >= ID_SHARE and 1 - ID_TOL <= med <= 1 + ID_TOL), med, share


def build_positions(out: Path, cost_mult: float = 1.0, verbose: bool = True) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Positions (one row each) and daily returns (position x session), plus coverage counts by year."""
    f, o, t = load(out)
    pf = purchase_filings(f, t)
    spy = pd.read_parquet(out / "prices" / "SPY.parquet").sort_values("date").reset_index(drop=True)
    sessions = spy["date"].values
    splits = pd.read_parquet(out / "splits.parquet") if (out / "splits.parquet").exists() else pd.DataFrame(columns=["ticker", "date", "ratio"])
    splits["date"] = pd.to_datetime(splits["date"])
    shares = pd.read_parquet(out / "shares.parquet")
    shares["cik"] = shares["cik"].astype(str).str.lstrip("0")
    shares = shares.sort_values("end")
    sh_by = {c: g for c, g in shares.groupby("cik")}
    french = pd.read_parquet(out / "french.parquet").set_index("month")

    ev_c = classified_events(f, o, t, pf)
    cov = pd.DataFrame({"year": ev_c["filing_date"].dt.year, "cls": ev_c["cls"], "has_ticker": ev_c["ticker"].notna()})

    pos_rows, day_rows, status = [], [], []
    ident = {}
    for (cik, tk), g in ev_c.groupby(["issuer_cik", "ticker"]):
        px = raw_prices(out, tk, splits)
        if px is None:
            status += [(i, "no_yahoo") for i in g.index]
            continue
        if (cik, tk) not in ident:
            ident[(cik, tk)] = identity_ok(px, pf[(pf["issuer_cik"] == cik) & (pf["ticker"] == tk)])
        if not ident[(cik, tk)][0]:
            status += [(i, "identity") for i in g.index]
            continue
        pdates = px["date"].values
        for c, gc in g.sort_values("filing_date").groupby("cls"):
            live_until = np.datetime64("1900-01-01")
            for i, r in gc.iterrows():
                k = np.searchsorted(sessions, np.datetime64(r["filing_date"]), side="right")     # first session after filing date
                if k + HOLD - 1 >= len(sessions):
                    status.append((i, "no_window"))
                    continue
                entry, exit_ = sessions[k], sessions[k + HOLD - 1]
                if entry <= live_until:
                    status.append((i, "already_held"))
                    continue
                a = np.searchsorted(pdates, entry)
                b = np.searchsorted(pdates, exit_)
                if a >= len(pdates) or pdates[a] != entry or b >= len(pdates) or pdates[b] != exit_ or a == 0:
                    status.append((i, "no_rows"))
                    continue
                prev_close = px["raw_close"].iat[a - 1]
                if not prev_close >= MIN_PRICE:
                    status.append((i, "price"))
                    continue
                sh = sh_by.get(cik)
                ent = pd.Timestamp(entry)
                if sh is None:
                    status.append((i, "no_shares"))
                    continue
                s = sh[(sh["end"] <= ent - pd.Timedelta(days=SHARES_MIN_AGE)) & (sh["end"] >= ent - pd.Timedelta(days=SHARES_MAX_AGE))]
                if s.empty:
                    status.append((i, "no_shares"))
                    continue
                mcap = prev_close * float(s["val"].iat[-1]) / 1e6
                bm = (ent.to_period("M") - 1).to_timestamp()
                if bm not in french.index:
                    status.append((i, "no_breakpoint"))
                    continue
                p20, p50 = french.loc[bm, "p20"], french.loc[bm, "p50"]
                if mcap < p20:
                    status.append((i, "microcap"))
                    continue
                small = mcap < p50
                cost = (COST_SMALL if small else COST_BIG) * cost_mult
                seg = px.iloc[a:b + 1]
                rets = np.empty(len(seg))
                rets[0] = seg["close"].iat[0] / seg["open"].iat[0] - 1
                rets[1:] = seg["adjclose"].values[1:] / seg["adjclose"].values[:-1] - 1
                rets[0] -= cost
                rets[-1] -= cost
                pid = len(pos_rows)
                pos_rows.append({"pid": pid, "cls": c, "issuer_cik": cik, "ticker": tk, "filing_date": r["filing_date"],
                                 "entry": ent, "exit": pd.Timestamp(exit_), "small": small, "mcap_m": mcap,
                                 "ret": float(np.prod(1 + rets) - 1)})
                day_rows.append(pd.DataFrame({"pid": pid, "date": seg["date"].values, "ret": rets}))
                status.append((i, "position"))
                live_until = exit_
    st = pd.DataFrame(status, columns=["i", "status"]).set_index("i")["status"]
    cov["status"] = st.reindex(cov.index).fillna("no_ticker").values
    pos = pd.DataFrame(pos_rows)
    days = pd.concat(day_rows, ignore_index=True).merge(pos[["pid", "cls", "filing_date", "small"]], on="pid") if day_rows else pd.DataFrame()
    spy_r = spy.assign(spy=spy["adjclose"].pct_change())[["date", "spy"]]
    if len(days):
        days = days.merge(spy_r, on="date", how="left")
    return pos, days, {"coverage": cov, "ident": ident}


def monthly(days: pd.DataFrame, sel=None) -> pd.DataFrame:
    """Monthly sums of (class portfolio - SPY) and of the opportunistic - routine spread, per the rule."""
    d = days if sel is None else days[sel]
    port = d.groupby(["date", "cls"])["ret"].mean().unstack("cls")
    spy = d.groupby("date")["spy"].first()
    ex = port.sub(spy, axis=0)
    out = pd.DataFrame(index=port.index)
    for c in ("opportunistic", "routine"):
        out[c] = ex[c] if c in ex else np.nan
    out["spread"] = (port["opportunistic"] - port["routine"]) if {"opportunistic", "routine"} <= set(port.columns) else np.nan
    m = out.groupby(out.index.to_period("M")).sum(min_count=1)
    return m


def tstat(x: pd.Series) -> dict:
    x = x.fillna(0.0)
    n = len(x)
    if n < 2:
        return {"n": n, "mean": math.nan, "se": math.nan, "t": math.nan}
    se = float(x.std(ddof=1) / math.sqrt(n))
    return {"n": n, "mean": float(x.mean()), "se": se, "t": float(x.mean() / se) if se else math.nan}


def full_months(m: pd.DataFrame, start: str, end: str) -> pd.DataFrame:
    idx = pd.period_range(start, end, freq="M")
    return m.reindex(idx).fillna(0.0)


def reading(test: pd.DataFrame, test2x: pd.DataFrame) -> tuple[str, dict]:
    s = tstat(test["spread"])
    mid = test.index[len(test) // 2]
    h1, h2 = tstat(test.loc[:mid - 1, "spread"]), tstat(test.loc[mid:, "spread"])
    s2 = tstat(test2x["spread"])
    if s["t"] >= READ_T and h1["mean"] > 0 and h2["mean"] > 0 and s2["mean"] > 0:
        r = "consistent with the CMP effect surviving among survivors"
    elif not (s["t"] >= 1) or h1["mean"] < 0 or h2["mean"] < 0:
        r = "no sign"
    else:
        r = "inconclusive"
    return r, {"spread": s, "half1": h1, "half2": h2, "spread_2x": s2, "split_month": str(mid)}


def run(out: Path) -> str:
    pos, days, info = build_positions(out)
    _, days2, _ = build_positions(out, cost_mult=2.0)
    last = days["date"].max().to_period("M")
    tr_sel = lambda d: d["filing_date"] <= TRAIN_END
    m_tr = full_months(monthly(days, tr_sel(days)), f"{FIRST_YEAR}-01", "2018-03")
    m_te = full_months(monthly(days, ~tr_sel(days)), "2018-01", str(last))
    m_te2 = full_months(monthly(days2, ~tr_sel(days2)), "2018-01", str(last))
    m_tr2 = full_months(monthly(days2, tr_sel(days2)), f"{FIRST_YEAR}-01", "2018-03")
    verdict, det = reading(m_te, m_te2)
    L = []
    pct = lambda x: f"{x * 100:+.2f}%" if x == x else "n/a"
    L.append("INSIDER BUYING (CMP 2012), SURVIVORS ONLY: DESCRIPTIVE, NOT A PASS / FAIL")
    L.append("Every stock is still listed under the same ticker in Dec 2026 (Yahoo has no delisted companies): levels vs SPY are biased up.")
    L.append("")
    L.append(f"Reading (fixed in the rule): {verdict}")
    s = det["spread"]
    L.append(f"  test spread opportunistic - routine, net: {pct(s['mean'])} a month +/- {s['se'] * 100:.2f} (t {s['t']:.2f}, {s['n']} months)")
    L.append(f"  halves (split {det['split_month']}): {pct(det['half1']['mean'])} (t {det['half1']['t']:.2f}) / {pct(det['half2']['mean'])} (t {det['half2']['t']:.2f})")
    L.append(f"  at 2x cost: {pct(det['spread_2x']['mean'])} (t {det['spread_2x']['t']:.2f})")
    L.append("")
    L.append("Monthly sums, net of costs (mean +/- SE, t, months)")
    L.append(f"{'series':42} {'train 2010-17':>28} {'test 2018-26':>28}")
    for name, col, a, b in (("opportunistic - SPY (biased up)", "opportunistic", m_tr, m_te), ("routine - SPY (biased up)", "routine", m_tr, m_te),
                            ("spread opp - routine", "spread", m_tr, m_te), ("spread at 2x cost", "spread", m_tr2, m_te2),
                            ("opportunistic - SPY at 2x cost", "opportunistic", m_tr2, m_te2)):
        x, y = tstat(a[col]), tstat(b[col])
        L.append(f"{name:42} {pct(x['mean']):>9} +/- {x['se'] * 100:5.2f} t {x['t']:5.2f}   {pct(y['mean']):>9} +/- {y['se'] * 100:5.2f} t {y['t']:5.2f}")
    L.append("")
    L.append("By size (test; descriptive)")
    for small, lab in ((False, "NYSE median and up"), (True, "small (20th-50th pct)")):
        sel = (~tr_sel(days)) & (days["small"] == small)
        mm = full_months(monthly(days, sel), "2018-01", str(last))
        L.append(f"  {lab:24} spread {pct(tstat(mm['spread'])['mean'])} (t {tstat(mm['spread'])['t']:.2f}), "
                 f"opportunistic - SPY {pct(tstat(mm['opportunistic'])['mean'])} (t {tstat(mm['opportunistic'])['t']:.2f})")
    L.append("")
    L.append("Positions (21-session returns, net)")
    for c, g in pos.groupby("cls"):
        for per, gg in (("train", g[g["filing_date"] <= TRAIN_END]), ("test", g[g["filing_date"] > TRAIN_END])):
            L.append(f"  {c:14} {per:5} {len(gg):6,} positions, {gg['issuer_cik'].nunique():5,} issuers, mean {pct(gg['ret'].mean())}, "
                     f"median {pct(gg['ret'].median())}, small {gg['small'].mean() * 100:.0f}%")
    L.append("")
    L.append("Coverage: P filings by classified insiders, by year and what happened to them (a filing counted once per class)")
    cov = info["coverage"]
    tab = cov.groupby(["year", "status"]).size().unstack(fill_value=0)
    L.append(tab.to_string())
    idf = pd.DataFrame([(k[1], *v) for k, v in info["ident"].items()], columns=["ticker", "ok", "median_ratio", "share"])
    L.append(f"\nidentity check: {len(idf):,} issuer-ticker pairs with Yahoo data, {int(idf['ok'].sum()):,} kept, "
             f"{int((~idf['ok']).sum()):,} dropped (median ratio of dropped: {idf.loc[~idf['ok'], 'median_ratio'].median():.2f})")
    txt = "\n".join(L) + "\n"
    (out / "report.txt").write_text(txt)
    pos.to_parquet(out / "positions.parquet", index=False)
    return txt


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("run",))
    ap.add_argument("out")
    a = ap.parse_args(argv)
    print(run(Path(a.out)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
