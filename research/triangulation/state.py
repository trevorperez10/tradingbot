"""State of the market just before each in-play maker fill, on sub-second global prices. Discovery matches only.

    arch -x86_64 .venv/bin/python research/triangulation/state.py OUT ESPORTS_DIR"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from explore import SPLIT, cl  # noqa: E402
from table import asof  # noqa: E402

SEE = 0.5                                                         # what a resting order could have known: half a second before the trade


def roll(ts, v, w, t):
    """(max - min, last - first) of v over the w seconds up to t."""
    a, b = np.searchsorted(ts, t - w, side="right") - 1, np.searchsorted(ts, t, side="right")
    rng, chg = np.full(len(t), np.nan), np.full(len(t), np.nan)
    for i, (x, y) in enumerate(zip(a, b)):
        if x >= 0 and y > x:
            s = v[x:y]
            rng[i], chg[i] = s.max() - s.min(), s[-1] - s[0]
    return rng, chg


def main():
    out, es = Path(sys.argv[1]), Path(sys.argv[2])
    d = pd.read_parquet(out / "maker_trades.parquet")
    d = d[~d["pre"] & (d["start_ts"] < SPLIT)].reset_index(drop=True)
    g = pd.read_csv(es / "g.csv.gz")
    if "j" in g:
        g = g[g["j"] == 0]
    g = g[g["cid"].isin(set(d["cid"]))].dropna(subset=["bid", "ask"]).sort_values(["cid", "ts"], kind="stable")
    G = {c: (x["ts"].to_numpy(float), ((x["bid"] + x["ask"]) / 2).to_numpy(float), (x["ask"] - x["bid"]).to_numpy(float)) for c, x in g.groupby("cid")}
    parts = []
    for cid, x in d.groupby("cid"):
        if cid not in G:
            continue
        ts, v, sp = G[cid]
        x = x.sort_values("ts").copy()
        t, s = x["ts"].to_numpy(float), np.where(x["team"] == 0, 1, -1)
        see = t - SEE
        f0 = asof(see, ts, v)
        x["fair"], x["g_spread"] = np.where(s > 0, f0, 1 - f0), asof(see, ts, sp)
        for w in (10, 60):
            r, c = roll(ts, v, w, see)
            x[f"rng{w}"], x[f"chg{w}"] = r, s * c
        x["after"] = s * (asof(t + 5, ts, v) - f0)
        # one order can print as many trades: same taker sweep = same team within 0.05s
        x["sweep"] = (np.r_[True, (np.diff(t) > .05) | (np.diff(x["team"].to_numpy()) != 0)]).cumsum()
        z = x.groupby("sweep")["qty"].transform("sum")
        x["order"] = z
        # trades of the last 60s that hit the same side, by size class
        for nm, lo, hi in (("tiny", 0, 5), ("mid", 5, 250)):
            k = ((x["order"] >= lo) & (x["order"] < hi)).to_numpy() * s
            cs = np.r_[0, np.cumsum(k)]
            x[f"flow_{nm}"] = s * (cs[np.searchsorted(t, t - SEE, side="right")] - cs[np.searchsorted(t, t - 60, side="right")])   # + = others also selling us this team
        parts.append(x)
    x = pd.concat(parts, ignore_index=True)
    x["edge"] = x["fair"] - x["px"]
    x.to_parquet(out / "states.parquet")
    f = x[(x["edge"] >= .015) & (x["g_spread"] <= .04) & (x["fair"] >= .1) & (x["fair"] <= .9)]
    print(f"in-play fills 1.5c+ under global 0.5s earlier: {len(f):,} prints, {f['cid'].nunique()} matches")

    def show(n, y):
        q = [cl(y["qty"].clip(upper=50) * (y[c] - y["px"]), y["qty"].clip(upper=50) * y["px"], y["cid"]) for c in ("m300", "m3600", "payout")]
        print(f"  {n:34}{q[0]['m']:4} m ${(y['qty'] * y['px']).sum():9,.0f}  +5m {100 * q[0]['r']:+6.2f}% (t{q[0]['t']:+5.1f})  +60m {100 * q[1]['r']:+6.2f}% (t{q[1]['t']:+5.1f})  result {100 * q[2]['r']:+6.2f}% (t{q[2]['t']:+5.1f})")
    show("all", f)
    for c, cuts in (("rng60", (0, .005, .01, .02, .04, .08, 1)), ("rng10", (0, .003, .0075, .015, .03, 1)), ("chg10", (-1, -.02, -.005, .005, .02, 1)), ("chg60", (-1, -.05, -.02, -.005, .005, .02, .05, 1)),
                    ("order", (0, 5, 20, 50, 250, 1e9)), ("flow_tiny", (-99999, -10, -3, 0, 3, 10, 99999)), ("flow_mid", (-99999, -5, -1, 1, 5, 99999)), ("edge", (.015, .025, .035, .05, .08, 1)),
                    ("fair", (.1, .2, .35, .5, .65, .8, .9))):
        print(c)
        for a, b in zip(cuts, cuts[1:]):
            y = f[(f[c] >= a) & (f[c] < b)]
            if y["cid"].nunique() > 20:
                show(f"{a:g} to {b:g}", y)


if __name__ == "__main__":
    main()
