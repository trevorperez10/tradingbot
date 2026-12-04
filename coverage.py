"""Matcher coverage scans: which Kalshi esports events have a linked sharp line, and why not.

One scan pulls open Kalshi match-winner events plus sharp markets, runs
matcher.EventResolver, and stores a row per event on each side in SQLite
(match_scans / match_results). The dashboard's Coverage view reads those tables.

    ODDSPAPI_API_KEY=... python coverage.py --games cs2          # ~2 OddsPapi requests
    ODDSPAPI_API_KEY=... python coverage.py                      # all four games (more requests)
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import datetime, timezone
from typing import Iterable, Sequence

from database import TradeDB
from games import KALSHI_SERIES_GAMES
from kalshi_client import KalshiEvent, KalshiRestClient
from matcher import EventResolver, Resolution, SharpEvent
from odds_client import OddsClient, SharpMarket


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


def scan_rows(kalshi_events: Sequence[KalshiEvent], sharp_events: Sequence[SharpEvent],
              resolution: Resolution) -> list[dict]:
    """Per-event rows for both sides. Unmatched Kalshi events get the reason from any sharp
    rejection that named them as its best candidate, otherwise "no_sharp_line"."""
    matched_k = {m.event_ticker: m for m in resolution.matches}
    matched_s = {m.sharp_event_id: m for m in resolution.matches}
    near_miss: dict[str, tuple[str, float, str]] = {}
    for rej in resolution.rejections:
        for ticker in (rej.candidate or "").split(","):
            if ticker and (ticker not in near_miss or rej.best_score > near_miss[ticker][1]):
                near_miss[ticker] = (rej.reason, rej.best_score, rej.sharp_event_id)
    rejected = {r.sharp_event_id: r for r in resolution.rejections}

    rows = []
    for k in kalshi_events:
        m = matched_k.get(k.event_ticker)
        reason, score, other = ("matched", m.score, m.sharp_event_id) if m else near_miss.get(
            k.event_ticker, ("no_sharp_line", None, None))
        rows.append({"side": "kalshi", "event_key": k.event_ticker, "title": k.title, "game": k.resolved_game,
                     "start_ts": _iso(k.start_time), "status": "matched" if m else "unmatched",
                     "reason": reason, "score": score, "counterpart": other})
    for s in sharp_events:
        m = matched_s.get(s.event_id)
        r = rejected.get(s.event_id)
        rows.append({"side": "sharp", "event_key": s.event_id, "title": " vs ".join(s.outcomes), "game": s.game,
                     "start_ts": _iso(s.start_time), "status": "matched" if m else "unmatched",
                     "reason": "matched" if m else (r.reason if r else "unknown"),
                     "score": m.score if m else (r.best_score if r else None),
                     "counterpart": m.event_ticker if m else (r.candidate if r else None)})
    return rows


def run_scan(
    db: TradeDB,
    kalshi_events: Iterable[KalshiEvent],
    sharp_markets: Iterable[SharpMarket],
    sharp_source: str,
    resolver: EventResolver | None = None,
) -> str:
    resolver = resolver or EventResolver()
    kalshi_events = list(kalshi_events)
    sharp_events = [SharpEvent.from_market(m) for m in sharp_markets]
    resolution = resolver.resolve(sharp_events, kalshi_events)
    return record_resolution(db, kalshi_events, sharp_events, resolution, sharp_source, resolver.threshold)


def record_resolution(db: TradeDB, kalshi_events: Sequence[KalshiEvent], sharp_events: Sequence[SharpEvent],
                      resolution: Resolution, sharp_source: str, threshold: float) -> str:
    """Store an already-computed resolution (the live loop resolves fixtures before fetching odds)."""
    scan_id = uuid.uuid4().hex[:8]
    db.record_scan(
        {"scan_id": scan_id, "scanned_ts": datetime.now(timezone.utc).isoformat(), "sharp_source": sharp_source,
         "kalshi_events": len(kalshi_events), "sharp_events": len(sharp_events),
         "matched": len(resolution.matches), "threshold": threshold},
        scan_rows(kalshi_events, sharp_events, resolution),
    )
    return scan_id


def live_scan(db: TradeDB, games: Sequence[str], odds: OddsClient | None = None,
              kalshi: KalshiRestClient | None = None, sharp_source: str = "oddspapi:pinnacle") -> str:
    """Kalshi (free, public) vs a live sharp source, restricted to `games`."""
    series = [s for s, g in KALSHI_SERIES_GAMES.items() if g in games]
    kalshi = kalshi or KalshiRestClient(series_tickers=series)
    if odds is None:
        from oddspapi_client import OddsPapiClient
        odds = OddsPapiClient.from_env(games=games)
    return run_scan(db, kalshi.esports_events(), odds.get_markets(["esports"]), sharp_source)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Record a matcher coverage scan (Kalshi vs OddsPapi Pinnacle).")
    p.add_argument("--games", nargs="+", default=["lol", "cs2", "dota2", "valorant"],
                   choices=["lol", "cs2", "dota2", "valorant"])
    p.add_argument("--db", default="paper_trades.db")
    args = p.parse_args(argv)
    with TradeDB(args.db) as db:
        scan_id = live_scan(db, args.games)
        scan = db.scans_df().set_index("scan_id").loc[scan_id]
    print(f"scan {scan_id}: {scan['matched']} matched / {scan['kalshi_events']} Kalshi events, "
          f"{scan['sharp_events']} sharp events -> {args.db}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
