"""Rest a bid at the best price on a near-certain side (95c+), at the back of the queue, no maker fee, hold to the result. Simulated on recorded Polymarket US books.

    arch -x86_64 .venv/bin/python research/alpha_discovery/late.py esports|sports [hold]

The earlier study (post_match_stale.py) only BOUGHT the ask. Here we wait: join the best bid once it is >= LO, move with it, queue = the size shown when we arrive, nobody
ahead ever cancels (cautious), filled by prints after the queue is used up, or in full when the price trades or quotes through us (the comebacks). One team at a time, CAP
contracts an event side, LAT seconds to react."""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import A, cl  # noqa: E402


def simulate(t, bid, bq, ask, op, tt, tp, tq, lo, hi, cap, lat):
    """Own-side book (t, bid, bq, ask, op) and prints that hit bids (tt, tp, tq). Returns [(time, price, contracts, 1 if run over)]."""
    out, pos = [], 0.0
    my, queue, since = np.nan, 0.0, 0.0                                       # resting price, contracts ahead, when it arrives
    i, k, n, m = 0, 0, len(t), len(tt)
    while (i < n or k < m) and pos < cap - 1e-9:
        if k < m and (i >= n or tt[k] <= t[i]):                               # a print that hit bids
            if my == my and tt[k] >= since:
                if tp[k] < my - 1e-9:
                    out.append((tt[k], my, cap - pos, 1)); pos = cap
                elif tp[k] < my + 1e-9:
                    q = tq[k] - queue
                    queue = max(0.0, -q)
                    if q > 1e-9:
                        q = min(q, cap - pos)
                        out.append((tt[k], my, q, 0)); pos += q
            k += 1
            continue
        b, a, now = bid[i], ask[i], t[i]
        if my == my and now >= since and a <= my + 1e-9:                      # the ask came through us
            out.append((now, my, cap - pos, 1)); pos = cap; break
        want = b if (op[i] == 1 and lo - 1e-9 <= b <= hi + 1e-9) else np.nan
        if want != my and not (want != want and my != my):
            if my == my and now >= since and (want != want or want < my):     # price dropped under us: we'd have been hit unless the level was cancelled
                pass                                                          # a drop by cancellation leaves us alone at the top; pull after LAT
            my, queue, since = want, (bq[i] if want == want else 0.0), now + lat
        i += 1
    return out


def one(a):
    slug, x, var = a
    f = A / "bbo" / f"{slug}.parquet"
    if not f.exists():
        return None
    b = pd.read_parquet(f)
    z = {c: b[c].to_numpy(float) for c in ("t", "bid", "bq", "ask", "aq", "open")}
    if np.nanmax(np.r_[z["bid"], 1 - z["ask"], 0]) < 0.95:
        return None
    x = x.sort_values("t")
    lt, m = x["long"].iloc[0], x.iloc[0]
    pl = m["payout"] if m["team"] == lt else 1 - m["payout"]
    o = []
    for side in (0, 1):                                                       # 0: bids on the long team; 1: bids on the short team
        own = (x["team"] == lt) if side == 0 else (x["team"] != lt)
        y = x[own]
        bk = (z["t"], z["bid"], z["bq"], z["ask"], z["open"]) if side == 0 else (z["t"], np.round(1 - z["ask"], 4), z["aq"], np.round(1 - z["bid"], 4), z["open"])
        pay = pl if side == 0 else 1 - pl
        for name, kw in var.items():
            r = simulate(*bk, y["t"].to_numpy(float), y["px"].to_numpy(float), y["qty"].to_numpy(float), **kw)
            o += [(name, slug, m["ev"], m["grp"], m["start_ts"], *q, pay) for q in r]
    return o


def run(kind, part, var):
    d = pd.read_parquet(A / f"{kind}_{part}.parquet", columns=["t", "team", "px", "qty", "payout", "ev", "grp", "start_ts", "slug"])
    for c in ("ev", "grp", "slug"):
        d[c] = d[c].astype(str)
    d["long"] = 0 if kind == "sports" else d["slug"].map(pd.read_csv(A / "matches.csv.gz").drop_duplicates("slug").set_index("slug")["side0"].map(lambda s: 0 if s == 0 else 1))
    with ProcessPoolExecutor(10) as ex:
        r = [y for x in ex.map(one, [(s, x, var) for s, x in d.groupby("slug")], chunksize=8) if x for y in x]
    return pd.DataFrame(r, columns="variant slug ev grp start_ts t p n run pay".split())


def report(f, by):
    o = []
    for k, x in f.groupby(by, observed=True):
        a, s, n = cl(100 * x["n"] * (x["pay"] - x["p"]), x["n"], x["ev"])
        e = x.groupby("ev").apply(lambda v: (v["n"] * (v["pay"] - v["p"])).sum(), include_groups=False)
        o.append(dict(zip(by, k), events=n, losing=int((e < -1e-9).sum()), ct=x["n"].sum(), run_over=x.loc[x["run"] == 1, "n"].sum() / x["n"].sum(), paid=(x["n"] * x["p"]).sum() / x["n"].sum(),
                      won=(x["n"] * x["pay"]).sum() / x["n"].sum(), cents=a, t=a / s if s else np.nan, usd=(x["n"] * (x["pay"] - x["p"])).sum()))
    return pd.DataFrame(o)


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    kind, part = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "dev"
    V = {f"{lo:.2f}-{hi:.2f}": dict(lo=lo, hi=hi, cap=100.0, lat=0.25) for lo, hi in ((0.95, 0.96), (0.95, 0.99), (0.97, 0.99), (0.99, 0.995))}
    f = run(kind, part, V)
    f.to_parquet(A / f"late_{kind}_{part}.parquet")
    print(kind, part)
    print(report(f, ["variant"]).to_string(index=False, float_format=lambda v: f"{v:,.3f}"))
    print(report(f[f["variant"] == "0.95-0.99"], ["variant", "grp"]).to_string(index=False, float_format=lambda v: f"{v:,.3f}"))
