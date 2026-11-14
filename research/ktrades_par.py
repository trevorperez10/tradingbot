"""Parallel ktrades.py for busy sports: N worker threads, results saved in chunks so memory stays flat and a rerun
resumes. Same output: SCRATCH/kalshi_trades.parquet.

    python research/ktrades_par.py SCRATCH [THREADS]
"""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import sys, time
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pandas as pd
from kalshi_client import KalshiRestClient

S = sys.argv[1]
N = int(sys.argv[2]) if len(sys.argv) > 2 else 6
parts = Path(S) / "ktrades_parts"
parts.mkdir(exist_ok=True)
L = pd.read_parquet(f"{S}/links.parquet"); L = L[L.agree]
tickers = list(L.ticker0) + list(L.ticker1)
done = set()
for f in parts.glob("*.parquet"):
    done |= set(pd.read_parquet(f, columns=["ticker"]).ticker.unique())
todo = [t for t in tickers if t not in done]
print(f"{len(tickers)} markets, {len(done)} already saved, {len(todo)} to fetch, {N} threads", flush=True)


def fetch(tk):
    rest = KalshiRestClient()          # one session per call: requests sessions aren't shared across threads
    return [(tk, r["created_time"], float(r["yes_price_dollars"]), float(r["count_fp"]), r["taker_side"])
            for r in rest._paginate("/markets/trades", "trades", ticker=tk, limit=1000)]


buf, n, t0, chunk = [], 0, time.time(), len(list(parts.glob("*.parquet")))


def flush():
    global buf, chunk
    if buf:
        k = pd.DataFrame(buf, columns=["ticker", "time", "yes_price", "count", "taker_side"])
        k["ts"] = (pd.to_datetime(k.time, format="ISO8601") - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
        k.drop(columns="time").to_parquet(parts / f"part{chunk:04d}.parquet")
        chunk += 1
        buf = []


with ThreadPoolExecutor(N) as ex:
    futs = {ex.submit(fetch, tk): tk for tk in todo}
    for i, f in enumerate(as_completed(futs), 1):
        try:
            buf += f.result()
        except Exception as e:  # noqa: BLE001 - a failed market is refetched on the next run
            print("failed", futs[f], e, flush=True)
            continue
        if len(buf) > 1_000_000:
            flush()
        if i % 250 == 0:
            print(i, len(todo), round(time.time() - t0), "s", flush=True)
flush()
k = pd.concat([pd.read_parquet(f) for f in sorted(parts.glob("*.parquet"))], ignore_index=True)
k.to_parquet(f"{S}/kalshi_trades.parquet")
print("done", len(k), "trades", k["count"].sum(), "contracts", k.ticker.nunique(), "markets")
