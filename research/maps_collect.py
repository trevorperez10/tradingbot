"""Collect per-map history for the map version of the lag backtest (all free, public data).

    python research/maps_collect.py SCRATCH_DIR [--days 30] [--until 2026-11-08]

Needs SCRATCH_DIR/links.parquet from research/kevents.py (Polymarket match <-> Kalshi match, with each side's ticker)
and copytrade.db's poly_matches (Polymarket event ids). For every linked match in the window it writes:

    maps.parquet           one row per map linked on both venues: condition id, Kalshi tickers per side, both results
    kalshi_map_trades.parquet   every Kalshi print on those map markets
    poly_map_fills.parquet      Polymarket taker fills on those map markets (the price tape)

Linking needs no fuzzy matching: a Kalshi map event is the match event's code under the map series with a "-N" suffix
(KXCS2GAME-26NOV112330VITFURIA -> KXCS2MAP-26NOV112330VITFURIA-2), each side's market keeps the match market's team
suffix, and Polymarket's map markets ("Map 2 Winner", LoL "Game 2 Winner") sit inside the match's Gamma event.
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kalshi_client import KalshiRestClient  # noqa: E402
from polymarket_client import GAMMA_BASE, PolymarketClient  # noqa: E402

MAP_SERIES = {"KXCS2GAME": "KXCS2MAP", "KXCSGOGAME": "KXCSGOMAP", "KXDOTA2GAME": "KXDOTA2MAP",
              "KXLOLGAME": "KXLOLMAP", "KXVALORANTGAME": "KXVALORANTMAP"}
MAP_TITLE = re.compile(r"^(?:Map|Game) (\d+) Winner$")


def poly_maps(poly: PolymarketClient, event_id: str, outcomes: tuple[str, str]) -> list[dict]:
    """The match event's map markets, oriented to the match market's outcome order (swapped ones are flipped)."""
    ev = poly._get(f"{GAMMA_BASE}/events/{event_id}")
    out = []
    for m in ev.get("markets") or []:
        title = MAP_TITLE.match(m.get("groupItemTitle") or "")
        if m.get("sportsMarketType") != "child_moneyline" or not title:
            continue
        names = tuple(json.loads(m["outcomes"]))
        if names == outcomes:
            flip = False
        elif names == outcomes[::-1]:
            flip = True
        else:
            continue
        prices = [float(p) for p in json.loads(m.get("outcomePrices") or "[]")]
        winner = prices.index(1.0) if prices in ([1.0, 0.0], [0.0, 1.0]) else None
        if winner is not None and flip:
            winner = 1 - winner
        closed = pd.to_datetime(m.get("closedTime"), utc=True, format="ISO8601") if m.get("closedTime") else None
        out.append({"map": int(title.group(1)), "map_condition": m["conditionId"], "flip": flip, "poly_winner": winner,
                    "map_closed_ts": closed.timestamp() if closed is not None else None,
                    "poly_volume": float(m.get("volume") or 0)})
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("scratch")
    p.add_argument("--db", default="copytrade.db")
    p.add_argument("--days", type=float, default=30)
    p.add_argument("--until", default="2026-11-08", help="UTC date; matches starting before it")
    args = p.parse_args(argv)
    S = Path(args.scratch)
    until = datetime.fromisoformat(args.until).replace(tzinfo=timezone.utc)
    since = until - timedelta(days=args.days)

    links = pd.read_parquet(S / "links.parquet")
    links = links[links.agree]
    pm = pd.read_sql("select condition_id, event_id, start_ts, outcome0, outcome1, game from poly_matches",
                     sqlite3.connect(args.db))
    L = links.merge(pm, on="condition_id")
    L = L[(L.start_ts >= since.timestamp()) & (L.start_ts < until.timestamp())]
    print(f"{len(L)} linked matches from {since:%Y-%m-%d} to {until:%Y-%m-%d}", flush=True)

    poly, rest = PolymarketClient(), KalshiRestClient()
    rows, t0 = [], time.time()
    for i, r in enumerate(L.itertuples(), 1):
        series, code = r.event_ticker.split("-", 1)
        mseries = MAP_SERIES.get(series)
        if mseries is None:
            continue
        suffix = (r.ticker0.rsplit("-", 1)[1], r.ticker1.rsplit("-", 1)[1])
        try:
            maps = poly_maps(poly, r.event_id, (r.outcome0, r.outcome1))
        except requests.RequestException as exc:
            print(f"  gamma {r.event_id}: {exc}", flush=True)
            continue
        for m in maps:
            event = f"{mseries}-{code}-{m['map']}"
            try:
                markets = rest._get("/markets", event_ticker=event).get("markets") or []
            except Exception as exc:  # noqa: BLE001 - one missing map shouldn't stop the run
                print(f"  kalshi {event}: {exc}", flush=True)
                continue
            by_ticker = {k["ticker"]: k for k in markets}
            tk = [f"{event}-{s}" for s in suffix]
            if not all(t in by_ticker for t in tk):
                continue
            res = [by_ticker[t].get("result") for t in tk]
            k_winner = 0 if res == ["yes", "no"] else 1 if res == ["no", "yes"] else None
            rows.append({"condition_id": r.condition_id, "match_event": r.event_ticker, "game": r.game,
                         "match_start_ts": r.start_ts, "map_event": event, "ticker0": tk[0], "ticker1": tk[1],
                         "kalshi_winner": k_winner, "kalshi_volume": sum(float(by_ticker[t].get("volume_fp") or 0) for t in tk),
                         **m})
        if i % 100 == 0:
            print(f"  {i}/{len(L)} matches, {len(rows)} maps linked, {time.time() - t0:.0f}s", flush=True)
    M = pd.DataFrame(rows)
    M["agree"] = M.poly_winner.notna() & (M.poly_winner == M.kalshi_winner)
    M.to_parquet(S / "maps.parquet")
    print(f"maps linked: {len(M)}; winners agree on {M.agree.mean():.1%} "
          f"({(M.poly_winner.notna() & M.kalshi_winner.notna()).sum()} with both results)", flush=True)
    M = M[M.agree]

    out = []
    for i, tk in enumerate(list(M.ticker0) + list(M.ticker1), 1):
        for r in rest._paginate("/markets/trades", "trades", ticker=tk, limit=1000):
            out.append((tk, r["created_time"], float(r["yes_price_dollars"]), float(r["count_fp"]), r["taker_side"]))
        if i % 500 == 0:
            print(f"  kalshi trades {i}/{2 * len(M)}: {len(out):,} prints, {time.time() - t0:.0f}s", flush=True)
    k = pd.DataFrame(out, columns=["ticker", "time", "yes_price", "count", "taker_side"])
    k["ts"] = (pd.to_datetime(k.time, format="ISO8601") - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    k.drop(columns="time").to_parquet(S / "kalshi_map_trades.parquet")
    print(f"kalshi map prints: {len(k):,}", flush=True)

    fills = []
    for i, cid in enumerate(M.map_condition, 1):
        for f in poly.iter_trades([cid], taker_only=True):
            fills.append((cid, f.outcome_index, f.side, f.price, f.size, f.ts))
        if i % 200 == 0:
            print(f"  poly fills {i}/{len(M)}: {len(fills):,}, {time.time() - t0:.0f}s", flush=True)
    pf = pd.DataFrame(fills, columns=["map_condition", "outcome_index", "side", "price", "size", "ts"])
    pf.to_parquet(S / "poly_map_fills.parquet")
    print(f"polymarket map taker fills: {len(pf):,}; done in {time.time() - t0:.0f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
