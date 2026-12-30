"""Is the price right after a goal? Descriptive. (No split by volume: a market's volume is only known afterwards, and draw markets that end in a draw trade more, so it leaks the result.)

    arch -x86_64 .venv/bin/python -W ignore research/soccer_goals/accuracy.py PART"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
OUT = Path(__file__).resolve().parents[2] / "archive" / "soccer" / "goals"
HS = (0, 1, 2, 3, 5, 10, 15, 30)


def slope(y, x, m, w=None):
    """(slope through the origin, s.e. by match)"""
    ok = np.isfinite(y) & np.isfinite(x)
    y, x, m = y[ok], x[ok], np.unique(m[ok], return_inverse=True)[1]
    if not len(y) or m.max() < 20:
        return np.nan, np.nan
    b = (x * y).sum() / (x * x).sum()
    k = np.bincount(m, x * (y - b * x))
    return b, np.sqrt((k ** 2).sum()) / (x * x).sum()


def mean(y, m):
    ok = np.isfinite(y)
    y, m = y[ok], np.unique(m[ok], return_inverse=True)[1]
    if len(y) == 0 or m.max() < 20:
        return np.nan, np.nan
    r = y.mean()
    return r, np.sqrt((np.bincount(m, y - r) ** 2).sum()) / len(y)


def load(o):
    """adds mid(h): the mid h minutes after the goal was seen, NaN where the spread is over 15c; late(h): the first good one from then on, else the result"""
    d = pd.read_parquet(o / "goals.parquet")
    d["m"] = pd.factorize(d["match"])[0]
    b, a = (d[[f"{s}{h}" for h in range(-5, 32)]].to_numpy(float) for s in "ba")
    mid = np.where(np.isfinite(b) & np.isfinite(a) & (a - b <= .15 + 1e-6), (a + b) / 2, np.nan)
    late = pd.DataFrame(np.c_[mid, d["pay"]].T).bfill().to_numpy().T
    d["pre"] = mid[:, 1]                                                          # 4 minutes before it was seen
    for h in HS:
        d[f"m{h}"], d[f"l{h}"], d[f"s{h}"] = mid[:, h + 5], late[:, h + 5], a[:, h + 5] - b[:, h + 5]
    d["role"] = np.where(d["kind"] != "GAME", d["kind"], "")
    g = d["kind"] == "GAME"
    first = d[g & ~d["ticker"].str.endswith("-TIE")].groupby("match")["ticker"].min()
    isf = d["ticker"] == d["match"].map(first)
    d.loc[g, "role"] = np.where(d.loc[g, "ticker"].str.endswith("-TIE"), "draw", np.where((d.loc[g, "who"] > 0) == isf[g], "scorer wins", "other wins"))
    L = d["lead0"] * d["who"]                                                     # the scorer's lead before the goal
    d["state"] = np.select([L < -1, L == -1, L == 0, L == 1], ["still behind", "equaliser", "takes the lead", "goes 2 up"], "extends 2+")
    sw = d[d["role"] == "scorer wins"].drop_duplicates(["match", "minute"]).set_index(["match", "minute"])["pre"]
    ow = d[d["role"] == "other wins"].drop_duplicates(["match", "minute"]).set_index(["match", "minute"])["pre"]
    k = pd.MultiIndex.from_frame(d[["match", "minute"]])
    d["psc"], d["pot"] = sw.reindex(k).to_numpy(), ow.reindex(k).to_numpy()
    return d


def show(d):
    c = lambda y, m: "{:+6.2f} ({:+4.1f})".format(100 * (z := mean(y, m))[0], z[0] / z[1] if z[1] else 0)
    G = d.drop_duplicates(["match", "minute"])
    print(f"{G.shape[0]:,} goals seen in {d.m.nunique():,} matches; taken back within 11 minutes {np.mean(G.taken_back > 0):.1%}; in the play-by-play {G.real.dropna().astype(float).mean():.1%}")
    print("\n1. The winner market around a goal, average price in cents")
    for r in ("scorer wins", "draw", "other wins"):
        x = d[d.role == r]
        x = x[x.pre.notna()]
        print(f"  {r:12} before {100 * x.pre.mean():5.1f} " + " ".join(f"+{h}m {100 * x[f'l{h}'].mean():5.1f}" for h in HS) + f"  result {100 * x.pay.mean():5.1f}   {len(x):,} goals")
    print("\n2. What came after, in the direction of the jump (cents a contract; t by match). Jump = price at +h minus the price before; 'after' = result minus price at +h, or +15 minutes on")
    for r, x in d.groupby("role"):
        for h in (1, 3, 5):
            j = x[f"m{h}"] - x.pre
            z = x[(j.abs() >= .03) & x[f"m{h}"].between(.03, .97)]
            s = np.sign(z[f"m{h}"] - z.pre)
            y15 = z["l30"] if h > 5 else z["l15"]
            b, e = slope((z.pay - z[f"m{h}"]).to_numpy(), (z[f"m{h}"] - z.pre).to_numpy(), z.m.to_numpy())
            print(f"  {r:12}+{h}m  jump {100 * (z[f'm{h}'] - z.pre).abs().mean():5.1f}c  to +15m {c((s * (y15 - z[f'm{h}'])).to_numpy(), z.m.to_numpy())}  to the result {c((s * (z.pay - z[f'm{h}'])).to_numpy(), z.m.to_numpy())}  slope {b:+.3f} +/- {e:.3f}  {len(z):6,} rows {z.m.nunique():5} m")
    print("\n3. Same, winner markets at +3 minutes, by situation")
    w = d[(d.kind == "GAME") & d.m3.between(.03, .97) & d.pre.notna()]
    w = w.assign(j=w.m3 - w.pre)
    cuts = {"state": w.state, "minute": pd.cut(w.minute, [-1, 25, 50, 80, 95, 200], labels=["0-25", "26-50", "51-80 (from ~min 35 to 62)", "81-95", "96+"]), "scorer before": pd.cut(w.psc, [0, .15, .3, .5, .7, 1]), "spread at +3": pd.cut(w.s3, [-1, .015, .025, .05, .16])}
    for n, k in cuts.items():
        for v, x in w.groupby(k, observed=True):
            out = []
            for r in ("scorer wins", "draw", "other wins"):
                y = x[x.role == r]
                out.append(f"{r}: at +3m {100 * y.m3.mean():5.1f} won {100 * y.pay.mean():5.1f} diff {c((y.pay - y.m3).to_numpy(), y.m.to_numpy())}")
            print(f"  {n:13} {str(v):28}", " | ".join(out), f"{x.drop_duplicates(['match', 'minute']).shape[0]:5} goals")
    print("\n4. Against the goals model fitted 4 minutes before: jump the market made (at +3m) and jump the model expected, both in the model's direction")
    for r, x in d[d.fair0.notna() & (d.fit0 <= .025) & d.m3.notna() & d.pre.notna() & (d.taken_back == 0)].groupby("role"):
        e, j = (x.hope - x.fair0).to_numpy(), (x.m3 - x.pre).to_numpy()
        ok = np.abs(e) >= .03
        x, e, j = x[ok], e[ok], j[ok]
        s = np.sign(e)
        both = np.c_[x.m3 - x.pre, x.hope - x.fair0 - (x.m3 - x.pre)]
        b, se = slope((x.pay - x.m3).to_numpy(), both[:, 1], x.m.to_numpy())
        b15, s15 = slope((x.l15 - x.m3).to_numpy(), both[:, 1], x.m.to_numpy())
        print(f"  {r:12} model {100 * (s * e).mean():5.1f}c  market {100 * (s * j).mean():5.1f}c  result {100 * (s * (x.pay - x.pre)).mean():5.1f}c; typical gap {100 * np.abs(both[:, 1]).mean():4.1f}c; when they differ, the result sides with the model by {b:+.2f} +/- {se:.2f} of the gap, the +15m price by {b15:+.2f} +/- {s15:.2f}  {len(x):6,} rows")
    print("\n5. How fast: share of the move to +5m already in the price, median spread, share with a spread over 5c / no usable quote")
    for r, x in d.groupby("role"):
        z = x[((x.l5 - x.pre).abs() >= .05)]
        t = (z.l5 - z.pre)
        print(f"  {r:12} " + "  ".join(f"+{h}m {(np.sign(t) * (z[f'l{h}'] - z.pre)).sum() / t.abs().sum():4.0%} {100 * x[f's{h}'].median():3.0f}c {np.mean(x[f's{h}'] > .0501):4.0%}/{np.mean(~(x[f's{h}'] <= .1501)):4.0%}" for h in (0, 1, 2, 3, 5, 10)))
    print("\n6. Calibration of every price between 3 and 97c, 3 minutes after a goal")
    z = d[d.m3.between(.03, .97)]
    for k, x in z.groupby(pd.cut(z.m3, [0, .05, .1, .2, .35, .5, .65, .8, .9, .95, 1])):
        print(f"  {str(k):14} price {100 * x.m3.mean():5.1f} came true {100 * x.pay.mean():5.1f}  diff {c((x.pay - x.m3).to_numpy(), x.m.to_numpy())}  winner only {c((x.pay - x.m3)[x.kind == 'GAME'].to_numpy(), x.m[x.kind == 'GAME'].to_numpy())}  {len(x):6,}")


if __name__ == "__main__":
    show(load(OUT / sys.argv[1]))
