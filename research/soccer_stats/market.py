"""Idea 1 and 3: do shots, corners and rest days add anything to the bookmakers' closing price? Fitted on 2021/22 - 2023/24, read on EXPLORE (2024/25) or `held` (2025/26 - Nov 20 2026).

    arch -x86_64 .venv/bin/python research/soccer_stats/market.py OUT explore|held"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import COLS, L, by, context, devig, logit, logloss, ratings, read, sig  # noqa: E402

K = dict(goals=.02, sot=.03, shots=.05, corners=.03)                          # chosen on FIT by how well each forecasts winners
FEATS = dict(goals=["goals"], sot=["sot"], shots=["shots"], corners=["corners"], sot_vs_goals=["sot", "goals"], all=["goals", "sot", "shots", "corners"], rest=["rest"])


def table(out):
    d = read(out / "fd")
    d = d.join(context(d))
    for s in K:
        r = ratings(d, s, K[s])
        d[f"{s}_d"], d[f"{s}_t"] = r[:, 0] - r[:, 1], r[:, 0] + r[:, 1]
    d["rest_d"], d["rest_t"] = (d.rest_h - d.rest_a) / 7, (d.rest_h + d.rest_a) / 14 - 1
    d[["ph", "pd", "pa"]] = devig(d.AvgCH, d.AvgCD, d.AvgCA)
    d["po"] = devig(d["AvgC>2.5"], d["AvgC<2.5"])[:, 0]
    d["yh"], d["ya"], d["yo"] = (d.FTHG > d.FTAG) * 1.0, (d.FTHG < d.FTAG) * 1.0, (d.FTHG + d.FTAG > 2.5) * 1.0
    return d[(d.played >= 10) & d.ph.notna() & d.po.notna()]


def main(out, part):
    d = table(out)
    f = d[d.season.isin(["2122", "2223", "2324"])]
    x = d[d.season == "2425"] if part == "explore" else d[d.season.isin(["2526", "2627"]) & (d.day < "2026-11-21")]
    print(part, "fit", len(f), "read", len(x))
    for y, p, k in (("yh", "ph", "_d"), ("ya", "pa", "_d"), ("yo", "po", "_t")):
        cm, _ = logit(f[y].to_numpy(), np.column_stack([np.ones(len(f)), L(f[p])]))
        M = sig(np.column_stack([np.ones(len(x)), L(x[p])]) @ cm)
        print(f"{y}: market slope {cm[1]:.3f}, log loss {logloss(x[y], M).mean():.4f}")
        for n, c in FEATS.items():
            z = [np.column_stack([np.ones(len(q)), L(q[p])] + [q[s + k] for s in c]) for q in (f, x)]
            b, s = logit(f[y].to_numpy(), z[0])
            m, e = by(logloss(x[y], M) - logloss(x[y], sig(z[1] @ b)), x.day)
            o = [logit(q[y].to_numpy(), np.column_stack([np.ones(len(q))] + [q[t + k] for t in c]))[0] for q in (f,)][0]
            alone = logloss(x[y], sig(np.column_stack([np.ones(len(x))] + [x[t + k] for t in c]) @ o)).mean()
            print(f"   {n:<13} saved {1e4 * m:+6.2f}e-4 +/- {1e4 * e:.2f} (t {m / e:+.1f}); fit coef " + " ".join(f"{q} {u:+.3f} (t {u / v:+.1f})" for q, u, v in zip(c, b[2:], s[2:])) + f"; alone {alone:.4f}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
