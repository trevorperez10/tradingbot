"""Fetch data for the Kalshi favourite-longshot study (research/kalshi_longshot.py; rules in its docstring).

    .venv/bin/python research/kalshi_longshot_fetch.py sample  /var/tmp/kalshi_longshot   # series listings + sample
    .venv/bin/python research/kalshi_longshot_fetch.py candles /var/tmp/kalshi_longshot   # hourly candles of the sample

Public endpoints only, no key, read-only.
- sample: `/series?include_volume=true`, then per category the series in random order: each one's settled markets
  in the window (live `/markets` with close-time filters from Oct 1, `/historical/markets?series_ticker` before,
  which ignores time filters and is paged until two pages in a row end before the window). Listings are cached in
  listings/SERIES.parquet (no prices kept). The sampling rule lives in kalshi_longshot.py.
- candles: hourly candlesticks for every sampled market over [max(A - 21d, open - 1h), A + 7h] (A = the market's anchor). Batch
  `/markets/candlesticks` first for post-cutoff events, then per-market `/series/.../candlesticks` and
  `/historical/markets/.../candlesticks`. A market with no candles anywhere goes to nocandles.json (never quoted:
  data, not a failure); an HTTP failure after retries goes to failures.json, which must be empty before analysis.
"""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
CUTOFF = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()
START = datetime(2026, 8, 1, tzinfo=timezone.utc).timestamp()
END = datetime(2026, 11, 30, tzinfo=timezone.utc).timestamp()

_local = __import__("threading").local()


def sess() -> requests.Session:
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers["User-Agent"] = "research-client"
    return _local.s


_lock = __import__("threading").Lock()
_next = [0.0]
RATE = 15.0  # requests a second, shared by all threads
N429 = [0]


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
            reset = r.headers.get("x-ratelimit-reset") or r.headers.get("Retry-After") or 1
            time.sleep(min(float(reset), 10) + 0.2 * (i + 1))
            continue
        r.raise_for_status()
        rem = r.headers.get("x-ratelimit-remaining")
        if rem is not None and float(rem) < 250:  # keep the shared bucket from running dry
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


KEEP = ("ticker", "event_ticker", "title", "yes_sub_title", "result", "strike_type", "early_close_condition",
        "market_type")


def compact(m: dict) -> dict:
    r = {k: m.get(k) for k in KEEP}
    r["series"] = m["event_ticker"].split("-")[0]
    for k in ("open_time", "close_time", "expected_expiration_time", "latest_expiration_time"):
        r[k.replace("_time", "") + "_ts"] = ts(m.get(k))
    r["volume"] = float(m.get("volume_fp") or m.get("volume") or 0)
    r["status"] = m.get("status")
    return r


def list_events(series: str, outdir: Path) -> list[str]:
    f = outdir / "events_all" / f"{series}.json"
    if f.exists():
        return json.loads(f.read_text())
    f.parent.mkdir(exist_ok=True)
    out, cursor = [], None
    while True:
        p = {"series_ticker": series, "limit": 200}
        if cursor:
            p["cursor"] = cursor
        d = get("/events", p)
        ev = d.get("events", [])
        out += [e["event_ticker"] for e in ev]
        cursor = d.get("cursor")
        if not cursor or not ev:
            break
    out = sorted(set(out))
    f.with_suffix(".tmp").write_text(json.dumps(out))
    os.replace(f.with_suffix(".tmp"), f)
    return out


def event_markets(event: str, outdir: Path, hist_first: bool = False) -> pd.DataFrame:
    """The event's non-combo markets closing in the window (live store, else historical)."""
    f = outdir / "markets2" / f"{event}.parquet"
    if f.exists():
        return pd.read_parquet(f)
    f.parent.mkdir(exist_ok=True)
    rows = []
    for path in ("/markets", "/historical/markets"):  # both stores: an event can straddle the cutoff
        cursor = None
        while True:
            p = {"event_ticker": event, "limit": 1000}
            if cursor:
                p["cursor"] = cursor
            d = get(path, p)
            ms = d.get("markets", [])
            rows += [compact(m) for m in ms]
            cursor = d.get("cursor")
            if not cursor or not ms:
                break
    df = pd.DataFrame(rows, columns=list(KEEP) + ["series", "open_ts", "close_ts", "expected_expiration_ts",
                                                   "latest_expiration_ts", "volume", "status"])
    df = df[~df.ticker.str.startswith("KXMVE") & (df.close_ts >= START) & (df.close_ts < END)
            & df.status.isin(["settled", "finalized", "determined"])]
    df = df.drop_duplicates("ticker")
    df.to_parquet(f.with_suffix(".tmp"), index=False)
    os.replace(f.with_suffix(".tmp"), f)
    return df


def series_table(outdir: Path) -> pd.DataFrame:
    sf = outdir / "series.parquet"
    if not sf.exists():
        s = get("/series", {"include_volume": "true"})["series"]
        pd.DataFrame([{"series": x["ticker"], "category": x.get("category") or "Other",
                       "fee_type": x.get("fee_type"), "fee_multiplier": x.get("fee_multiplier"),
                       "series_volume": float(x.get("volume_fp") or 0), "frequency": x.get("frequency")}
                      for x in s]).to_parquet(sf, index=False)
    return pd.read_parquet(sf)


def candles(outdir: Path) -> None:
    sys.path.insert(0, str(Path(__file__).parent))
    from kalshi_longshot import with_anchor
    sm = with_anchor(pd.read_parquet(outdir / "sample.parquet"), outdir)
    sm = sm[sm.anchor_ts.notna()]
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
        st = int(max(e.anchor_ts.min() - 21 * 86400, e.open_ts.min() - 3600))
        en = int(e.anchor_ts.max() + 7 * 3600)
        rows, got = [], set()
        try:
            if e.close_ts.min() >= CUTOFF:
                for i in range(0, len(e), 10):
                    tk = list(e.ticker)[i:i + 10]
                    try:
                        d = get("/markets/candlesticks", {"market_tickers": ",".join(tk), "start_ts": st,
                                                          "end_ts": en, "period_interval": 60})
                    except requests.HTTPError:
                        continue  # per-market fallback below
                    for m in d.get("markets", []):
                        if m.get("candlesticks"):
                            rows += parse(m["market_ticker"], m["candlesticks"])
                            got.add(m["market_ticker"])
            for t, s, cl, a, op in zip(e.ticker, e.series, e.close_ts, e.anchor_ts, e.open_ts):
                if t in got:
                    continue
                st = int(max(a - 21 * 86400, op - 3600))  # this market's own range
                en = int(a + 7 * 3600)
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
        pd.DataFrame(rows, columns=["ticker", "ts", "ask", "bid", "volume"]).to_parquet(f.with_suffix(".tmp"), index=False)
        os.replace(f.with_suffix(".tmp"), f)
        return len(rows)

    items = list(sm.groupby("event_ticker"))
    t0 = time.time()
    with ThreadPoolExecutor(8) as ex:
        for i, n in enumerate(ex.map(one_event, items)):
            if i % 200 == 0:
                print(f"{i}/{len(items)} events ({time.time() - t0:.0f}s), failures {len(failures)}", flush=True)
    (outdir / "failures.json").write_text(json.dumps(failures, indent=1))
    old = json.loads((outdir / "nocandles.json").read_text()) if (outdir / "nocandles.json").exists() else []
    (outdir / "nocandles.json").write_text(json.dumps(sorted(set(old) | set(nocandles))))
    print(f"done: {len(items)} events, failures {len(failures)}, no-candle markets {len(nocandles)}", flush=True)


if __name__ == "__main__":
    cmd, out = sys.argv[1], Path(sys.argv[2])
    if cmd == "sample":
        sys.path.insert(0, str(Path(__file__).parent))
        from kalshi_longshot import sample_events
        sample_events(out)
    elif cmd == "candles":
        candles(out)
