from pathlib import Path
import sys, time
ROOT = Path(__file__).resolve().parent.parent   # the project folder
sys.path.insert(0, str(ROOT))
import pandas as pd
from kalshi_client import KalshiRestClient
S = sys.argv[1]
L = pd.read_parquet(f"{S}/links.parquet"); L = L[L.agree]
rest = KalshiRestClient()
out, t0 = [], time.time()
tickers = list(L.ticker0) + list(L.ticker1)
for i, tk in enumerate(tickers, 1):
    for r in rest._paginate("/markets/trades", "trades", ticker=tk, limit=1000):
        out.append((tk, r["created_time"], float(r["yes_price_dollars"]), float(r["count_fp"]), r["taker_side"]))
    if i % 250 == 0:
        print(i, len(tickers), len(out), round(time.time() - t0), flush=True)
k = pd.DataFrame(out, columns=["ticker", "time", "yes_price", "count", "taker_side"])
k["ts"] = (pd.to_datetime(k.time, format="ISO8601") - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
k.drop(columns="time").to_parquet(f"{S}/kalshi_trades.parquet")
print("done", len(k), "trades", k["count"].sum(), "contracts")
