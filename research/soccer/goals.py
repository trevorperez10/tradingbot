"""Around goals: how prices move after one, and resting bids only in the quiet minute after it. EARLIER matches unless told otherwise. Descriptive / exploration.

    arch -x86_64 .venv/bin/python research/soccer/goals.py OUT dev

A goal is read from prices: any of a match's three Kalshi mids moves 6c+ within 10 seconds, at least 90 seconds after the last such move. The time used is when the move had been seen."""
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quotes as S  # noqa: E402
from quotes import Q, at  # noqa: E402

BIG, SPAN, GAP = .06, 10.0, 90.0
HS = (15, 30, 60, 120, 300, 900)


def goals(d):
    t = []
    for k in [d["k0"][:, [0, 1, 3]], *d["others"]]:
        m = np.where(np.isfinite(k[:, 1]) & np.isfinite(k[:, 2]) & (k[:, 2] - k[:, 1] <= .1), (k[:, 1] + k[:, 2]) / 2, np.nan)
        t.append(k[np.abs(m - at(k[:, 0], m, k[:, 0] - SPAN)) >= BIG - 1e-9, 0])
    t = np.sort(np.concatenate(t))
    out = []
    for x in t[t >= d["start"]]:
        if not out or x - last > GAP:
            out.append(x)
        last = x
    return np.array(out)


def work(a):
    f, cells, up = a
    d = pickle.loads(Path(f).read_bytes())
    x, out, path = S.Book(d, up), [], []
    g = goals(d)
    if not len(g):
        return pd.DataFrame(), pd.DataFrame()
    end = min(d["k0"][-1, 0], d["us"][-1, 0])
    lv = lambda v, t: np.where(t <= end, at(x.ts, v, t), d["pay"])
    km, um = (np.nan_to_num(x.kb) + np.nan_to_num(x.ka, nan=1)) / 2, x.mid
    for t in g:
        r = dict(ev=d["ev"], slug=d["slug"], draw=d["draw"], start=d["start"], t=t, minute=(t - d["start"]) / 60, pay=d["pay"], k_before=at(x.ts, km, t - SPAN - 5), u_before=at(x.ts, um, t - SPAN - 5),
                 ub=at(x.ts, x.ub, t + 15), ua=at(x.ts, x.ua, t + 15), kb=at(x.ts, x.kb, t + 15), ka=at(x.ts, x.ka, t + 15))
        r = {k: float(v) if isinstance(v, np.ndarray) else v for k, v in r.items()}
        for h in HS:
            r[f"k{h}"], r[f"u{h}"] = float(lv(km, t + h)), float(lv(um, t + h))
        path.append(r)
    jt = x.jt
    for name, c in cells.items():
        x.jt = np.sort(g) if c.get("goal") else jt
        r, sent = Q.engine(Q.quotes(x, c), d["us"], d["tr"], **{k: c[k] for k in ("band", "skew", "net", "size", "through") if k in c})
        if len(r):
            out.append(x.marks(r).assign(cell=name, sent=sent, slug=d["slug"]))
    return pd.DataFrame(path), pd.concat(out) if out else pd.DataFrame()


def run(o, part, cells):
    Q.build_lib()
    up, fs = Q.ups(o), sorted((o / part).glob("*.pkl"))
    with ProcessPoolExecutor(8) as ex:
        a, b = zip(*ex.map(work, [(f, cells, up) for f in fs], chunksize=4))
    return pd.concat(a, ignore_index=True), pd.concat(b, ignore_index=True)


DESIGNS = {f"{a} {k}c, {lo}-{hi}s after a goal": dict(anchor=a, k=k / 100, goal=1, window=(lo, hi)) for a in ("low", "avg") for k in (1, 2, 4) for lo, hi in ((5, 60), (15, 60), (15, 120), (120, 1e9))}
DESIGNS |= {f"join best, {lo}-{hi}s after a goal": dict(anchor="low", k=0, best=1, band=0, goal=1, window=(lo, hi)) for lo, hi in ((5, 60), (15, 120))}

if __name__ == "__main__":
    o, part = Path(sys.argv[1]), sys.argv[2]
    p, f = run(o, part, DESIGNS)
    p.to_parquet(o / f"goals_{part}.parquet")
    f.to_parquet(o / f"goal_fills_{part}.parquet")
    print(f"{p.groupby('ev').t.nunique().sum()} goals on {p.ev.nunique()} matches")
    p["up"] = np.sign(p.k15 - p.k_before)
    q = p[(p.k15 - p.k_before).abs() >= .03]
    print("after the first 15 seconds, does the price keep going the same way? cents, t by match")
    sp = {"all": q.ev == q.ev, "outcome up": q.up > 0, "outcome down": q.up < 0, "draw market": q.draw, "team markets": ~q.draw, "before minute 60": q.minute < 77, "after minute 60": q.minute >= 77, "upset (rise from under 35c)": (q.up > 0) & (q.k_before < .35), "favourite scores (from 50c+)": (q.up > 0) & (q.k_before >= .5)}
    for v in "ku":
        for n, m in sp.items():
            z, s = q[m], f"  {'Kalshi' if v == 'k' else 'PM US':7}{n:30}{m.sum():5}"
            for h in (*HS[1:], "pay"):
                y = 100 * z.up * ((z.pay if h == "pay" else z[f"{v}{h}"]) - z[f"{v}15"])
                e = (y - y.mean()).groupby(z.ev).sum()
                s += f"  {h}: {y.mean():+.2f} ({y.mean() / (np.sqrt((e ** 2).sum()) / len(y)):+.1f})"
            print(s)
    for n in DESIGNS:
        x = f[f.cell == n]
        if x.ev.nunique() > 10:
            print(f"{n:34}", Q.line(x, S.DAYS[part]))
