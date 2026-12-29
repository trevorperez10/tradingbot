"""Every "odd one out" attempt on Polymarket US and Kalshi esports, from logged prices. No choices are made here (study.py makes them).

    arch -x86_64 .venv/bin/python research/triangulation/table.py OUT      # -> attempts.parquet

Three prices of one team: G = global Polymarket mid, U = Polymarket US, K = Kalshi. G and U come from the server's poll (1.5s in play,
15s before the start); K is the last 1-minute candle that had already closed, so it is 0-60s old, never newer than the poll.
An attempt on a venue: its ask, plus the full taker fee, is at least 2% below the fair given by the other two (the lower of them, so
both must say it is cheap). One attempt a side per 5 minutes in play, per 30 minutes before the start. Also stored: the same attempt
rule with one reference only (G alone, or the other US venue alone), to show what the second opinion adds.
Fill: Polymarket US at the first poll 1-8s later (5-40s before the start), Kalshi at the first candle that closes after the signal (up to
60s later); only if the ask is then no worse than the one seen; we pay the ask then."""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

FEE_US, FEE_K = 0.0695, 0.07
MAX_SPREAD = {"G": 0.04, "U": 0.06, "K": 0.06}
COOL = {"live": 300.0, "pre": 1800.0}
ARRIVE = {"live": (1.0, 8.0), "pre": (5.0, 40.0)}
MARKS = (300, 1800, 7200)


def asof(t, ts, v):
    i = np.searchsorted(ts, t, side="right") - 1
    return np.where(i >= 0, v[np.maximum(i, 0)], np.nan) if len(ts) else np.full(len(t), np.nan)


def kalshi(folder, tickers):
    """(times, bid, ask) for team 0 from both teams' markets: the best bid is the better of YES 0's bid and 1 - YES 1's ask."""
    c = []
    for tk in tickers:
        p = folder / f"{tk}.parquet"
        x = pd.read_parquet(p) if p.exists() else pd.DataFrame(columns=["ts", "bid", "ask"])
        x = x[(x["ask"] > 0) & (x["bid"].notna())]
        c.append((x["ts"].to_numpy(float), x["bid"].to_numpy(float), x["ask"].to_numpy(float)))
    t = np.unique(np.r_[c[0][0], c[1][0]])
    b0, a0, b1, a1 = asof(t, c[0][0], c[0][1]), asof(t, c[0][0], c[0][2]), asof(t, c[1][0], c[1][1]), asof(t, c[1][0], c[1][2])
    return t, np.fmax(b0, 1 - a1), np.fmin(a0, 1 - b1)


def first(ok, t, cool):
    out, last = [], -np.inf
    for i in np.flatnonzero(ok):
        if t[i] - last >= cool:
            out.append(i)
            last = t[i]
    return np.array(out, int)


def attempts(q, k, meta, phase):
    """`q`: polls ts, us_bid, us_ask (US long side), g_bid, g_ask (global team 0). `k`: kalshi()."""
    t = q["ts"].to_numpy(float)
    gb, ga, ub, ua = (q[c].to_numpy(float) for c in ("g_bid", "g_ask", "us_bid", "us_ask"))
    if meta["side0"] == 1:                                        # US long side is team 1: turn it into team 0
        ub, ua = 1 - ua, 1 - ub
    kt, kb, ka = k
    kbp, kap = asof(t, kt, kb), asof(t, kt, ka)
    lo, hi = ARRIVE[phase]
    out = []
    # later value of team 0 = global's mid whatever its spread or level, a missing bid as 0 and a missing ask as 1, and the result once the
    # in-play log ends. Leaving decided matches out would drop mostly losers among cheap sides (it did in the first version of this table).
    val = np.where(np.isnan(gb) & np.isnan(ga), np.nan, (np.nan_to_num(gb, nan=0.0) + np.where(np.isnan(ga), 1.0, ga)) / 2)
    seen = ~np.isnan(val)
    val = asof(t, t[seen], val[seen]) if seen.any() else val
    r = meta["result"]
    end = np.nan if phase == "pre" or pd.isna(r) else {0: 1.0, 1: 0.0}.get(int(r), 0.5)
    with np.errstate(invalid="ignore"):
        good = {n: (a - b <= MAX_SPREAD[n] + 1e-9) & (a > b - 1e-9) & (b > 0.03) & (a < 0.97) for n, b, a in (("G", gb, ga), ("U", ub, ua), ("K", kbp, kap))}
        for side in (0, 1):
            s = lambda b, a: (b, a) if side == 0 else (1 - a, 1 - b)
            (Gb, Ga), (Ub, Ua), (Kb, Ka) = s(gb, ga), s(ub, ua), s(kbp, kap)
            G, U, K = (Gb + Ga) / 2, (Ub + Ua) / 2, (Kb + Ka) / 2
            for venue, ask, fee, other, on in (("U", Ua, FEE_US, K, "K"), ("K", Ka, FEE_K, U, "U")):
                c = ask + fee * ask * (1 - ask)
                for ref, fair, ok in (("both", np.minimum(G, other), good["G"] & good[on]), ("global", G, good["G"]), ("peer", other, good[on])):
                    # the venue's own spread may be anything up to 10c: we pay its ask
                    own = (Ua - Ub if venue == "U" else Ka - Kb) <= 0.10 + 1e-9
                    e = fair / c - 1
                    idx = first(ok & own & (e >= 0.02) & (ask >= 0.05) & (ask <= 0.95), t, COOL[phase])
                    if not len(idx):
                        continue
                    if venue == "U":
                        j = np.searchsorted(t, t[idx] + lo)
                        jj = np.minimum(j, len(t) - 1)
                        px = np.where((j < len(t)) & (t[jj] <= t[idx] + hi), ask[jj], np.nan)
                        ft = t[jj]
                    else:
                        ks = ka if side == 0 else 1 - kb
                        j = np.searchsorted(kt, t[idx], side="right")
                        jj = np.minimum(j, len(kt) - 1)
                        new = (j < len(kt)) & (kt[jj] <= t[idx] + 60)      # a quiet minute has no candle: the quote didn't change
                        px, ft = np.where(new, ks[jj], ask[idx]), t[idx] + 60
                    px = np.where(px <= ask[idx] + 1e-9, px, np.nan)
                    d = dict(venue=venue, ref=ref, side=side, ts=t[idx], ask=ask[idx], G=G[idx], U=U[idx], K=K[idx], edge=e[idx], fill_ts=ft, px=px, fee=fee * px * (1 - px),
                             own_spread=(Ua - Ub if venue == "U" else Ka - Kb)[idx], g_move=G[idx] - asof(t[idx] - 60, t, G), k_age=t[idx] - asof(t[idx], kt, kt))
                    for h in MARKS:                                # later value: see `later`
                        m = asof(ft + h, t, val if side == 0 else 1 - val)
                        d[f"m{h}"] = np.where(ft + h <= t[-1] + 5, m, end if side == 0 else 1 - end)
                    out.append(pd.DataFrame(d))
    if not out:
        return None
    o = pd.concat(out, ignore_index=True)
    o["payout"] = np.nan if pd.isna(r) else (0.5 if r == -1 else (o["side"] == r).astype(float))
    for c in ("cid", "game", "start_ts"):
        o[c] = meta[c]
    o["phase"] = phase
    return o


def one(a):
    q, k, meta, phase, folder = a
    return attempts(q, kalshi(folder, k), meta, phase)


def main():
    out = Path(sys.argv[1])
    m = pd.read_csv(out / "matches.csv.gz").set_index("cid")
    L = pd.read_parquet(out / "links.parquet").sort_values("side").groupby("cid")["ticker"].agg(list)
    jobs = []
    for phase, name, cols in (("live", "quotes", ["ts", "cid", "live", "us_bid", "us_ask", "g_bid", "g_ask"]), ("pre", "pre_quotes", ["ts", "cid", "us_bid", "us_ask", "g_bid", "g_ask"])):
        q = pd.read_csv(out / f"{name}.csv.gz", header=None, names=cols)
        if phase == "live":
            q = q[q["live"] == 1]
        for cid, x in q[q["cid"].isin(L.index)].groupby("cid"):
            jobs.append((x.sort_values("ts").drop(columns="cid"), L[cid], dict(cid=cid, **m.loc[cid, ["game", "start_ts", "side0", "result"]].to_dict()), phase, out / "candles"))
    with ProcessPoolExecutor(6) as ex:
        r = [x for x in ex.map(one, jobs, chunksize=20) if x is not None]
    d = pd.concat(r, ignore_index=True)
    d.to_parquet(out / "attempts.parquet")
    print(len(jobs), "match-phases;", d.groupby(["phase", "venue", "ref"]).agg(n=("ts", "size"), matches=("cid", "nunique"), filled=("px", lambda s: s.notna().mean())).to_string())


if __name__ == "__main__":
    main()
