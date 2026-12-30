"""Before kick-off, hour by hour from the day a market is listed: spreads, drift to the closing price, takers, and orders resting for an hour. Exploration.

    arch -x86_64 .venv/bin/python research/soccer_alpha/early.py build OUT NAME START END       # OUT/hours_NAME.parquet from OUT/h
    arch -x86_64 .venv/bin/python research/soccer_alpha/early.py scan OUT NAME

`mko` = the mid in the last hour before the listed kick-off (first tight one from then on; the result if none). A resting order set at the close of an hour stands for the next hour."""
import itertools
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402
import mine as N  # noqa: E402


def one(a):
    f, g = a
    c = pd.read_parquet(f)
    g = g[g["ticker"].isin(c["ticker"].unique())].sort_values("ticker").reset_index(drop=True)
    if not len(g):
        return None
    ko = int(g["ko"].iloc[0]) // 3600 * 3600                         # bars end on the hour: the last one used ends at or before kick-off
    n = int((ko - c["t"].min()) // 3600) + 1
    c = c[c["t"] <= ko].assign(t=lambda x: (x["t"] - (ko - 3600 * (n - 1))) // 3600 * 60)
    if n < 3 or not len(c):
        return None
    x = B.cube(c, g["ticker"], 0, n)
    b, k, w = x["bc"], x["ac"], (g["result"] == "yes").to_numpy(float)
    ok = np.isfinite(b) & np.isfinite(k) & (k > b)
    mid = np.where(ok, (b + k) / 2, np.nan).astype("float32")
    tight = np.where(k - b <= .10 + 1e-6, mid, np.nan)
    later = pd.DataFrame(np.c_[tight, w].T).bfill().to_numpy().T[:, :-1].astype("float32")
    none = np.full(len(g), np.nan)
    flow = np.nan_to_num(x["vol"] * np.sign(x["pm"] - np.where(np.isfinite(B.back(mid, 1)), B.back(mid, 1), mid)))
    game = g[g["kind"] == "GAME"].index
    z = dict(bid=b, ask=k, vol1=x["vol"], vol5=B.roll(x["vol"], 6), vol30=B.roll(x["vol"], 24), flow1=flow, flow5=B.roll(flow, 6), flow30=B.roll(flow, 24), ret1=mid - B.back(mid, 1), ret5=mid - B.back(mid, 6),
             ret60=mid - B.back(mid, 24), dipb=b - x["bl"], popa=x["ah"] - k, oi=x["oi"], ask1=B.ahead(k, 1, none), bid1=B.ahead(b, 1, none), lo1=B.ahead(x["pl"], 1, none), hi1=B.ahead(x["ph"], 1, none),
             nv=B.ahead(x["vol"], 1, 0 * none + 0), sum3=np.repeat((mid[game].sum(0) if len(game) == 3 else np.full(n, np.nan))[None], len(g), 0), start_mid=np.repeat(np.array([m[np.isfinite(m)][0] if np.isfinite(m).any() else np.nan for m in tight])[:, None], n, 1))
    for h in (6, 24):
        z[f"m{h}"] = B.ahead(later, 1 + h, w)
        z[f"m{h}"][:, max(n - 1 - h, 0):] = later[:, -1:]
    z["mko"] = np.repeat(later[:, -1:], n, 1)
    keep = ok & (k - b <= .15 + 1e-6) & (mid >= .02) & (mid <= .98)
    keep[:, -1] = False
    i, j = np.nonzero(keep)
    r = pd.DataFrame({q: v[i, j].astype("float32") for q, v in z.items()})
    r["to_go"] = (n - 1 - j).astype("int16")
    t = ko - 3600 * (n - 1 - j)
    r["age"] = ((t - g["open"].to_numpy()[i]) / 3600).astype("float32")
    r["hour"], r["day"] = (t // 3600 % 24).astype("int8"), ((t // 86400 + 3) % 7).astype("int8")
    r["pay"], r["match"], r["ticker"] = w[i].astype("float32"), g["match"].iloc[0], g["ticker"].to_numpy()[i]
    return r


def build(o, name, a, z):
    d = B.deep.table(B.LIST)
    d = d[d["result"].isin(["yes", "no"]) & (d["ko"] >= B.tm(a + "T00:00Z")) & (d["ko"] < B.tm(z + "T00:00Z"))]
    J = [(o / "h" / f"{m}.parquet", g) for m, g in d.groupby("match") if (o / "h" / f"{m}.parquet").exists()]
    with ProcessPoolExecutor(8) as ex:
        r = pd.concat([x for x in ex.map(one, J, chunksize=4) if x is not None], ignore_index=True)
    u = d.drop_duplicates("ticker").set_index("ticker")
    for c in ("match", "ticker"):
        r[c] = r[c].astype("category")
    r["kind"], r["league"] = r["ticker"].map(u["kind"]).astype("category"), r["ticker"].map(u["league"]).astype("category")
    for c in ("fee", "strike", "volume"):
        r[c] = r["ticker"].map(u[c]).astype("float32")
    r["ko"] = r["ticker"].map(u["ko"]).astype("float64")
    r.to_parquet(o / f"hours_{name}.parquet")
    print(f"{len(J)} matches, {r.ticker.nunique():,} markets, {len(r):,} rows")


def prepare(o, name):
    d = pd.read_parquet(o / f"hours_{name}.parquet")
    k = d["kind"].astype(str).to_numpy()
    g = np.full(len(d), "none", "U9")
    for n, v in N.GROUPS.items():
        g[np.isin(k, v)] = n
    g[(k == "GAME") & np.asarray(d["ticker"].cat.categories.str.endswith("-TIE"))[d["ticker"].cat.codes]] = "draw"
    d["g"], d["m"] = pd.Categorical(g), d["match"].cat.codes.astype("int32")
    d["mid"], d["spr"] = (d["bid"] + d["ask"]) / 2, ((d["ask"] - d["bid"]) * 100).round().astype("float32")
    d["phase"] = pd.cut(d["to_go"], [0, 6, 24, 48, 96, 999], labels=["1-6h", "6-24h", "1-2 days", "2-4 days", "4+ days"])
    d["lflow5"], d["lflow30"] = d["flow5"] / (d["vol5"] + 1), d["flow30"] / (d["vol30"] + 1)
    d["off1"], d["from_open"] = d["sum3"] - 1, d["mid"] - d["start_mid"]
    d["half"] = (d["ko"] > d.drop_duplicates("match")["ko"].median()).astype("int8")
    return d


FEATS = ["mid", "spr", "ret1", "ret5", "ret60", "from_open", "vol1", "vol30", "lflow5", "lflow30", "age", "hour", "day", "off1", "oi", "dipb", "popa"]

if __name__ == "__main__":
    what, o, name, *r = sys.argv[1:]
    if what == "build":
        build(Path(o), name, *r)
    else:
        t0, d = time.time(), prepare(Path(o), name)
        print(f"{len(d):,} rows, {d.m.nunique()} matches")
        s = d.groupby(["g", "phase"], observed=True).agg(rows=("mid", "size"), matches=("m", "nunique"), spread=("spr", "mean"), traded=("vol1", lambda v: (v > 0).mean()), move_to_close=("mko", lambda v: 100 * (v - d.loc[v.index, "mid"]).abs().mean()))
        print(s.round(2).to_string())
        z = pd.concat([N.scan(d, ["g", "phase"], FEATS, hs=("m6", "mko", "pay")), N.scan(d, ["g"], list(itertools.combinations(["mid", "spr", "ret60", "from_open", "lflow30", "age", "vol30"], 2)), hs=("m6", "mko", "pay"))])
        z.to_parquet(Path(o) / f"early_{name}.parquet")
        N.show(z, 20)
        print(f"{time.time() - t0:.0f}s")
