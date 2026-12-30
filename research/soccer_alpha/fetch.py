"""Kalshi soccer, full one-minute and hourly bars (quotes, trades, volume, open interest). Read-only, no key.

    arch -x86_64 .venv/bin/python research/soccer_alpha/fetch.py recent OUT START END            # every traded market of every match, batched (markets settled since about Nov 23)
    arch -x86_64 .venv/bin/python research/soccer_alpha/fetch.py old OUT START END N             # N random matches, main markets, one call a market (older ones)
    arch -x86_64 .venv/bin/python research/soccer_alpha/fetch.py priced OUT START END            # like recent, only the kinds fair.py prices, from 1 hour before kick-off, no hourly bars (TEST)

Market list: /var/tmp/soccer2/markets.parquet (soccer_deep/fetch.py list). OUT/m/<match>.parquet: 1-minute bars from 3 hours before kick-off to the end; OUT/h/<match>.parquet: hourly bars from listing to kick-off."""
import importlib.util
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

R = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(R / "soccer"))
from kalshi_fetch import get, tm  # noqa: E402

_s = importlib.util.spec_from_file_location("deep_fetch", R / "soccer_deep" / "fetch.py")
deep = importlib.util.module_from_spec(_s)
_s.loader.exec_module(deep)
LIST = Path("/var/tmp/soccer2")
COL = ["ticker", "t", "bo", "bh", "bl", "bc", "ao", "ah", "al", "ac", "po", "ph", "pl", "pc", "pm", "vol", "oi"]
MAIN = dict(GAME=3, TOTAL=6, BTTS=1, TEAMTOTAL=2)             # busiest markets of a match, by kind, for the one-call-a-market download


def row(t, c):
    f = lambda d, k: d.get(k + "_dollars", d.get(k))
    b, a, p = c["yes_bid"], c["yes_ask"], c["price"]
    return (t, c["end_period_ts"], *(f(b, k) for k in ("open", "high", "low", "close")), *(f(a, k) for k in ("open", "high", "low", "close")),
            *(f(p, k) for k in ("open", "high", "low", "close", "mean")), c.get("volume_fp", c.get("volume")), c.get("open_interest_fp", c.get("open_interest")))


def frame(rows):
    r = pd.DataFrame(rows, columns=COL)
    r[COL[2:]] = r[COL[2:]].apply(pd.to_numeric).astype("float32")
    return r


def batch(t, s, e, per):
    out, n = [], max(1, min(100, 9900 // ((e - s) // (60 * per) + 2)))
    for i in range(0, len(t), n):
        for y in get("markets/candlesticks", market_tickers=",".join(t[i:i + n]), start_ts=s, end_ts=e, period_interval=per)["markets"]:
            out += [row(y["market_ticker"], c) for c in y["candlesticks"]]
    return out


def single(t, s, e, per):
    return [row(k, c) for k in t for c in get(f"historical/markets/{k}/candlesticks", start_ts=s, end_ts=e, period_interval=per)["candlesticks"]]


PRICED = ["GAME", "TOTAL", "SPREAD", "BTTS", "TEAMTOTAL", "SCORE"]


def run(o, a, z, n=0, priced=False):
    d = deep.table(LIST)
    d = d[(d["ko"] >= tm(a + "T00:00Z")) & (d["ko"] < tm(z + "T00:00Z")) & (d["volume"] > 0) & d["result"].isin(["yes", "no"])]
    if priced:
        d = d[d["kind"].isin(PRICED)]
    if n:
        d = d[d["match"].isin(np.random.default_rng(4).permutation(np.sort(d["match"].unique()))[:n])]
        d = d.sort_values("volume", ascending=False)
        d = d[d.groupby(["match", "kind"]).cumcount() < d["kind"].map(MAIN).fillna(0)]
    read, t0, bad = (single if n else batch), time.time(), []
    for x in "mh":
        (o / x).mkdir(exist_ok=True, parents=True)

    def one(x):
        m, g = x
        ko, end, t = int(g["ko"].iloc[0]), int(g["end"].iloc[0]), sorted(g["ticker"])
        try:
            if not (o / "m" / f"{m}.parquet").exists():
                frame(read(t, ko - 3600 if n or priced else ko - 3 * 3600, end + 60, 1)).to_parquet(o / "m" / f"{m}.parquet")
            if not n and not priced and not (o / "h" / f"{m}.parquet").exists():
                w = g[g["kind"].isin(["GAME", "TOTAL", "SPREAD", "BTTS", "1H", "1HTOTAL", "TEAMTOTAL", "SCORE"])]
                w = w[w["open"] < ko - 7200]
                h = [y for op, q in w.groupby((w["open"] // 86400)) for y in read(sorted(q["ticker"]), int(q["open"].min()) - 3600, ko, 60)]
                frame(h).to_parquet(o / "h" / f"{m}.parquet")
        except Exception as ex:  # noqa: BLE001
            bad.append((m, str(ex)))

    L = sorted(d.groupby("match"), key=lambda x: hash(x[0]) % 9973)
    print(len(L), "matches", len(d), "markets", flush=True)
    with ThreadPoolExecutor(8) as ex:
        for i, _ in enumerate(ex.map(one, L), 1):
            if i % 50 == 0:
                print(i, "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:3], flush=True)


if __name__ == "__main__":
    c, o, a, z, *n = sys.argv[1:]
    run(Path(o), a, z, int(n[0]) if c == "old" else 0, c == "priced")
