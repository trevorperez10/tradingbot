"""Resting orders and taker buys priced from a match's own other markets (fair.py), one minute at a time. Exploration helper, imported by the study.

    arch -x86_64 .venv/bin/python research/soccer_alpha/quote.py OUT NAME

Bid = fair - e rounded down, offer = fair + e rounded up, post-only against the quote at the close of the minute; the order stands for the whole next minute and fills only if a trade goes past it."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine as N  # noqa: E402

COLS = ["match", "ticker", "kind", "league", "strike", "minute", "goals", "lead", "sj", "bid", "ask", "bid1", "ask1", "lo1", "hi1", "nv", "m1", "m5", "m15", "m60", "pay", "fee", "ko", "oi", "vol1", "vol5", "vol30", "flow5",
        "flow30", "ret1", "ret5", "ret15", "ret60", "st", "gjump", "doi5", "sum3", "volume", "age", "dipb", "popa"]


def crossed(f):
    """the next minute's highest bid and lowest ask (NaN where there is no next minute): a price there at or past our order means it would have been taken, trade or no trade."""
    x = pd.read_parquet(f, columns=["ticker", "minute", "bid", "ask", "popb", "dipa"])
    c, m = x["ticker"].cat.codes.to_numpy(), x["minute"].to_numpy()
    nxt = np.r_[(c[1:] == c[:-1]) & (m[1:] == m[:-1] + 1), False]
    ah = lambda v: np.where(nxt, np.r_[v[1:], np.nan], np.nan)
    return ah((x["bid"] + x["popb"]).to_numpy(float)), ah((x["ask"] - x["dipa"]).to_numpy(float))


def panel(o, name):
    d = pd.concat([N.read(o, name, COLS), pd.read_parquet(o / f"fair_{name}.parquet")], axis=1)
    d["bh1"], d["al1"] = crossed(o / f"panel_{name}.parquet")
    d["half"] = (d["ko"] > d.drop_duplicates("match")["ko"].median()).astype("int8")
    d["gap"] = d["fair"] - d["mid"]
    d["dn"], d["up"] = d[["d1", "d2"]].min(axis=1), d[["d1", "d2"]].max(axis=1)             # the worst and the best the next goal can do to the YES price
    return d


def rest(d, e, fair="fair"):
    """every simulated fill of quoting both sides e from fair."""
    f, out = d[fair].to_numpy(float), []
    for s in (1, -1):
        p = np.floor((f - e) * 100 + 1e-6) / 100 if s > 0 else np.ceil((f + e) * 100 - 1e-6) / 100
        ok = np.isfinite(f) & (p >= .01) & (p <= .99) & ((p < d["ask"].to_numpy() - 1e-4) if s > 0 else (p > d["bid"].to_numpy() + 1e-4))
        hit = ok & ((d["lo1"].to_numpy() < p - 1e-4) if s > 0 else (d["hi1"].to_numpy() > p + 1e-4))
        x = d[hit]
        q = p[hit]
        x = x.assign(side=s, goal_worst=np.where(s > 0, x["dn"], -x["up"]), goal_best=np.where(s > 0, x["up"], -x["dn"]), px=q, inside=np.where(s > 0, q - x["bid"], x["ask"] - q).round(2), qty=np.minimum(x["nv"], 10.0), mf=x["fee"] * q * (1 - q))
        for h in ("m1", "m5", "m15", "m60", "pay"):
            x["p_" + h] = s * (x[h] - q) - x["mf"]
        out.append(x)
    return pd.concat(out)


def stat(x, c="p_m5", w=None):
    """cents a contract, t by match."""
    if x["m"].nunique() < 5:
        return np.nan, 0.0
    w = np.ones(len(x)) if w is None else x[w].to_numpy(float)
    v = x[c].to_numpy(float)
    r = (w * v).sum() / w.sum()
    k = np.bincount(x["m"].to_numpy(), w * (v - r))
    s = np.sqrt((k ** 2).sum()) / w.sum()
    return 100 * r, r / s if s else 0.0


def line(x, w=None):
    return "  ".join(f"{h[2:]:>3} {a:+6.2f}c ({t:+5.1f})" for h, (a, t) in ((h, stat(x, h, w)) for h in ("p_m1", "p_m5", "p_m15", "p_pay"))) + f"  {len(x):7,} fills {x['m'].nunique():5} m"


if __name__ == "__main__":
    o, name = Path(sys.argv[1]), sys.argv[2]
    d = panel(o, name)
    d = d[d["fair"].notna() & (d["fit"] <= .025)]
    print(f"{len(d):,} priced rows, {d.m.nunique()} matches")
    print("\ndoes the mid move toward the fair price? cents, by gap (fair - mid)")
    for g, x in d.groupby("g", observed=True):
        b = pd.cut(x["gap"], [-1, -.06, -.03, -.015, .015, .03, .06, 1])
        for k, y in x.groupby(b, observed=True):
            if y["m"].nunique() >= 40:
                print(f"  {g:10}{str(k):18}gap {100 * y.gap.mean():+6.2f}c", "  ".join(f"{h} {a:+5.2f}c ({t:+4.1f})" for h, (a, t) in ((h, stat(y.assign(z=y[h] - y["mid"]), "z")) for h in ("m1", "m5", "m15", "pay"))), f"{len(y):8,} rows {y.m.nunique():5} m  spread {y.spr.mean():.1f}c")
    for e in (.01, .02, .03, .05):
        f = rest(d, e)
        print(f"\nresting {100 * e:.0f}c from fair")
        print(f"  {'all':26}", line(f))
        for g, x in f.groupby("g", observed=True):
            for s, y in x.groupby("side"):
                if y["m"].nunique() >= 40:
                    print(f"  {g:10}{'buy yes' if s > 0 else 'sell yes':16}", line(y))
        for (g, s), y in f[(f.goal_worst >= -.005)].groupby(["g", "side"], observed=True):
            if y["m"].nunique() >= 40:
                print(f"  SAFE {g:10}{'buy yes' if s > 0 else 'sell yes':11}", line(y))
        for n, m in {"inside by 1c+": f.inside >= .01, "at the best price": f.inside == 0, "behind": f.inside < 0, "within 5 min of a jump": f.sj <= 5, "5-15 min": f.sj.between(6, 15), "15+ min": f.sj > 15, "minute 1-47": f.minute.between(1, 47), "half time": f.minute.between(48, 62), "63-95": f.minute.between(63, 95), "96+": f.minute > 95,
                     "next goal can't hurt": f.goal_worst >= -.005, "it can cost up to 10c": f.goal_worst.between(-.10, -.005, inclusive="left"), "it can cost more": f.goal_worst < -.10}.items():
            if f[m]["m"].nunique() >= 40:
                print(f"  {n:26}", line(f[m]))
