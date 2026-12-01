"""Record Kalshi crypto order books next to Coinbase spot, for the lag measurement (research only, read-only).

    .venv/bin/python research/kalshi_crypto_record.py OUT_DIR --minutes 90

Every ~1s: one batched Kalshi `/markets/orderbooks` call for
  - the open KXBTC15M and KXETH15M markets (one each), and
  - the current-hour KXBTCD / KXETHD "above" markets whose strike is within 1.5% of spot (re-picked every 20s),
and writes best bid / ask, sizes and contracts within 2c of the ask per market to `books.csv`.
A Coinbase Exchange websocket (`ticker` channel, BTC-USD and ETH-USD; public, no key) writes every tick to `spot.csv`.
Market metadata (strike, close time) goes to `markets.csv`. Nothing is sent anywhere except public GET / subscribe.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import ssl

import certifi
import requests
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kalshi_client import KalshiRestClient  # noqa: E402

B = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = {"KXBTC15M": "BTC", "KXETH15M": "ETH", "KXBTCD": "BTC", "KXETHD": "ETH"}
BAND = 0.015


def iso_ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


class Recorder:
    def __init__(self, out: Path, minutes: float):
        self.out = out
        self.end = time.time() + minutes * 60
        self.spot: dict[str, float] = {}
        self.tickers: list[str] = []
        self.meta_seen: set[str] = set()
        self.kalshi = KalshiRestClient()
        out.mkdir(parents=True, exist_ok=True)
        self.books_f = open(out / "books.csv", "a", newline="")
        self.spot_f = open(out / "spot.csv", "a", newline="")
        self.meta_f = open(out / "markets.csv", "a", newline="")
        self.books = csv.writer(self.books_f)
        self.spots = csv.writer(self.spot_f)
        self.meta = csv.writer(self.meta_f)
        if self.books_f.tell() == 0:
            self.books.writerow(["ts", "ticker", "bid", "bid_size", "ask", "ask_size", "ask_size_2c", "rtt_ms"])
            self.spots.writerow(["ts", "product", "price", "exch_ts"])
            self.meta.writerow(["ticker", "series", "asset", "strike_type", "floor_strike", "close_ts"])

    def pick_markets(self) -> None:
        picked = []
        now = time.time()
        for series, asset in SERIES.items():
            # /markets lists every open market of the series (the /events list can bury the current 15M market
            # behind future ones); retried, since a 429 used to keep a stale pick
            markets = None
            for attempt in range(4):
                try:
                    r = requests.get(f"{B}/markets", params={"series_ticker": series, "status": "open",
                                                             "limit": 1000}, timeout=20)
                    if r.status_code == 200:
                        markets = r.json()["markets"]
                        break
                except Exception as exc:  # noqa: BLE001
                    print("pick error", series, exc, flush=True)
                time.sleep(1 + attempt)
            if markets is None:
                print("pick failed", series, flush=True)
                continue
            markets = [m for m in markets if iso_ts(m["open_time"]) <= now < iso_ts(m["close_time"])]
            if not markets:
                continue
            first_close = min(iso_ts(m["close_time"]) for m in markets)
            markets = [m for m in markets if iso_ts(m["close_time"]) == first_close]
            spot = self.spot.get(asset)
            for m in markets:
                if series.endswith("15M"):
                    ok = True
                else:
                    ok = spot is not None and m.get("floor_strike") is not None and \
                        abs(float(m["floor_strike"]) / spot - 1) <= BAND
                if ok:
                    picked.append(m["ticker"])
                    if m["ticker"] not in self.meta_seen:
                        self.meta_seen.add(m["ticker"])
                        self.meta.writerow([m["ticker"], series, asset, m.get("strike_type"),
                                            m.get("floor_strike"), iso_ts(m["close_time"])])
                        self.meta_f.flush()
        self.tickers = picked[:100]

    def poll_books(self) -> None:
        if not self.tickers:
            return
        t0 = time.time()
        try:
            books = self.kalshi.get_orderbooks(self.tickers)
        except Exception as exc:
            print("books failed", exc, flush=True)
            return
        t1 = time.time()
        ts = (t0 + t1) / 2
        for tk, ob in books.items():
            bid = ob.yes_bids[0] if ob.yes_bids else None
            ask = ob.yes_asks[0] if ob.yes_asks else None
            near = sum(lvl.size for lvl in ob.yes_asks if ask and lvl.price <= ask.price + 0.02 + 1e-9)
            self.books.writerow([f"{ts:.3f}", tk, bid.price if bid else "", bid.size if bid else "",
                                 ask.price if ask else "", ask.size if ask else "", near,
                                 round((t1 - t0) * 1000)])

    async def kalshi_loop(self) -> None:
        last_pick = 0.0
        while time.time() < self.end:
            if time.time() - last_pick > 20 or not self.tickers:
                await asyncio.to_thread(self.pick_markets)
                last_pick = time.time()
            start = time.time()
            await asyncio.to_thread(self.poll_books)
            self.books_f.flush()
            await asyncio.sleep(max(0.0, 1.0 - (time.time() - start)))

    async def spot_loop(self) -> None:
        sub = {"type": "subscribe", "product_ids": ["BTC-USD", "ETH-USD"], "channels": ["ticker"]}
        while time.time() < self.end:
            try:
                ctx = ssl.create_default_context(cafile=certifi.where())
                async with websockets.connect("wss://ws-feed.exchange.coinbase.com", ping_interval=20,
                                              ssl=ctx) as ws:
                    await ws.send(json.dumps(sub))
                    while time.time() < self.end:
                        msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
                        if msg.get("type") != "ticker":
                            continue
                        asset = msg["product_id"].split("-")[0]
                        px = float(msg["price"])
                        self.spot[asset] = px
                        self.spots.writerow([f"{time.time():.3f}", asset, px, msg.get("time", "")])
            except Exception as exc:
                print("spot ws error", exc, flush=True)
                await asyncio.sleep(2)
            finally:
                self.spot_f.flush()

    async def run(self) -> None:
        spot_task = asyncio.create_task(self.spot_loop())
        for _ in range(30):  # wait for spot so the hourly strikes can be picked
            if len(self.spot) == 2:
                break
            await asyncio.sleep(1)
        await self.kalshi_loop()
        await spot_task
        for f in (self.books_f, self.spot_f, self.meta_f):
            f.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--minutes", type=float, default=90)
    a = ap.parse_args()
    asyncio.run(Recorder(Path(a.out), a.minutes).run())


if __name__ == "__main__":
    main()
