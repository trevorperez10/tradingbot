"""True per-wallet P&L (cash flows + resolution payout) and behaviour features, esports 90d."""
import sys
import numpy as np, pandas as pd
S = sys.argv[1]
m = pd.read_parquet(f"{S}/matches.parquet")
t = pd.read_parquet(f"{S}/fills.parquet")
t["wallet"] = t["wallet"].astype(str); t["condition_id"] = t["condition_id"].astype(str)
# taker = largest row in each tx (checked 259/259 against taker_only=true)
r = t.groupby(["tx", "condition_id"], observed=True)["size"].rank(method="first", ascending=False)
t["taker"] = (r == 1)
t = t.merge(m[["condition_id", "start_ts", "winner", "game"]], on="condition_id")
t["notional"] = t["price"] * t["size"]
buy = t["side"] == "BUY"
t["cash"] = np.where(buy, -t["notional"], t["notional"])
t["dpos"] = np.where(buy, t["size"], -t["size"])
t["won"] = (t["outcome_index"] == t["winner"]).astype("int8")
t["payout"] = t["dpos"] * t["won"]          # sum over a wallet-match = final winning position
t["inplay"] = t["ts"] >= t["start_ts"]
t["sniper"] = buy & (t["price"] >= 0.95)    # buys at near-certain prices
t["mins_to_start"] = (t["start_ts"] - t["ts"]) / 60
t.drop(columns=["tx", "name"]).to_parquet(f"{S}/fills2.parquet")

wm = t.groupby(["wallet", "condition_id"], observed=True).agg(
    start_ts=("start_ts", "first"), game=("game", "first"), cash=("cash", "sum"), payout=("payout", "sum"),
    vol=("notional", "sum"), fills=("size", "size"), maker_vol=("notional", lambda s: 0), ).reset_index()
wm["pnl"] = wm["cash"] + wm["payout"]
wm.drop(columns="maker_vol").to_parquet(f"{S}/wallet_match.parquet")
print("wallet-matches", len(wm), "total pnl", wm.pnl.sum().round(0), "(should be ~0 net of mint/merge)")
