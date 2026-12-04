"""LOCKED RUN INVALID AS TIMED: the price-history label is the start of the minute (real time is label + ~70-90s). Call
build(..., lat=2 - offset) for corrected timing; see CLAUDE.md.

Polymarket US vs global Polymarket lag backtest. Rules fixed Nov 25 2026 before any price history was analysed.

    .venv/bin/python research/pmus_backtest.py US_DIR HISTORY_DIR LIVE_DIR

US prices: /v1/price-history, one point a minute (longPrice = cost to buy the long side, shortPrice = to buy the other).
Fair: global Polymarket known 2s before that minute: median of the last 5 taker prints (newest <= 60s old).
Buy a side when fair / (ask + fee) - 1 >= E, in-play, US long + short <= 1.06, ask 5-95c; hold to the result. $1 a buy, at
most one buy a side per 5 min, first $20 a match. Fee 0.0695 x p x (1-p) x 30% (API taker rate after the 70% rebate,
through Dec 31 2026); the un-rebated fee is a declared sensitivity.
Fills: I = at that minute's price (optimistic: assumes the quote is live); W = at the NEXT point's price, only if it is
no worse and comes within 90s (harsh: the ask must last a minute). A minute grid can't see seconds.
Grid: E 1 / 2 / 4 / 6% x side fair >= 5% or >= 35% x I / W = 16. Pooled, match-clustered.
PASS (per variant): train (first 60% of matches by start) t >= 3, test (last 40%) t >= 2. Any pass on I only means "worth
logging live"; a pass on W is a real lead. No pass on I means the idea is dead.
"""
import math, sys
import numpy as np, pandas as pd
import maker_backtest as M
TH = 0.0695


def fair_src(d):
    _, p = None, None
    L = pd.read_parquet(f"{d}/links.parquet"); L = L[L.agree].reset_index(drop=True); cid = {c: i for i, c in enumerate(L.condition_id)}
    q = pd.read_parquet(f"{d}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker"], filters=[("taker", "==", True)]); q = q[q.condition_id.isin(cid)]
    p = pd.DataFrame({"m": q.condition_id, "ts": q.ts.astype(float), "p0": np.where(q.outcome_index == 0, q.price, 1 - q.price)})
    x = M.med5(p); x["m"] = x.m.astype(str); return x


def build(K, hist, src, lat=2.0):
    """One row per US observation and side: cid, t, j (global outcome), ask, next ask / gap, fair, won."""
    h = hist.merge(K[["cid", "side0", "poly_winner", "start_ts", "game", "src"]], on="cid"); h = h[h.lp.notna() & h.sp.notna()].sort_values(["cid", "t"], kind="stable").drop_duplicates(["cid", "t"])
    for c in ("t", "lp", "sp"): h["n" + c] = h.groupby("cid")[c].shift(-1)
    h["key"] = h.t - lat; h = h.sort_values("key", kind="stable"); s = src.rename(columns={"m": "cid"}).sort_values("fts", kind="stable")
    h = pd.merge_asof(h, s, left_on="key", right_on="fts", by="cid", direction="backward", tolerance=60.0); out = []
    for side, a, na in ((0, "lp", "nlp"), (1, "sp", "nsp")):
        j = np.where(h.side0 == 0, side, 1 - side)       # side0 = which US side is global outcome 0
        f = np.where(j == 0, h.f0, 1 - h.f0); out.append(pd.DataFrame(dict(m=h.cid, t=h.t, j=j, ask=h[a], nask=h[na], gap=h.nt - h.t, width=h.lp + h.sp, fair=f, won=(j == h.poly_winner).astype(float), start=h.start_ts, game=h.game, src=h.src)))
    x = pd.concat(out); return x[x.t >= x.start].sort_values("t", kind="stable").reset_index(drop=True)


def trades(x, E, floor, mode, fee=TH * .3):
    c = x.ask + fee * x.ask * (1 - x.ask); ok = x.fair.notna() & (x.fair >= floor) & (x.fair <= .95) & x.ask.between(.05, .95) & (x.width <= 1.06 + 1e-9) & (x.fair / c - 1 >= E)
    if mode == "W": ok &= (x.gap <= 90) & (x.nask <= x.ask + 1e-9)
    y = x[ok].copy(); p = y.nask if mode == "W" else y.ask; y["cost"] = p + fee * p * (1 - p); last, keep = {}, []
    for i, t, k in zip(y.index, y.t, zip(y.m, y.j)):
        if t - last.get(k, -1e18) >= 300: keep.append(i); last[k] = t
    y = y.loc[keep]; y["ret"] = y.won / y.cost - 1; n = y.groupby("m").cumcount(); return y[n < 20]


def st(y):
    if y.m.nunique() < 20: return dict(buys=len(y), matches=y.m.nunique(), roi=np.nan, se=np.nan, t=np.nan)
    g = y.groupby("m").ret.agg(["sum", "size"]); r = g["sum"].sum() / g["size"].sum(); se = math.sqrt(((g["sum"] - r * g["size"]) ** 2).sum()) / g["size"].sum()
    return dict(buys=len(y), matches=len(g), roi=100 * r, se=100 * se, t=r / se)


def main(U, H, V):
    pd.set_option("display.width", 220); K = pd.read_parquet(f"{U}/links.parquet"); hist = pd.read_parquet(f"{U}/hist.parquet"); x = build(K, hist, pd.concat([fair_src(H), fair_src(V)]))
    cut = K[K.cid.isin(x.m.unique())].start_ts.quantile(.6); print("US matches with prices", hist.cid.nunique(), "; in-play rows", len(x), "with fair", x.fair.notna().sum(), "on", x[x.fair.notna()].m.nunique(), "matches; split", pd.to_datetime(cut, unit="s")); rows = []
    for mode in "IW":
        for floor in (.05, .35):
            for E in (.01, .02, .04, .06):
                y = trades(x, E, floor, mode); a, b, c = st(y[y.start < cut]), st(y[y.start >= cut]), st(y); z = st(trades(x, E, floor, mode, TH)); rows.append(dict(fill=mode, floor=floor, E=E, buys=c["buys"], matches=c["matches"], tr_roi=a["roi"], tr_t=a["t"], te_roi=b["roi"], te_se=b["se"], te_t=b["t"], all_roi=c["roi"], se=c["se"], full_fee_roi=z["roi"], PASS=a["t"] >= 3 and b["t"] >= 2))
    print(pd.DataFrame(rows).round(2).to_string(index=False)); return x, K, cut


if __name__ == "__main__":
    main(*sys.argv[1:4])
