"""Dump esports fills + matches to parquet with tx hash, for strategy analysis."""
import sqlite3, sys
import pandas as pd
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent   # the project folder
S = sys.argv[1]
con = sqlite3.connect(str(ROOT / "copytrade.db"))
m = pd.read_sql("select condition_id, game, league, start_ts, winner, volume, outcome0, outcome1 from poly_matches "
                "where closed=1 and trades_complete=1 and winner is not null", con)
m.to_parquet(f"{S}/matches.parquet")
t = pd.read_sql("select substr(trade_key,1,66) tx, wallet, condition_id, outcome_index, side, price, size, ts, name "
                "from poly_trades", con)
t = t[t["condition_id"].isin(m["condition_id"])]
for c in ("tx", "wallet", "condition_id", "side", "name"):
    t[c] = t[c].astype("category")
t["outcome_index"] = t["outcome_index"].astype("int8")
t.to_parquet(f"{S}/fills.parquet")
print(len(m), len(t), t["wallet"].nunique())
