"""Pre-match maker backtest on Kalshi, priced off global Polymarket. Research only, local files, no network, no orders.
Rules FIXED Nov 30 2026 before the first run (Pinnacle history needs an OddsPapi key this laptop doesn't have, so the
user chose Polymarket as the anchor).

    .venv/bin/python research/kalshi_prematch_maker.py /var/tmp/lag_tennis /var/tmp/lag_esports

Data per sport dir (sport_links.py + ktrades_par.py): links.parquet (Kalshi event <-> Polymarket match, winners agree),
fills2.parquet (Polymarket fills, start_ts), kalshi_trades.parquet (every Kalshi print with taker_side).
Tennis: ATP / WTA / Challengers, Aug 10 - Nov 8 2026. Esports: CS2 / Dota 2 / LoL / Valorant, Aug 10 - Nov 7 2026.

Pre-match only: Kalshi prints in the 24h before the listed start (tennis starts are scheduled, usually late, so prints
before them are pre-match).
Fair for team j: median of the last 5 Polymarket taker prints of that match (3+ needed) known 5s before the Kalshi print,
newest no older than F seconds; fair in 5-95%.
Quote: a resting offer to sell team j at s = fair_j + m, rounded UP to the cent (the same as a bid for the other team at
1 - s), 3-97c. Fill (price priority, last in the queue at s, never on touch): a taker bought team j at a >= s + 1c, so
our cheaper offer would have been hit first; we fill at s, at most 20 contracts a print.
P&L a contract = s - won_j - maker fee; capital = 1 - s + maker fee. Maker fee = rate x s(1-s) a contract (Kalshi rounds
to $0.0001; ignored): tennis 0.0175 (tennis series charge makers), esports 0 (fee_type "quadratic", no maker fee).
Held to the result.
Grid per sport: m in 1, 2, 3, 4, 6c x F in 60 / 600s = 10 variants.
Measures, pooled over capital, errors clustered by match (never one vote per match):
  ROI held to result on the first $100 of capital per match in time order (the main measure) and uncapped;
  closing value (CLV) = s - the Polymarket fair at the listed start (last fair before it, within 1h), less the fee;
  markout = s - the Polymarket fair 5 min and 60 min after the fill (capped at the start), less the fee;
  fills and capital a day (capacity).
Split: train = the first 60% of matches by start, test = the rest.
Pick per sport: the highest train t (first-$100 ROI) among variants with 30+ train matches.
PASS (a pre-match maker worth building): train t >= 3, then test ROI > 0 with t >= 2 AND test CLV > 0. Else not supported.
Reported but never used to pick: tennis with no maker fee; the pick split by time to start (< 2h / 2-24h).
Known optimism: the fill assumes the taker would have traded at our better price and that no resting order at s was
ahead of us on prints through s; Kalshi books aren't in this history, so we can't check that our offer would have
been the best one (it is at least 1c under the print). Known pessimism: prints exactly at s are never counted.
"""
from __future__ import annotations

import math
import sys

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

MS, FRESH, LAT, CAP, MAX_N, WINDOW = (1, 2, 3, 4, 6), (60.0, 600.0), 5.0, 100.0, 20, 86400.0
MAKER_FEE = {"tennis": 0.0175, "esports": 0.0}


def load(d):
    L = pd.read_parquet(f"{d}/links.parquet")
    L = L[L.agree].reset_index(drop=True)
    f = pd.read_parquet(f"{d}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "start_ts", "taker"])
    starts = f.groupby("condition_id").start_ts.first()
    cid = {c: i for i, c in enumerate(L.condition_id)}
    f = f[f.taker & f.condition_id.isin(cid)]
    p = pd.DataFrame({"m": f.condition_id.map(cid).astype(np.int32), "ts": f.ts.astype(float),
                      "p0": np.where(f.outcome_index == 0, f.price, 1 - f.price)})
    del f
    start = np.array([starts.get(c, np.nan) for c in L.condition_id], float)
    tm = {t: (n, 0) for n, t in enumerate(L.ticker0)} | {t: (n, 1) for n, t in enumerate(L.ticker1)}
    k = pq.read_table(f"{d}/kalshi_trades.parquet", columns=["ticker", "yes_price", "count", "taker_side", "ts"],
                      read_dictionary=["ticker", "taker_side"]).to_pandas()
    cats = k.ticker.cat.categories
    cm = np.array([tm.get(t, (-1, 0))[0] for t in cats]); ci = np.array([tm.get(t, (-1, 0))[1] for t in cats])
    codes = k.ticker.cat.codes.to_numpy()
    k = k.drop(columns="ticker").assign(m=cm[codes], i=ci[codes])
    k = k[k.m >= 0]
    k["start"] = start[k.m.to_numpy()]
    k = k[(k.ts < k.start) & (k.ts >= k.start - WINDOW)]
    yes = (k.taker_side == "yes").to_numpy()
    j = np.where(yes, k.i, 1 - k.i)
    w = L.poly_winner.to_numpy()[k.m.to_numpy()]
    out = pd.DataFrame({"m": k.m.to_numpy(np.int32), "ts": k.ts.to_numpy(float), "start": k.start.to_numpy(float), "j": j,
                        "a": np.where(yes, k.yes_price, 1 - k.yes_price).round(4), "count": k["count"].to_numpy(float),
                        "won": (j == w).astype(float)})
    return out.sort_values("ts", kind="stable").reset_index(drop=True), p, start


def med5(p):
    p = p.sort_values(["m", "ts"], kind="stable")
    r = p.groupby("m").p0.rolling(5, min_periods=3).median().reset_index(level=0, drop=True)
    return p.assign(f0=r)[["m", "ts", "f0"]].dropna().rename(columns={"ts": "fts"}).sort_values("fts", kind="stable")


def fair_at(m, t, src, tol):
    x = pd.DataFrame({"m": m, "key": t, "n": np.arange(len(t))}).sort_values("key", kind="stable")
    r = pd.merge_asof(x, src, left_on="key", right_on="fts", by="m", direction="backward", tolerance=tol)
    return r.set_index("n").f0.sort_index().to_numpy()


def st(x, cap=CAP, pnl="p"):
    if cap:
        b = x.groupby("m").u.cumsum() - x.u
        f = np.clip((cap - b) / x.u, 0, 1)
        x = x.assign(u=x.u * f, **{pnl: x[pnl] * f})
    g = x.dropna(subset=[pnl]).groupby("m")[["u", pnl]].sum()
    g = g[g.u > 0]
    if len(g) < 3:
        return dict(matches=len(g), roi=np.nan, se=np.nan, t=np.nan, usd=g.u.sum())
    r = g[pnl].sum() / g.u.sum()
    se = math.sqrt(((g[pnl] - r * g.u) ** 2).sum()) / g.u.sum()
    t = g[pnl].mean() / (g[pnl].std() / math.sqrt(len(g))) if g[pnl].std() > 0 else np.nan
    return dict(matches=len(g), roi=r, se=se, t=t, usd=g.u.sum())


def fills(k, m, F, rate):
    f0 = k[f"f{int(F)}"].to_numpy()
    f = np.where(k.j == 0, f0, 1 - f0)
    s = np.ceil((f + m / 100) * 100 - 1e-6) / 100
    ok = ~np.isnan(f) & (f >= .05) & (f <= .95) & (s >= .03) & (s <= .97) & (k.a.to_numpy() >= s + .01 - 1e-9)
    x = k[ok].copy()
    x["s"] = s[ok]
    n = np.minimum(x["count"], MAX_N)
    fee = rate * x.s * (1 - x.s)
    x["n_"] = n
    x["u"] = n * (1 - x.s + fee)
    x["p"] = n * (x.s - x.won - fee)
    for c in ("close", "h300", "h3600"):
        v0 = x[c].to_numpy()
        v = np.where(x.j == 0, v0, 1 - v0)
        x[f"p_{c}"] = n * (x.s - v - fee)
    return x


def pct(v):
    return f"{100*v:+.1f}%" if pd.notna(v) else ""


def run(d):
    sport = "tennis" if "tennis" in d else "esports"
    k, p, start = load(d)
    src = med5(p)
    for F in FRESH:
        k[f"f{int(F)}"] = fair_at(k.m.to_numpy(), k.ts.to_numpy() - LAT, src, F)
    k["close"] = fair_at(k.m.to_numpy(), k.start.to_numpy() - 1e-3, src, 3600.0)
    for h in (300, 3600):
        k[f"h{h}"] = fair_at(k.m.to_numpy(), np.minimum(k.ts.to_numpy() + h, k.start.to_numpy() - 1e-3), src, 3600.0)
    ms = pd.Series(start).dropna()
    ms = ms[ms.index.isin(k.m.unique())]
    cut = ms.quantile(.6)
    k["train"] = k.start < cut
    days = {True: (cut - ms.min()) / 86400, False: (ms.max() - cut) / 86400}
    print(f"\n######## {sport}: {k.m.nunique()} matches with pre-match Kalshi prints, {len(k):,} prints "
          f"({k['count'].sum():,.0f} contracts); split {pd.Timestamp(cut, unit='s'):%Y-%m-%d %H:%M} UTC; "
          f"train {days[True]:.0f} d, test {days[False]:.0f} d; maker fee {MAKER_FEE[sport]}")
    rows, keep = [], {}
    for rate_name, rate in (("fee", MAKER_FEE[sport]),) + ((("nofee", 0.0),) if MAKER_FEE[sport] else ()):
        for F in FRESH:
            for m in MS:
                x = fills(k, m, F, rate)
                keep[(rate_name, F, m)] = x
                for part in (True, False):
                    y = x[x.train == part]
                    c, a = st(y), st(y, cap=None)
                    rows.append(dict(fee=rate_name, F=int(F), m=m, part="train" if part else "test", fills=len(y),
                                     per_day=len(y) / days[part], usd_day=y.u.sum() / days[part], matches=c["matches"],
                                     cap_roi=c["roi"], cap_se=c["se"], cap_t=c["t"], roi=a["roi"], roi_se=a["se"],
                                     clv=st(y, None, "p_close")["roi"], mk5m=st(y, None, "p_h300")["roi"],
                                     mk60m=st(y, None, "p_h3600")["roi"], cap_clv=st(y, CAP, "p_close")["roi"]))
    t = pd.DataFrame(rows)
    show = t.copy()
    for c in ("cap_roi", "cap_se", "roi", "roi_se", "clv", "mk5m", "mk60m", "cap_clv"):
        show[c] = show[c].map(pct)
    print(show.round(2).to_string(index=False))
    tr = t[(t.fee == "fee") & (t.part == "train") & (t.matches >= 30)]
    if tr.empty:
        print("no variant has 30+ train matches"); return
    pk = tr.sort_values("cap_t", ascending=False).iloc[0]
    te = t[(t.fee == "fee") & (t.part == "test") & (t.F == pk.F) & (t.m == pk.m)].iloc[0]
    ok = pk.cap_t >= 3 and te.cap_roi > 0 and te.cap_t >= 2 and te.clv > 0
    print(f"\nPICK ({sport}): m {pk.m}c, F {pk.F}s: train first-$100 ROI {pct(pk.cap_roi)} (t {pk.cap_t:.2f}, {pk.matches} matches)")
    print(f"  test: first-$100 ROI {pct(te.cap_roi)} +/- {pct(te.cap_se)} (t {te.cap_t:.2f}, {te.matches} matches); "
          f"uncapped {pct(te.roi)} +/- {pct(te.roi_se)}; CLV {pct(te.clv)}; markout 5m {pct(te.mk5m)} / 60m {pct(te.mk60m)}; "
          f"{te.per_day:.0f} fills, ${te.usd_day:,.0f} capital a day")
    print(f"  VERDICT ({sport}): {'PASS' if ok else 'not supported'}")
    x = keep[("fee", float(pk.F), int(pk.m))]
    x = x.assign(when=np.where(x.start - x.ts < 7200, "<2h", "2-24h"))
    for (part, w), g in x.groupby([x.train.map({True: "train", False: "test"}), "when"]):
        a = st(g, None)
        print(f"  pick, {part} {w}: {len(g)} fills, {a['matches']} matches, ROI {pct(a['roi'])} +/- {pct(a['se'])}, "
              f"CLV {pct(st(g, None, 'p_close')['roi'])}")


if __name__ == "__main__":
    pd.set_option("display.width", 260)
    for d in sys.argv[1:]:
        run(d)
