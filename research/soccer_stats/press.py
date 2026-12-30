"""Ideas 4 - 6: do shots, corners, cards or the stoppage board add anything to Kalshi's in-play price?

    arch -x86_64 .venv/bin/python research/soccer_stats/press.py OUT explore

One row per match, snapshot and market. Offset = the price's log odds; each feature gets its own coefficient, errors by match. Then a taker buys (one minute later) where the feature is extreme."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import L, sig  # noqa: E402

fee = lambda p: .07 * p * (1 - p)
SIDES = ["goal", "shot", "corner", "yellow", "red", "foul", "sub"]


def load(out, part, deep=Path("/var/tmp/soccer2")):
    s = pd.read_parquet(deep / f"snap_{part}.parquet", columns=["match", "league", "kind", "ticker", "strike", "result", "ko", "minute", "bid", "ask", "bid1", "ask1", "goals", "lead", "first", "volume"])
    s = s[s["kind"].isin(["GAME", "TOTAL"]) & (s["minute"] >= 10)]
    p = pd.read_parquet(out / f"panel_{part}.parquet")
    x = s.merge(p, on=["match", "minute"])
    x["mid"], x["y"] = (x.bid + x.ask) / 2, (x["result"] == "yes") * 1.0
    # which team is home in the feed: Kalshi's ticker names the home team first in the match code
    side = x["ticker"].str.rsplit("-", n=1).str[1]
    code = x["match"].str[7:]
    x["home"] = np.where(x["kind"] != "GAME", 0, np.where(side == "TIE", 0, np.where([c.startswith(z) for c, z in zip(code, side)], 1, np.where([c.endswith(z) for c, z in zip(code, side)], -1, 0))))
    for n in SIDES:
        for lab in ("", "_15"):
            x[f"{n}_d{lab}"], x[f"{n}_t{lab}"] = x[f"{n}_h{lab}"] - x[f"{n}_a{lab}"], x[f"{n}_h{lab}"] + x[f"{n}_a{lab}"]
    return x[(x.bid > 0) & (x.ask < 1) & (x.ask - x.bid <= .06) & x.mid.between(.05, .95)]


def fit(y, off, X, g):
    """logistic with offset, sandwich errors by match"""
    b = np.zeros(X.shape[1])
    for _ in range(25):
        p = sig(off + X @ b)
        H = (X * (p * (1 - p))[:, None]).T @ X
        b = b + np.linalg.solve(H, X.T @ (y - p))
    u = pd.DataFrame(X * (y - sig(off + X @ b))[:, None]).groupby(np.asarray(g)).sum().to_numpy()
    V = np.linalg.inv(H)
    return b, np.sqrt(np.diag(V @ (u.T @ u) @ V))


def roi(cost, won, match):
    if len(cost) < 20:
        return "few"
    d = pd.DataFrame(dict(c=cost, w=won, m=match))
    r = (d.w - d.c).sum() / d.c.sum()
    e = ((d.w - d.c) - r * d.c).groupby(d.m).sum()
    se = np.sqrt((e ** 2).sum()) / d.c.sum()
    return f"{len(d):5} buys {d.m.nunique():4} matches ROI {r:+6.1%} +/- {se:.1%} (t {r / se:+.1f})"


def signals(x):
    """per market family: rows, sign of the row (+1 = the YES side gains when the feature is high), feature names"""
    w = x[(x.kind == "GAME") & (x.home != 0)]
    o = x[x.kind == "TOTAL"].copy()
    o["d50"] = (o.mid - .5).abs()
    o = o.loc[o.groupby(["match", "minute"]).d50.idxmin()]
    return dict(winner=(w, w.home.to_numpy(), "_d"), totals=(o, np.ones(len(o)), "_t"))


def centred(x, n, suf, lab):
    """feature minus its usual value at that minute (for totals: how unusual is this much action by now), in units of its spread"""
    v = x[f"{n}{suf}{lab}"].astype(float)
    if suf == "_t":
        v = v - v.groupby(x["minute"]).transform("mean")
    s = v.std()
    return (v / s if s > 0 else v).to_numpy()


def main(out, part):
    x = load(out, part)
    print(f"{part}: {x.match.nunique()} matches, {len(x):,} quotes; with every shot {x[x.shots_known].match.nunique()}")
    for fam, (d, sgn, suf) in signals(x).items():
        for phase, ph in (("all", d.minute > 0), ("first half", d.half == 1), ("second half", d.half == 2)):
            print(f"\n{fam}, {phase}: coefficient per standard deviation next to the price (t by match)")
            for n in SIDES[1:]:
                need = d.shots_known if n in ("shot", "foul") else d.minute > 0
                u = (ph & need).to_numpy()
                if u.sum() < 500:
                    continue
                o = []
                for lab in ("", "_15"):
                    v = centred(d[u], n, suf, lab) * sgn[u]
                    if v.std() == 0:
                        continue
                    b, se = fit(d.y[u].to_numpy(), L(d.mid[u].to_numpy()), np.column_stack([np.ones(u.sum()) if suf == "_t" else sgn[u], v]), d.match[u])
                    hi, lo = v >= 1, v <= -1
                    q = d[u]
                    ty = roi((q.ask1 + fee(q.ask1))[hi], q.y[hi], q.match[hi])
                    tn = roi((1 - q.bid1 + fee(q.bid1))[lo], 1 - q.y[lo], q.match[lo])
                    o.append(f"{'so far' if not lab else 'last 15'} {b[1]:+.3f} (t {b[1] / se[1]:+.1f})\n        buy it when high: {ty}\n        sell it when low:  {tn}")
                print(f"  {n:<7} {d[u].match.nunique()} matches " + "\n                      ".join(o))
    t = signals(x)["totals"][0]
    t = t[t.board.notna()]
    print("\nstoppage board shown, totals line nearest 50c:")
    for h in (1, 2):
        for lo, hi in ((1, 3), (4, 5), (6, 7), (8, 30)):
            q = t[t.board.between(lo, hi) & ((t.half == 2) if h == 2 else (t.half < 2))].drop_duplicates("match")
            if len(q) > 15:
                print(f"  half {h}, {lo}-{hi} minutes: {len(q)} matches, price {q.mid.mean():.3f}, happened {q.y.mean():.3f}; buy over {roi(q.ask1 + fee(q.ask1), q.y, q.match)}; buy under {roi(1 - q.bid1 + fee(q.bid1), 1 - q.y, q.match)}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
