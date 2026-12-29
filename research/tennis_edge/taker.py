"""Tennis: who moves first after a jump, and does buying on the slower venue pay? DEV exploration.

    arch -x86_64 .venv/bin/python research/tennis_edge/taker.py OUT dev
"""
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from look import at, kalshi  # noqa: E402

STEPS = (-2, -1, 0, 0.5, 1, 1.5, 2, 3, 5, 10, 30, 60)
FEE = dict(k=0.07, us=0.0695)


def mids(d):
    k, u = kalshi(d), d["us"]
    ub, ua = np.nan_to_num(u[:, 2], nan=0), np.nan_to_num(u[:, 12], nan=1)
    V = dict(k=dict(ts=k["ts"], bid=k["bid"], ask=k["ask"], qb=k["qb"], qa=k["qa"]),
             us=dict(ts=u[:, 0], bid=ub, ask=ua, qb=np.nan_to_num(u[:, 7]), qa=np.nan_to_num(u[:, 17]), open=u[:, 1] == 1))
    for v in V.values():
        v["mid"], v["spread"] = (v["bid"] + v["ask"]) / 2, v["ask"] - v["bid"]
    return V


def jumps(d, V):
    """First moments a venue's mid is 2c+ away from its value 2s earlier (10s apart): both venues' path around it, signed by the move."""
    out = []
    for v, o in (("k", "us"), ("us", "k")):
        a, b = V[v], V[o]
        mv = a["mid"] - at(a["ts"], a["mid"], a["ts"] - 2)
        ok = (np.abs(mv) >= 0.02 - 1e-9) & (a["spread"] <= .03) & (a["ts"] > d["start"]) & (a["mid"] > .1) & (a["mid"] < .9)
        last = 0
        for i in np.flatnonzero(ok):
            t = a["ts"][i]
            if t - last < 10:
                continue
            last, s, tt = t, np.sign(mv[i]), t + np.array(STEPS)
            x, y = at(a["ts"], a["mid"], tt), at(b["ts"], b["mid"], tt)
            out.append([d["ev"], v] + list(100 * s * (x - x[0])) + list(100 * s * (y - y[0])))
    return out


def trades(d, V, venue, lat, live=True):
    """Every moment the other venue's mid beats this venue's ask: one row per episode start (30s apart a side), with the fill `lat` later at no worse a price."""
    a, b = V[venue], V["us" if venue == "k" else "k"]
    ts = np.union1d(a["ts"], b["ts"])
    ts = ts[(ts >= d["start"]) == live] if live is not None else ts
    if not len(ts):
        return []
    A = {c: at(a["ts"], a[c], ts) for c in ("bid", "ask", "mid", "qa", "qb", "spread")}
    B = {c: at(b["ts"], b[c], ts) for c in ("mid", "spread")}
    age_a, age_b = ts - at(a["ts"], a["ts"], ts), ts - at(b["ts"], b["ts"], ts)
    U = V["us"]
    op = at(U["ts"], U["open"].astype(float), ts)
    b5 = at(b["ts"], b["mid"], ts - 5)
    end, out = min(a["ts"][-1], b["ts"][-1]), []
    for j in (0, 1):
        ask = A["ask"] if j == 0 else 1 - A["bid"]
        f, f5 = (B["mid"], b5) if j == 0 else (1 - B["mid"], 1 - b5)
        edge = f - ask - FEE[venue] * ask * (1 - ask)
        ok = (edge >= 0) & (B["spread"] <= .03) & (A["spread"] > 0) & (A["spread"] <= .06) & (ask >= .05) & (ask <= .95) & (op == 1) & (age_a < 120) & (age_b < 120)
        last = 0
        for i in np.flatnonzero(ok):
            t = ts[i]
            if t - last < 30:
                continue
            last, t2 = t, t + lat
            p2, q2 = (at(a["ts"], a["ask"], t2), at(a["ts"], a["qa"], t2)) if j == 0 else (1 - at(a["ts"], a["bid"], t2), at(a["ts"], a["qb"], t2))
            w = lambda v, h: (lambda m: m if j == 0 else 1 - m)(at(v["ts"], v["mid"], t2 + h)) if t2 + h <= end + 5 else (d["pay"] if j == 0 else 1 - d["pay"])
            r = dict(ev=d["ev"], tour=d["tour"], start=d["start"], ts=t, j=j, venue=venue, lat=lat, edge=edge[i], ask=ask[i], fair=f[i], move=f[i] - f5[i], age_a=age_a[i], sp=A["spread"][i],
                     filled=bool(p2 <= ask[i] + 1e-9), px=float(p2), size=float(min(q2, 10)), pay=d["pay"] if j == 0 else 1 - d["pay"])
            out.append(r | {f"m{h}": float((w(a, h) + w(b, h)) / 2) for h in (60, 300, 1800)})
    return out


def work(f):
    d = pickle.loads(Path(f).read_bytes())
    V = mids(d)
    return jumps(d, V), [r for v in ("k", "us") for lat in (0.3, 1.5) for r in trades(d, V, v, lat)]


def stat(x, col, fee):
    c = x["size"] * (x.px + fee * x.px * (1 - x.px))
    p = x["size"] * x[col] - c
    r = p.sum() / c.sum()
    e = (p - r * c).groupby(x.ev).sum()
    se = np.sqrt((e ** 2).sum()) / c.sum()
    return f"{100 * r:+6.2f}% ({r / se if se else 0:+.1f})"


if __name__ == "__main__":
    o, part = Path(sys.argv[1]), sys.argv[2]
    with ProcessPoolExecutor(8) as ex:
        R = list(ex.map(work, sorted((o / part).glob("*.pkl")), chunksize=4))
    J = pd.DataFrame([r for a, _ in R for r in a])
    print("Cents moved since 2s before, around a 2c+ move in 2s (0 = when we see it):\n" + " " * 34 + "".join(f"{s:>7}s" for s in STEPS))
    for v, x in J.groupby(1):
        n = len(STEPS)
        for nm, c in (("itself", range(2, 2 + n)), ("the other venue", range(2 + n, 2 + 2 * n))):
            print(f"  {v:3}jumps {len(x):6}, {nm:16}" + "".join(f"{x[i].mean():8.2f}" for i in c))
    T = pd.DataFrame([r for _, b in R for r in b])
    T.to_parquet(o / f"taker_{part}.parquet")
    for (v, lat), x in T.groupby(["venue", "lat"]):
        print(f"\nBuy on {v}, order arrives {lat}s later. Edge after full fee vs the other venue's mid; returns at 60s, 5 min, 30 min, result (t)")
        for name, y in [(f"{lo}-{hi}c", x[x.edge.between(lo / 100, hi / 100, inclusive='left')]) for lo, hi in ((0, 1), (1, 2), (2, 4), (4, 8), (8, 99))] + [("1c+, just moved 1c+ in 5s", x[(x.edge >= .01) & (x.move >= .01)]), ("1c+, no recent move", x[(x.edge >= .01) & (x.move < .01)])]:
            z = y[y.filled & (y["size"] > 0)]
            if len(z) > 20:
                print(f"  {name:28}{len(y):6} signals {z.ev.nunique():4} matches  filled {len(z) / len(y):4.0%}  " + "  ".join(stat(z, c, FEE[v]) for c in ("m60", "m300", "m1800", "pay")))
