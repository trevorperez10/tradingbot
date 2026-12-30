"""Kalshi's corner quotes in the day before kick-off, EPL and La Liga, kick-offs Oct 9 - Nov 20 2026 (EXPLORE). Read-only, no key. Later matches are already in the deep dive's folder.

    arch -x86_64 .venv/bin/python research/soccer_stats/quotes.py OUT          # OUT/corner_quotes_explore.parquet"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

R = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(R / "soccer_deep")]
from fetch import table  # noqa: E402
from kalshi_fetch import get, tm  # noqa: E402

LEAGUES = dict(KXEPLGAME="E0", KXLALIGAGAME="SP1")
SPLIT = tm("2026-11-21T00:00Z")


def markets(deep=Path("/var/tmp/soccer2")):
    d = table(deep)
    return d[d["kind"].isin(["CORNERS", "TCORNERS"]) & d["league"].isin(LEAGUES)].reset_index(drop=True)


def one(r):
    f = lambda c, k: (c.get(k) or {}).get("close_dollars", (c.get(k) or {}).get("close"))
    q = dict(start_ts=int(r.ko) - 86400, end_ts=int(r.ko), period_interval=1)
    c = get(f"historical/markets/{r.ticker}/candlesticks", **q)["candlesticks"]
    return [(r.ticker, x["end_period_ts"], f(x, "yes_bid"), f(x, "yes_ask"), x.get("volume_fp", x.get("volume"))) for x in c]


if __name__ == "__main__":
    out, t0 = Path(sys.argv[1]), time.time()
    m = markets()
    m = m[m["ko"] < SPLIT]
    print(len(m), "markets", m.match.nunique(), "matches", flush=True)
    rows, bad = [], []
    with ThreadPoolExecutor(6) as ex:
        for i, (r, fu) in enumerate([(r, ex.submit(one, r)) for r in m.itertuples()], 1):
            try:
                rows += fu.result()
            except Exception as e:  # noqa: BLE001
                bad.append((r.ticker, str(e)))
            if i % 200 == 0:
                print(i, len(bad), f"{time.time() - t0:.0f}s", flush=True)
    d = pd.DataFrame(rows, columns=["ticker", "t", "bid", "ask", "vol"])
    d[["bid", "ask", "vol"]] = d[["bid", "ask", "vol"]].apply(pd.to_numeric)
    d.to_parquet(out / "corner_quotes_explore.parquet")
    print(len(d), "candles", d.ticker.nunique(), "markets, failed", len(bad), bad[:3], f"{time.time() - t0:.0f}s")
