"""Other tennis approaches, after the lag and favourite ideas failed (Nov 15 2026).

    python research/tennis_explore.py SCRATCH        # SCRATCH from sport_links.py + ktrades_par.py

Rules fixed before running: matches before SPLIT (60% of them) are train, the rest test. An idea is a candidate only
if it reaches t >= 3 by match on train; it survives only with a positive test return at t >= 2. Returns are per
dollar, held to the result, prints capped at 100 contracts, dollar-weighted within a match, t on per-match P&L.

  A  Kalshi calibration: taker buys by price and phase (the baseline every idea must beat)
  B  Maker side: the other side of every print, after a maker fee, by price and by the prior 10s move
  C  Reverse lag: Polymarket taker buys priced against the last Kalshi price (Kalshi leads in tennis)
  D  Momentum / reversal: taker buys after the side's Kalshi price moved over the previous 30s
  E  Pre-match: Kalshi taker buys in the last 2h before the scheduled start, by price

30M prints on an 8 GB laptop: compact dtypes, and prior prices by searchsorted on a (match, time) key, not merges.
"""
import sqlite3, sys
from pathlib import Path
import numpy as np
import pandas as pd
pd.set_option("display.width", 250); pd.set_option("display.max_rows", 200)
ROOT = Path(__file__).resolve().parent.parent
S = sys.argv[1]
SPLIT = pd.Timestamp("2026-10-13 14:24", tz="UTC").timestamp()
TAKER, MAKER = 0.07, 0.0175            # Kalshi fee rates (C·P·(1-P)); maker fee on markets that charge one
PMUS = 0.095                           # Polymarket US taker theta (below $10k 30-day volume)


def per_match(cid, pnl, usd, train):
    g = pd.DataFrame({"cid": cid, "pnl": pnl, "usd": usd}).groupby("cid").sum()
    tr = pd.Series(train, index=cid).groupby(level=0).first().reindex(g.index)
    out = {}
    for name, h in (("train", g[tr.values]), ("test", g[~tr.values])):
        n = len(h)
        t = h.pnl.mean() / (h.pnl.std() / np.sqrt(n)) if n > 2 and h.pnl.std() > 0 else np.nan
        out |= {f"{name} n": n, f"{name} ROI": h.pnl.sum() / h.usd.sum() if h.usd.sum() else np.nan, f"{name} t": t}
    return out


def table(df, by, pnl, usd, title):
    rows = {}
    for key, d in df.groupby(by, observed=True):
        rows[key] = per_match(d.cid.to_numpy(), d[pnl].to_numpy(), d[usd].to_numpy(), d.train.to_numpy())
    r = pd.DataFrame(rows).T
    r["candidate"] = np.where((r["train t"] >= 3) & (r["train ROI"] > 0), "CANDIDATE", "")
    print(f"\n### {title}\n" + r.round(3).to_string(), flush=True)


# -- Kalshi prints -----------------------------------------------------------------------------------------------
L = pd.read_parquet(f"{S}/links.parquet"); L = L[L.agree].reset_index(drop=True)
con = sqlite3.connect(str(ROOT / "copytrade_tennis.db"))
starts = pd.read_sql("select condition_id, start_ts from poly_matches", con).set_index("condition_id").start_ts
L["start_ts"] = L.condition_id.map(starts)
code = {c: n for n, c in enumerate(L.condition_id)}
tk_cid = {**dict(zip(L.ticker0, L.index)), **dict(zip(L.ticker1, L.index))}
tk_i = {**{t: 0 for t in L.ticker0}, **{t: 1 for t in L.ticker1}}

raw = pd.read_parquet(f"{S}/kalshi_trades.parquet")
cid = raw.ticker.map(tk_cid)
ok = cid.notna()
raw, cid = raw[ok], cid[ok].astype(np.int32).to_numpy()
i = raw.ticker.map(tk_i).astype(np.int8).to_numpy()
yes = (raw.taker_side == "yes").to_numpy()
yp = raw.yes_price.to_numpy(np.float32)
k = pd.DataFrame({"cid": cid, "ts": raw.ts.to_numpy(), "j": np.where(yes, i, 1 - i).astype(np.int8),
                  "a": np.where(yes, yp, 1 - yp).astype(np.float32),
                  "n": raw["count"].clip(upper=100).to_numpy(np.float32)})
del raw, cid, i, yes, yp
k = k[(k.a >= 0.03) & (k.a <= 0.97)]
win = L.poly_winner.to_numpy(np.int8)
st = L.start_ts.to_numpy()
k["won"] = (k.j.to_numpy() == win[k.cid.to_numpy()]).astype(np.int8)
k["inplay"] = k.ts.to_numpy() >= st[k.cid.to_numpy()]
k["train"] = st[k.cid.to_numpy()] < SPLIT
k["p0"] = np.where(k.j == 0, k.a, 1 - k.a).astype(np.float32)
k = k.sort_values(["cid", "ts"]).reset_index(drop=True)
print(f"{len(k):,} Kalshi prints, {k.cid.nunique():,} matches; train = matches before "
      f"{pd.to_datetime(SPLIT, unit='s', utc=True):%b %d %H:%M} UTC", flush=True)

comb = k.cid.to_numpy(np.float64) * 1e10 + k.ts.to_numpy()      # sorted (match, time) key
cidv, p0v = k.cid.to_numpy(), k.p0.to_numpy()


def prior_p0(lag_s):
    """Team-0 price at the last print at or before t - lag_s in the same match (NaN if none)."""
    idx = np.searchsorted(comb, comb - lag_s, side="right") - 1
    ok = (idx >= 0) & (cidv[np.clip(idx, 0, None)] == cidv)
    return np.where(ok, p0v[np.clip(idx, 0, None)], np.nan).astype(np.float32)


a = k.a.to_numpy()
k["usd"] = (k.n * (a + TAKER * a * (1 - a))).astype(np.float32)
k["pnl"] = (k.n * k.won - k.usd).astype(np.float32)
k["pbin"] = pd.cut(k.a, [0, .2, .35, .5, .65, .8, .9, 1])
k["phase"] = np.where(k.inplay, "in-play", "pre-match")

# A
table(k, ["phase", "pbin"], "pnl", "usd", "A. Kalshi taker buys by price (after taker fee)")

# B: the maker sold side j at a = bought the other side at b = 1 - a
b = 1 - a
k["m_usd"] = (k.n * (b + MAKER * b * (1 - b))).astype(np.float32)
k["m_pnl"] = (k.n * (1 - k.won) - k.m_usd).astype(np.float32)
table(k, ["phase", "pbin"], "m_pnl", "m_usd", "B1. Maker side of every print, by the taker's price (after maker fee)")
mv = p0v - prior_p0(10)
k["mv10"] = np.where(k.j == 0, mv, -mv)                          # + = taker's side was rising into the print
k["mvbin"] = pd.cut(k.mv10, [-1, -0.05, -0.02, -0.005, 0.005, 0.02, 0.05, 1])
table(k[k.inplay], "mvbin", "m_pnl", "m_usd", "B2. In-play maker side by the taker side's move over the prior 10s")

# D
mv = p0v - prior_p0(30)
k["mv30"] = np.where(k.j == 0, mv, -mv)
k["mvbin"] = pd.cut(k.mv30, [-1, -0.10, -0.05, -0.02, 0.02, 0.05, 0.10, 1])
table(k[k.inplay], "mvbin", "pnl", "usd", "D. In-play taker buys by the side's move over the prior 30s "
      "(+ = buying after a rise: momentum; - = after a fall: reversal)")

# E
pre = k[~k.inplay & (st[k.cid.to_numpy()] - k.ts.to_numpy() <= 7200)]
table(pre, "pbin", "pnl", "usd", "E. Pre-match taker buys in the last 2h, by price")
del pre
kpath = pd.DataFrame({"cid": cidv, "kts": k.ts.to_numpy(), "k0": p0v})
del k

# C: Polymarket taker buys vs the last Kalshi price
p = pd.read_sql("select substr(trade_key,1,66) tx, condition_id, outcome_index, side, price, size, ts from poly_trades",
                con)
p = p[p.condition_id.isin(code)]
p["rk"] = p.groupby(["tx", "condition_id"])["size"].rank(method="first", ascending=False)
p = p[p.rk == 1].drop(columns=["tx", "rk"])               # the taker's row (largest in the tx)
p["cid"] = p.condition_id.map(code).astype(np.int32)
buy = p.side == "BUY"
p["j"] = np.where(buy, p.outcome_index, 1 - p.outcome_index)
p["a"] = np.where(buy, p.price, 1 - p.price)
p = p[(p.a >= 0.03) & (p.a <= 0.97)].copy()
p["won"] = (p.j.to_numpy() == win[p.cid.to_numpy()]).astype(np.int8)
p["inplay"] = p.ts.to_numpy() >= st[p.cid.to_numpy()]
p["train"] = st[p.cid.to_numpy()] < SPLIT
p["phase"] = np.where(p.inplay, "in-play", "pre-match")
p["n"] = p["size"].clip(upper=100)
p["key"] = p.ts - 2.0
q = pd.merge_asof(p.sort_values("key"), kpath.sort_values("kts"), left_on="key", right_on="kts", by="cid",
                  direction="backward", tolerance=30.0).dropna(subset=["k0"])
q["kfair"] = np.where(q.j == 0, q.k0, 1 - q.k0)
print(f"\n{len(q):,} Polymarket taker fills with a Kalshi print in the 30s before (2s latency)", flush=True)
for fee_name, cost in (("no fee", q.a), ("Polymarket US fee", q.a + PMUS * q.a * (1 - q.a))):
    q["usd"] = q.n * cost
    q["pnl"] = q.n * q.won - q.usd
    q["edge"] = q.kfair / cost - 1
    q["ebin"] = pd.cut(q.edge, [-1, 0, 0.02, 0.04, 0.06, 0.10, 10])
    table(q, ["phase", "ebin"], "pnl", "usd", f"C. Polymarket taker buys by edge vs the last Kalshi print, {fee_name}")
