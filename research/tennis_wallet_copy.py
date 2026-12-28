"""Descriptive follow-up: is thestingsnake's gain left for a slow copier, after fees? (Seen after the profiles; a lead at best.)   python ... OUT"""
import sys
from pathlib import Path
import numpy as np, pandas as pd
from tennis_wallets import prepare
m, f, wm = prepare(Path(sys.argv[1])); cut = int(len(m) * .6); win = m.winner.to_numpy()
p0 = np.where(f.oi == 0, f.p, 1 - f.p).astype(float); f["d0"] = np.where(f.buy == (f.oi == 0), 1, -1)
f["cp"] = np.where(f.d0 == 1, p0, 1 - p0); f["won"] = ((f.d0 == 1) == (win[f.mid] == 0)).astype(float)
pr = f[f.taker][["mid", "ts", "d0", "cp", "q", "w"]].sort_values("ts")
def copies(w, h):
    g = f[(f.w == w) & f.taker][["mid", "ts", "d0", "q", "won", "cp"]].rename(columns={"cp": "own"})
    P = pr[pr.w != w].rename(columns={"ts": "t2", "cp": "y", "q": "q2"}).drop(columns="w")
    return pd.merge_asof(g.assign(k=g.ts + h).sort_values("k"), P, left_on="k", right_on="t2", by=["mid", "d0"], direction="forward", tolerance=300).dropna(subset="y")
def stat(r, fee, q):
    y = r.y; c = y + fee * y * (1 - y)
    x = pd.DataFrame({"mid": r.mid, "v": q * (r.won - c), "u": q * c}).groupby("mid").sum()
    k = x.v.sum() / x.u.sum(); se = np.sqrt(((x.v - k * x.u) ** 2).sum()) / x.u.sum()
    top = x.v.sort_values(ascending=False).head(10).sum()
    return f"{k:+.2%} ± {se:.2%} (t {k / se:.1f}, {len(x)} matches, top 10 matches " + (f"{top / x.v.sum():.0%} of profit)" if k > 0 else "n/a)")
for w, n in ((23, "thestingsnake"), (280, "SchruteBucks")):
    for h in (10, 60):
        r = copies(w, h)
        for lab, s in (("SELECT", r[r.mid < cut]), ("CHECK", r[r.mid >= cut])):
            for sz, q in (("his size", s.q), ("$10 a copy", 10 / s.y)):
                print(f"{n} {h}s {lab} {sz}:")
                for fl, fee in (("no fee", 0), ("global .03", .03), ("US rebated .021", .021), ("US full .0695 / Kalshi .07", .07)):
                    print(f"    {fl:28s}", stat(s, fee, q))
