"""Quote one cent INSIDE a wide Polymarket US spread, on both sides, first in line. Simulated fills on recorded books; nothing is sent.

    arch -x86_64 .venv/bin/python research/alpha_discovery/inside.py esports|sports [hold]          # DEV events unless `hold`

Earlier studies joined the best price (behind a queue) or rested a fixed distance under a leading venue. This one uses only the US book: when best ask - best bid >= S, bid
at best + 1c and offer at best - 1c. We are alone at a new price, so there is no queue to guess. A quote uses the book LAT seconds ago; post-only: not placed if the ask had
already come down to it. It is filled by (a) every print on that side at our price or worse, at most SIZE contracts a second and the size printed, and (b) in full whenever the
other side of the book moves onto or through our price while we rest there - the bad fills a table of real trades never shows. |net| <= NET contracts a market.
What it cannot show: rivals stepping in front of us once we are there. `undercut` = share of quotes improved within 5 seconds in the real book, as a hint."""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import A, cl  # noqa: E402

TICK, SIZE, NET = 0.01, 10.0, 50.0


def asof(ts, x, t):
    i = np.searchsorted(ts, t, side="right") - 1
    return np.where(i >= 0, x[np.maximum(i, 0)], np.nan)


def simulate(b: dict, tr: dict, s: float, lat: float, step: float = TICK, lo=0.05, hi=0.95, size=SIZE, net_cap=NET, age: float = 0.0) -> list[tuple]:
    """b: t, bid, ask, open (long book). tr: t, px, qty, buy (taker bought long). Returns (t, +1 bought long / -1 sold long, price, contracts, 1 if run over)."""
    t, bid, ask = b["t"], b["bid"], b["ask"]
    wide = (ask - bid >= s - 1e-9) & (b["open"] == 1) & (bid >= lo) & (ask <= hi)
    if not wide.any():
        return []
    q = {1: np.where(wide, bid + step, np.nan), -1: np.where(wide, ask - step, np.nan)}
    live = t + lat                                                                       # row i governs our quotes from live[i] to live[i + 1]
    ev = []
    for side in (1, -1):
        p = q[side]
        opp = ask if side == 1 else bid
        there = asof(t, opp, live)                                                       # the other side when the quote arrives
        ok = ~np.isnan(p) & (((there - p) * side > 1e-9) | np.isnan(there))
        p = np.where(ok, p, np.nan)
        k = tr["buy"] == (side == -1)                                                    # takers who sell long hit our bid
        i = np.searchsorted(live, tr["t"][k], side="right") - 1
        ours = np.where(i >= 0, p[np.maximum(i, 0)], np.nan)
        hit = (ours - tr["px"][k]) * side >= -1e-9                                       # printed at our price or worse for the taker
        ev += [(a, side, c, d, 0) for a, c, d in zip(tr["t"][k][hit], ours[hit], tr["qty"][k][hit])]
        i = np.searchsorted(live, t, side="right") - 1
        ours = np.where(i >= 0, p[np.maximum(i, 0)], np.nan)
        run = (ours - opp) * side >= -1e-9
        ev += [(a, side, c, size, 1) for a, c in zip(t[run], ours[run])]
    ev.sort(key=lambda x: (x[0], -x[4]))
    out, net, last, used = [], 0.0, {1: -9.0, -1: -9.0}, {1: 0.0, -1: 0.0}
    for a, side, p, n, r in ev:
        if a - last[side] > 1.0:
            last[side], used[side] = a, 0.0
        n = min(n, size - used[side], net_cap - side * net)
        if n > 1e-9:
            used[side] += n
            net += side * n
            out.append((a, side, p, n, r))
    return out


def one(a):
    slug, x, variants = a
    f = A / "bbo" / f"{slug}.parquet"
    if not f.exists():
        return []
    b = pd.read_parquet(f)
    b = {c: b[c].to_numpy(float) for c in ("t", "bid", "ask", "open")}
    m = x.iloc[0]
    # the panel is maker-side; back to the long book
    lt = m["long"]
    buy = (x["team"] != lt).to_numpy()
    tr = dict(t=x["t"].to_numpy(float), px=np.where(buy, 1 - x["px"], x["px"]), qty=x["qty"].to_numpy(float), buy=buy)
    pl = m["payout"] if m["team"] == lt else 1 - m["payout"]
    mid = (np.nan_to_num(b["bid"], nan=0.0) + np.nan_to_num(b["ask"], nan=1.0)) / 2
    rows = []
    for name, kw in variants.items():
        r = simulate(b, tr, **kw)
        if not r:
            continue
        o = pd.DataFrame(r, columns=["t", "side", "p", "n", "run"])
        for h in (60, 300, 1800):
            v = np.where(o["t"] + h <= b["t"][-1], asof(b["t"], mid, o["t"].to_numpy() + h), pl)
            o[f"v{h}"] = o["side"] * (v - o["p"])
        o["res"] = o["side"] * (pl - o["p"])
        o["cost"] = np.where(o["side"] == 1, o["p"], 1 - o["p"])
        rows.append(o.assign(variant=name, slug=slug, ev=m["ev"], grp=m["grp"], start_ts=m["start_ts"]))
    return rows


def run(kind, part, variants):
    d = pd.read_parquet(A / f"{kind}_{part}.parquet")
    d["ev"], d["grp"], d["slug"] = d["ev"].astype(str), d["grp"].astype(str), d["slug"].astype(str)
    if kind == "sports":
        d["long"] = 0
    else:
        d["long"] = d["slug"].map(pd.read_csv(A / "matches.csv.gz").drop_duplicates("slug").set_index("slug")["side0"].map(lambda s: 0 if s == 0 else 1))
    cols = ["t", "team", "px", "qty", "payout", "ev", "grp", "start_ts", "long"]
    jobs = [(s, x[cols], variants) for s, x in d.groupby("slug")]
    with ProcessPoolExecutor(10) as ex:
        r = [y for x in ex.map(one, jobs, chunksize=8) for y in x]
    return pd.concat(r, ignore_index=True), d["ev"].nunique(), (d["t"].max() - d["t"].min()) / 86400


def report(f, by=("variant",)):
    rows = []
    for k, x in f.groupby(list(by), observed=True):
        r = dict(zip(by, k), events=x["ev"].nunique(), ct=x["n"].sum(), run_over=x.loc[x["run"] == 1, "n"].sum() / x["n"].sum())
        for c in ("v60", "v300", "v1800", "res"):
            a, s, _ = cl(100 * x["n"] * x[c], x["n"], x["ev"])
            r[c] = f"{a:+.2f} ({a / s:+.1f})"
        r["ROI"] = 100 * (x["n"] * x["res"]).sum() / (x["n"] * x["cost"]).sum()
        r["$"] = (x["n"] * x["res"]).sum()
        rows.append(r)
    return pd.DataFrame(rows)


if __name__ == "__main__":
    pd.set_option("display.width", 250)
    kind, part = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "dev"
    V = {f"S{int(100 * s)} lat{lat}": dict(s=s, lat=lat) for s in (0.03, 0.05, 0.08, 0.12) for lat in (0.25, 1.0)}
    f, n, days = run(kind, part, V)
    f.to_parquet(A / f"inside_{kind}_{part}.parquet")
    print(kind, part, n, "events; cents a contract at US mid 1 / 5 / 30 min later and at the result (t by event)")
    print(report(f).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
    f["phase"] = np.where(f["t"] < f["start_ts"], "before", "after start")
    x = f[f["variant"].isin(["S5 lat0.25", "S8 lat0.25"])]
    print(report(x, ("variant", "phase")).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
    print(report(x, ("variant", "grp")).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
