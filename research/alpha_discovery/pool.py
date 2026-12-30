"""Dollars a day that takers hand to resting orders on Polymarket US, by who is on each side, and how soon a quote is beaten. All recorded days.

    arch -x86_64 .venv/bin/python research/alpha_discovery/pool.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import A, cl, load  # noqa: E402

for kind in ("esports", "sports"):
    d = pd.concat([load(kind, p) for p in ("dev", "hold")], ignore_index=True)
    days = (d["t"].max() - d["t"].min()) / 86400
    d["mk"], d["tk"] = np.where(d["mc"] == "pro", "pro maker", "retail maker"), np.where(d["tc"] == "pro", "pro taker", "retail taker")
    print(f"\n{kind}: {days:.1f} days, {d['qty'].sum() / days:,.0f} contracts a day")
    for k, x in d.groupby(["tk", "mk"]):
        a, s, _ = cl(100 * x["qty"] * (x["u300"] - x["px"]), x["qty"], x["ev"])
        r, sr, _ = cl(100 * x["qty"] * (x["payout"] - x["px"]), x["qty"], x["ev"])
        print(f"  {k[0]:13} {k[1]:13} {x['qty'].sum() / d['qty'].sum():5.1%} of contracts; maker keeps {a:+.2f}c (t {a / s:+.1f}) at 5 min = ${x['qty'].sum() * a / 100 / days:9,.0f} a day; result {r:+.2f}c (t {r / sr:+.1f})")
    if kind == "sports":
        g = d[d["tk"] == "retail taker"].groupby("grp", observed=True).apply(lambda x: (x["qty"] * (x["u300"] - x["px"])).sum() / days, include_groups=False)
        print("  retail takers' cost a day by sport:", g.round(0).to_dict())
# how long does a better price last alone? time until another order matches or beats a new best bid
r = []
fs = sorted((A / "bbo").glob("*.parquet"))
for f in np.random.default_rng(3).choice(fs, 400, replace=False):
    b = pd.read_parquet(f, columns=["t", "bid", "ask", "bq", "open"])
    if len(b) < 50:
        continue
    t, p, a, q = (b[c].to_numpy(float) for c in ("t", "bid", "ask", "bq"))
    up = np.flatnonzero((np.diff(p) > 1e-6) & (b["open"].to_numpy()[1:] == 1) & ((a - p)[1:] >= .02)) + 1         # a new best bid with room left above it
    nx = np.searchsorted(t, t[up] + 60, side="right")
    for i, n in zip(up[:3000], nx[:3000]):
        w = slice(i + 1, n)
        beat = np.flatnonzero(p[w] > p[i] + 1e-6)
        r.append((t[i + 1 + beat[0]] - t[i]) if len(beat) else 60.0)
r = np.array(r)
print(f"\na new best bid with 2c+ of room is beaten within 0.25 / 1 / 5 / 60 s: {(r <= .25).mean():.0%} / {(r <= 1).mean():.0%} / {(r <= 5).mean():.0%} / {(r < 60).mean():.0%} ({len(r):,} quotes, 400 markets)")
