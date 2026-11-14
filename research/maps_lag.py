"""Per-map vs per-match lag backtest on the same matches and dates.

    python research/maps_lag.py SCRATCH_DIR [MAPS_SUBDIR]   # SCRATCH_DIR/maps (default) from maps_collect.py,
                                                             # plus the match backtest files in SCRATCH_DIR

Same method as research/lag.py + bands.py: every Kalshi print is an ask someone hit (taker NO on side i = buying the
other side at 1 - yes_price); fair = the last Polymarket taker print for that market at least LAT seconds earlier
(and no older than 60s); held to the result with Kalshi's taker fee; 100 contracts max per print; dollar-weighted.
t-stats treat each *match* as one observation, since a match's maps are correlated bets.

Map specifics: Polymarket map markets can list the teams in the other order (`flip`), so their prices are turned into
"chance the match's team 0 wins this map". Prints after the map's Polymarket close are dropped (already decided).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

pd.set_option("display.width", 230)
FEE = 0.07
BANDS = [-1, 0, 0.01, 0.02, 0.03, 0.04, 0.06, 0.10, 10]


def bought(k: pd.DataFrame) -> pd.DataFrame:
    """Kalshi prints -> the side the taker effectively bought (j) and the price paid (a)."""
    yes = k.taker_side == "yes"
    return k.assign(j=np.where(yes, k.i, 1 - k.i), a=np.where(yes, k.yes_price, 1 - k.yes_price))


def lag_frame(k: pd.DataFrame, tape: pd.DataFrame, lat: float) -> pd.DataFrame:
    """k: key, cluster, ts, j, a, count, winner, start_ts, end_ts. tape: key, ts, p0. One row per usable print."""
    k = k[(k.a >= 0.03) & (k.a <= 0.97)].copy()
    k["won"] = (k.j == k.winner).astype(int)
    k["look"] = k.ts - lat
    t = tape.rename(columns={"ts": "pts"}).sort_values("pts")
    k = pd.merge_asof(k.sort_values("look"), t, left_on="look", right_on="pts", by="key", direction="backward",
                      tolerance=60.0)
    k = k[k.p0.notna()]
    k["fair"] = np.where(k.j == 0, k.p0, 1 - k.p0)
    k["phase"] = np.where(k.ts >= k.start_ts, "in-play", "pre-match")
    if "end_ts" in k:
        k = k[k.end_ts.isna() | (k.ts < k.end_ts)]
    k["cost"] = k.a + FEE * k.a * (1 - k.a)
    k["edge"] = k.fair / k.cost - 1
    k["ret"] = k.won / k.cost - 1
    k["count"] = k["count"].clip(upper=100)
    k["usd"] = k["count"] * k.cost
    k["pnl"] = k.usd * k.ret
    return k


def table(k: pd.DataFrame, by: str) -> pd.DataFrame:
    rows = []
    for b, x in k.groupby(by, observed=True):
        g = x.groupby("cluster").agg(pnl=("pnl", "sum"), usd=("usd", "sum"))
        rows.append({by: str(b), "prints": len(x), "matches": len(g), "usd_k": x.usd.sum() / 1e3,
                     "ROI": g.pnl.sum() / g.usd.sum(),
                     "t": g.pnl.mean() / (g.pnl.std() / np.sqrt(len(g))) if len(g) > 2 else np.nan})
    return pd.DataFrame(rows)


def main(scratch: str, sub: str = "maps") -> int:
    S = Path(scratch)
    M = pd.read_parquet(S / sub / "maps.parquet")
    M = M[M.agree]
    # -- map version ----------------------------------------------------------------------------------------------
    km = pd.read_parquet(S / sub / "kalshi_map_trades.parquet")
    sides = pd.concat([M.assign(ticker=M.ticker0, i=0), M.assign(ticker=M.ticker1, i=1)])
    km = bought(km.merge(sides[["ticker", "i", "map_event", "condition_id", "kalshi_winner", "match_start_ts",
                                "map_closed_ts"]], on="ticker"))
    km = km.rename(columns={"map_event": "key", "condition_id": "cluster", "kalshi_winner": "winner",
                            "match_start_ts": "start_ts", "map_closed_ts": "end_ts"})
    pf = pd.read_parquet(S / sub / "poly_map_fills.parquet").merge(M[["map_condition", "map_event", "flip"]],
                                                                       on="map_condition")
    team = np.where(pf.flip, 1 - pf.outcome_index, pf.outcome_index)      # in the match market's team order
    tape_m = pd.DataFrame({"key": pf.map_event, "ts": pf.ts.astype(float), "p0": np.where(team == 0, pf.price, 1 - pf.price)})
    # -- match version, same matches -----------------------------------------------------------------------------
    L = pd.read_parquet(S / "links.parquet")
    L = L[L.agree & L.condition_id.isin(M.condition_id)]
    starts = M.groupby("condition_id").match_start_ts.first()
    kt = pd.read_parquet(S / "kalshi_trades.parquet")
    msides = pd.concat([L[["condition_id", "ticker0", "poly_winner"]].rename(columns={"ticker0": "ticker"}).assign(i=0),
                        L[["condition_id", "ticker1", "poly_winner"]].rename(columns={"ticker1": "ticker"}).assign(i=1)])
    kt = bought(kt.merge(msides, on="ticker")).rename(columns={"poly_winner": "winner"})
    kt["key"] = kt.condition_id
    kt["cluster"] = kt.condition_id
    kt["start_ts"] = kt.condition_id.map(starts)
    pm = pd.read_parquet(S / "fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker"])
    pm = pm[pm.taker & pm.condition_id.isin(set(L.condition_id))]
    tape_x = pd.DataFrame({"key": pm.condition_id.astype(str), "ts": pm.ts.astype(float),
                           "p0": np.where(pm.outcome_index == 0, pm.price, 1 - pm.price)})

    print(f"{M.condition_id.nunique()} matches, {len(M)} maps (both venues agree on every winner); "
          f"Kalshi prints: {len(km):,} on maps vs {len(kt):,} on the same matches' match-winner markets")
    for lat in (2.0, 5.0, 15.0):
        mapk = lag_frame(km, tape_m, lat)
        mat = lag_frame(kt, tape_x, lat)
        for name, k in (("MAP", mapk), ("MATCH", mat)):
            k = k[k.phase == "in-play"].assign(band=pd.cut(k.edge, BANDS))
            k = k[k.band.notna()]
            print(f"\n## {name}, Polymarket {lat:.0f}s old, in-play: "
                  f"${k.usd.sum() / 1e3:,.0f}k of capped prints, {k.cluster.nunique()} matches")
            print(table(k, "band").round(3).to_string(index=False))
    # underdog split at 5s, 1-4% edge, both versions
    for name, k in (("MAP", lag_frame(km, tape_m, 5.0)), ("MATCH", lag_frame(kt, tape_x, 5.0))):
        k = k[(k.phase == "in-play") & (k.edge >= 0.01) & (k.edge <= 0.04)]
        k = k.assign(side=pd.cut(k.fair, [0, .35, .65, .85, 1], labels=["<35%", "35-65%", "65-85%", ">85%"]))
        print(f"\n## {name}, 5s, in-play, 1-4% edge, by Polymarket's chance for the side bought")
        print(table(k, "side").round(3).to_string(index=False))
        live = k[k.fair >= 0.35]
        g = live.groupby("cluster").agg(pnl=("pnl", "sum"), usd=("usd", "sum"))
        print(f"   live bot's rules (1-4%, side >= 35%): ROI {g.pnl.sum() / g.usd.sum():+.1%}, "
              f"t {g.pnl.mean() / (g.pnl.std() / np.sqrt(len(g))):+.2f}, {len(g)} matches, ${live.usd.sum() / 1e3:,.0f}k")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
