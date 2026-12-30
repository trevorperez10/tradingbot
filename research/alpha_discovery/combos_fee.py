"""What is left of a combo seller's margin after the seller's fee (descriptive, all 27 days; the fee rate is a third-party figure).

    arch -x86_64 .venv/bin/python research/alpha_discovery/combos_fee.py"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import cl  # noqa: E402

t = pd.read_parquet("/var/tmp/alpha/combo_scored_all.parquet")
t = t[(t["taker"] == "yes") & t["fair"].notna()].copy()
p = t["yes"]
t["w"], t["fee"] = np.minimum(t["qty"], 50 / (1 - p)), 0.035 * p * (1 - p)
for same, a in t.groupby("same"):
    print("\nsame game" if same else "\ndifferent games", "| cents a contract, trades capped at $50 of the seller's money, t by day")
    a = a.assign(px=pd.cut(a["yes"], [0, .01, .03, .1, .2, .4, .7, 1]).astype(str))
    for n, x in [("all", a), ("1c-70c", a[a["yes"].between(.01, .7)])] + list(a.groupby("px")):
        m, risk = x["yes"] - x["fair"], x["w"] * (1 - x["yes"])
        r = [cl(100 * x["w"] * v, x["w"], x["day"]) for v in (m, m - x["fee"], x["yes"] - x["pay"] - x["fee"])]
        k = cl(x["w"] * (m - x["fee"]), risk, x["day"])
        print(f"  {n:12} {len(x):6,} trades  price {100 * (x['w'] * x['yes']).sum() / x['w'].sum():5.1f}c  margin {r[0][0]:+.2f}  fee {100 * (x['w'] * x['fee']).sum() / x['w'].sum():.2f}  left {r[1][0]:+.2f} (t {r[1][0] / r[1][1]:+.1f})"
              f"  at the result {r[2][0]:+.2f} +/- {r[2][1]:.2f}  | left on own money {k[0]:+.2%}")
