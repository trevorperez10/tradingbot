"""Does the wait-and-recheck filter pay on the 90-day history (Aug 10 - Nov 7 2026)? Rule fixed Nov 25 2026 before running.

    .venv/bin/python research/lag_filter90.py /var/tmp/lag_esports

The filter was found on the live quotes of Nov 9-25 (value left 60s after a signal), so this history is independent of it.

Baseline (the live rules): an in-play Kalshi print is an ask someone hit for team j at price a. Polymarket = last taker
print at least LAT = 2s earlier (at most 60s old). Edge = fair / (a + fee) - 1 in [1%, 4%], fair >= 35%. Held to the
result, Kalshi taker fee, at most 100 contracts a print, dollar-weighted; every statistic is clustered by match.
KEPT = both of:
  held      the Polymarket price known LAT + 3s before the print also gave edge >= 1% at price a;
  not down  the last price somebody paid to buy team j on Kalshi 30s-10min earlier is not 1c or more above a.
Prints with no such earlier Kalshi price or no earlier Polymarket price are unclassified and left out of both groups.
PASS needs all of, fixed in advance:
  1. kept ROI beats dropped ROI, one-sided match-bootstrap p < 0.05;
  2. kept ROI > 0 in both halves (matches split at the median start);
  3. kept t >= 2.
Declared secondary looks, which cannot turn a FAIL into a PASS: each half of the filter alone, and LAT = 5s.
"""
import math, sys
import numpy as np, pandas as pd
FEE, TOL = 0.07, 60.0


def build(k, p, links, starts, lat):
    """k: Kalshi prints; p: Polymarket taker prints (condition_id, ts, p0)."""
    L = links[links.agree].reset_index(drop=True); cid = {c: n for n, c in enumerate(L.condition_id)}
    side = pd.DataFrame({"ticker": list(L.ticker0) + list(L.ticker1), "m": list(range(len(L))) * 2,
                         "i": [0] * len(L) + [1] * len(L), "w": list(L.poly_winner) * 2})
    k = k.merge(side, on="ticker").drop(columns="ticker"); yes = (k.taker_side == "yes").to_numpy()
    k["j"] = np.where(yes, k.i, 1 - k.i); k["a"] = np.where(yes, k.yes_price, 1 - k.yes_price).round(4)
    k["won"] = (k.j == k.w).astype(float); k["start"] = k.m.map(pd.Series([starts.get(c, np.nan) for c in L.condition_id]))
    k = k[(k.a >= .03) & (k.a <= .97)].drop(columns=["taker_side", "yes_price", "i", "w"])
    p = p[p.condition_id.isin(cid)]; p = pd.DataFrame({"m": p.condition_id.map(cid).astype(int), "pts": p.ts.astype(float), "p0": p.p0})
    p = p.sort_values("pts", kind="stable")
    # the price known at time x = last print strictly usable by then
    def asof(key, right, rcol, val, by, tol):
        x = pd.DataFrame({**{b: k[b].to_numpy() for b in by}, "key": key.to_numpy(), "n": np.arange(len(k))}).sort_values("key", kind="stable")
        r = pd.merge_asof(x, right, left_on="key", right_on=rcol, by=by, direction="backward", tolerance=tol)
        return r.set_index("n")[val].sort_index().to_numpy()
    f1, f2 = (asof(k.ts - h, p, "pts", "p0", ["m"], TOL) for h in (lat, lat + 3))
    ks = k[["m", "j", "ts", "a"]].sort_values("ts", kind="stable").rename(columns={"ts": "kts", "a": "ka"})
    prev = asof(k.ts - 30, ks, "kts", "ka", ["m", "j"], 570.0)
    j = k.j.to_numpy(); k["fair"] = np.where(j == 0, f1, 1 - f1); k["fair2"] = np.where(j == 0, f2, 1 - f2); k["prev"] = prev
    k["cost"] = k.a + FEE * k.a * (1 - k.a); k["edge"] = k.fair / k.cost - 1; k["edge2"] = k.fair2 / k.cost - 1
    k = k[(k.ts >= k.start) & (k.edge >= .01) & (k.edge <= .04) & (k.fair >= .35)].copy()
    k["held"] = np.where(k.edge2.isna(), np.nan, (k.edge2 >= .01 - 1e-12).astype(float))
    k["notdown"] = np.where(k.prev.isna(), np.nan, (k.prev - k.a < .01 - 1e-9).astype(float))
    k["u"] = k["count"].clip(upper=100) * k.cost; k["p"] = k.u * (k.won / k.cost - 1)
    return k


def stat(d, med=None):
    g = d.groupby("m")[["u", "p"]].sum(); r = g.p.sum() / g.u.sum(); se = math.sqrt(((g.p - r * g.u) ** 2).sum()) / g.u.sum()
    o = {"prints": len(d), "matches": len(g), "usd_k": g.u.sum() / 1e3, "ROI%": 100 * r, "se": 100 * se,
         "t": g.p.mean() / (g.p.std() / math.sqrt(len(g))), "claimed%": 100 * (d.edge * d.u).sum() / d.u.sum()}
    if med is not None:
        for n, x in (("H1%", d[d.start < med]), ("H2%", d[d.start >= med])):
            o[n] = 100 * x.p.sum() / x.u.sum()
    return o


def diff(a, b, n=5000, seed=0):
    ix = sorted(set(a.m) | set(b.m)); A, B = (x.groupby("m")[["u", "p"]].sum().reindex(ix, fill_value=0).to_numpy() for x in (a, b))
    k = np.random.default_rng(seed).integers(0, len(ix), (n, len(ix))); s = A[k].sum(1), B[k].sum(1)
    d = s[0][:, 1] / s[0][:, 0] - s[1][:, 1] / s[1][:, 0]
    return 100 * (A[:, 1].sum() / A[:, 0].sum() - B[:, 1].sum() / B[:, 0].sum()), float(np.mean(d <= 0)), 100 * d.std()


def main(S):
    pd.set_option("display.width", 220)
    links = pd.read_parquet(f"{S}/links.parquet"); k = pd.read_parquet(f"{S}/kalshi_trades.parquet")
    q = pd.read_parquet(f"{S}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "start_ts"], filters=[("taker", "==", True)])
    starts = q.groupby("condition_id").start_ts.first(); q["p0"] = np.where(q.outcome_index == 0, q.price, 1 - q.price)
    for lat in (2.0, 5.0):
        d = build(k, q, links, starts, lat); med = d.groupby("m").start.first().median()
        c = d[d.held.notna() & d.notdown.notna()]; keep = (c.held == 1) & (c.notdown == 1)
        print(f"\n=== LAT {lat:.0f}s {'(PRIMARY)' if lat == 2 else '(secondary)'}: {len(d):,} live-rule prints, {len(c):,} classified")
        T = {"live rules, all": d, "classified": c, "KEPT": c[keep], "DROPPED": c[~keep], "held only": c[c.held == 1], "not held": c[c.held == 0],
             "Kalshi not down": c[c.notdown == 1], "Kalshi down 1c+": c[c.notdown == 0]}
        print(pd.DataFrame({n: stat(x, med) for n, x in T.items()}).T.round(2).to_string())
        dd, p, sd = diff(c[keep], c[~keep]); s = stat(c[keep], med); chk = [dd > 0 and p < .05, s["H1%"] > 0 and s["H2%"] > 0, s["t"] >= 2]
        print(f"kept - dropped = {dd:+.2f} pts (bootstrap sd {sd:.2f}, one-sided p {p:.3f}); checks 1/2/3 = {chk} -> {'PASS' if all(chk) else 'FAIL'}")


if __name__ == "__main__":
    main(sys.argv[1])
