"""How tennis prices move on Kalshi and Polymarket US (descriptive, DEV matches only unless told otherwise). One row per market every 5 seconds, player 0's side.

    arch -x86_64 .venv/bin/python research/tennis_edge/look.py OUT dev build|show
"""
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HS = (5, 30, 60, 300, 1800)


def at(ts, x, t, stale=None):
    i = np.searchsorted(ts, t, side="right") - 1
    v = np.where(i >= 0, x[np.maximum(i, 0)], np.nan)
    return v if stale is None else np.where(t - ts[np.maximum(i, 0)] <= stale, v, np.nan)


def kalshi(d):
    """Player 0's best bid / ask on Kalshi from both of its markets: a bid for player 1 at p is an offer of player 0 at 1 - p."""
    a, b = d["k0"], d["k1"]
    ts = np.union1d(a[:, 0], b[:, 0])
    g = lambda k, c, e: np.nan_to_num(at(k[:, 0], k[:, c], ts), nan=e)
    b0, a0, b1, a1 = g(a, 1, 0.0), g(a, 3, 1.0), g(b, 1, 0.0), g(b, 3, 1.0)
    s = lambda k, c: np.nan_to_num(at(k[:, 0], k[:, c], ts))
    return dict(ts=ts, b0=b0, a0=a0, bid=np.maximum(b0, 1 - a1), ask=np.minimum(a0, 1 - b1), qb=s(a, 2) + s(b, 4), qa=s(a, 4) + s(b, 2))


def panel(f):
    d = pickle.loads(Path(f).read_bytes())
    k, u = kalshi(d), d["us"]
    t0, t1 = max(k["ts"][0], u[0, 0]) + 60, min(k["ts"][-1], u[-1, 0])
    if t1 - t0 < 60:
        return None
    t = np.arange(t0, t1, 5.0)
    K = {c: at(k["ts"], k[c], t) for c in ("b0", "a0", "bid", "ask", "qb", "qa")}
    U = {n: at(u[:, 0], u[:, c], t) for n, c in (("open", 1), ("ub", 2), ("uqb", 7), ("ua", 12), ("uqa", 17))}
    km, um = (k["bid"] + k["ask"]) / 2, (np.nan_to_num(u[:, 2], nan=0) + np.nan_to_num(u[:, 12], nan=1)) / 2
    p = pd.DataFrame(dict(ev=d["ev"], tour=d["tour"], start=d["start"], pay=d["pay"], t=t, live=t >= d["start"], **K, **U))
    p["k"], p["u"] = at(k["ts"], km, t), at(u[:, 0], um, t)
    for h in (5, 30, 300):
        p[f"kp{h}"], p[f"up{h}"] = at(k["ts"], km, t - h), at(u[:, 0], um, t - h)
    for h in HS:                                                   # once a log has ended the result stands in, so decided matches stay in
        p[f"k{h}"] = np.where(t + h <= k["ts"][-1] + 5, at(k["ts"], km, t + h), d["pay"])
        p[f"u{h}"] = np.where(t + h <= u[-1, 0] + 5, at(u[:, 0], um, t + h), d["pay"])
    return p


def ols(y, X, ev):
    X = np.column_stack([np.ones(len(y))] + X)
    A = np.linalg.inv(X.T @ X)
    b = A @ X.T @ y
    e = y - X @ b
    g = pd.DataFrame(X * e[:, None]).groupby(np.asarray(ev)).sum().to_numpy()
    se = np.sqrt(np.diag(A @ (g.T @ g) @ A))
    return b, se, 1 - e.var() / y.var()


def show(o, part):
    p = pd.read_parquet(o / f"panel_{part}.parquet")
    print(f"{p.ev.nunique()} matches, {len(p):,} rows; in play {p.live.mean():.0%}")
    p["ks"], p["us_"] = p.ask - p.bid, p.ua - p.ub
    print(p.groupby(["tour", "live"]).agg(m=("ev", "nunique"), k_spread=("ks", "median"), us_spread=("us_", "median"), qb=("qb", "median"), uqb=("uqb", "median")).round(3))
    q = p[p.live & (p.open == 1) & (p.ks <= .04) & (p.ks > 0) & (p.us_ <= .04) & (p.us_ > 0) & p.k.between(.1, .9)].dropna(subset=["kp300", "up300"])
    print(f"\nboth books tight, in play: {len(q):,} rows, {q.ev.nunique()} matches; |US - Kalshi| mean {100 * (q.u - q.k).abs().mean():.2f}c, 2c+ apart {((q.u - q.k).abs() >= .02).mean():.1%}")
    im = lambda a, b: ((a - b) / (a + b)).fillna(0)
    X = dict(gap=100 * (q.u - q.k), k_imb=im(q.qb, q.qa), u_imb=im(q.uqb, q.uqa), k_ret5=100 * (q.k - q.kp5), u_ret5=100 * (q.u - q.up5), k_ret30=100 * (q.kp5 - q.kp30), k_ret300=100 * (q.kp30 - q.kp300))
    for v in "ku":
        print(f"\nWhat predicts {'Kalshi' if v == 'k' else 'Polymarket US'}'s mid (cents per cent, or per unit of book imbalance; t by match)")
        for h in HS + ("pay",):
            y = 100 * ((q.pay if h == "pay" else q[f"{v}{h}"]) - q[v])
            b, se, r2 = ols(y.to_numpy(), [x.to_numpy() for x in X.values()], q.ev)
            print(f"  {str(h):>5}  " + "  ".join(f"{n} {c:+.3f} ({c / s:+.1f})" for n, c, s in zip(X, b[1:], se[1:])) + f"  R2 {r2:.3%}")
    print("\nCalibration at the Kalshi mid, in play, one row a match-minute")
    z = p[p.live & (p.ks <= .04) & p.k.between(.03, .97)].copy()
    z = z.groupby(["ev", (z.t // 60)]).first().reset_index(level=0)
    z = pd.concat([z[["ev", "k", "pay"]], z.assign(k=1 - z.k, pay=1 - z.pay)[["ev", "k", "pay"]]])
    for iv, x in z.groupby(pd.cut(z.k, [0, .1, .2, .35, .5, .65, .8, .9, 1])):
        e = 100 * (x.pay - x.k)
        s = e.groupby(x.ev).sum() - e.mean() * x.groupby("ev").size()
        print(f"  {iv}: paid minus price {e.mean():+.2f}c +/- {np.sqrt((s ** 2).sum()) / len(x):.2f}  {x.ev.nunique()} matches")


if __name__ == "__main__":
    o, part = Path(sys.argv[1]), sys.argv[2]
    if sys.argv[3] == "build":
        with ProcessPoolExecutor(8) as ex:
            pd.concat([x for x in ex.map(panel, sorted((o / part).glob("*.pkl")), chunksize=4) if x is not None], ignore_index=True).to_parquet(o / f"panel_{part}.parquet")
    show(o, part)
