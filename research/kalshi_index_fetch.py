"""Fetch data for the Kalshi stock-index backtest (research/kalshi_index.py).

    .venv/bin/python research/kalshi_index_fetch.py /var/tmp/kalshi_index [--start 2026-11-02]

All free and public, no key.
- Kalshi settled events since --start for KXINXU (S&P 500 hourly above/below), KXNASDAQ100U (Nasdaq-100 hourly
  above/below), KXINX / KXNASDAQ100 (daily close ranges) and KXINX15M (S&P 500 up in 15 min). Markets of each event
  (`/markets?event_ticker=`), `expiration_value` = the index value the market settled on.
- Every trade print of every market with volume (`/markets/trades?ticker=`, paged; taker side, price, count, time).
- 1-minute candlesticks (best yes bid / ask at each minute's close) for traded markets over the settlement day's
  regular hours (`/markets/candlesticks`, batched by event; all markets are < 2 months old).
- Yahoo Finance chart API, 1-minute bars of ^GSPC, ^NDX (the indexes themselves, not ETFs) and ^VIX. Yahoo serves 1m
  bars only for the last 30 days, so this must run within 30 days of --start. Unofficial endpoint, personal-use terms;
  research only. (Pyth's public history now needs a key; Hermes historical lookups answered 401.)

Writes events.parquet, markets.parquet, trades.parquet, candles.parquet, index_1m.parquet and failures.json (must be
empty before analysing). Resumable: trades and candles are saved per event in OUT/parts.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/"
SERIES = {"KXINXU": "SPX", "KXNASDAQ100U": "NDX", "KXINX": "SPX", "KXNASDAQ100": "NDX", "KXINX15M": "SPX"}
YSYMS = {"^GSPC": "SPX", "^NDX": "NDX", "^VIX": "VIX"}

STATS: dict = {}
S = requests.Session()
S.headers["User-Agent"] = "research-client"


def get(url: str, params: dict, tries: int = 25, headers: dict | None = None) -> dict:
    for i in range(tries):
        try:
            r = S.get(url, params=params, timeout=60, headers=headers)
        except requests.RequestException:
            time.sleep(2 * (i + 1))
            continue
        STATS[r.status_code] = STATS.get(r.status_code, 0) + 1
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(float(r.headers.get("Retry-After", min(30, 1.5 ** i))))
            continue
        r.raise_for_status()
        time.sleep(0.1)
        return r.json()
    raise RuntimeError(f"failed after {tries} tries: {url} {params}")


def iso(s: str | None) -> float | None:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


def fetch_yahoo(start_ts: int, out: Path) -> None:
    rows = []
    end = int(time.time())
    for sym, name in YSYMS.items():
        p1 = start_ts
        while p1 < end:
            p2 = min(p1 + 7 * 86400, end)
            j = get(YAHOO + sym, {"interval": "1m", "period1": p1, "period2": p2},
                    headers={"User-Agent": "Mozilla/5.0"})
            res = (j["chart"].get("result") or [None])[0]
            if res and res.get("timestamp"):
                q = res["indicators"]["quote"][0]
                for t, o, c in zip(res["timestamp"], q["open"], q["close"]):
                    if c is not None:
                        rows.append((name, t, o, c))
            p1 = p2
    df = pd.DataFrame(rows, columns=["sym", "ts", "open", "close"]).drop_duplicates(["sym", "ts"])
    df.to_parquet(out / "index_1m.parquet")
    print("index bars", df.groupby("sym").size().to_dict(), flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--start", default="2026-11-02")
    a = ap.parse_args()
    out = Path(a.out)
    (out / "parts").mkdir(parents=True, exist_ok=True)
    start_ts = int(datetime.fromisoformat(a.start).replace(tzinfo=timezone.utc).timestamp())
    failures: list = []

    if not (out / "index_1m.parquet").exists():
        fetch_yahoo(start_ts, out)

    events, markets = [], []
    for st, idx in SERIES.items():
        cur = None
        while True:
            j = get(KALSHI + "/events", {"series_ticker": st, "status": "settled", "limit": 200,
                                         "min_close_ts": start_ts, "cursor": cur})
            for e in j.get("events", []):
                events.append({"series": st, "index": idx, "event_ticker": e["event_ticker"]})
            cur = j.get("cursor")
            if not cur or not j.get("events"):
                break
    print("events", pd.DataFrame(events).groupby("series").size().to_dict(), flush=True)

    def one(ev: dict) -> None:
        et = ev["event_ticker"]
        part = out / "parts" / f"{et}.json"
        if part.exists():
            return
        try:
            j = get(KALSHI + "/markets", {"event_ticker": et, "limit": 1000})
            ms = j["markets"]
            mrows = [{"series": ev["series"], "index": ev["index"], "event_ticker": et, "ticker": m["ticker"],
                      "strike_type": m.get("strike_type"), "floor": m.get("floor_strike"),
                      "cap": m.get("cap_strike"), "open_ts": iso(m.get("open_time")),
                      "close_ts": iso(m.get("close_time")), "result": m.get("result"),
                      "expiration_value": m.get("expiration_value"),
                      "volume": float(m.get("volume_fp") or 0)} for m in ms]
            trades = []
            traded = [m["ticker"] for m in mrows if m["volume"] > 0]
            for tk in traded:
                cur = None
                while True:
                    tj = get(KALSHI + "/markets/trades", {"ticker": tk, "limit": 1000, "cursor": cur})
                    for t in tj.get("trades", []):
                        trades.append({"ticker": tk, "ts": iso(t["created_time"]), "taker_side": t["taker_side"],
                                       "yes_price": float(t["yes_price_dollars"]), "count": float(t["count_fp"])})
                    cur = tj.get("cursor")
                    if not cur or not tj.get("trades"):
                        break
            candles = []
            close_ts = max(m["close_ts"] for m in mrows)
            day0 = datetime.fromtimestamp(close_ts, timezone.utc).replace(hour=14, minute=0, second=0)
            c0, c1 = int(day0.timestamp()), int(close_ts) + 60
            for i in range(0, len(traded), 20):
                cj = get(KALSHI + "/markets/candlesticks", {"market_tickers": ",".join(traded[i:i + 20]),
                                                           "start_ts": c0, "end_ts": c1, "period_interval": 1})
                for cm in cj.get("markets", []):
                    for c in cm["candlesticks"]:
                        ya, yb = c.get("yes_ask") or {}, c.get("yes_bid") or {}
                        candles.append({"ticker": cm["market_ticker"], "ts": c["end_period_ts"],
                                        "ask": float(ya["close_dollars"]) if ya.get("close_dollars") else None,
                                        "bid": float(yb["close_dollars"]) if yb.get("close_dollars") else None,
                                        "volume": float(c.get("volume_fp") or 0)})
            part.write_text(json.dumps({"markets": mrows, "trades": trades, "candles": candles}))
        except Exception as exc:  # noqa: BLE001
            failures.append({"event": et, "error": str(exc)})

    with ThreadPoolExecutor(2) as pool:
        for n, _ in enumerate(pool.map(one, events)):
            if n % 10 == 0:
                print(n, "/", len(events), time.strftime("%H:%M:%S"), STATS, flush=True)

    tr, cd = [], []
    for ev in events:
        p = out / "parts" / f"{ev['event_ticker']}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text())
        markets += d["markets"]
        tr += d["trades"]
        cd += d["candles"]
    pd.DataFrame(events).to_parquet(out / "events.parquet")
    pd.DataFrame(markets).to_parquet(out / "markets.parquet")
    pd.DataFrame(tr).to_parquet(out / "trades.parquet")
    pd.DataFrame(cd).to_parquet(out / "candles.parquet")
    (out / "failures.json").write_text(json.dumps(failures, indent=1))
    print("markets", len(markets), "trades", len(tr), "candles", len(cd), "failures", len(failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
