"""The goal-safe dip: a resting order a few cents behind the best price, only on the side the next goal cannot hurt, only when nothing has just happened. Used by the study.

    arch -x86_64 .venv/bin/python research/soccer_alpha/dips.py OUT NAME          # the grid of designs around it (exploration)

Safe side: the goals model (fair.py) says a goal by EITHER team would leave our side no worse than half a cent down: "over" bought, "both teams score" bought, "team N+ goals" bought, the draw sold while level, the
current exact score sold. Everyone who sells to us there is not reacting to a goal, so a sudden dip is more likely somebody in a hurry."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quote as Q  # noqa: E402

FIT, QUIET, HURT = .025, 5, .005


def panel(o, name, keep=None):
    d = Q.panel(o, name)
    d = d[(d["minute"] >= 1) & d["fair"].notna() & (d["fit"] <= FIT)]
    return d if keep is None else d[d["match"].astype(str).isin(keep)]


def orders(d, k, e, quiet=QUIET, unsafe=False, cap=10.0, tick=0.0, cross=False):
    """every fill of orders k behind the best price and at least e better than the model's fair; `tick` = only trades that far past our price count; `cross` = also filled when the other side's best price reached ours."""
    out = []
    for s in (1, -1):
        worst = d["dn"] if s > 0 else -d["up"]
        p = (d["bid"] - k if s > 0 else d["ask"] + k).round(4)
        edge = d["fair"] - p if s > 0 else p - d["fair"]
        on = (p >= .01) & (p <= .99) & (edge >= e - 1e-6) & (d["sj"] > quiet) & ((worst < -.05) if unsafe else (worst >= -HURT))
        hit = on & ((d["lo1"] < p - tick - 1e-4) if s > 0 else (d["hi1"] > p + tick + 1e-4))
        met = on & ~hit & ((d["al1"] <= p + 1e-4) if s > 0 else (d["bh1"] >= p - 1e-4)) if cross else hit & False
        hit = hit | met
        x, q = d[hit], p[hit]
        x = x.assign(side=s, px=q, edge=edge[hit], cost=q if s > 0 else 1 - q, qty=np.where(met[hit], cap, np.minimum(x["nv"], cap)), mf=x["fee"] * q * (1 - q), offered=int(on.sum()))
        for h in ("m1", "m5", "m15", "m60", "pay"):
            x["p_" + h] = s * (x[h] - q) - x["mf"]
        out.append(x)
    return pd.concat(out)


if __name__ == "__main__":
    o, name = Path(sys.argv[1]), sys.argv[2]
    keep = set(pd.read_csv(sys.argv[3])["match"]) if len(sys.argv) > 3 else None
    d = panel(o, name)
    parts = {"all": d} if keep is None else {"matches the design was picked on": d[d["match"].astype(str).isin(keep)], "matches that arrived later": d[~d["match"].astype(str).isin(keep)]}
    for n, x in parts.items():
        if not len(x):
            continue
        print(f"\n{n}: {x.m.nunique()} matches")
        for e in (.02, .04, .06):
            for k in (.02, .03, .04, .05, .06, .08):
                f = orders(x, k, e)
                if f["m"].nunique() >= 20:
                    print(f"  {100 * k:.0f}c behind, {100 * e:.0f}c+ under fair", Q.line(f), f"5-min ${10 * f.p_m5.sum():+5.0f}, result ${10 * f.p_pay.sum():+5.0f}")
        for q in (0, 2, 10, 20):
            print(f"  5c, 4c+, quiet {q:2} min      ", Q.line(orders(x, .05, .04, q)))
        print("  5c, 4c+, side a goal can hurt", Q.line(orders(x, .05, .04, unsafe=True)))
