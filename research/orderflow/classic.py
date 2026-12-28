"""The equity-market yardsticks on our data. Descriptive.

    arch -x86_64 .venv/bin/python research/orderflow/classic.py OUT

1. Contemporaneous R2 of the 60s mid change on the same 60s of order-flow imbalance (Cont, Kukanov and Stoikov 2014 find ~65% in
   10s windows on US stocks) and of signed trade share, next to the R2 of the NEXT 60s on the same flow.
2. Price impact (Kyle's lambda): cents per best-level-depth of signed OFI, by sport.
3. Trade-sign autocorrelation at lags 1, 5, 20 (Kalshi tapes, median over markets with 200+ trades)."""

import sys
from pathlib import Path

import numpy as np
import pandas as pd

out = Path(sys.argv[1])
L = []


def say(s):
    print(s)
    L.append(s)


r2 = lambda x, y: 100 * np.corrcoef(x, y)[0, 1] ** 2
for v in ("us", "kalshi"):
    d = pd.read_parquet(out / f"table_{v}.parquet", columns=["grp", "t", "start_ts", "ret60", "y60", "ofi60", "tfi60", "qb", "qa"]).dropna()
    d = d[(d["t"] >= d["start_ts"]) & (np.round(d["t"] - d["start_ts"]) % 60 == 0)]       # non-overlapping minutes in play
    say(f"\n{v}: R2 in % (same minute: OFI, trades; next minute: OFI, trades); impact in cents per unit of OFI / best depth")
    for g, x in [("all", d)] + list(d.groupby(d["grp"].astype(str))):
        lam = 100 * np.polyfit(x["ofi60"], x["ret60"], 1)[0]
        say(f"  {g:9}{len(x):8,}  {r2(x['ofi60'], x['ret60']):6.2f}{r2(x['tfi60'], x['ret60']):7.2f}  |{r2(x['ofi60'], x['y60']):7.3f}{r2(x['tfi60'], x['y60']):7.3f}  | {lam:+.3f}")
A = []
for f in (out / "tape").glob("*.parquet"):
    s = pd.read_parquet(f, columns=["sign"])["sign"].to_numpy(float)
    if len(s) >= 200 and s.std() > 0:
        A.append([np.corrcoef(s[k:], s[:-k])[0, 1] for k in (1, 5, 20)])
say(f"\nTrade-sign autocorrelation, Kalshi, {len(A)} markets: lag 1 / 5 / 20 median " + " / ".join(f"{x:+.2f}" for x in np.nanmedian(A, 0)))
(out / "report_classic.txt").write_text("\n".join(L) + "\n")
