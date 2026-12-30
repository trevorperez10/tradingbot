"""Exact scores before kick-off: which ones does the crowd overpay for? Quotes and per-candle volume from fetch.py's candles.

    arch -x86_64 .venv/bin/python research/soccer_deep/scores.py OUT explore

Everything uses only what was known at the time: volume traded so far, quotes, and the match's own goals model. Seller's result at the ask and at one cent under it (held, no fee)."""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402
import model as M  # noqa: E402


def one(a):
    f, g = a
    ko, k = g["ko"].iloc[0], g[g["kind"] == "SCORE"]
    c = pd.read_parquet(f)
    c = c[c["ticker"].isin(k["ticker"]) & (c["t"] <= ko) & ((c["per"] == 60) & (c["t"] <= ko - 5400) | (c["per"] == 1))].sort_values(["ticker", "t"])
    c["sofar"] = c.groupby("ticker")["vol"].cumsum()
    return c.assign(match=g["match"].iloc[0], ko=ko).merge(k[["ticker", "result", "league"]], on="ticker")


def load(o, part):
    d = B.table(o)
    a, z = B.PART[part]
    d = d[(d["ko"] >= a) & (d["ko"] < z) & d["result"].isin(["yes", "no"])]
    J = [(o / "c" / f"{m}.parquet", g) for m, g in d.groupby("match") if (g["kind"] == "SCORE").any() and (o / "c" / f"{m}.parquet").exists()]
    with ProcessPoolExecutor(8) as ex:
        return pd.concat(ex.map(one, J, chunksize=4), ignore_index=True)


def line(x, w, px):
    r = px - (x["result"] == "yes")
    m = (w * r).sum() / w.sum()
    s = np.sqrt((((w * (r - m)).groupby(x["match"]).sum()) ** 2).sum()) / w.sum()
    return f"{100 * m:+5.2f}c (t {m / s if s else 0:+4.1f})  {len(x):6,} rows {x['match'].nunique():4} matches"


def main(o, part):
    c = load(o, part)
    x = c[(c["vol"] > 0) & c["ask"].between(.02, .6)]
    print("seller's result, weighted by contracts traded each hour / minute before kick-off, at the closing ask ", line(x, x["vol"], x["ask"]))
    print("the same, bid", line(x[x["bid"] > 0], x[x["bid"] > 0]["vol"], x[x["bid"] > 0]["bid"]))
    y = x.assign(v=np.minimum(x["vol"], 200))
    print("at most 200 contracts a candle", line(y, y["v"], y["ask"]))
    f = pd.read_parquet(o / f"fair_{part}.parquet")
    f = f[(f["minute"] == -60)]
    g = f[f["kind"] == "GAME"].pivot_table(index="match", columns="first", values="fair")
    s = f[(f["kind"] == "SCORE") & (f["ask"] - f["bid"] <= .05)].copy()
    T = M.terms(pd.read_parquet(o / f"snap_{part}.parquet", filters=[("minute", "==", -60), ("kind", "in", ["GAME", "SCORE"])]))
    s["h"], s["a"] = zip(*(T[t][1:] for t in s["ticker"]))
    fav = s["match"].map(g[1.0] >= g[0.0])
    s["f"], s["u"] = np.where(fav, s["h"], s["a"]), np.where(fav, s["a"], s["h"])
    v = c[c["t"] <= c["ko"] - 3600].groupby("ticker")["sofar"].last()
    s["vol"] = s["ticker"].map(v).fillna(0)
    s["rank"] = s.groupby("match")["vol"].rank(ascending=False, method="first")
    one_ = np.ones(len(s))
    s["type"] = np.select([s["f"] == s["u"], (s["f"] > s["u"]) & (s["u"] == 0), s["f"] > s["u"], s["u"] > s["f"]], ["draw", "favourite to nil", "favourite wins, both score", "underdog wins"], "")
    print("\n1 hour before kick-off, one contract each: at the ask | a cent under it | ask minus model")
    s["w"] = one_
    for n, k in (("all", one_ > 0), *((f"traded most: rank {a}-{b}", s["rank"].between(a, b)) for a, b in ((1, 3), (4, 6), (7, 12), (13, 40))), *((t, s["type"] == t) for t in s["type"].unique()),
                 *((f"{a}-{b} (favourite first)", (s["f"] == a) & (s["u"] == b)) for a, b in ((0, 0), (1, 0), (2, 0), (3, 0), (1, 1), (2, 1), (3, 1), (2, 2), (0, 1), (1, 2)))):
        z = s[k]
        if z["match"].nunique() >= 60:
            print(f"{n:32}{line(z, z['w'], z['ask'])} | {line(z, z['w'], z['ask'] - .01)[:17]} | {100 * (z['ask'] - z['fair']).mean():+.2f}c")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
