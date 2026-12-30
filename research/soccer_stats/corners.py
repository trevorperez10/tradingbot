"""Expected corners from past corners, shots and the match's favourite. Fitted on football-data.co.uk matches; odds used are the ones collected days before kick-off (Avg*), so nothing later is used.

    arch -x86_64 .venv/bin/python research/soccer_stats/corners.py OUT          # how good is the forecast on seasons it never saw?"""
import sys
from math import lgamma
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import L, by, context, devig, ratings, read  # noqa: E402

TOP = ["E0", "SP1", "D1", "I1", "F1"]


def table(out):
    d = read(out / "fd")
    d = d.join(context(d))
    for s, k in dict(corners=.02, shots=.03, sot=.03).items():
        r = ratings(d, s, k)
        d[f"{s}_h"], d[f"{s}_a"], d[f"{s}_avg"] = r[:, 0], r[:, 1], r[:, 2]
    p = devig(d.AvgH, d.AvgD, d.AvgA)
    d["sup"], d["over"] = np.log(p[:, 0] / p[:, 2]), L(devig(d["Avg>2.5"], d["Avg<2.5"])[:, 0])
    return d[(d.played >= 10) & d["sup"].notna() & d["over"].notna() & d.HC.notna() & d.AC.notna()].reset_index(drop=True)


def design(d, home, use="all"):
    s = 1 if home else -1
    a, b = ("h", "a") if home else ("a", "h")
    z = [np.ones(len(d)), np.log(d.corners_avg / 2)]
    if use in ("all", "own"):
        z += [d[f"corners_{a}"], d[f"corners_{b}"]]
    if use == "all":
        z += [d[f"shots_{a}"], d[f"shots_{b}"], s * d["sup"], d["sup"] ** 2, d["over"]]
    return np.column_stack(z)


def poisson(y, X, steps=25):
    b = np.zeros(X.shape[1])
    b[0] = np.log(y.mean())
    for _ in range(steps):
        m = np.exp(X @ b)
        H = (X * m[:, None]).T @ X + 1e-6 * np.eye(len(b))
        b = b + np.linalg.solve(H, X.T @ (y - m))
    return b, np.sqrt(np.diag(np.linalg.inv(H)))


class Model:
    def __init__(self, f, use="all"):
        self.use = use
        self.b = [poisson(f[c].to_numpy(float), design(f, h, use)) for c, h in (("HC", True), ("AC", False))]
        m = self.mean(f)
        y = f[["HC", "AC"]].to_numpy(float)
        over = lambda y, m: max(((y - m) ** 2 - m).sum() / (m ** 2).sum(), 1e-6)       # variance = m + alpha m^2
        self.alpha = over(y[:, 0], m[:, 0]), over(y[:, 1], m[:, 1]), over(y.sum(1), m.sum(1))

    def mean(self, d):
        return np.column_stack([np.exp(design(d, h, self.use) @ b) for h, (b, _) in zip((True, False), self.b)])


def at_least(n, m, alpha):
    """Chance of n or more when the count is negative binomial with mean m."""
    r = 1 / alpha
    return 1 - sum(np.exp(lgamma(j + r) - lgamma(r) - lgamma(j + 1) + r * np.log(r / (r + m)) + j * np.log(m / (r + m))) for j in range(int(n)))


def main(out):
    d = table(out)
    f, x = d[d.season <= "2425"], d[(d.season >= "2526") & (d.day < "2026-10-09")]
    print(f"fit {len(f)}, read {len(x)} (2025/26 to Oct 8 2026)")
    y = x[["HC", "AC"]].to_numpy(float)
    for use in ("none", "own", "all"):
        M = Model(f, use)
        m = M.mean(x)
        t, T = m.sum(1), y.sum(1)
        g, G = m[:, 0] - m[:, 1], y[:, 0] - y[:, 1]
        sl = [np.polyfit(a, b, 1)[0] for a, b in ((t, T), (g, G))]
        print(f"  {use:<5} total: corr {np.corrcoef(t, T)[0, 1] if use != 'none' else 0:.3f} slope {sl[0]:.2f} rms {np.sqrt(((T - t) ** 2).mean()):.3f} (spread of forecast {t.std():.2f}); difference: corr {np.corrcoef(g, G)[0, 1]:.3f} slope {sl[1]:.2f}; overdispersion {np.round(M.alpha, 3)}")
        top = x["div"].isin(["E0", "SP1"]).to_numpy()
        print(f"        EPL + La Liga: total corr {np.corrcoef(t[top], T[top])[0, 1]:.3f} mean error {(T - t)[top].mean():+.2f}; difference corr {np.corrcoef(g[top], G[top])[0, 1]:.3f}")
    print("  home:", " ".join(f"{b:+.3f} (t {b / s:+.1f})" for b, s in zip(*M.b[0])))
    print("  away:", " ".join(f"{b:+.3f} (t {b / s:+.1f})" for b, s in zip(*M.b[1])))
    for n in (8, 9, 10, 11, 12):
        p = np.array([at_least(n, a, M.alpha[2]) for a in t])
        print(f"  {n}+ corners: forecast {p.mean():.3f}, happened {(T >= n).mean():.3f}; saves {1e4 * by((T.__ge__(n) - (T >= n).mean()) ** 2 - ((T >= n) - p) ** 2, x.day)[0]:+.1f}e-4 of squared error vs the average rate")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
