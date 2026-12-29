"""Do jump timing and book patterns improve the 3c esports quotes (global Polymarket as the leader)? The frozen strategy itself is untouched; this compares variants.

    arch -x86_64 .venv/bin/python research/tennis_edge/esports.py OUT build | dev | more        (`dev` = matches starting before Dec 13 2026)
"""
import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "triangulation"), str(HERE.parents[1])]
import maker as Q  # noqa: E402
from look import at  # noqa: E402

DIRS = [Path("/var/tmp/tri/first"), Path("/var/tmp/orderflow/esports")]
CUT = pd.Timestamp("2026-12-13", tz="UTC").timestamp()


def lv(s):
    a = np.full((5, 2), np.nan)
    x = json.loads(s or "[]")[:5]
    if x:
        a[:len(x)] = np.array([r[:2] for r in x], float)
    return a.T.ravel()


def build(o, dirs=DIRS):
    import net as N
    (o / "es").mkdir(exist_ok=True)
    for d in dirs:
        game = pd.read_csv(d / "links.csv.gz").set_index("cid")["game"]
        for m in N.load(d, "all", exchange_time=True):
            s = m.side0 == 0                                           # is global's team 0 the long side?
            g = [m.g[j][["ts", "bid", "ask"]].astype(float).to_numpy() for j in ((0, 1) if s else (1, 0))]
            if not len(g[0]) or not len(g[1]) or not len(m.trades):
                continue
            u = np.array([np.r_[r.ts, r.state == "MARKET_STATE_OPEN", lv(r.bids), lv(r.asks)] for r in m.us.itertuples()])
            tr = np.column_stack([m.trades.ts, m.trades.price, m.trades.qty, m.trades.taker_side.eq("ORDER_SIDE_BUY")]).astype(float)
            pay = .5 if m.result == -1 else float((m.result == 0) == s)
            (o / "es" / f"{m.cid}.pkl").write_bytes(pickle.dumps(dict(ev=m.cid, tour=game[m.cid], start=m.start_ts, pay=pay, g0=g[0], g1=g[1], us=u, tr=tr, up=m.up)))
        print(d, len(list((o / "es").glob("*.pkl"))), flush=True)


BOTH = [("us", 2), ("g", 2)]
MORE = {"the rule": {}, "pause 2s after either jump": dict(pause=BOTH), "pause 5s after either jump": dict(pause=[("us", 5), ("g", 5)]), "pause + book 50%": dict(pause=BOTH, deep=.5), "pause + agree 2c": dict(pause=BOTH, agree=.02),
        "pause + book 50% + agree 2c": dict(pause=BOTH, deep=.5, agree=.02), "pause + book 50% + agree 3c": dict(pause=BOTH, deep=.5, agree=.03), "book 50% + agree 2c": dict(deep=.5, agree=.02), "agree within 3c": dict(agree=.03), "pause + book 50%, 1s delay": dict(pause=BOTH, deep=.5, lat=1.0), "the rule, 1s delay": dict(lat=1.0)}


def fair(g, t):
    m = np.where((g[:, 2] - g[:, 1] <= .04 + 1e-9) & (g[:, 1] > 0), (g[:, 1] + g[:, 2]) / 2, np.nan)
    return at(g[:, 0], m, t)


C = {"the rule": {}, "pause 2s after a US jump": dict(pause=("us", 2)), "pause 2s after a global jump": dict(pause=("g", 2)), "pause 10s after a global jump": dict(pause=("g", 10)), "pull if book < 25% of usual": dict(deep=.25), "pull if book < 50%": dict(deep=.5),
     "lean 0.5c on US imbalance": dict(imb=.005), "lean 1c on US imbalance": dict(imb=.01), "lean 2c on US imbalance": dict(imb=.02), "lower of global and US": dict(low=1), "agree within 2c": dict(agree=.02), "agree within 1c": dict(agree=.01), "lower of both, agree 1c, 4c": dict(low=1, agree=.01, k=.04), "4c": dict(k=.04)}


def work(a):
    f, C = a
    d = pickle.loads(Path(f).read_bytes())
    u = d["us"]
    ts0 = np.union1d(d["g0"][:, 0], d["g1"][:, 0])
    ts = np.union1d(ts0, u[:, 0])
    F = [fair(d["g0"], ts), fair(d["g1"], ts)]
    g = lambda x: at(u[:, 0], x, ts)
    ub, ua = g(u[:, 2]), g(u[:, 12])
    U = np.where(ua - ub <= .04 + 1e-9, (ub + ua) / 2, np.nan)
    qb, qa = g(u[:, 7]), g(u[:, 17])
    imb = np.nan_to_num((qb - qa) / (qb + qa))
    D = g(np.nansum(u[:, 7:12], 1) + np.nansum(u[:, 17:22], 1))
    grid = np.arange(ts[0], ts[-1] + 1, 5.0)
    dep = D / np.maximum(at(grid, pd.Series(at(ts, D, grid)).rolling(24, min_periods=6).median().to_numpy(), ts), 1)
    ups = np.array(d["up"])
    i = np.searchsorted(ups[:, 0], ts, side="right") - 1
    up = (i >= 0) & (ts < ups[np.maximum(i, 0), 1])
    um = (np.nan_to_num(ub) + np.nan_to_num(ua, nan=1)) / 2
    J = {n: ts[np.abs(m - at(ts, m, ts - 1.0)) >= .02 - 1e-9] for n, m in (("us", um), ("g", F[0]))}
    out = []
    for name, c in C.items():
        pauses = [c["pause"]] if isinstance(c.get("pause"), tuple) else c.get("pause", [])
        extra = np.unique(np.concatenate([J[v] + s for v, s in pauses])) if pauses else np.empty(0)
        t = np.union1d(ts, extra) if len(extra) else ts
        n = np.searchsorted(ts, t, side="right") - 1
        k, r, ok = c.get("k", .03), [], up[n].copy()
        for j in (0, 1):
            uj, l = (U if j == 0 else 1 - U), (1 if j == 0 else -1)
            f0 = F[j][n]
            x = np.fmin(f0, uj[n]) if c.get("low") else f0
            x = x + l * c.get("imb", 0) * imb[n] - k
            good = ok & (f0 >= .15 - 1e-9) & (f0 <= .85 + 1e-9)
            if c.get("agree"):
                good &= np.abs(f0 - uj[n]) <= c["agree"] + 1e-9
            if c.get("deep"):
                good &= dep[n] >= c["deep"]
            for v, s in pauses:
                jt = J[v]
                q = np.searchsorted(jt, t, side="right") - 1
                good &= ~((q >= 0) & (t - (jt[np.maximum(q, 0)] if len(jt) else 0) < s - 1e-9))
            r.append(np.where(good, x, np.nan))
        e = np.column_stack([t + c.get("lat", .25), *r])
        same = np.r_[False, np.all((e[1:, 1:] == e[:-1, 1:]) | (np.isnan(e[1:, 1:]) & np.isnan(e[:-1, 1:])), axis=1)]
        z, sent = Q.engine(e[~same], u, d["tr"], through=c.get("through", 0))
        if not len(z):
            continue
        z = pd.DataFrame(z, columns=["ts", "j", "price", "contracts"])
        for h in (5, 300, 1800):
            z[f"m{h}"] = np.nan
            for j in (0, 1):
                G = d[f"g{j}"]
                mk = (np.nan_to_num(G[:, 1]) + np.nan_to_num(G[:, 2], nan=1)) / 2
                w = z.j == j
                z.loc[w, f"m{h}"] = np.where(z.ts[w] + h <= G[-1, 0] + 5, at(G[:, 0], mk, z.ts[w].to_numpy() + h), d["pay"] if j == 0 else 1 - d["pay"])
        z["payout"] = np.where(z.j == 0, d["pay"], 1 - d["pay"])
        out.append(z.assign(ev=d["ev"], tour=d["tour"], start=d["start"], cell=name, sent=sent))
    return out


def run(o, part, C=C):
    Q.build_lib()
    fs = [f for f in sorted((o / "es").glob("*.pkl"))]
    st = {f: pickle.loads(f.read_bytes())["start"] for f in fs}
    fs = [f for f in fs if (st[f] < CUT) == (part == "dev")]
    with ProcessPoolExecutor(8) as ex:
        rows = [y for x in ex.map(work, [(f, C) for f in fs], chunksize=4) for y in x]
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def versus(f, name, col="payout"):
    """Variant minus the rule, dollars by match on the same matches: difference in return, joint error."""
    a, b = f[f.cell == name], f[f.cell == "the rule"]
    ra, rb = Q.roi(a, col)[0], Q.roi(b, col)[0]
    e = lambda x, r: (x.contracts * (x[col] - x.price * (1 + r))).groupby(x.ev).sum() / (x.contracts * x.price).sum()
    d = e(a, ra).sub(e(b, rb), fill_value=0)
    return ra - rb, float(np.sqrt((d ** 2).sum()))


def table(f, days):
    for n in f.cell.unique():
        d, se = versus(f, n)
        m, ms = versus(f, n, "m1800")
        print(f"{n:32}", Q.line(f[f.cell == n], days), "" if n == "the rule" else f" vs rule: result {100 * d:+.2f} ({d / se:+.1f}), 30 min {100 * m:+.2f} ({m / ms:+.1f})")


if __name__ == "__main__":
    o = Path(sys.argv[1])
    build(o) if sys.argv[2] == "build" else table(run(o, "dev", MORE if sys.argv[2] == "more" else C), 10.5)
