"""Polymarket US soccer, every public trade of Dec 3 - 15: what the resting side keeps, by who took it, when, and which outcome. Descriptive; the halves are kick-offs before / from Dec 9.

    arch -x86_64 .venv/bin/python research/soccer_alpha/us_flow.py /var/tmp/alpha

Reads the trade table of research/alpha_discovery (sports_dev / sports_hold). Contracts are capped at 500 a trade; cents a contract, errors by match."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def load(o):
    d = pd.concat([pd.read_parquet(o / f"sports_{p}.parquet", filters=[("grp", "==", "soccer")]).assign(half=h) for p, h in (("dev", 0), ("hold", 1))], ignore_index=True)
    d["w"] = d["qty"].clip(upper=500)
    d["draw"] = d["slug"].astype(str).str.endswith("-draw")
    d["what"] = np.where(d["draw"], np.where(d["team"] == 0, "draw", "not draw"), np.where(d["team"] == 0, "team", "not team"))
    d["min"] = (d["t"] - d["start_ts"]) / 60
    d["when"] = pd.cut(d["min"], [-1e9, -360, -60, 0, 47, 62, 95, 1e9], labels=["6h+ before", "1-6h before", "last hour", "first half", "half time", "to minute 80", "late"])
    d["band"] = pd.cut(d["px"], [0, .1, .2, .35, .5, .65, .8, .9, 1.0])
    d["ev"] = d["ev"].astype(str)
    return d


def cell(x, c):
    v = x[c] - x["px"]                                                 # `team` / `px` are the RESTING side's: what it bought and at what price
    ok = v.notna()
    v, w, m = v[ok], x["w"][ok], x["ev"][ok]
    r = (w * v).sum() / w.sum()
    s = np.sqrt((((v - r) * w).groupby(m).sum() ** 2).sum()) / w.sum()
    return 100 * r, r / s if s else 0


def show(d, by, least=25):
    for k, x in d.groupby(by, observed=True):
        if x["ev"].nunique() < least:
            continue
        a, b, p = cell(x, "u300"), cell(x, "u1800"), cell(x, "payout")
        h = [cell(x[x["half"] == i], "payout")[0] if (x["half"] == i).any() else np.nan for i in (0, 1)]
        print(f"  {str(k if isinstance(k, str) else ' / '.join(map(str, k)) if isinstance(k, tuple) else k):44} 5 min {a[0]:+5.2f}c ({a[1]:+4.1f})  30 min {b[0]:+5.2f}c ({b[1]:+4.1f})  result {p[0]:+5.2f}c ({p[1]:+4.1f}) halves {h[0]:+5.1f} {h[1]:+5.1f}  "
              f"{x['qty'].sum() / 1e3:7.0f}k contracts {x['ev'].nunique():4} matches")


if __name__ == "__main__":
    d = load(Path(sys.argv[1]))
    print(f"{len(d):,} trades, {d.ev.nunique()} matches")
    d["who"] = np.where(d["ti"] == "PRO", "pro", "ordinary")
    d["maker"] = np.where(d["mi"] == "PRO", "pro maker", "ordinary maker")
    for by in ("who", "maker", "what", "when", "band", ["who", "maker"], ["when", "who"], ["what", "who"], ["what", "when"], ["who", "band"], ["what", "band"]):
        print("by", by)
        show(d, by)
