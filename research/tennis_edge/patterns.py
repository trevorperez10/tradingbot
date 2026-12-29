"""Do order patterns predict tennis prices on Polymarket US? One row a second in play, player 0's side, everything known at t; prices are the live US book (not the 1s Kalshi poll).

    arch -x86_64 .venv/bin/python research/tennis_edge/patterns.py OUT build dev | show
Train = matches starting Dec 3-6, check = Dec 7-8 (all inside DEV).
"""
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

np.seterr(divide="ignore", invalid="ignore")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from look import at, kalshi, ols  # noqa: E402

HS, LAT = (1, 5, 30, 60, 300), 0.3
SIZES = {"1-9": (0, 10), "10-99": (10, 100), "100-999": (100, 1000), "1000+": (1000, 1e12)}


def jumps(ts, mid):
    j = ts[np.abs(mid - at(ts, mid, ts - 1.0)) >= .02 - 1e-9]
    return j[np.r_[True, np.diff(j) > 3]] if len(j) else j


def rows(f, step=1.0):
    d = pickle.loads(Path(f).read_bytes())
    u, tr, k = d["us"], d["tr"], kalshi(d)
    ts = u[:, 0]
    if ts[-1] - d["start"] < 600 or len(tr) < 50:
        return None
    b, a = u[:, 2], u[:, 12]
    mid = (np.nan_to_num(b) + np.nan_to_num(a, nan=1)) / 2
    bq, aq = np.nan_to_num(u[:, 7:12]), np.nan_to_num(u[:, 17:22])
    jt = jumps(ts, mid)
    t = np.arange(max(d["start"], ts[0] + 120), ts[-1], step)
    if not len(jt) or not len(t):
        return None
    g = lambda x: at(ts, x, t)
    B, A = g(bq.sum(1)), g(aq.sum(1))
    med = lambda x: pd.Series(x).rolling(int(120 / step), min_periods=30).median().to_numpy()
    s = np.where(tr[:, 3] > .5, 1, -1)
    o = np.unique(tr[:, 0] * 2 + (s > 0), return_inverse=True)[1]                # one taker order = same time and side
    oq = np.bincount(o, tr[:, 2])[o]
    cum = lambda w: np.r_[0, np.cumsum(w)]
    flow = lambda w, h: (lambda c: c[np.searchsorted(tr[:, 0], t, side="right")] - c[np.searchsorted(tr[:, 0], t - h, side="right")])(cum(w))
    sq = lambda x: np.sign(x) * np.log1p(np.abs(x))
    X = dict(imb1=(g(bq[:, 0]) - g(aq[:, 0])) / (g(bq[:, 0]) + g(aq[:, 0])), imb5=(B - A) / (B + A), drain=np.clip(np.log((B + 1) / (med(B) + 1)) - np.log((A + 1) / (med(A) + 1)), -4, 4),
             flow1=sq(flow(s * tr[:, 2], 1)), flow3=sq(flow(s * tr[:, 2], 3)), flow10=sq(flow(s * tr[:, 2], 10)), flow60=sq(flow(s * tr[:, 2], 60)),
             ret1=100 * (g(mid) - at(ts, mid, t - 1)), ret5=100 * (g(mid) - at(ts, mid, t - 5)), ret30=100 * (g(mid) - at(ts, mid, t - 30)), ret300=100 * (g(mid) - at(ts, mid, t - 300)),
             gap=100 * (at(k["ts"], (k["bid"] + k["ask"]) / 2, t) - g(mid)), kimb=at(k["ts"], (k["qb"] - k["qa"]) / (k["qb"] + k["qa"]), t))
    for n, (lo, hi) in SIZES.items():
        X[f"size {n}"] = np.clip(flow(s * ((oq >= lo) & (oq < hi)), 10), -5, 5)
    X["round 100s"] = np.clip(flow(s * ((oq >= 100) & (np.abs(oq % 100) < 1e-6)), 10), -5, 5)
    i = np.searchsorted(jt, t, side="right") - 1
    p = pd.DataFrame(X).assign(ev=d["ev"], start=d["start"], t=t, mid=g(mid), spread=g(a - b), open=g(u[:, 1]), since=np.where(i >= 0, t - jt[np.maximum(i, 0)], 1e3), dep=(B + A) / med(B + A), pay=d["pay"])
    p["ask"], p["bid"] = at(ts, a, t + LAT), at(ts, b, t + LAT)
    nx = np.searchsorted(jt, t + LAT, side="right")
    p["nextjump"] = np.where(nx < len(jt), jt[np.minimum(nx, len(jt) - 1)] - t, 1e9)
    for h in HS:
        p[f"y{h}"] = np.where(t + LAT + h <= ts[-1] + 5, at(ts, mid, t + LAT + h), d["pay"])
    p = p[(p.open == 1) & p.mid.between(.12, .88) & (p.spread > 0) & (p.spread <= .06)]
    f32 = p.select_dtypes("float64").columns.difference(["t", "start"])
    return p.astype({c: "float32" for c in f32}) if len(p) else None


FEATS = ["imb1", "imb5", "drain", "flow1", "flow3", "flow10", "flow60", "ret1", "ret5", "ret30", "ret300", "gap", "kimb"] + [f"size {n}" for n in SIZES] + ["round 100s"]


def hazard(p):
    """Rough chance of a jump soon: table by time since the last one x depth left x spread, learned on the training matches."""
    return pd.cut(p.since, [-1, 5, 15, 25, 50, 80, 130, 1e9]).cat.codes * 100 + pd.cut(p.dep, [-1, .25, .6, 1.2, 1e9]).cat.codes * 10 + (p.spread > .015)


def show(o):
    p = pd.read_parquet(o / "patterns_dev.parquet").replace([np.inf, -np.inf], np.nan).fillna({c: 0 for c in FEATS})
    cut = pd.Timestamp("2026-12-07", tz="UTC").timestamp()
    tr, te = p[p.start < cut], p[p.start >= cut]
    print(f"train {tr.ev.nunique()} matches {len(tr):,} rows, check {te.ev.nunique()} matches {len(te):,} rows")
    H = tr.assign(h=hazard(tr), z=tr.nextjump <= 5).groupby("h").z.mean()
    for x in (tr, te):
        x.insert(0, "h", hazard(x).map(H).fillna(H.mean()).astype("float32"))
    print("\nEach pattern alone: cents the US mid moves next per 1 SD (t by match), train | check")
    for c in FEATS:
        s = f"  {c:12}"
        for x in (tr, te):
            sd = tr[c].std()
            for h in (5, 60, 300):
                b, se, _ = ols(100 * (x[f"y{h}"] - x.mid).to_numpy(float), [(x[c] / sd).to_numpy(float)], x.ev)
                s += f" {h}s {b[1]:+.3f} ({b[1] / se[1]:+5.1f})"
            s += "  |"
        print(s)
    print("\nWho trades just before a jump? Taker flow in the last 1s / 3s and the direction of the jump that starts within 1s (check matches)")
    for nm, x in (("train", tr), ("check", te)):
        j = x[x.nextjump <= 1]
        d = np.sign(j.y5 - j.mid)
        for c in ("flow1", "flow3", "drain", "imb1", "imb5", "gap", "ret1"):
            for lo in (0, 1.0):
                q = j[c].abs() > lo * tr[c].std()
                q &= d != 0
                print(f"  {nm} {c:6} |x| > {lo:.0f} SD: right {np.mean(np.sign(j[c][q]) == d[q]):.1%} of {q.sum()}", end="  ")
            print()
    M = lambda x: np.column_stack([x[FEATS].to_numpy(float), x[FEATS].to_numpy(float) * (x.h.to_numpy(float)[:, None])])
    print("\nRidge on all patterns plus patterns x jump risk. Buy the side it likes at the ask 0.3s later (full fee) or value it at mid; check matches")
    m, s = 0, M(tr).std(0)
    X = M(tr) / s
    for h in (5, 60, 300):
        y = 100 * (tr[f"y{h}"] - tr.mid).to_numpy(float)
        w = np.linalg.solve(X.T @ X + 1e3 * np.eye(X.shape[1]), X.T @ y)
        f = M(te) / s @ w
        yy = 100 * (te[f"y{h}"] - te.mid).to_numpy(float)
        print(f"  {h}s: out-of-sample R2 {1 - ((yy - f) ** 2).sum() / (yy ** 2).sum():.3%}; correlation {np.corrcoef(f, yy)[0, 1]:.3f}")
        for q in (.9, .99, .999):
            z = np.abs(f) >= np.quantile(np.abs(f), q)
            x, sg = te[z], np.sign(f[z])
            x = x.assign(sg=sg).groupby(["ev", (x.t // 30)]).first().reset_index(level=0)
            px = np.where(x.sg > 0, x.ask, 1 - x.bid)
            gain = 100 * (np.where(x.sg > 0, x[f"y{h}"], 1 - x[f"y{h}"]) - px)
            res = 100 * (np.where(x.sg > 0, x["pay"], 1 - x["pay"]) - px)
            fee = 100 * .0695 * px * (1 - px)
            se = lambda v: np.sqrt((pd.Series(v - v.mean()).groupby(x.ev.to_numpy()).sum() ** 2).sum()) / len(v)
            ok = ~np.isnan(gain)
            gain, res, fee, x = gain[ok], res[ok], fee[ok], x[ok]
            print(f"    top {1 - q:.1%}: {len(x):6} trades {x.ev.nunique()} matches, mid moves {np.mean(100 * x.sg * (x[f'y{h}'] - x.mid)):+.2f}c; buying at the ask {gain.mean():+.2f}c before fee ({gain.mean() / se(gain):+.1f}), {np.mean(gain - fee):+.2f}c after; to the result {np.mean(res - fee):+.2f}c +/- {se(res):.2f}")


if __name__ == "__main__":
    o = Path(sys.argv[1])
    if sys.argv[2] == "build":
        with ProcessPoolExecutor(6) as ex:
            pd.concat([x for x in ex.map(rows, sorted((o / sys.argv[3]).glob("*.pkl")), chunksize=4) if x is not None], ignore_index=True).to_parquet(o / f"patterns_{sys.argv[3]}.parquet")
    else:
        show(o)
