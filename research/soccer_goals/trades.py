"""Is there a trade after a goal? Taker buys and resting orders, every cell counted. Exploration helper, imported by the study.

    arch -x86_64 .venv/bin/python -W ignore research/soccer_goals/trades.py PART

Signal at the close of minute k after the goal was seen, bought at the quote one full minute later (k + 1), spread up to 10c, fee paid. Held to the result, or sold at the quote 5 / 15 minutes later with the fee again."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import accuracy as C  # noqa: E402

fee = lambda p: .07 * p * (1 - p)
KS = (0, 1, 2, 3, 5, 10)
COLS = ["match", "m", "ko", "ticker", "kind", "role", "state", "minute", "psc", "volume", "fee", "league", "pay", "pre", "fair0", "hope", "fit0", "taken_back", "strike"]


def buys(d, k, limit=.10):
    """both sides of every market, bought k + 1 minutes after the goal: px, cost, profit held / after 5 / after 15 minutes; `up` = this side gained from the goal; `cheap` = how far under the model the price at k is"""
    out = []
    b, a, b1, a1 = (d[f"{s}{h}"].to_numpy(float) for h in (k, k + 1) for s in "ba")
    f = d[f"fair{k or 'm'}"].to_numpy(float)
    ft = d[f"fit{k or 'm'}"].to_numpy(float)
    for s in (1, -1):
        p0, p = (a, a1) if s > 0 else (1 - b, 1 - b1)
        ok = (a - b <= limit + 1e-6) & (a1 - b1 <= limit + 1e-6) & (a1 - b1 > 1e-6) & (p > .02) & (p < .98)
        x = d.loc[ok, COLS].copy()
        x["side"], x["px"], x["p0"], x["spr"], x["k"] = s, p[ok], p0[ok], (a - b)[ok], k
        x["mid"] = (a + b)[ok] / 2 if s > 0 else 1 - (a + b)[ok] / 2
        x["fair"], x["fit"] = (f[ok] if s > 0 else 1 - f[ok]), ft[ok]
        x["was"] = x["pre"] if s > 0 else 1 - x["pre"]
        x["should"] = x["hope"] if s > 0 else 1 - x["hope"]
        x["jump"], x["cheap"], x["short"] = x["mid"] - x["was"], x["fair"] - x["px"], x["should"] - x["mid"]
        c = x["px"] + fee(x["px"])
        x["cost"], x["hold"] = c, (x["pay"] if s > 0 else 1 - x["pay"]) - c
        for h in (5, 15):
            q = d[f"b{k + 1 + h}"].to_numpy(float)[ok] if s > 0 else 1 - d[f"a{k + 1 + h}"].to_numpy(float)[ok]
            q = np.where(np.isfinite(q), q, x["pay"] if s > 0 else 1 - x["pay"])
            x[f"out{h}"] = q - fee(q) - c
        out.append(x)
    return pd.concat(out, ignore_index=True)


def stat(x, c):
    r, s = C.mean(x[c].to_numpy(float), x["m"].to_numpy())
    return 100 * r, r / s if s else 0.0


def cells(z):
    """the splits listed in PLAN.md"""
    up = z["jump"]
    base = {"rose 3c+": up >= .03, "fell 3c+": up <= -.03, "rose 15c+": up >= .15, "fell 15c+": up <= -.15,
            "rose less than the model by 3c+": (up >= .03) & (z["short"] >= .03) & (z["fit0"] <= .025), "rose more than the model by 3c+": (up >= .03) & (z["short"] <= -.03) & (z["fit0"] <= .025),
            "fell more than the model by 3c+": (up <= -.03) & (z["short"] >= .03) & (z["fit0"] <= .025), "fell less than the model by 3c+": (up <= -.03) & (z["short"] <= -.03) & (z["fit0"] <= .025),
            "2c+ under the match's other prices": (z["cheap"] >= .02) & (z["fit"] <= .025), "4c+ under them": (z["cheap"] >= .04) & (z["fit"] <= .025), "all": up.notna()}
    split = {"": pd.Series("", z.index), "state": z["state"], "minute": pd.cut(z["minute"], [-1, 25, 50, 80, 95, 200]).astype(str), "scorer": pd.cut(z["psc"], [0, .15, .3, .5, .7, 1]).astype(str),
             "price": pd.cut(z["px"], [0, .1, .25, .5, .75, .9, 1]).astype(str), "spread": pd.cut(z["spr"], [0, .015, .03, .06, .11]).astype(str)}
    for r, i in z.groupby("role").indices.items():
        w = z.iloc[i]
        for bn, bm in base.items():
            y = w[bm.iloc[i].to_numpy()]
            for sn, sv in split.items():
                for v, j in y.groupby(sv.loc[y.index]).indices.items():
                    q = y.iloc[j]
                    if q["m"].nunique() >= 60:
                        yield (r, bn, sn, v), q


def scan(d):
    rows = []
    for k in KS:
        z = buys(d, k)
        for key, q in cells(z):
            for c in ("hold", "out5", "out15"):
                r, t = stat(q, c)
                rows.append((k, *key, c, r, t, len(q), q["m"].nunique()))
    return pd.DataFrame(rows, columns=["k", "role", "base", "split", "value", "exit", "c", "t", "n", "matches"])


if __name__ == "__main__":
    o = C.OUT / sys.argv[1]
    d = C.load(o)
    s = scan(d)
    s.to_parquet(o / "scan.parquet")
    pd.set_option("display.width", 220)
    print(f"{len(s):,} cells; t >= 3: {(s.t >= 3).sum()}, t >= 2: {(s.t >= 2).sum()} (chance ~{.0228 * len(s):.0f}), t <= -2: {(s.t <= -2).sum()}; median {s.c.median():+.2f}c, held only {s[s.exit == 'hold'].c.median():+.2f}c")
    print(s.sort_values("t", ascending=False).head(40).round(2).to_string())
    print("\nplain: every role, all splits off, held / out after 5 / 15")
    p = s[(s.split == "")].assign(x=lambda v: v.c.map("{:+.2f}".format) + " (" + v.t.map("{:+.1f}".format) + ")")
    print(p.pivot_table(index=["role", "base", "exit"], columns="k", values="x", aggfunc="first").to_string())
