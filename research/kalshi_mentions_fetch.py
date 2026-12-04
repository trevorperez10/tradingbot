"""Fetch data for the Kalshi mention-market study (research/kalshi_mentions.py; rules in its docstring).

    .venv/bin/python research/kalshi_mentions_fetch.py markets /var/tmp/kalshi_mentions   # every settled mention market
    .venv/bin/python research/kalshi_mentions_fetch.py candles /var/tmp/kalshi_mentions   # hourly candles, trade window

Public endpoints only, no key, read-only.
- markets: `/series?include_volume=true`; mention series = category "Mentions" or "MENTION" in the ticker. For each
  series, every market from live `/markets?series_ticker&status=settled` and `/historical/markets?series_ticker`
  (paged), compacted (word, result, times, volume, open interest) into markets/SERIES.parquet. Results are kept here
  for the base rates; the analysis only reads a market's result after its decision time.
- candles: hourly candlesticks for every market whose event anchor (kalshi_mentions.anchor) is in the trade window,
  over [A - 26h, A + 1h]. Batch `/markets/candlesticks` for events at/after the historical cutoff, else per market
  (`/series/.../candlesticks`, `/historical/markets/.../candlesticks`). No candles anywhere -> nocandles.json (data);
  an HTTP failure after retries -> failures.json, which must be empty before analysis.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
CUTOFF = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()

_local = threading.local()
_lock = threading.Lock()
_next = [0.0]
RATE = 3.3  # requests a second, all threads together (>= 0.3s apart)
N429 = [0]


def sess() -> requests.Session:
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers["User-Agent"] = "research-client"
    return _local.s


def _pace() -> None:
    with _lock:
        now = time.monotonic()
        wait = _next[0] - now
        _next[0] = max(now, _next[0]) + 1 / RATE
    if wait > 0:
        time.sleep(wait)


def get(path: str, params: dict, tries: int = 12, ok404: bool = False):
    for i in range(tries):
        _pace()
        try:
            r = sess().get(KALSHI + path, params=params, timeout=40)
        except requests.RequestException:
            time.sleep(2 * (i + 1))
            continue
        if r.status_code == 404 and ok404:
            return None
        if r.status_code == 429 or r.status_code >= 500:
            N429[0] += 1
            with _lock:
                _next[0] = max(_next[0], time.monotonic() + 5 + 2 * i)
            time.sleep(5 + 2 * i)
            continue
        r.raise_for_status()
        rem = r.headers.get("x-ratelimit-remaining")
        if rem is not None and float(rem) < 250:
            with _lock:
                _next[0] = max(_next[0], time.monotonic() + (250 - float(rem)) / 60)
        return r.json()
    raise RuntimeError(f"failed after {tries} tries: {path} {params}")


def ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def compact(m: dict) -> dict:
    cs = m.get("custom_strike") or {}
    word = cs.get("Word") if isinstance(cs, dict) else None
    return {
        "ticker": m["ticker"], "event_ticker": m["event_ticker"], "series": m["event_ticker"].split("-")[0],
        "word": word if word is not None else (m.get("yes_sub_title") or ""),
        "yes_sub_title": m.get("yes_sub_title"), "title": m.get("title"),
        "result": m.get("result"), "status": m.get("status"), "strike_type": m.get("strike_type"),
        "open_ts": ts(m.get("open_time")), "close_ts": ts(m.get("close_time")),
        "expected_expiration_ts": ts(m.get("expected_expiration_time")),
        "occurrence_ts": ts(m.get("occurrence_datetime")),
        "volume": float(m.get("volume_fp") or m.get("volume") or 0),
        "early_close_condition": m.get("early_close_condition"),
        "settlement_value": m.get("settlement_value_dollars"),
    }


def mention_series(outdir: Path) -> pd.DataFrame:
    f = outdir / "series.parquet"
    if not f.exists():
        s = get("/series", {"include_volume": "true"})["series"]
        rows = [{"series": x["ticker"], "category": x.get("category"), "title": x.get("title"),
                 "tags": ",".join(x.get("tags") or []), "fee_type": x.get("fee_type"),
                 "fee_multiplier": x.get("fee_multiplier"), "series_volume": float(x.get("volume_fp") or 0),
                 "frequency": x.get("frequency")}
                for x in s if x.get("category") == "Mentions" or "MENTION" in x["ticker"].upper()]
        pd.DataFrame(rows).to_parquet(f, index=False)
    return pd.read_parquet(f)


def series_markets(series: str, outdir: Path) -> int:
    f = outdir / "markets" / f"{series}.parquet"
    if f.exists():
        return -1
    f.parent.mkdir(exist_ok=True)
    rows = []
    for path, extra in (("/markets", {"status": "settled"}), ("/historical/markets", {})):
        cursor = None
        while True:
            p = {"series_ticker": series, "limit": 1000, **extra}
            if cursor:
                p["cursor"] = cursor
            d = get(path, p)
            ms = d.get("markets") or []
            rows += [compact(m) for m in ms]
            cursor = d.get("cursor")
            if not cursor or not ms:
                break
    df = pd.DataFrame(rows)
    if len(df):
        df = df.drop_duplicates("ticker")
    df.to_parquet(f.with_suffix(".tmp"), index=False)
    os.replace(f.with_suffix(".tmp"), f)
    return len(df)


def markets(outdir: Path) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    ser = mention_series(outdir)
    failures = []
    t0 = time.time()

    def one(s):
        try:
            return series_markets(s, outdir)
        except Exception as exc:  # noqa: BLE001
            failures.append({"series": s, "error": str(exc)})
            return 0

    with ThreadPoolExecutor(3) as ex:
        for i, n in enumerate(ex.map(one, list(ser.series))):
            if i % 25 == 0:
                print(f"{i}/{len(ser)} series ({time.time() - t0:.0f}s), 429s {N429[0]}, failures {len(failures)}",
                      flush=True)
    (outdir / "market_failures.json").write_text(json.dumps(failures, indent=1))
    print(f"done: {len(ser)} series, failures {len(failures)}", flush=True)


def candles(outdir: Path) -> None:
    sys.path.insert(0, str(Path(__file__).parent))
    from kalshi_mentions import load_markets, trade_window
    sm = trade_window(load_markets(outdir))
    sm = sm[sm.open_ts <= sm.anchor_ts - 3 * 3600]  # never tradable at D3 or D24 otherwise
    cdir = outdir / "candles"
    cdir.mkdir(exist_ok=True)
    failures, nocandles = [], []

    def parse(ticker, cs):
        out = []
        for c in cs:
            def p(block, key):
                b = c.get(block) or {}
                v = b.get(key + "_dollars", b.get(key))
                return float(v) if v not in (None, "") else None
            out.append({"ticker": ticker, "ts": c["end_period_ts"], "ask": p("yes_ask", "close"),
                        "bid": p("yes_bid", "close"), "volume": float(c.get("volume_fp") or c.get("volume") or 0)})
        return out

    def one_event(item):
        ev, e = item
        f = cdir / f"{ev}.parquet"
        if f.exists():
            return 0
        a = float(e.anchor_ts.iloc[0])
        st, en = int(a - 26 * 3600), int(a + 3600)
        rows, got = [], set()
        try:
            if e.close_ts.min() >= CUTOFF:
                for i in range(0, len(e), 10):
                    tk = list(e.ticker)[i:i + 10]
                    try:
                        d = get("/markets/candlesticks", {"market_tickers": ",".join(tk), "start_ts": st,
                                                          "end_ts": en, "period_interval": 60})
                    except requests.HTTPError:
                        continue
                    for m in d.get("markets", []):
                        if m.get("candlesticks"):
                            rows += parse(m["market_ticker"], m["candlesticks"])
                            got.add(m["market_ticker"])
            for t, s, cl in zip(e.ticker, e.series, e.close_ts):
                if t in got:
                    continue
                cs = None
                paths = [f"/series/{s}/markets/{t}/candlesticks", f"/historical/markets/{t}/candlesticks"]
                if cl < CUTOFF:
                    paths.reverse()
                for path in paths:
                    d = get(path, {"start_ts": st, "end_ts": en, "period_interval": 60}, ok404=True)
                    cs = (d or {}).get("candlesticks")
                    if cs:
                        break
                if cs:
                    rows += parse(t, cs)
                else:
                    nocandles.append(t)
        except Exception as exc:  # noqa: BLE001
            failures.append({"event": ev, "error": str(exc)})
            return 0
        pd.DataFrame(rows, columns=["ticker", "ts", "ask", "bid", "volume"]).to_parquet(f.with_suffix(".tmp"),
                                                                                       index=False)
        os.replace(f.with_suffix(".tmp"), f)
        return len(rows)

    items = list(sm.groupby("event_ticker"))
    t0 = time.time()
    with ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(one_event, items)):
            if i % 100 == 0:
                print(f"{i}/{len(items)} events ({time.time() - t0:.0f}s), 429s {N429[0]}, failures {len(failures)}",
                      flush=True)
    (outdir / "failures.json").write_text(json.dumps(failures, indent=1))
    old = json.loads((outdir / "nocandles.json").read_text()) if (outdir / "nocandles.json").exists() else []
    (outdir / "nocandles.json").write_text(json.dumps(sorted(set(old) | set(nocandles))))
    print(f"done: {len(items)} events, failures {len(failures)}, no-candle markets {len(nocandles)}", flush=True)


def depth(outdir: Path) -> None:
    """One live snapshot of open mention markets' books: size at the best ask and within 2c (capacity only)."""
    global RATE
    RATE = 1.0  # share the IP politely with the candle fetch
    ser = mention_series(outdir)
    vol = ser.sort_values("series_volume", ascending=False).series.head(40)
    rows = []
    for s in vol:
        d = get("/markets", {"series_ticker": s, "status": "open", "limit": 1000})
        for m in d.get("markets") or []:
            rows.append({"series": s, "ticker": m["ticker"], "event_ticker": m["event_ticker"],
                         "close_ts": ts(m.get("close_time")), "volume": float(m.get("volume_fp") or 0)})
    mk = pd.DataFrame(rows)
    out = []
    for i in range(0, len(mk), 100):
        tk = list(mk.ticker[i:i + 100])
        d = get("/markets/orderbooks", {"tickers": tk})
        for b in d.get("orderbooks") or []:
            ob = b.get("orderbook_fp") or {}
            def lv(k):
                return sorted(((float(p), float(q)) for p, q in (ob.get(k) or [])), reverse=True)
            yes, no = lv("yes_dollars"), lv("no_dollars")
            r = {"ticker": b.get("ticker")}
            if no:  # YES asks come from NO bids
                ask = round(1 - no[0][0], 4)
                r.update(ask=ask, ask_size=no[0][1], ask_2c=sum(q for p, q in no if 1 - p <= ask + 0.02 + 1e-9))
            if yes:
                bid = yes[0][0]
                r.update(bid=bid, bid_size=yes[0][1], bid_2c=sum(q for p, q in yes if p >= bid - 0.02 - 1e-9))
            out.append(r)
    df = mk.merge(pd.DataFrame(out), on="ticker", how="left")
    df.to_parquet(outdir / "depth_snapshot.parquet", index=False)
    print(len(df), "open markets;", df.event_ticker.nunique(), "events")
    print(df[["ask_size", "ask_2c", "bid_size", "bid_2c"]].describe(percentiles=[.25, .5, .75]).to_string())


if __name__ == "__main__":
    cmd, out = sys.argv[1], Path(sys.argv[2])
    {"markets": markets, "candles": candles, "depth": depth}[cmd](out)
