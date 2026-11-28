"""Maker (resting-order) backtest for Kalshi esports. Rules fixed Nov 25 2026 before running.

    .venv/bin/python research/maker_backtest.py HISTORY_DIR [LIVE_DIR]

We rest offers to sell each team at s = fair + m, rounded up to the cent (a bid on the other side of the same market is
the same thing). A print where a taker paid a >= s + 1c for that team would have hit us first (price priority), so we
fill at s. Prints at exactly s are not counted (we don't know our place in the queue). P&L a contract = s - (1 if that
team won), capital 1 - s, no maker fee (series fee_type "quadratic", checked on the API). At most 20 contracts a print.
fair: FAMILY P = median of the last 5 Polymarket taker prints known LAT seconds before (newest <= 60s old);
      FAMILY K = the same from Kalshi's own prints (no Polymarket at all).
Grid, all of it: m in 0,1,2,3,4,6c x phase in-play / pre-match x family P / K, LAT 5s = 24 variants.
Measure: pooled P&L over capital, chronological cap (first $100 of capital in each match), match-clustered errors.
PASS: train (first 60% of matches by start) t >= 3, then test (last 40%) t >= 2 with ROI > 0, then positive on the live
matches since Nov 9. Declared sensitivity for survivors only: LAT 2 / 10 / 20s, other caps, game, price, halves.
"""
import math, sys
import numpy as np, pandas as pd


def prints(d):
    L = pd.read_parquet(f"{d}/links.parquet"); L = L[L.agree].reset_index(drop=True)
    q = pd.read_parquet(f"{d}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "start_ts", "taker"], filters=[("taker", "==", True)])
    starts = q.groupby("condition_id").start_ts.first(); cid = {c: i for i, c in enumerate(L.condition_id)}
    q = q[q.condition_id.isin(cid)]; p = pd.DataFrame({"m": q.condition_id.map(cid).astype(int), "ts": q.ts.astype(float), "p0": np.where(q.outcome_index == 0, q.price, 1 - q.price)})
    k = pd.read_parquet(f"{d}/kalshi_trades.parquet")
    side = pd.DataFrame({"ticker": list(L.ticker0) + list(L.ticker1), "m": list(range(len(L))) * 2, "i": [0] * len(L) + [1] * len(L), "w": list(L.poly_winner) * 2})
    k = k.merge(side, on="ticker"); yes = (k.taker_side == "yes").to_numpy()
    k["j"] = np.where(yes, k.i, 1 - k.i); k["a"] = np.where(yes, k.yes_price, 1 - k.yes_price).round(4); k["won"] = (k.j == k.w).astype(float)
    k["start"] = k.m.map(pd.Series([starts.get(c, np.nan) for c in L.condition_id])); k["p0"] = np.where(k.j == 0, k.a, 1 - k.a)
    g = np.array([t[2:6] for t in L.ticker0]); k["game"] = g[k.m]
    return k.drop(columns=["taker_side", "yes_price", "w"]).sort_values("ts", kind="stable").reset_index(drop=True), p


def med5(x):
    x = x.sort_values("ts", kind="stable"); r = x.groupby("m").p0.rolling(5, min_periods=3).median()
    return x.assign(f0=r.reset_index(level=0, drop=True))[["m", "ts", "f0"]].rename(columns={"ts": "fts"}).dropna().sort_values("fts", kind="stable")


def with_fair(k, src, lat):
    x = pd.DataFrame({"m": k.m, "key": k.ts - lat, "n": np.arange(len(k))}).sort_values("key", kind="stable")
    f0 = pd.merge_asof(x, src, left_on="key", right_on="fts", by="m", direction="backward", tolerance=60.0).set_index("n").f0.sort_index().to_numpy()
    return k.assign(fair=np.where(k.j == 0, f0, 1 - f0))


def fills(k, m, phase, fair="fair"):
    f = k[fair].to_numpy(); s = np.ceil((f + m / 100) * 100 - 1e-6) / 100
    ok = ~np.isnan(f) & (f >= .05) & (f <= .95) & (s >= .03) & (s <= .97) & (k.a.to_numpy() >= s + .01 - 1e-9) & ((k.ts >= k.start) == (phase == "in-play")).to_numpy()
    x = k[ok].copy(); x["s"] = s[ok]; n = np.minimum(x["count"], 20); x["u"] = n * (1 - x.s); x["p"] = n * (x.s - x.won); x["n_"] = n
    return x


def first(x, usd):
    b = x.groupby("m").u.cumsum() - x.u; f = np.clip((usd - b) / x.u, 0, 1); return x.assign(u=x.u * f, p=x.p * f)


def st(x, cap=100):
    y = first(x, cap) if cap else x; g = y.groupby("m")[["u", "p"]].sum()
    if len(g) < 10: return dict(matches=len(g), roi=np.nan, se=np.nan, t=np.nan, usd=0, pnl=0)
    r = g.p.sum() / g.u.sum(); se = math.sqrt(((g.p - r * g.u) ** 2).sum()) / g.u.sum()
    return dict(matches=len(g), roi=100 * r, se=100 * se, t=g.p.mean() / (g.p.std() / math.sqrt(len(g))), usd=g.u.sum(), pnl=g.p.sum())


def main(H, V=None):
    pd.set_option("display.width", 230); k, p = prints(H); sp, sk = med5(p), med5(k[["m", "ts", "p0"]])
    cut = k.groupby("m").start.first().quantile(.6); fam = {"P": with_fair(k, sp, 5.0), "K": with_fair(k, sk, 5.0)}; rows = []; keep = []
    if V: vk, vp = prints(V); vf = {"P": with_fair(vk, med5(vp), 5.0), "K": with_fair(vk, med5(vk[["m", "ts", "p0"]]), 5.0)}
    for F in fam:
        for ph in ("in-play", "pre-match"):
            for m in (0, 1, 2, 3, 4, 6):
                x = fills(fam[F], m, ph); tr, te = st(x[x.start < cut]), st(x[x.start >= cut]); r = dict(fam=F, phase=ph, m=m, **{f"tr_{a}": tr[a] for a in ("matches", "roi", "t")}, **{f"te_{a}": te[a] for a in ("matches", "roi", "se", "t", "usd")})
                if V: lv = st(fills(vf[F], m, ph)); r.update(live_matches=lv["matches"], live_roi=lv["roi"], live_se=lv["se"], live_t=lv["t"])
                r["PASS"] = tr["t"] >= 3 and te["t"] >= 2 and te["roi"] > 0 and (not V or lv["roi"] > 0); rows.append(r)
    print(pd.DataFrame(rows).round(2).to_string(index=False)); return fam, k, p, cut


if __name__ == "__main__":
    main(*sys.argv[1:3])
