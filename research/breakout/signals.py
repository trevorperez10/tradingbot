"""Ranges, compression, breakouts and failed breakouts on Bars. Every index i returned is a bar at which the signal is fully known
(tests recompute with the future deleted). Direction d: +1 = price broke up, buy YES; -1 = broke down, buy NO."""

from __future__ import annotations

import numpy as np
import pandas as pd

TICK, EPS = 0.01, 1e-9
KALSHI = dict(orb=(5, 15, 30), orb_live=1440, looks=(60, 360, 1440), hold=5, recent=5, fail=60, move=5, jump_gap=360, xwin=5)     # bars of 60s
BOOKS = dict(orb=(30, 90, 180), orb_live=360, looks=(30, 90, 180), hold=3, recent=6, fail=30, move=30, jump_gap=90, xwin=30)        # bars of 10s


def roll(x, w, how):
    r = pd.Series(x).rolling(w, min_periods=max(int(0.8 * w), 2))
    return getattr(r, how)().shift(1).to_numpy()                # the w bars before this one


def change(x, w):
    return np.concatenate([np.full(min(w, len(x)), np.nan), x[w:] - x[:-w]]) if len(x) > w else np.full(len(x), np.nan)


def anchors(b, P):
    """name -> first bars of opening ranges."""
    ok = np.flatnonzero(b.ok)
    if not len(ok):
        return {}
    out, n = {}, len(b.t)
    v = pd.Series(b.vol).rolling(P["move"], min_periods=1).sum().to_numpy()

    def jumps(x, extra):
        with np.errstate(invalid="ignore"):
            i, keep, last = np.flatnonzero((np.abs(change(x, P["move"])) >= 0.05 - EPS) & extra), [], -10**9
        for k in i:
            if k - last >= P["jump_gap"]:
                keep.append(k + 1)
                last = k
        return keep

    if b.dt == 60:
        if b.meta["first"]:
            out["listing"] = [ok[0]]
            c = np.searchsorted(b.cum, 1000)
            out["activity"] = [c + 1] if c < n else []
            tight = pd.Series(np.where(b.ok, b.spread, np.inf) <= 0.03 + EPS).rolling(30).sum().to_numpy() >= 30
            out["liquidity"] = [np.argmax(tight) + 1] if tight.any() else []
        out["jump"] = jumps(b.m, v >= 100)
    else:
        s = np.searchsorted(b.t, b.start)
        out["start"] = [s] if 0 < s < n else []
        out["jump"] = jumps(b.m, v > 0)
        if b.om is not None:
            out["leader_jump"] = jumps(b.om, np.ones(n, bool))
    return out


def flags(b, P, i, d, hi, lo, a, z):
    """Confirmation at bar i for a break of [lo, hi] formed over bars a..z-1."""
    edge = hi if d > 0 else lo
    r = max(i - P["recent"] + 1, 0)
    v = b.vol[r:i + 1].sum()
    base = b.vol[a:z].mean() * (i + 1 - r)
    f = dict(volume=bool(v > 0 and v >= 3 * base), quiet_vol=bool(v <= base), quotes=bool(b.bid[i] > hi + EPS if d > 0 else b.ask[i] < lo - EPS),
             beyond=d * (b.mid[i] - edge), big=bool(d * (b.mid[i] - edge) >= max(0.02, 0.5 * (hi - lo)) - EPS), vol_range=b.vol[a:z].sum(), flow=False, cross=False, against=False, lead=np.nan)
    if b.flow is not None:
        s = d * b.flow[r:i + 1].sum()
        f["flow"] = bool(v > 0 and s >= 0.5 * v)
    if b.om is not None:
        x = d * (b.om[i] - b.om[max(i - P["xwin"], 0)])
        f["cross"], f["against"], f["lead"] = bool(x >= 0.01 - EPS), bool(x < 0.005), d * (b.om[i] - b.mid[i])
    return f


def entry_ok(b, i):
    return b.ok[i] and (b.dt != 60 or b.cum[i] >= 1000)


def held(b, P, i, d, edge):
    """Bar at which the price has stayed beyond the edge for P['hold'] more bars, else None."""
    j = i + P["hold"]
    if j >= len(b.t):
        return None
    w = b.m[i:j + 1]
    with np.errstate(invalid="ignore"):
        return j if np.all(d * (w - edge) >= 0.005 - EPS) and entry_ok(b, j) else None


def failed(b, P, i, d, edge):
    """First bar within P['fail'] where the price is back inside the range by a cent or more."""
    w = b.m[i + 1:i + 1 + P["fail"]]
    with np.errstate(invalid="ignore"):
        k = np.flatnonzero(d * (w - edge) <= -TICK + EPS)
    return i + 1 + k[0] if len(k) else None


def emit(b, P, base, i, d, hi, lo, a, z, extra, out):
    edge, f = (hi if d > 0 else lo), flags(b, P, i, d, hi, lo, a, z)
    row = dict(base=base, hi=hi, lo=lo, width=hi - lo, **f, **extra)
    if entry_ok(b, i):
        out.append(dict(row, kind="break", trig="plain", i=i, d=d))
        j = held(b, P, i, d, edge)
        if j is not None:
            out.append(dict(row, kind="break", trig="hold", i=j, d=d))
    k = failed(b, P, i, d, edge)
    if k is not None and entry_ok(b, k):
        out.append(dict(row, kind="fail", trig="plain", i=k, d=-d))
    return k


def opening_ranges(b, P):
    out, n = [], len(b.t)
    for name, starts in anchors(b, P).items():
        for a in starts:
            for L in P["orb"]:
                z = a + L
                if z >= n or np.isfinite(b.m[a:z]).mean() < 0.8:
                    continue
                hi, lo = np.nanmax(b.m[a:z]), np.nanmin(b.m[a:z])
                w = b.m[z:z + P["orb_live"]]
                with np.errstate(invalid="ignore"):
                    k = np.flatnonzero((w >= hi + TICK - EPS) | (w <= lo - TICK + EPS))
                x = dict(strat="orb", anchor=name, look=L, compressed=False, calm=False, pct=np.nan, repeat=False)
                if not len(k):
                    out.append(dict(x, base=f"{name}:{L}", kind="none", trig="none", i=z, d=0, hi=hi, lo=lo, width=hi - lo))
                    continue
                i = z + k[0]
                emit(b, P, f"{name}:{L}", i, 1 if b.m[i] > hi else -1, hi, lo, a, z, x, out)
    return out


def rolling_ranges(b, P):
    """New highs / lows of the last W bars, marked compressed when that range (or realised volatility) sits in the bottom
    fifth of the market's own previous values and the market has moved 3c+ before."""
    out, n = [], len(b.t)
    dm = np.abs(change(b.m, 1)) ** 2
    for W in P["looks"]:
        if n <= W:
            continue
        hi, lo = roll(b.m, W, "max"), roll(b.m, W, "min")
        rng, rv = hi - lo, np.sqrt(np.maximum(roll(dm, W, "sum"), 0))
        with np.errstate(invalid="ignore"):
            idx = np.flatnonzero((b.m >= hi + TICK - EPS) | (b.m <= lo - TICK + EPS))
        last, fails = -10**9, []
        for i in idx:
            if i - last < W or i < W:
                continue
            last = i
            z = slice(max(i - 5 * W, 0), i - W)
            old = np.isfinite(rng[z]).sum() >= 1.5 * W and np.nanmax(b.m[z]) - np.nanmin(b.m[z]) >= 0.03 - EPS
            pc = np.nanmean(rng[z] <= rng[i] + EPS) if old else np.nan            # share of the past as tight as now
            pv = np.nanmean(rv[z] <= rv[i] + EPS) if old else np.nan
            d = 1 if b.m[i] > hi[i] else -1
            edge = hi[i] if d > 0 else lo[i]
            rep = any(dd == d and i - kk <= 3 * W and abs(e - edge) <= 0.02 + EPS for kk, dd, e in fails)
            x = dict(strat="roll", anchor="", look=W, compressed=bool(old and pc <= 0.2), calm=bool(old and pv <= 0.2), pct=pc, repeat=rep)
            k = emit(b, P, f"W{W}", i, d, hi[i], lo[i], i - W, i, x, out)
            if k is not None:
                fails.append((k, d, edge))
    return out


def baselines(b, P, rng):
    out, blank = [], dict(hi=np.nan, lo=np.nan, width=np.nan)
    good = np.flatnonzero(b.ok & ((b.dt != 60) | (b.cum >= 1000)))
    if len(good):
        for i in np.sort(rng.choice(good, min(5, len(good)), replace=False)):
            out.append(dict(blank, strat="random", base="random", kind="base", trig="plain", i=i, d=int(rng.choice([-1, 1])), look=0))
    for W in P["looks"]:
        c, last = change(b.m, W), -10**9
        with np.errstate(invalid="ignore"):
            idx = np.flatnonzero(np.abs(c) >= 0.03 - EPS)
        for i in idx:
            if i - last >= W and entry_ok(b, i):
                last = i
                out.append(dict(blank, strat="momentum", base=f"W{W}", kind="base", trig="plain", i=i, d=int(np.sign(c[i])), look=W))
    if b.om is not None:
        g, last = b.om - b.m, -10**9
        with np.errstate(invalid="ignore"):
            idx = np.flatnonzero(np.abs(g) >= 0.03 - EPS)
        for i in idx:
            if i - last >= 30:
                last = i
                out.append(dict(blank, strat="gap", base="gap3c", kind="base", trig="plain", i=i, d=int(np.sign(g[i])), look=0, lead=abs(g[i])))
    return out


def all_signals(b, P, rng):
    return opening_ranges(b, P) + rolling_ranges(b, P) + baselines(b, P, rng)
