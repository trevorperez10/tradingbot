"""Idea 3: do a match's markets fit together? Two views, both on build.py's snapshots.

    arch -x86_64 .venv/bin/python research/soccer_deep/model.py OUT explore|test

1. Fair prices: each team's goals still to come are Poisson. The two rates are the ones that best fit the winner market (3 prices) and the totals; every other full-match market is priced from them.
   In play the current score is read from prices (build.py) and the result must agree with it, so matches where that reading is wrong at the end are left out of nothing: the row is
   simply priced from what could be known then.
2. Outright: sets of markets that must pay at least $1 together (or whose prices must be ordered), bought at the quotes a minute later, after fees."""
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

G = np.arange(0, 11)
LAM = np.concatenate([np.arange(.02, .3, .04), np.arange(.3, 1.6, .06), np.arange(1.6, 4.3, .12)])
H, A = (x.ravel() for x in np.meshgrid(LAM, LAM, indexing="ij"))
FACT = np.cumprod(np.r_[1.0, np.arange(1, 11)])
P = np.exp(-LAM)[:, None] * LAM[:, None] ** G / FACT                # goals still to come, by rate
fee = lambda p: .07 * p * (1 - p)


def terms(d):
    """Each market as a yes/no function of the final score: (type, a, b). None for markets the full-match score doesn't settle."""
    first = d[(d["kind"] == "GAME") & (d["first"] == 1)].drop_duplicates("match").set_index("match")["ticker"].str.rsplit("-", n=1).str[1]
    second = d[(d["kind"] == "GAME") & (d["first"] == 0)].drop_duplicates("match").set_index("match")["ticker"].str.rsplit("-", n=1).str[1]
    u, out = d.drop_duplicates("ticker"), {}
    for r in u.itertuples():
        s, f, z = r.ticker.rsplit("-", 1)[1], first.get(r.match), second.get(r.match)
        if f is None or z is None:
            continue
        team = lambda c: 0 if c == f else 1 if c == z else None
        t = None
        if r.kind == "GAME":
            t = ("res", -1 if s == "TIE" else team(s), 0)
        elif r.kind == "TOTAL" and r.strike == r.strike:
            t = ("tot", r.strike, 0)
        elif r.kind == "BTTS":
            t = ("btts", 0, 0)
        elif r.kind in ("SPREAD", "TEAMTOTAL") and r.strike == r.strike:
            t = ("spr" if r.kind == "SPREAD" else "team", team(re.sub(r"\d+$", "", s)), r.strike)
        elif r.kind == "SCORE":
            m = re.fullmatch(rf"({re.escape(f)}|{re.escape(z)})(\d+)({re.escape(f)}|{re.escape(z)})(\d+)", s)
            if m and m[1] != m[3]:
                x = (int(m[2]), int(m[4])) if m[1] == f else (int(m[4]), int(m[2]))
                t = ("score", *x)
        if t and t[1] is not None:
            out[r.ticker] = t
    return out


def pays(t, h, a):
    k, x, y = t
    if k == "res":
        return (h == a) if x == -1 else (h > a) if x == 0 else (a > h)
    if k == "tot":
        return h + a > x
    if k == "btts":
        return (h > 0) & (a > 0)
    if k == "spr":
        return (h - a if x == 0 else a - h) > y
    if k == "team":
        return (h if x == 0 else a) > y
    return (h == x) & (a == y)


def fair(d, T):
    """adds `fair` to the rows of T's markets; rates fitted on GAME and TOTAL mids with spreads up to 6c."""
    d = d[d["ticker"].isin(T)].copy()
    d["mid"], cache = (d["bid"] + d["ask"]) / 2, {}
    h, a = (x.ravel() for x in np.meshgrid(G, G, indexing="ij"))

    def grid(t, sh, sa):                                              # probability of a market for every pair of rates, given the score now
        k = (t, sh, sa)
        if k not in cache:
            w = pays(t, h + sh, a + sa).reshape(11, 11).astype(float)
            cache[k] = (P @ w @ P.T).ravel()
        return cache[k]

    out = np.full(len(d), np.nan)
    err = np.full(len(d), np.nan)
    pos = pd.Series(np.arange(len(d)), index=d.index)
    for _, g in d.groupby(["match", "minute"], sort=False):
        goals, lead = int(g["goals"].iloc[0]), int(g["lead"].iloc[0])
        if (goals + lead) % 2 or abs(lead) > goals:
            continue
        sh, sa = (goals + lead) // 2, (goals - lead) // 2
        f = g[g["kind"].isin(["GAME", "TOTAL"]) & (g["ask"] - g["bid"] <= .06 + 1e-6) & g["mid"].between(.03, .97)]
        if (f["kind"] == "GAME").sum() < 3 or (f["kind"] == "TOTAL").sum() < 1:
            continue
        e = sum((grid(T[t], sh, sa) - m) ** 2 for t, m in zip(f["ticker"], f["mid"])) / len(f)
        i = int(np.argmin(e))
        j = pos[g.index].to_numpy()
        out[j] = [grid(T[t], sh, sa)[i] for t in g["ticker"]]
        err[j] = np.sqrt(e[i])
    return d.assign(fair=out, fit=err)


def buys(d):
    """Both sides of every row, bought a minute later if the quote is no worse than at the snapshot: side, cost with fee, pay, edge at the snapshot."""
    y = d.assign(side="yes", px=d["ask"], px1=d["ask1"], pay=(d["result"] == "yes") * 1.0, q=d.get("fair"))
    n = d.assign(side="no", px=1 - d["bid"], px1=1 - d["bid1"], pay=(d["result"] == "no") * 1.0, q=1 - d["fair"] if "fair" in d else None)
    z = pd.concat([y, n], ignore_index=True)
    z = z[(z["px"] > .005) & (z["px"] < .995) & (z["ask"] - z["bid"] <= .10 + 1e-6) & (z["px1"] <= z["px"] + 1e-6) & (z["px1"] > 0)]
    z["cost"] = z["px"] + fee(z["px"])                                # filled at our limit, never better
    return z


def line(z, w=None):
    """Return on dollars, one contract each (or weights), errors by match."""
    w = np.ones(len(z)) if w is None else w
    c, p = w * z["cost"], w * (z["pay"] - z["cost"])
    r = p.sum() / c.sum()
    s = np.sqrt((((p - r * c).groupby(z["match"]).sum()) ** 2).sum()) / c.sum()
    return r, r / s if s else 0.0, f"{100 * r:+6.1f}% (t {r / s if s else 0:+5.1f})  won {z['pay'].mean():.1%} at {z['cost'].mean():.1%}  {len(z):6,} buys {z['match'].nunique():4} matches"


def locks(d):
    """Pairs that can't both lose: over k.5 (NO) with over j.5 (YES), j < k, etc., at quotes a minute later. -> rows with profit > 0 after fees at both moments."""
    out = []
    for (m, t), g in d.groupby(["match", "minute"], sort=False):
        q = {}
        for r in g.itertuples():
            q[r.kind, r.ticker] = r
        T = sorted((r for r in g.itertuples() if r.kind == "TOTAL" and r.strike == r.strike), key=lambda r: r.strike)
        pairs = [(x, y, "totals ladder") for i, x in enumerate(T) for y in T[i + 1:]]                    # YES x (easier) + NO y (harder) pays >= 1
        o15 = next((r for r in T if r.strike == 1.5), None)
        b = next((r for r in g.itertuples() if r.kind == "BTTS"), None)
        if o15 and b:
            pairs.append((o15, b, "both score needs 2 goals"))
        win = {r.ticker.rsplit("-", 1)[1]: r for r in g.itertuples() if r.kind == "GAME"}
        for r in g.itertuples():
            if r.kind == "SPREAD":
                w = win.get(re.sub(r"\d+$", "", r.ticker.rsplit("-", 1)[1]))
                if w is not None:
                    pairs.append((w, r, "winning by 2+ needs winning"))
            if r.kind == "TEAMTOTAL":
                e = next((x for x in T if x.strike == r.strike), None)
                if e is not None:
                    pairs.append((e, r, "team goals need goals"))
        for x, y, n in pairs:
            c0, c1 = x.ask + 1 - y.bid, x.ask1 + 1 - y.bid1
            f = fee(x.ask1) + fee(y.bid1)
            if 1 - c0 - fee(x.ask) - fee(y.bid) > 0 and 1 - c1 - f > 0:
                out.append((m, t, n, 1 - c1 - f, (x.result == "yes") + (y.result == "no"), x.ticker, y.ticker))
        w = list(win.values())
        if len(w) == 3:
            for n, c0, c1, base in (("all three results", sum(r.ask + fee(r.ask) for r in w), sum(r.ask1 + fee(r.ask1) for r in w), 1), ("against all three", sum(1 - r.bid + fee(r.bid) for r in w), sum(1 - r.bid1 + fee(r.bid1) for r in w), 2)):
                if c0 < base and c1 < base:
                    out.append((m, t, n, base - c1, base, "", ""))
    return pd.DataFrame(out, columns=["match", "minute", "what", "profit", "paid", "a", "b"])


def main(o, part):
    d = pd.read_parquet(o / f"snap_{part}.parquet")
    d = d[d["result"].isin(["yes", "no"])]
    f = fair(d, terms(d))
    f.to_parquet(o / f"fair_{part}.parquet")
    z = buys(f[f["fair"].notna()])
    z["edge"] = z["q"] / z["cost"] - 1
    z["when"] = np.where(z["minute"] < 0, "before", "in play")
    print(f"fit error (rms) before {f[f.minute < 0].fit.mean():.3f}, in play {f[f.minute > 0].fit.mean():.3f}")
    for (k, w), g in z.groupby(["kind", "when"]):
        print(k, w)
        for lo, hi in ((-9, -.1), (-.1, 0), (0, .05), (.05, .1), (.1, .2), (.2, .5), (.5, 99)):
            x = g[(g["edge"] >= lo) & (g["edge"] < hi)]
            if x["match"].nunique() >= 25:
                print(f"   model says {lo:+5.0%} to {hi:+5.0%}  {line(x)[2]}")
    L = locks(d)
    L.to_parquet(o / f"locks_{part}.parquet")
    print("\noutright locks (seen at the snapshot and still there a minute later)")
    if len(L):
        print(L.groupby("what").agg(n=("profit", "size"), matches=("match", "nunique"), median_profit=("profit", "median"), best=("profit", "max"), paid_less=("paid", lambda p: (p < 1).sum())).to_string())


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
