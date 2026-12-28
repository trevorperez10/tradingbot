"""Tables behind the audit, from the BASE simulation of every match (sim.py).

    arch -x86_64 .venv/bin/python research/hedge_audit/build.py AUDIT_DIR TEST_DIR FIRST_DIR

AUDIT_DIR gets: fills (each fill, with the market around it and what followed), lots (each piece of inventory from opening to pairing or the
result, first in first out), idle (random moments and quotes that were never filled), makers (real resting orders that traded), leadlag / jumps
(which venue moves first), accuracy (each minute's price against the result), premium (what US buyers paid against global's ask)."""

from __future__ import annotations

import re
import sys
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim as A  # noqa: E402
from table import asof  # noqa: E402

N = A.N
H = (1, 5, 30, 60, 300, 1800)
FEE_US, FEE_G = 0.0695, 0.03


class Path_:
    """Global and US prices of both teams as step functions; after global's log ends, the result."""

    def __init__(self, m):
        self.m, self.end = m, m.g[0]["ts"].iloc[-1]
        self.pay = {j: 0.5 if m.result == -1 else float(m.result == j) for j in (0, 1)}
        self.g = {j: (x["ts"].to_numpy(float), x["bid"].fillna(0).to_numpy(float), x["ask"].fillna(1).to_numpy(float)) for j, x in m.g.items()}
        t = [N.Fast(m, j) for j in (0, 1)]
        self.us_ts = m.us["ts"].to_numpy(float)
        b = [t[0].book(x) for x in self.us_ts]
        bid0 = np.array([l[0][0] if l else np.nan for _, l, _ in b], float)
        ask0 = np.array([np.nan if a is None else a for _, _, a in b], float)
        self.us = {0: (bid0, ask0), 1: (1 - ask0, 1 - bid0)}

    def mid(self, j, t):
        ts, b, a = self.g[j]
        return np.where(t > self.end + 5, self.pay[j], asof(t, ts, (b + a) / 2))

    def gbid(self, j, t):
        ts, b, _ = self.g[j]
        return np.where(t > self.end + 5, self.pay[j], asof(t, ts, b))

    def gask(self, j, t):
        ts, _, a = self.g[j]
        return np.where(t > self.end + 5, self.pay[j], asof(t, ts, a))

    def usbid(self, j, t):
        return asof(t, self.us_ts, self.us[j][0])

    def usask(self, j, t):
        return asof(t, self.us_ts, self.us[j][1])

    def range(self, j, a, b):
        """(lowest, highest) global mid between a and b."""
        ts, lo, hi = self.g[j]
        i, k = max(0, np.searchsorted(ts, a, side="right") - 1), np.searchsorted(ts, b, side="right")
        v = ((lo + hi) / 2)[i:max(k, i + 1)]
        return v.min(), v.max()


def follow(P, j, t):
    """Global's price for team j now and later, for arrays of times (one team)."""
    out = {"mid": P.mid(j, t), "gbid": P.gbid(j, t), "gask": P.gask(j, t), "before5": P.mid(j, t) - P.mid(j, t - 5)}
    for h in H:
        out[f"d{h}"], out[f"x{h}"] = P.mid(j, t + h) - out["mid"], P.gbid(j, t + h) - out["gbid"]
    out["dend"] = P.pay[j] - out["mid"]
    return out


def frame(P, m, rows):
    d = pd.DataFrame(rows)
    parts = []
    for j, x in d.groupby("team"):
        t = x["ts"].to_numpy(float)
        x = x.assign(**follow(P, j, t), us_bid=P.usbid(j, t - 1e-3), us_ask=P.usask(j, t - 1e-3), payout=P.pay[j], start_ts=m.start_ts)
        gts = P.g[0][0]
        x["g_age"] = t - gts[np.maximum(np.searchsorted(gts, t, side="right") - 1, 0)]
        parts.append(x)
    return pd.concat(parts, ignore_index=True).sort_values("ts", kind="stable")


def lots(P, fills):
    """First in, first out: a fill first closes open contracts of the other team, the rest opens a new lot."""
    open_, out = {0: deque(), 1: deque()}, []
    for f in fills:
        j, q = f["team"], f["contracts"]
        while q > 1e-9 and open_[1 - j]:
            o = open_[1 - j][0]
            n = min(q, o["q"])
            out.append(dict(o, q=n, t1=f["ts"], p1=f["price"], paired=True))
            o["q"] -= n
            q -= n
            if o["q"] <= 1e-9:
                open_[1 - j].popleft()
        if q > 1e-9:
            open_[j].append(dict(cid=f["cid"], team=j, t0=f["ts"], p0=f["price"], q=q))
    out += [dict(o, t1=P.end, p1=np.nan, paired=False) for j in (0, 1) for o in open_[j] if o["q"] > 1e-9]
    for o in out:
        j = o["team"]
        o["payout"] = P.pay[j]
        o["m0"] = float(P.mid(j, np.array([o["t0"]]))[0])
        o["m1"] = float(P.mid(j, np.array([o["t1"]]))[0]) if o["paired"] else o["payout"]
        lo, hi = P.range(j, o["t0"], o["t1"])
        o["worst"], o["best"] = min(lo, o["m1"]) - o["p0"], max(hi, o["m1"]) - o["p0"]
        for h in (60, 300, 900, 1800, 3600):
            o[f"v{h}"] = float(P.mid(j, np.array([o["t0"] + h]))[0]) - o["p0"] if o["t0"] + h < o["t1"] else np.nan
        o["pnl"] = o["q"] * ((1 - o["p0"] - o["p1"]) if o["paired"] else o["payout"] - o["p0"])
    return out


def work(m):
    P, quotes = Path_(m), []
    teams = [N.Fast(m, 0), N.Fast(m, 1)]
    f = A.simulate(m, teams=teams, quotes=quotes)
    rng = np.random.default_rng(int(m.cid[2:10], 16))
    res = {}
    t0, t1 = m.us["ts"].iloc[0], m.us["ts"].iloc[-1]
    if f:
        x = frame(P, m, f)
        tr = m.trades.sort_values("ts")
        cs, tt = np.r_[0, tr["qty"].to_numpy(float).cumsum()], tr["ts"].to_numpy(float)
        x["vol5m"] = cs[np.searchsorted(tt, x["ts"])] - cs[np.searchsorted(tt, x["ts"] - 300)]
        r = [P.range(0, t - 300, t) for t in x["ts"]]
        x["range5m"] = [b - a for a, b in r]
        x["left"] = t1 - x["ts"]
        res["fills"] = x
        res["lots"] = pd.DataFrame(lots(P, f)).assign(start_ts=m.start_ts)
    q = pd.DataFrame(quotes, columns=["cid", "team", "ts", "t1", "price", "got"])
    q["t1"] = q[["ts", "t1"]].max(axis=1)                                      # a last quote can open after global's log ends
    # random moments while a quote was resting, and random moments of quotes that never got a fill (both weighted by time)
    pick = []
    for kind, z in (("random moment", q), ("unfilled quote", q[q["got"] == 0])):
        w = (z["t1"] - z["ts"]).to_numpy()
        if len(z) and w.sum() > 0:
            i = rng.choice(len(z), 150, p=w / w.sum())
            pick.append(z.iloc[i].assign(ts=lambda y: y["ts"] + rng.random(len(y)) * (y["t1"] - y["ts"]), kind=kind, contracts=1.0))
    if pick:
        res["idle"] = frame(P, m, pd.concat(pick).drop(columns=["t1", "got"]).to_dict("records")).drop(columns=["us_bid", "us_ask"])
    y = m.trades[(m.trades["ts"] >= t0) & (m.trades["ts"] <= t1)]
    if len(y):
        long_, z = y["taker_side"].eq("ORDER_SIDE_SELL"), []
        for j in (0, 1):
            is_long = teams[j].long
            for mk, s in ((True, y[long_ if is_long else ~long_]),):
                z.append(pd.DataFrame(dict(cid=m.cid, team=j, ts=s["ts"], price=s["price"] if is_long else 1 - s["price"], contracts=s["qty"])))
        k = frame(P, m, pd.concat(z).to_dict("records"))
        res["makers"] = k
        # the taker bought the other team at 1 - maker's price
        ga = np.where(k["team"] == 0, P.gask(1, k["ts"].to_numpy()), P.gask(0, k["ts"].to_numpy()))
        pay = 1 - k["price"]
        ok = (k["gask"] - k["gbid"] <= .04 + 1e-9) & k["mid"].between(.05, .95)
        k = k.assign(pay=pay, ask_g=ga, all_us=pay + FEE_US * pay * (1 - pay), all_g=ga + FEE_G * ga * (1 - ga))[ok]
        res["premium"] = pd.DataFrame([dict(cid=m.cid, start_ts=m.start_ts, n=k["contracts"].sum(), over_mid=(k["contracts"] * (k["pay"] > 1 - k["mid"] + 1e-9)).sum(), over_ask=(k["contracts"] * (k["pay"] > k["ask_g"] + 1e-9)).sum(),
                                           over_all_in=(k["contracts"] * (k["all_us"] > k["all_g"] + 1e-9)).sum(), usd_mid=(k["contracts"] * (k["pay"] - (1 - k["mid"]))).sum(), usd_ask=(k["contracts"] * (k["pay"] - k["ask_g"])).sum(),
                                           usd_all_in=(k["contracts"] * (k["all_us"] - k["all_g"])).sum())])
    # one-second grid: who moves first
    g = np.arange(t0, t1, 1.0)
    G, ub, ua = P.mid(0, g), P.usbid(0, g), P.usask(0, g)
    U = np.where(ua - ub <= .06, (ua + ub) / 2, np.nan)
    G = np.where((P.gask(0, g) - P.gbid(0, g) <= .04 + 1e-9) & (G > .05) & (G < .95), G, np.nan)
    if len(g) > 120:
        dG, dU = np.diff(G), np.diff(U)
        row = dict(cid=m.cid, start_ts=m.start_ts)
        for k in range(-10, 11):
            a, b = (dG[:len(dG) - k], dU[k:]) if k >= 0 else (dG[-k:], dU[:k])        # k > 0: US change k seconds after global's
            ok = ~np.isnan(a) & ~np.isnan(b)
            row[f"c{k}"], row[f"n{k}"] = float((a[ok] * b[ok]).sum()), int(ok.sum())
        row["vg"], row["vu"] = float(np.nansum(dG ** 2) / max(1, (~np.isnan(dG)).sum())), float(np.nansum(dU ** 2) / max(1, (~np.isnan(dU)).sum()))
        res["leadlag"] = pd.DataFrame([row])
        j = []
        for name, a, b in (("US", U, G), ("global", G, U)):                            # `name` jumps 2c+ in 5s while the other moved under 0.5c
            d5, o5 = a[5:] - a[:-5], b[5:] - b[:-5]
            i, last = np.flatnonzero((np.abs(d5) >= .02 - 1e-9) & (np.abs(o5) < .005)) + 5, -1e9
            for z in i:
                if z - last < 60 or z + 60 >= len(g):
                    continue
                last, s = z, np.sign(a[z] - a[z - 5])
                j.append(dict(cid=m.cid, first=name, size=s * (a[z] - a[z - 5]), **{f"other{h}": s * (b[z + h] - b[z]) for h in (5, 30, 60)}, **{f"own{h}": s * (a[z + h] - a[z]) for h in (5, 30, 60)}))
        res["jumps"] = pd.DataFrame(j)
        s = slice(None, None, 60)
        ok = ~np.isnan(G[s]) & ~np.isnan(U[s])
        res["accuracy"] = pd.DataFrame(dict(cid=m.cid, G=G[s][ok], U=U[s][ok], y=P.pay[0]))
    res["match"] = pd.DataFrame([dict(cid=m.cid, start_ts=m.start_ts, t0=t0, t1=t1, volume=float(y["qty"].sum()), g_changes=len(m.g[0]), vol=float(np.nanstd(np.diff(P.mid(0, np.arange(t0, t1, 60.0))))) if t1 - t0 > 180 else np.nan,
                                      quote_hours=float((q["t1"] - q["ts"]).sum() / 3600), quoted_usd_hours=float(((q["t1"] - q["ts"]) * q["price"] * A.SIZE).sum() / 3600), quotes=len(q), quotes_filled=int((q["got"] > 0).sum()))])
    return res


def league(title):
    x = title.split(" - ", 1)[1] if isinstance(title, str) and " - " in title else "unknown"
    x = re.sub(r"\b(Closed|Open)?\s*Qualifiers?.*|\bPlayoffs?.*|\bGroup.*|\bRegular Season.*|\b(Grand )?Finals?\b.*|\bSwiss.*|\bStage.*|\bRound.*|\bPlay-?ins?.*|\bSeason \d+.*|#\d+.*|[:].*", "", x, flags=re.I)
    return re.sub(r"\s+", " ", x).strip(" -:") or "unknown"


def main():
    out = Path(sys.argv[1])
    ms = [(m, "test") for m in N.load(Path(sys.argv[2]), "test", exchange_time=True)] + [(m, "first") for m in N.load(Path(sys.argv[3]), "all", exchange_time=True)]
    with ProcessPoolExecutor(8) as ex:
        r = list(ex.map(work, [m for m, _ in ms], chunksize=2))
    info = pd.read_csv(out / "titles.csv").assign(league=lambda d: d["title"].map(league))[["cid", "league", "game"]]
    part = pd.DataFrame([dict(cid=m.cid, part=p) for m, p in ms])
    for k in sorted({k for x in r for k in x}):
        d = pd.concat([x[k] for x in r if k in x and len(x[k])], ignore_index=True).merge(part, on="cid").merge(info, on="cid", how="left")
        d.to_parquet(out / f"{k}.parquet")
        print(k, len(d), d["cid"].nunique(), "matches")


if __name__ == "__main__":
    main()
