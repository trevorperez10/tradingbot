"""Rest a bid on both teams at the best price BEFORE a game starts, then hold what is left to the result. Simulated on recorded Polymarket US books; makers pay no fee.

    arch -x86_64 .venv/bin/python research/alpha_discovery/pregame.py [hold]

Queue: we arrive behind everything shown at the price. The number ahead of us falls with trades, and can never exceed what the book still shows at that price (our own order is
not in the recorded book). We fill only after everyone ahead has, or in full when a trade or the other side's price goes through us. LAT seconds pass before any order rests or moves;
the old order stays live until then. A filled order is replaced at the back of the queue. |bids filled on A - on B| <= NET. All quotes are pulled STOP seconds before the listed start.
 join  always at the current best bid
 stay  keep the order (and its place) while it is within a cent of the best bid"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import A, cl  # noqa: E402

SIZE, NET, LAT, STOP, WINDOW = 20.0, 60.0, 0.25, 60.0, 6 * 3600.0
VAR = {f"{p}{'' if g == 1 else ' 1c spread only'}": (p, g) for p in ("join", "stay") for g in (1, 0)}


def simulate(ev, policy, wide_ok=1, size=SIZE, net_cap=NET, lat=LAT):
    """ev: time-sorted rows (t, kind, side, price, qty, ask, open); kind 0 = a trade hitting bids on `side`; kind 1 = that side's best bid, its size, its ask.
    Returns [(t, side, price, contracts, run over, queue joined)]."""
    out, held = [], [0.0, 0.0]
    my, ahead, left = [np.nan, np.nan], [0.0, 0.0], [0.0, 0.0]                 # the live order on each side
    want, at = [np.nan, np.nan], [np.inf, np.inf]                             # the order on its way, and when it lands
    best, shown, askp = [np.nan, np.nan], [0.0, 0.0], [np.nan, np.nan]
    first = [0.0, 0.0]                                                        # the queue we joined

    def fill(t, s, q, run):
        out.append((t, s, my[s], q, run, first[s]))
        held[s] += q
        left[s] -= q
        if left[s] <= 1e-9:
            my[s] = np.nan
            if at[s] == np.inf:                                               # replace it at the back
                want[s], at[s] = target(s), t + lat

    def target(s):
        b, a = best[s], askp[s]
        if not (0.05 - 1e-9 <= b <= 0.95 + 1e-9) or a != a or (not wide_ok and a - b > 0.0101):
            return np.nan
        if policy == "stay" and my[s] == my[s] and abs(my[s] - b) <= 0.0101 and my[s] < a - 1e-9:
            return my[s]
        return b

    for t, kind, s, p, q, a, op in ev:
        s = int(s)
        for z in (0, 1):                                                      # orders that land before this event
            if at[z] <= t:
                w = want[z]
                room = net_cap - (held[z] - held[1 - z])
                if w == w and room >= 1 and (askp[z] != askp[z] or w < askp[z] - 1e-9):   # post-only
                    if not my[z] == w:
                        my[z], left[z] = w, min(size, room)
                        ahead[z] = shown[z] if abs(w - best[z]) < 1e-9 else (0.0 if w > best[z] else np.inf)
                        first[z] = ahead[z]
                else:
                    my[z] = np.nan
                at[z] = np.inf
        if kind == 0:
            if my[s] == my[s]:
                if p < my[s] - 1e-9:
                    fill(t, s, left[s], 1)
                elif p < my[s] + 1e-9:
                    got = q - ahead[s]
                    ahead[s] = max(0.0, -got)
                    if got > 1e-9:
                        fill(t, s, min(got, left[s]), 0)
            continue
        best[s], shown[s], askp[s] = p, q, a
        if my[s] == my[s]:
            if a <= my[s] + 1e-9:
                fill(t, s, left[s], 1)
            elif abs(p - my[s]) < 1e-9:
                ahead[s] = min(ahead[s], q)
            elif p < my[s] - 1e-9:
                ahead[s] = 0.0
        w = target(s) if op == 1 else np.nan
        if my[s] == my[s] and held[s] - held[1 - s] > net_cap - 1:
            w = np.nan
        cur = want[s] if at[s] < np.inf else my[s]
        if not (w == cur or (w != w and cur != cur)):
            want[s], at[s] = w, t + lat
    return out


def one(a):
    slug, x = a
    f = A / "bbo" / f"{slug}.parquet"
    if not f.exists():
        return []
    m, b = x.iloc[0], pd.read_parquet(f)
    end = m["start_ts"] - STOP
    w = b[(b["t"] >= end - WINDOW) & (b["t"] <= end)]
    if len(w) < 5:
        return []
    r4 = lambda v: np.round(np.asarray(v, float), 4)
    t = w["t"].to_numpy(float)
    y = x[(x["t"] >= t[0]) & (x["t"] <= end)]
    row = lambda t, k, s, p, q, a, o: np.column_stack([t, np.full(len(t), k), np.full(len(t), s), p, q, a, o])
    E = [row(t, 1, 0, r4(w["bid"]), w["bq"], r4(w["ask"]), w["open"]), row(t, 1, 1, r4(1 - w["ask"].astype(float)), w["aq"], r4(1 - w["bid"].astype(float)), w["open"])]
    for s in (0, 1):
        z = y[y["team"] == s]
        E.append(row(z["t"], 0, s, r4(z["px"]), z["qty"], np.zeros(len(z)), np.ones(len(z))))
    E = np.vstack(E)
    E = E[np.lexsort((E[:, 1], E[:, 0]))]
    bt, mid = b["t"].to_numpy(float), (b["bid"].astype(float) + b["ask"].astype(float)).to_numpy() / 2
    at = lambda u: mid[np.maximum(np.searchsorted(bt, u, side="right") - 1, 0)]
    pl = m["payout"] if m["team"] == 0 else 1 - m["payout"]
    o = []
    for name, (p, g) in VAR.items():
        for u, s, px, q, run, q0 in simulate(E.tolist(), p, g):
            v = [at(u), at(u + 300), at(end), pl]
            o.append((name, slug, m["ev"], m["grp"], m["start_ts"], u, s, px, q, run, q0, *(v if s == 0 else [1 - k for k in v])))
    return o


def run(part, groups=None):
    d = pd.read_parquet(A / f"sports_{part}.parquet", columns=["t", "team", "px", "qty", "payout", "ev", "grp", "start_ts", "slug"])
    for c in ("ev", "grp", "slug"):
        d[c] = d[c].astype(str)
    if groups:
        d = d[d["grp"].isin(groups)]
    with ProcessPoolExecutor(10) as ex:
        r = [y for x in ex.map(one, list(d.groupby("slug")), chunksize=8) for y in x]
    return pd.DataFrame(r, columns="variant slug ev grp start_ts t side p n run queue now m300 mstart pay".split())


def report(f, by):
    o = []
    for k, x in f.groupby(by, observed=True):
        q = x.pivot_table(index="slug", columns="side", values="n", aggfunc="sum").reindex(columns=[0, 1]).fillna(0)
        c = {n: cl(100 * x["n"] * (x[n] - x["p"]), x["n"], x["ev"]) for n in ("m300", "mstart", "pay")}
        days = max((x["start_ts"].max() - x["start_ts"].min()) / 86400, 1)
        o.append(dict(zip(by, k), events=c["pay"][2], contracts=x["n"].sum(), price=(x["n"] * x["p"]).sum() / x["n"].sum(), run_over=x.loc[x["run"] == 1, "n"].sum() / x["n"].sum(), paired=2 * q.min(axis=1).sum() / x["n"].sum(),
                      **{n: f"{v[0]:+.2f} (t {v[0] / v[1]:+.1f})" for n, v in c.items()}, usd_day_at_start=(x["n"] * (x["mstart"] - x["p"])).sum() / days))
    return pd.DataFrame(o)


if __name__ == "__main__":
    pd.set_option("display.width", 240)
    part = "hold" if "hold" in sys.argv else "dev"
    f = run(part)
    f.to_parquet(A / f"pregame_{part}.parquet")
    print(part, "cents a contract: US mid 5 minutes later, US mid just before the start, result")
    print(report(f, ["variant"]).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
    print(report(f, ["variant", "grp"]).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
    f["queue"] = pd.cut(f["queue"], [-1, 0, 20, 100, 500, 2000, 1e12], labels=["first", "1-20", "21-100", "101-500", "501-2000", "2000+"])
    print("\njoin, by the queue we joined\n" + report(f[f["variant"] == "join"], ["variant", "queue"]).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
    g = f[(f["variant"] == "join") & (f["grp"] != "tennis")]
    print("\njoin without tennis\n" + report(g, ["variant", "queue"]).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
