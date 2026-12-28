"""What real makers earned on each Polymarket US esports trade, by time to the start, price and size.

    arch -x86_64 .venv/bin/python research/triangulation/makers.py OUT TRADES.csv.gz [all]     # discovery matches (before Dec 13) unless `all`

Each trade seen from the resting order it hit: the maker bought one team at `px` with no fee. Value of that team later = global mid
5 / 60 minutes after, at the last quote before the start (the closing price), and the result."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from explore import SPLIT, cl  # noqa: E402
from table import asof  # noqa: E402


def quotes(out, cids):
    a = pd.read_csv(out / "quotes.csv.gz", header=None, names=["ts", "cid", "live", "us_bid", "us_ask", "g_bid", "g_ask"])
    b = pd.read_csv(out / "pre_quotes.csv.gz", header=None, names=["ts", "cid", "us_bid", "us_ask", "g_bid", "g_ask"]).assign(live=-1)
    q = pd.concat([a, b])
    return q[q["cid"].isin(cids)].sort_values(["cid", "ts"], kind="stable")


def trades(out, path):
    m = pd.read_csv(out / "matches.csv.gz")
    m = m[m["game"].isin(["cs2", "lol", "dota2", "valorant"])]
    t = pd.read_csv(path).merge(m[["cid", "slug", "game", "side0", "start_ts", "result"]], on="slug").sort_values(["cid", "ts"], kind="stable")
    long_ = t["taker_side"].eq("ORDER_SIDE_SELL")                 # taker sold the long team: the maker bought it
    t["px"] = np.where(long_, t["price"], 1 - t["price"])
    t["team"] = np.where(long_, t["side0"], 1 - t["side0"])       # us side 0 (long) is global team `side0`
    t["payout"] = np.where(t["result"].isna(), np.nan, np.where(t["result"] == -1, 0.5, (t["team"] == t["result"]).astype(float)))
    Q = dict(list(quotes(out, set(t["cid"])).groupby("cid")))
    parts = []
    for cid, x in t.groupby("cid"):
        q = Q.get(cid)
        if q is None:
            continue
        v = ((q["g_bid"].fillna(0) + q["g_ask"].fillna(1)) / 2).where(q["g_bid"].notna() | q["g_ask"].notna()).to_numpy(float)
        ok, ts = ~np.isnan(v), q["ts"].to_numpy(float)
        ts, v, pre = ts[ok], v[ok], (q["live"].to_numpy() == -1)[ok]
        if not len(ts):
            continue
        tt, tm = x["ts"].to_numpy(float), x["team"].to_numpy()
        side = lambda z: np.where(tm == 0, z, 1 - z)
        x = x.copy()
        x["g_now"] = side(asof(tt, ts, v))
        for h in (300, 3600):
            x[f"m{h}"] = np.where(tt + h <= ts[-1] + 5, side(asof(tt + h, ts, v)), x["payout"])
        x["close"] = side(np.full(len(x), v[pre][-1] if pre.any() else np.nan))
        x["pre"] = tt < (ts[pre][-1] if pre.any() else x["start_ts"].iloc[0])
        parts.append(x)
    return pd.concat(parts, ignore_index=True)


def show(name, x):
    r = []
    for c in ("g_now", "m300", "m3600", "close", "payout"):
        y = x[x[c].notna()]
        q = cl(y["qty"] * (y[c] - y["px"]), y["qty"] * y["px"], y["cid"])
        r.append(f"{100 * q['r']:+6.2f}% (t{q['t']:+5.1f})")
    print(f"  {name:26}{x['cid'].nunique():4} m {x['qty'].sum():10,.0f} ct ${(x['qty'] * x['px']).sum():10,.0f}  " + "  ".join(r))


def main():
    out = Path(sys.argv[1])
    p = out / "maker_trades.parquet"
    d = pd.read_parquet(p) if p.exists() else trades(out, sys.argv[2])
    if not p.exists():
        d.to_parquet(p)
    if "all" not in sys.argv:
        d = d[d["start_ts"] < SPLIT]
    print(d["cid"].nunique(), "matches; maker's return on its dollars, against global now, +5m, +60m, the pre-match close, the result")
    d["hrs"] = (d["start_ts"] - d["ts"]) / 3600
    for ph, x in (("BEFORE THE START", d[d["pre"]]), ("IN PLAY", d[~d["pre"]])):
        print(ph)
        show("all", x)
        if ph[0] == "B":
            for a, b in ((0, .5), (.5, 1), (1, 2), (2, 4), (4, 50)):
                show(f"{a}-{b}h before", x[(x["hrs"] >= a) & (x["hrs"] < b)])
        for a, b in ((0, .2), (.2, .35), (.35, .5), (.5, .65), (.65, .8), (.8, 1)):
            show(f"maker buys at {100 * a:.0f}-{100 * b:.0f}c", x[(x["px"] >= a) & (x["px"] < b)])
        for a, b in ((0, 5), (5, 50), (50, 250), (250, 1e9)):
            show(f"trade of {a}-{b:.0f} contracts", x[(x["qty"] >= a) & (x["qty"] < b)])
        e = x["g_now"] - x["px"]
        for a, b in ((-1, -.02), (-.02, 0), (0, .01), (.01, .02), (.02, .04), (.04, 1)):
            show(f"price {100 * a:.0f} to {100 * b:.0f}c under global", x[(e >= a) & (e < b)])


if __name__ == "__main__":
    main()
