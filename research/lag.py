"""Kalshi vs Polymarket lead-lag backtest on linked, settled esports matches.

Every Kalshi print is an ask someone hit: taker YES on team i at y -> team i at y; taker NO -> the other team at 1 - y.
Fair = median Polymarket taker print for that team in the 30s window ending `lat` seconds before the Kalshi print.
"""
import sys
import numpy as np
import pandas as pd
pd.set_option("display.width", 250)
S = sys.argv[1]
LAT = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0
WIN = sys.argv[3] if len(sys.argv) > 3 else "30s"

L = pd.read_parquet(f"{S}/links.parquet")
L = L[L.agree]
k = pd.read_parquet(f"{S}/kalshi_trades.parquet")
side = pd.concat([L[["condition_id", "ticker0", "poly_winner"]].rename(columns={"ticker0": "ticker"}).assign(i=0),
                  L[["condition_id", "ticker1", "poly_winner"]].rename(columns={"ticker1": "ticker"}).assign(i=1)])
k = k.merge(side, on="ticker")
yes = k.taker_side == "yes"
k["j"] = np.where(yes, k.i, 1 - k.i)                     # team the taker effectively bought
k["a"] = np.where(yes, k.yes_price, 1 - k.yes_price)     # price paid for that team
k = k[(k.a >= 0.03) & (k.a <= 0.97)]
k["won"] = (k.j == k.poly_winner).astype(int)

p = pd.read_parquet(f"{S}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker", "start_ts"])
p = p[p.taker & p.condition_id.isin(L.condition_id)]
starts = p.groupby("condition_id").start_ts.first()
p["p0"] = np.where(p.outcome_index == 0, p.price, 1 - p.price)
p = p.sort_values("ts")[["condition_id", "ts", "p0"]]
# rolling 30s median of Polymarket prints, per match
med = (p.set_index(pd.to_datetime(p.ts, unit="s")).groupby("condition_id").p0
       .rolling(WIN).median().reset_index())
med["ts"] = (med["ts"] - pd.Timestamp(0)) / pd.Timedelta(seconds=1)
med = med.rename(columns={"ts": "pts", "p0": "fair0"}).sort_values("pts")

k["key"] = k.ts - LAT
k = pd.merge_asof(k.sort_values("key"), med, left_on="key", right_on="pts", by="condition_id",
                  direction="backward", tolerance=60.0)
k = k[k.fair0.notna()].copy()
k["fair"] = np.where(k.j == 0, k.fair0, 1 - k.fair0)
k["start_ts"] = k.condition_id.map(starts)
k["phase"] = np.where(k.ts >= k.start_ts, "in-play", "pre-match")
k["cost"] = k.a + 0.07 * k.a * (1 - k.a)
k["edge"] = k.fair / k.cost - 1                          # expected EV at the Polymarket price
k["ret"] = k.won / k.cost - 1                            # realised, held to resolution
k["gap"] = k.fair - k.a
k["late"] = k.start_ts >= np.median(starts)
k.to_parquet(f"{S}/lag_prints.parquet")

print(f"[window {WIN}] Kalshi prints with a fresh Polymarket price: {len(k):,} on {k.condition_id.nunique():,} matches, "
      f"{k['count'].sum():,.0f} contracts. Latency {LAT}s.")
print("gap (Polymarket fair - Kalshi price paid), cents: "
      f"median {k.gap.median()*100:+.2f}, mean {k.gap.mean()*100:+.2f}, |gap| p90 {k.gap.abs().quantile(.9)*100:.1f}")

def summary(d):
    pm = d.groupby("condition_id").apply(lambda g: np.average(g.ret, weights=g["count"]), include_groups=False)
    return pd.Series({"prints": len(d), "matches": len(pm), "contracts": d["count"].sum(),
                      "dollars": (d["count"] * d.cost).sum(), "exp_edge": np.average(d.edge, weights=d["count"]),
                      "realised": np.average(d.ret, weights=d["count"]), "per_match": pm.mean(),
                      "t": pm.mean() / (pm.std() / np.sqrt(len(pm))) if len(pm) > 2 else np.nan,
                      "early": np.average(d.ret[~d.late], weights=d["count"][~d.late]) if (~d.late).any() else np.nan,
                      "late": np.average(d.ret[d.late], weights=d["count"][d.late]) if d.late.any() else np.nan})

rows = []
for ph in ("pre-match", "in-play", "all"):
    d0 = k if ph == "all" else k[k.phase == ph]
    for th in (-1, 0.0, 0.02, 0.04, 0.06, 0.10):
        d = d0[d0.edge > th]
        if len(d) > 20:
            rows.append(summary(d).rename(f"{ph} edge>{th:+.2f}" if th > -1 else f"{ph} every print"))
print(pd.DataFrame(rows).round(3).to_string())
