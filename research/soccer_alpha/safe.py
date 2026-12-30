"""Resting orders only on the side the next goal cannot hurt: "over", "both teams score", "team to score N+" bought, the draw sold while level, the current exact score sold. Exploration helper and grid.

    arch -x86_64 .venv/bin/python research/soccer_alpha/safe.py OUT NAME

No model: a bid k cents under the market's own best bid (or an offer k cents over the best offer), standing for one minute. `other` = the same orders on the opposite, unsafe side."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine as N  # noqa: E402
import quote as Q  # noqa: E402


def panel(o, name):
    d = N.read(o, name, Q.COLS)
    d = d[d["minute"] >= 1]
    d["half"] = (d["ko"] > d.drop_duplicates("match")["ko"].median()).astype("int8")
    t, k, g = d["ticker"].astype(str), d["kind"].astype(str), d["g"].astype(str)
    s = np.zeros(len(d), "int8")                                           # +1: buying YES is safe, -1: selling YES is
    s[np.isin(k, ["TOTAL", "TEAMTOTAL", "BTTS", "1HTOTAL", "1HBTTS", "GOAL"])] = 1
    s[(g == "draw").to_numpy() & (d["lead"] == 0).to_numpy()] = -1
    d["safe"] = s
    return d


def rest(d, k, flip=False, base="best"):
    """fills of a bid k cents under the best bid (k may be negative: inside), on the safe side; flip = the unsafe side."""
    out = []
    for s in (1, -1):
        x = d[d["safe"] == (-s if flip else s)]
        p = (x["bid"] - k if s > 0 else x["ask"] + k).round(4).to_numpy()
        ok = (p >= .01) & (p <= .99) & ((p < x["ask"].to_numpy() - 1e-4) if s > 0 else (p > x["bid"].to_numpy() + 1e-4))
        hit = ok & ((x["lo1"].to_numpy() < p - 1e-4) if s > 0 else (x["hi1"].to_numpy() > p + 1e-4))
        x, q = x[hit], p[hit]
        x = x.assign(side=s, px=q, qty=np.minimum(x["nv"], 10.0), mf=x["fee"] * q * (1 - q))
        for h in ("m1", "m5", "m15", "m60", "pay"):
            x["p_" + h] = s * (x[h] - q) - x["mf"]
        out.append(x)
    return pd.concat(out)


if __name__ == "__main__":
    o, name = Path(sys.argv[1]), sys.argv[2]
    d = panel(o, name)
    print(f"{d.m.nunique()} matches")
    for k in (0, .01, .02, .03, .05, .08):
        a, b = rest(d, k), rest(d, k, True)
        for n, f in (("safe", a), ("safe, quiet 5+ min", a[a.sj > 5]), ("safe, quiet, spread <= 3c", a[(a.sj > 5) & (a.spr <= 3)]), ("unsafe, quiet", b[b.sj > 5])):
            print(f"{100 * k:+.0f}c past best  {n:27}", Q.line(f))
        f = a[a.sj > 5]
        for g, y in f.groupby("kind", observed=True):
            if y["m"].nunique() >= 40:
                print(f"        {g:12}", Q.line(y))
