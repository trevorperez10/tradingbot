"""Idea 1: what the resting side of every trade keeps, by market kind, price and time.

    arch -x86_64 .venv/bin/python research/soccer_deep/trades.py fetch OUT explore|test N     # N random matches per kind
    arch -x86_64 .venv/bin/python research/soccer_deep/trades.py report OUT explore|test

EXPLORE = matches Oct 1 - Nov 20, TEST = Nov 21 - Dec 28 (by close). GAME markets are capped at 5 pages (5,000 trades, the latest ones)."""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "soccer")]
import kalshi_fetch as F  # noqa: E402
from fetch import tm  # noqa: E402

PART = dict(explore=(tm("2026-10-01T00:00Z"), tm("2026-11-21T00:00Z")), test=(tm("2026-11-21T00:00Z"), tm("2026-12-29T00:00Z")))
CUT = tm("2026-11-23T00:00Z")                                    # older trades are only on the cheap "historical" endpoint


def tape(t, close):
    old, out, c = close < CUT, [], None
    for _ in range(5):
        d = F.get("historical/trades" if old else "markets/trades", ticker=t, limit=1000, **({"cursor": c} if c else {}))
        out += [(x["created_time"], float(x["yes_price_dollars"]), float(x["count_fp"]), x["taker_side"] == "yes") for x in d["trades"] if not x.get("is_block_trade")]
        c = d.get("cursor")
        if not c or not d["trades"]:
            break
    return out


def fetch(o, part, n):
    d = pd.read_parquet(o / "markets.parquet")
    a, z = PART[part]
    d = d[(d["close"] >= a) & (d["close"] < z) & (d["volume"] > 0) & d["result"].isin(["yes", "no"])]
    pick = [np.random.default_rng(0).permutation(np.sort(g["ev"].unique()))[:n] for _, g in d.groupby("kind")]
    d = d[d["ev"].isin(np.concatenate(pick))].sample(frac=1, random_state=0)
    d.to_parquet(o / f"tape_markets_{part}.parquet")
    f, t0, bad = o / f"tape_{part}", time.time(), []
    f.mkdir(exist_ok=True)
    F.PACE = .055 if part == "explore" else .27
    print(len(d), "markets on", d.ev.nunique(), "events", flush=True)

    def one(r):
        p = f / f"{r.ticker}.json"
        try:
            if not p.exists():
                p.write_text(json.dumps(tape(r.ticker, r.close)))
        except Exception as e:  # noqa: BLE001
            bad.append((r.ticker, str(e)))

    with ThreadPoolExecutor(10) as ex:
        for i, _ in enumerate(ex.map(one, list(d.itertuples())), 1):
            if i % 1000 == 0:
                print(i, "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:2], flush=True)


def load(o, part):
    m, rows = pd.read_parquet(o / f"tape_markets_{part}.parquet"), []
    for r in m.itertuples():
        x = json.loads((o / f"tape_{part}" / f"{r.ticker}.json").read_text())
        if x:
            rows.append(pd.DataFrame(x, columns=["time", "yes", "qty", "buy"]).assign(ticker=r.ticker))
    t = pd.concat(rows, ignore_index=True)
    t["ts"] = (pd.to_datetime(t.pop("time"), format="ISO8601", utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    t = t.merge(m[["ticker", "ev", "match", "kind", "fee", "result", "close", "exp"]], on="ticker")
    t["ko"] = (pd.to_datetime(t.pop("exp"), utc=True, format="ISO8601") - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1) - 3 * 3600
    t["win"] = (t["result"] == "yes").astype(float)
    # the resting side: sells YES to a YES buyer (holds NO at 1 - yes), or buys YES from a NO buyer (holds YES at yes)
    t["price"] = np.where(t["buy"], 1 - t["yes"], t["yes"])
    t["pay"] = np.where(t["buy"], 1 - t["win"], t["win"])
    t["pnl"] = t["pay"] - t["price"] - t["fee"] * t["yes"] * (1 - t["yes"])
    t["w"] = np.minimum(t["qty"], 200.0)
    return t


def line(x):
    """cents a contract, dollar-free: contracts capped at 200 a trade, errors by match."""
    r = (x["w"] * x["pnl"]).sum() / x["w"].sum()
    e = (x["w"] * (x["pnl"] - r)).groupby(x["match"]).sum()
    s = np.sqrt((e ** 2).sum()) / x["w"].sum()
    return f"{100 * r:+6.2f}c (t {r / s if s else 0:+5.1f})  return {100 * (x['w'] * x['pnl']).sum() / (x['w'] * x['price']).sum():+6.1f}%  {x['match'].nunique():4} matches {x['qty'].sum() / 1e6:7.2f}M contracts"


def report(o, part):
    t = load(o, part)
    t["when"] = np.where(t["ts"] < t["ko"], "before", "in play")
    t["band"] = pd.cut(t["yes"], [0, .05, .1, .2, .35, .65, .9, 1], labels=["<5c", "5-10c", "10-20c", "20-35c", "35-65c", "65-90c", "90c+"])
    print("what the resting side keeps, held to the result, its fee included")
    for (k, b), x in t.groupby(["kind", "buy"]):
        if x["match"].nunique() >= 20:
            print(f"{k:10}{'sold YES to a buyer' if b else 'bought YES (sold NO)':22}{line(x)}")
    print("\nsold YES, by price and time, side markets")
    for k in ["ALL SIDE", *sorted(t["kind"].unique())]:
        z = t[t["buy"] & ((t["kind"] != "GAME") if k == "ALL SIDE" else (t["kind"] == k))]
        for (w, b), x in z.groupby(["when", "band"], observed=True):
            if x["match"].nunique() >= 30:
                print(f"{k:10}{w:8}{b:8}{line(x)}")


if __name__ == "__main__":
    a = sys.argv
    fetch(Path(a[2]), a[3], int(a[4])) if a[1] == "fetch" else report(Path(a[2]), a[3])
