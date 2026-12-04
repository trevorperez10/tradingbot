"""Kalshi vs Polymarket US, non-sports: data fetch (research only, read-only public endpoints, no keys).

    python research/kalshi_pmus_nonsports_fetch.py OUT inventory   # US non-sports events + Kalshi open events/series
    python research/kalshi_pmus_nonsports_fetch.py OUT closed      # US closed non-sports events (for history)
    python research/kalshi_pmus_nonsports_fetch.py OUT books       # one snapshot of both books for linked pairs
    python research/kalshi_pmus_nonsports_fetch.py OUT history     # price history for linked settled pairs

Writes into OUT (use /var/tmp/kalshi_pmus_nonsports, never /tmp):
  us_open.json      every open US event whose category != sports (markets nested, rules text in `description`)
  us_closed.json    closed US non-sports events
  k_events.json     every open Kalshi event with nested markets (/events?status=open&with_nested_markets=true)
  k_series.json     /series (category, fee_type, fee_multiplier, settlement sources)
  books_<ts>.json   {pair id: {us: /book payload, k: orderbook}} for links.parquet pairs (written by `books`)
  hist/             per-pair price histories (written by `history`)

Kalshi calls are paced >= 0.35s apart and back off on 429 (the per-IP bucket is shared with other fetches).
US calls >= 0.35s apart; /book URLs carry a random query param (the endpoint is CDN-cached otherwise).
"""
from __future__ import annotations

import json
import random
import re
import sys
import time
from pathlib import Path

import requests

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
US = "https://gateway.polymarket.us"
HIST_CATS = ["politics", "culture", "macro", "climate", "geopolitics", "technology", "science"]
US_CATS = ["politics", "culture", "crypto", "finance", "macro", "climate", "geopolitics", "technology", "science"]

_s = requests.Session()
_s.headers["User-Agent"] = "research-client"
_next = {"k": 0.0, "us": 0.0}
GAP = {"k": 0.35, "us": 0.35}
N429 = {"k": 0, "us": 0}


def _get(kind: str, url: str, params=None, tries: int = 10, ok404: bool = False):
    for i in range(tries):
        wait = _next[kind] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _next[kind] = time.monotonic() + GAP[kind]
        try:
            r = _s.get(url, params=params, timeout=40)
        except requests.RequestException:
            time.sleep(2 * (i + 1))
            continue
        if r.status_code == 404 and ok404:
            return None
        if r.status_code == 429 or r.status_code >= 500:
            N429[kind] += 1
            reset = r.headers.get("x-ratelimit-reset") or r.headers.get("Retry-After") or 2
            try:
                reset = float(reset)
            except ValueError:
                reset = 2
            time.sleep(min(reset, 15) + 1.0 * (i + 1))
            continue
        if r.status_code >= 400 and ok404:
            return None
        r.raise_for_status()
        if kind == "k":
            rem = r.headers.get("x-ratelimit-remaining")
            if rem is not None and float(rem) < 300:
                _next["k"] = time.monotonic() + (300 - float(rem)) / 100
        return r.json()
    raise RuntimeError(f"failed after {tries} tries: {url} {params}")


def kget(path, params=None, **kw):
    return _get("k", KALSHI + path, params, **kw)


def uget(path, params=None, **kw):
    return _get("us", US + path, params, **kw)


def us_events(closed: bool, cats=US_CATS) -> list[dict]:
    out = []
    for cat in cats:
        off = 0
        while True:
            d = uget("/v1/events", dict(limit=100, offset=off, closed=str(closed).lower(), categories=cat))
            ev = d.get("events") or []
            out += [e for e in ev if e.get("category") != "sports"]
            if len(ev) < 100:
                break
            off += 100
        print(f"us {'closed' if closed else 'open'} {cat}: {sum(e.get('category') == cat for e in out)}", flush=True)
    # dedupe by id
    return list({e["id"]: e for e in out}.values())


def kalshi_open_events() -> list[dict]:
    out, cursor = [], None
    while True:
        p = dict(status="open", limit=200, with_nested_markets="true")
        if cursor:
            p["cursor"] = cursor
        d = kget("/events", p)
        out += d.get("events") or []
        cursor = d.get("cursor")
        if len(out) % 2000 < 200:
            print(f"kalshi events {len(out)}", flush=True)
        if not cursor or not d.get("events"):
            break
    return out


def inventory(O: Path) -> None:
    (O / "us_open.json").write_text(json.dumps(us_events(False)))
    (O / "k_series.json").write_text(json.dumps(kget("/series", {}).get("series") or []))
    (O / "k_events.json").write_text(json.dumps(kalshi_open_events()))
    print("429s", N429)


def closed(O: Path) -> None:
    # crypto / finance closed lists are 60k+ 5m/15m up-down events: left out of history (snapshot only)
    (O / "us_closed.json").write_text(json.dumps(us_events(True, HIST_CATS)))
    print("429s", N429)


def books(O: Path) -> None:
    """One read of both books per linked pair, event by event: the Kalshi batch for the event's tickers, then each
    US book (random query param against the CDN cache). Every read keeps its own wall-clock time."""
    import pandas as pd
    links = pd.read_parquet(O / "links.parquet")
    out = {"ts": time.time(), "us": {}, "k": {}}
    for ev, g in links.groupby("k_event"):
        tick = sorted(set(g.k_ticker))
        for i in range(0, len(tick), 100):
            t0 = time.time()
            d = kget("/markets/orderbooks", {"tickers": tick[i:i + 100]})
            for b in d.get("orderbooks") or []:
                out["k"][b.get("ticker")] = {"t": t0, "book": b}
        for slug in sorted(set(g.us_slug)):
            t0 = time.time()
            out["us"][slug] = {"t": t0, "book": uget(f"/v1/markets/{slug}/book", {"_": random.random()}, ok404=True)}
    out["ts_end"] = time.time()
    (O / f"books_{int(out['ts'])}.json").write_text(json.dumps(out))
    print(f"books: us {len(out['us'])} k {len(out['k'])} in {out['ts_end'] - out['ts']:.0f}s; 429s {N429}")


HIST_SERIES = [
    # weather (US has daily highs / lows / rain / wind since Apr 2026)
    "KXHIGHNY", "KXHIGHCHI", "KXHIGHMIA", "KXHIGHLAX", "KXHIGHTSFO", "KXHIGHPHIL", "KXHIGHAUS", "KXHIGHTSEA",
    "KXLOWTNYC", "KXLOWTCHI", "KXLOWTPHIL", "KXLOWTMIA", "KXLOWTLAX", "KXRAIN", "KXWINDSPEEDNYC", "KXWINDSPEEDCHI",
    # macro
    "KXAAAGASD", "KXAAAGASW", "KXDIESELD", "KXDIESELW", "KXCPI", "KXCPIYOY", "KXCPICORE", "KXCPICOREYOY",
    "KXPAYROLLS", "KXU3", "KXFEDDECISION", "KXGDP", "KXUST10A", "KXUST2A",
    # politics (2026 midterms)
    "KXHOUSERACE", "KXSENATERACE", "KXGOVRACE", "KXMIDTERMMOV", "KXMIDTERMVOTETURN", "CONTROLH", "CONTROLS",
    "KXHOUSEPOPVOTEMARGIND", "KXTRUMPAPPROVE",
    # culture
    "KXTOPSONG", "KXTOPALBUM", "KXNETFLIXRANKSHOW", "KXNETFLIXRANKMOVIE", "KXRT",
]
HIST_FROM = "2026-04-01"


def ksettled(O: Path) -> None:
    """Settled Kalshi events (nested markets) for HIST_SERIES plus every series in links.parquet, newest first,
    paging stops at events whose markets all closed before HIST_FROM."""
    import pandas as pd
    series = sorted(set(HIST_SERIES) | set(pd.read_parquet(O / "links.parquet").k_series))
    # crypto: US closed crypto events are not fetched (60k+ short up/down events), so no Kalshi side either
    series = [s for s in series if not re.match(r"KX(BTC|ETH|XRP|SOL|DOGE)", s)]
    out = []
    for i, s in enumerate(series):
        cursor = None
        while True:
            p = dict(series_ticker=s, status="settled", limit=200, with_nested_markets="true")
            if cursor:
                p["cursor"] = cursor
            d = kget("/events", p) or {}
            ev = d.get("events") or []
            out += ev
            closes = [m.get("close_time") or "" for e in ev for m in e.get("markets") or []]
            cursor = d.get("cursor")
            if not cursor or not ev or (closes and max(closes) < HIST_FROM):
                break
        if i % 20 == 0:
            print(f"ksettled {i}/{len(series)} series, {len(out)} events", flush=True)
    (O / "k_settled.json").write_text(json.dumps(out))
    print(f"ksettled: {len(out)} events from {len(series)} series; 429s {N429}")


def history(O: Path) -> None:
    """US 1-minute price history + Kalshi 1-minute candles for every settled linked pair in hist_links.parquet."""
    import pandas as pd
    links = pd.read_parquet(O / "hist_links.parquet")
    H = O / "hist"
    H.mkdir(exist_ok=True)
    fails = []
    import threading
    from concurrent.futures import ThreadPoolExecutor
    lock = threading.Lock()

    def one(r):
        f = H / f"{r.pair}.json"
        if f.exists():
            return
        a, b = int(r.t0), int(r.t1)
        us_rows, k_rows = [], []
        try:
            for lo in range(a, b, 86400 * 14):  # US returns up to 14 days of minutes in one call
                hi = min(b, lo + 86400 * 14)
                d = uget("/v1/price-history", {"symbol": r.us_slug, "fidelity": 1,
                                                "timestamp.startTimestamp": lo, "timestamp.endTimestamp": hi}) or {}
                us_rows += d.get("history") or []
            hist = False
            for lo in range(a, b, 4980 * 60):   # Kalshi: at most 5000 candles a request
                hi = min(b, lo + 4980 * 60)
                q = {"start_ts": lo, "end_ts": hi, "period_interval": 1}
                d = None if hist else kget(f"/series/{r.k_series}/markets/{r.k_ticker}/candlesticks", q, ok404=True)
                if d is None:   # settled before Kalshi's historical cutoff
                    hist = True
                    d = kget(f"/historical/markets/{r.k_ticker}/candlesticks", q, ok404=True) or {}
                k_rows += d.get("candlesticks") or []
        except Exception as e:  # noqa: BLE001
            with lock:
                fails.append((r.pair, repr(e)))
            return
        f.write_text(json.dumps({"us": us_rows, "k": k_rows}))

    with ThreadPoolExecutor(2) as ex:   # one US and one Kalshi call can overlap; pacing per host is shared
        list(ex.map(one, links.itertuples()))
    (O / "hist_fails.json").write_text(json.dumps(fails))
    print(f"history: {len(links)} pairs, {len(fails)} failed; 429s {N429}")


if __name__ == "__main__":
    O = Path(sys.argv[1])
    O.mkdir(parents=True, exist_ok=True)
    {"inventory": inventory, "closed": closed, "books": books, "ksettled": ksettled, "history": history}[sys.argv[2]](O)
