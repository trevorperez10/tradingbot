"""Look for patterns: every feature, cut into bands, by market kind and phase, against what a taker or a resting order would have made afterwards. Exploration; every cell is counted.

    arch -x86_64 .venv/bin/python research/soccer_alpha/mine.py single OUT NAME       # one feature at a time
    arch -x86_64 .venv/bin/python research/soccer_alpha/mine.py pairs OUT NAME        # two at a time

Payoffs a contract, in dollars (a market's YES side unless said):
  buy / sell     taker, at the quote one minute later, fee included, valued at the later mid (m5, m15, m60) or the result (pay)
  bid / offer    resting at the best price for the next minute, filled only by a trade past it
  bid+ / offer+  the same, one cent better than the best price (spread of 2c or more)
Errors by match."""
import itertools
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

fee = lambda p: .07 * p * (1 - p)
GROUPS = dict(team=["GAME"], draw=[], total=["TOTAL"], spread=["SPREAD"], btts=["BTTS"], half=["1H", "1HTOTAL", "1HSPREAD", "1HBTTS", "2H", "2HTOTAL", "2HSPREAD", "2HBTTS"], score=["SCORE", "1HSCORE"],
              teamtotal=["TEAMTOTAL"], player=["GOAL", "FIRSTGOAL", "AST", "SOA", "FTTS"], other=["ADVANCE", "CORNERS", "TCORNERS"])


def read(o, name, columns=None):
    d = pd.read_parquet(o / f"panel_{name}.parquet", columns=columns)
    k = d["kind"].astype(str).to_numpy()
    g = np.full(len(d), "none", "U9")
    for n, v in GROUPS.items():
        g[np.isin(k, v)] = n
    tie = np.asarray(d["ticker"].cat.categories.str.endswith("-TIE"))[d["ticker"].cat.codes]
    g[(k == "GAME") & tie] = "draw"
    d["g"] = pd.Categorical(g)
    d["m"] = d["match"].cat.codes.astype("int32")
    d["mid"], d["spr"] = (d["bid"] + d["ask"]) / 2, ((d["ask"] - d["bid"]) * 100).round().astype("float32")
    d["phase"] = pd.cut(d["minute"], [-999, -61, -1, 48, 63, 95, 9999], labels=["3-1h before", "last hour", "first half", "half time", "to minute 80", "late"])
    d["surge"] = d["vol1"] / (d["vol30"] / 30 + 1)
    d["lflow5"], d["lflow30"] = d["flow5"] / (d["vol5"] + 1), d["flow30"] / (d["vol30"] + 1)
    d["opening"] = (d["doi5"] / (d["vol5"] + 1)).clip(-1, 1)
    d["off1"] = d["sum3"] - 1
    d["behind"] = d["st"].clip(upper=200).astype("float32")
    return d


def payoffs(d, h):
    """{name: (used mask, profit a contract, price paid)}"""
    v, b, a, b1, a1 = d[h].to_numpy(), d["bid"].to_numpy(), d["ask"].to_numpy(), d["bid1"].to_numpy(), d["ask1"].to_numpy()
    lo, hi, mf = d["lo1"].to_numpy(), d["hi1"].to_numpy(), d["fee"].to_numpy()
    e, w = 1e-4, a - b >= .02 - 1e-4
    out = {"buy": ((a1 > .005) & (a1 < .995), v - a1 - fee(a1), a1), "sell": ((b1 > .005) & (b1 < .995), b1 - v - fee(b1), 1 - b1)}
    for n, m, p, s in (("bid", b > .005, b, 1), ("bid+", w, b + .01, 1), ("offer", a < .995, a, -1), ("offer+", w, a - .01, -1)):
        out[n] = (m & ((lo < p - e) if s > 0 else (hi > p + e)), s * (v - p) - mf * p * (1 - p), p if s > 0 else 1 - p)
    return out


def cells(code, n, match, x, half):
    """mean, t (by match), rows, matches, and the two halves' means for each cell code."""
    ok = (code >= 0) & np.isfinite(x)
    c, m, x, h = code[ok].astype("int64"), match[ok].astype("int64"), x[ok].astype("float64"), half[ok]
    M = int(match.max()) + 1
    k = c * M + m
    u, inv = np.unique(k, return_inverse=True)
    s, q = np.bincount(inv, x), np.bincount(inv).astype(float)
    cu = u // M
    N, S = np.bincount(cu, q, n), np.bincount(cu, s, n)
    mu = S / np.maximum(N, 1)
    r = s - q * mu[cu]
    se = np.sqrt(np.bincount(cu, r * r, n)) / np.maximum(N, 1)
    hh = [np.bincount(c[h == i], x[h == i], n) / np.maximum(np.bincount(c[h == i], minlength=n), 1) for i in (0, 1)]
    return pd.DataFrame(dict(mean=100 * mu, t=np.where(se > 0, mu / np.where(se > 0, se, 1), 0), rows=N, matches=np.bincount(cu, minlength=n), a=100 * hh[0], b=100 * hh[1]))


FEATURES = ["mid", "spr", "ret1", "ret5", "ret15", "ret60", "vol1", "vol5", "vol30", "surge", "lflow5", "lflow30", "flow1", "opening", "dipb", "popa", "popb", "dipa", "behind", "off1", "gjump", "sj", "age", "volume_so_far", "lead_side", "goals"]


def bands(x, k=8):
    """integer band per row; quantile edges, ties merged; -1 for missing."""
    f = np.isfinite(x)
    if not f.any():
        return np.full(len(x), -1), []
    s = x[f][:: max(1, f.sum() // 400_000)]
    e = np.unique(np.quantile(s, np.linspace(0, 1, k + 1)))
    if len(e) < 3:
        v = np.unique(s)
        e = np.r_[v[0], (v[:-1] + v[1:]) / 2, v[-1]] if len(v) < 12 else e
    if (s == 0).mean() > .3:
        nz = s[s != 0]
        e = np.unique(np.r_[s.min(), np.quantile(nz[nz < 0], [.33, .67]) if (nz < 0).any() else [], -1e-6, 1e-6, np.quantile(nz[nz > 0], [.33, .67]) if (nz > 0).any() else [], s.max()])
    c = np.clip(np.searchsorted(e, x, side="right") - 1, 0, len(e) - 2)
    return np.where(f, c, -1), e


def prepare(o, name):
    d = read(o, name)
    d["volume_so_far"] = d["oi"]
    d["lead_side"] = d["lead"].astype("float32")
    d["half"] = (d["ko"] > d.drop_duplicates("match")["ko"].median()).astype("int8")
    return d


def scan(d, by, feats, least=60, rows=300, hs=("m5", "m60", "pay")):
    out, g = [], d.groupby(by, observed=True).ngroup().to_numpy()
    lab = d.assign(_g=g).drop_duplicates("_g").set_index("_g")[by].astype(str).agg(" / ".join, axis=1)
    m, half = d["m"].to_numpy(), d["half"].to_numpy()
    P = {h: payoffs(d, h) for h in hs}
    for f in feats:
        f = (f,) if isinstance(f, str) else f
        code, n, E = g.copy(), g.max() + 1, []
        for q in f:
            c, e = bands(d[q].to_numpy().astype("float32"), 8 if len(f) == 1 else 5)
            E.append(e)
            k = max(len(e) - 1, 1)
            code, n = np.where((code < 0) | (c < 0), -1, code * k + c), n * k
        for h in hs:
            for a, (ok, x, _) in P[h].items():
                z = cells(np.where(ok, code, -1), n, m, x, half)
                z = z[(z["matches"] >= least) & (z["rows"] >= rows)]
                for i, r in z.iterrows():
                    j, t = i, []
                    for q, e in zip(f[::-1], E[::-1]):
                        k = max(len(e) - 1, 1)
                        t.append(f"{q} {e[j % k]:.3g}..{e[j % k + 1]:.3g}" if len(e) > 1 else q)
                        j //= k
                    out.append((lab[j], " & ".join(t[::-1]), a, h, *r))
    return pd.DataFrame(out, columns=["group", "cell", "act", "h", "mean", "t", "rows", "matches", "a", "b"])


def show(z, n=25):
    for (a, h), x in z.groupby([z["act"].isin(["buy", "sell"]).map({True: "taker", False: "resting"}), "h"]):
        good = x[(x["a"] > 0) & (x["b"] > 0)]
        print(f"\n{a}, {h}: {len(x):,} cells, t >= 3: {(x['t'] >= 3).sum()}, t <= -3: {(x['t'] <= -3).sum()}, median {x['mean'].median():+.2f}c")
        for r in good.sort_values("t", ascending=False).head(n).itertuples():
            print(f"  {r.act:7}{r.group:28}{r.cell:52}{r.mean:+6.2f}c t {r.t:+5.1f}  {int(r.rows):8,} rows {int(r.matches):5} m  halves {r.a:+5.1f} {r.b:+5.1f}")


if __name__ == "__main__":
    what, o, name = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    t0, d = time.time(), prepare(Path(sys.argv[2]), sys.argv[3])
    print(f"{len(d):,} rows, {d.m.nunique()} matches")
    F = FEATURES if what == "single" else [p for p in itertools.combinations(["mid", "spr", "ret5", "ret60", "surge", "lflow30", "behind", "sj", "lead_side", "goals"], 2)]
    z = scan(d, ["g", "phase"] if what == "single" else ["g"], F)
    z.to_parquet(o / f"{what}_{name}.parquet")
    show(z)
    print(f"{time.time() - t0:.0f}s")
