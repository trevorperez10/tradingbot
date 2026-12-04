"""Polymarket esports data: match-winner markets (Gamma) and every fill with its wallet (Data API v2).

Polymarket trades are public, so unlike Kalshi every fill names its wallet
(`proxy_wallet`). That is what makes trader discovery possible here.

  * Gamma `/events?series_id=...`: one event per match. The match-winner market
    is the one with `sportsMarketType == "moneyline"`. `outcomePrices` of
    ["1", "0"] after close means outcome 0 won; ["0.5", "0.5"] means voided.
  * Data API `/v2/trades?condition=...`: cursor-paginated fills, newest first,
    up to 1000 a page. `taker_only=false` also returns maker rows, so traders
    entering with limit orders are included. Rows don't say which side was the
    maker. No API key, and no quota beyond per-IP rate limits (429 + Retry-After).
    Responses are CDN-cached up to 300s per URL: live polls must vary the URL.

Both were checked live (Nov 2026). Data API v1 is retired (HTTP 410).

    python polymarket_client.py --games cs2 --closed --limit 5     # recent finished matches
    python polymarket_client.py --trades <condition_id> --limit 5  # fills for one market
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterator, Sequence

import requests

log = logging.getLogger(__name__)
GAMMA_BASE = "https://gamma-api.polymarket.com"
DATA_BASE = "https://data-api.polymarket.com/v2"

# game -> Gamma series id, from /sports (checked Nov 2026). Esports events carry tag 64.
ESPORTS_SERIES = {"cs2": 10310, "lol": 10311, "dota2": 10309, "valorant": 10369}
# Singles tennis has the same event shape: one "moneyline" market per match, plus set/totals markets.
TENNIS_SERIES = {"atp": 10365, "wta": 10366}
# Smaller esports titles (Gamma /sports codes r6siege, ow, rl, codmw; checked Nov 2026). Only the Polymarket US logger
# reads them, and it keeps them out of every frozen verdict. The keys match Polymarket US slug prefixes.
MINOR_ESPORTS_SERIES = {"r6": 10432, "ow": 10430, "rl": 10433, "cod": 10427}
# Darts (Gamma /sports "darts": series 12754 = PDC events, 12755 = the Modus Super Series; moneyline markets, checked
# Nov 30 2026). Logged by the Polymarket US logger only, like the minor esports: the one other group that fit the
# "global leads, US catches up" pattern (research/pmus_why_esports.py).
DARTS_SERIES = {"pdcdarts": 12754, "modus": 12755}
POLY_SERIES = ESPORTS_SERIES | TENNIS_SERIES | MINOR_ESPORTS_SERIES | DARTS_SERIES
GAMMA_PAGE = 100          # Gamma caps `limit` at 100
GAMMA_MAX_OFFSET = 2000   # larger offsets return 422
TRADES_PAGE = 1000        # Data API maximum


@dataclass(frozen=True)
class PolyMatch:
    """One Polymarket match-winner market."""
    event_id: str
    condition_id: str
    slug: str
    title: str
    game: str
    outcomes: tuple[str, str]
    token_ids: tuple[str, str]
    start_time: datetime | None
    closed: bool
    winner: int | None          # outcome index that won; None while open or if voided
    volume: float
    league: str = ""


@dataclass(frozen=True)
class PolyTrade:
    trade_key: str              # tx hash + wallet + token + side + size: unique per row
    wallet: str
    condition_id: str
    token_id: str
    outcome_index: int
    side: str                   # BUY | SELL, from this wallet's point of view
    price: float
    size: float                 # outcome shares
    ts: int                     # block timestamp, epoch seconds
    name: str = ""              # profile name or pseudonym


def _parse_time(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00").replace(" ", "T")
    if text.endswith("+00"):
        text += ":00"
    dt = datetime.fromisoformat(text)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _json_list(value: Any) -> list:
    return json.loads(value) if isinstance(value, str) else list(value or [])


def parse_winner(prices: Sequence[Any]) -> int | None:
    """Index of the outcome priced at 1 after resolution, or None (open, voided, or 50/50)."""
    p = [float(x) for x in prices]
    if len(p) == 2 and sorted(p) == [0.0, 1.0]:
        return p.index(1.0)
    return None


def parse_event(event: dict[str, Any], game: str) -> PolyMatch | None:
    """The event's moneyline market as a PolyMatch, or None if it has no two-way moneyline."""
    market = next((m for m in event.get("markets") or [] if m.get("sportsMarketType") == "moneyline"), None)
    if market is None:
        return None
    outcomes, tokens = _json_list(market.get("outcomes")), _json_list(market.get("clobTokenIds"))
    if len(outcomes) != 2 or len(tokens) != 2:
        return None
    closed = bool(market.get("closed", event.get("closed")))
    winner = parse_winner(_json_list(market.get("outcomePrices"))) if closed else None
    meta = event.get("eventMetadata") or {}
    league = " ".join(str(meta[k]) for k in ("league", "serie", "tournament") if meta.get(k))
    return PolyMatch(
        event_id=str(event["id"]), condition_id=market["conditionId"], slug=event.get("slug", ""),
        title=event.get("title", ""), game=game, outcomes=(outcomes[0], outcomes[1]),
        token_ids=(str(tokens[0]), str(tokens[1])),
        start_time=_parse_time(market.get("gameStartTime") or event.get("startTime")),
        closed=closed, winner=winner, volume=float(market.get("volume") or event.get("volume") or 0.0),
        league=league,
    )


def parse_trade(row: dict[str, Any]) -> PolyTrade:
    key = f"{row['transaction_hash']}:{row['proxy_wallet']}:{row['token_id']}:{row['side']}:{row['size']}"
    return PolyTrade(
        trade_key=key, wallet=row["proxy_wallet"].lower(), condition_id=row["condition_id"],
        token_id=str(row["token_id"]), outcome_index=int(row["outcome_index"]), side=row["side"],
        price=float(row["price"]), size=float(row["size"]), ts=int(row["timestamp"]),
        name=row.get("name") or row.get("pseudonym") or "",
    )


class PolymarketClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        min_interval_s: float = 0.15,
        max_retries: int = 5,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.session = session or requests.Session()
        self.min_interval_s, self.max_retries = min_interval_s, max_retries
        self.clock, self.sleep = clock, sleep
        self.requests_made = 0
        self.server_offset_s: float | None = None   # server Date header minus local wall clock
        self._last: float | None = None

    def _get(self, url: str, _retries: int | None = None, **params: Any) -> Any:
        """GET with throttle and retries. `_retries=0` raises on the first 429 instead of sleeping."""
        params = {k: v for k, v in params.items() if v is not None}
        retries = self.max_retries if _retries is None else _retries
        for attempt in range(retries + 1):
            if self._last is not None:
                self.sleep(max(0.0, self.min_interval_s - (self.clock() - self._last)))
            self._last = self.clock()
            self.requests_made += 1
            try:
                resp = self.session.get(url, params=params, timeout=30)
            except requests.RequestException as exc:
                if attempt == retries:
                    raise
                log.warning("GET %s failed (%s), retrying", url, exc)
                self.sleep(2.0 ** attempt)
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt == retries:
                    resp.raise_for_status()
                wait = float(resp.headers.get("Retry-After") or 2.0 ** attempt)
                log.warning("GET %s -> %s, waiting %.1fs", url, resp.status_code, wait)
                self.sleep(wait)
                continue
            resp.raise_for_status()
            self._note_server_time(resp)
            return resp.json()
        raise RuntimeError("unreachable")

    def _note_server_time(self, resp: Any) -> None:
        """Track how far the local clock is from the server's (1s resolution).

        Fill timestamps are server time. A local clock 63 minutes slow was seen live
        (Nov 7 2026), which silently broke "copy buys after session start" and lag.
        """
        headers = getattr(resp, "headers", None) or {}
        date = headers.get("Date")
        if not date:
            return
        try:
            # A CDN cache hit keeps the origin's Date; Age says how stale it is.
            offset = parsedate_to_datetime(date).timestamp() + float(headers.get("Age") or 0) - time.time()
        except (TypeError, ValueError):
            return
        if self.server_offset_s is None and abs(offset) > 30:
            log.warning("local clock is %.0fs %s Polymarket's: using server time", abs(offset),
                        "behind" if offset > 0 else "ahead of")
        self.server_offset_s = offset

    def server_time(self) -> float:
        """Epoch seconds on the server's clock (local clock if no response seen yet)."""
        return time.time() + (self.server_offset_s or 0.0)

    # ---- Gamma: matches ------------------------------------------------------

    def iter_events(self, game: str, closed: bool) -> Iterator[dict[str, Any]]:
        """Raw Gamma events for one game, newest first.

        Gamma rejects offset > 2000 (HTTP 422, checked Nov 2026). At the cap, paging restarts
        at offset 0 with start_date_max = the oldest startDate seen; ids already yielded are skipped.
        """
        offset, before, seen = 0, None, set()
        while True:
            page = self._get(f"{GAMMA_BASE}/events", series_id=POLY_SERIES[game], closed=str(closed).lower(),
                             limit=GAMMA_PAGE, offset=offset, order="id", ascending="false", start_date_max=before)
            new = [e for e in page if e.get("id") not in seen]
            seen.update(e.get("id") for e in new)
            yield from new
            if len(page) < GAMMA_PAGE:
                return
            if offset + GAMMA_PAGE > GAMMA_MAX_OFFSET:
                oldest = min((e["startDate"] for e in page if e.get("startDate")), default=None)
                if oldest is None or oldest == before or not new:
                    return
                offset, before = 0, oldest
            else:
                offset += GAMMA_PAGE

    def matches(self, game: str, closed: bool, since: datetime | None = None,
                until: datetime | None = None, min_volume: float = 0.0, max_events: int | None = None) -> list[PolyMatch]:
        """Moneyline matches starting in [since, until] with at least min_volume traded.

        Events come newest-created first. Closed events stop paging after 50 in a row
        start before `since`. Open events don't stop early: the open list keeps stale
        events from months ago mixed in.
        """
        out, stale, seen = [], 0, 0
        for event in self.iter_events(game, closed):
            seen += 1
            if max_events is not None and seen > max_events:
                break
            m = parse_event(event, game)
            if m is None:
                continue
            if since is not None and (m.start_time is None or m.start_time < since):
                stale += 1
                if closed and stale >= 50:
                    break
                continue
            stale = 0
            if until is not None and m.start_time is not None and m.start_time > until:
                continue
            if m.volume >= min_volume:
                out.append(m)
        return out

    def upcoming(self, games: Sequence[str], now: datetime, ahead_s: float, in_play_s: float,
                 min_volume: float = 0.0) -> list[PolyMatch]:
        """Open matches starting within ahead_s, or started less than in_play_s ago."""
        out = []
        for game in games:
            out += self.matches(game, closed=False, since=now - timedelta(seconds=in_play_s),
                                until=now + timedelta(seconds=ahead_s), min_volume=min_volume)
        return out

    # ---- Data API: fills -----------------------------------------------------

    def iter_trades(self, condition_ids: Sequence[str] | None = None, user: str | None = None,
                    start: int | None = None, end: int | None = None,
                    max_rows: int | None = None, page_size: int = TRADES_PAGE,
                    taker_only: bool = False) -> Iterator[PolyTrade]:
        """Fills newest first: maker and taker rows, or only the taker's row of each fill (half the rows; enough
        for a price tape). Up to 20 condition ids per call.

        Filters are re-sent on every page: the cursor doesn't carry them.
        """
        if condition_ids is not None and not 0 < len(condition_ids) <= 20:
            raise ValueError("pass 1-20 condition ids")
        params = {"condition": ",".join(condition_ids) if condition_ids else None, "user": user,
                  "start": start, "end": end, "taker_only": str(taker_only).lower(), "limit": page_size}
        cursor, n = None, 0
        while True:
            page = self._get(f"{DATA_BASE}/trades", **params, cursor=cursor)
            for row in page.get("data") or []:
                yield parse_trade(row)
                n += 1
                if max_rows is not None and n >= max_rows:
                    return
            cursor = (page.get("pagination") or {}).get("next_cursor")
            if not cursor:
                return

    def trades_since(self, condition_ids: Sequence[str], since_ts: int, page_size: int = 200) -> list[PolyTrade]:
        """Fills at or after since_ts for up to 20 markets. Stops paging at the first older row.

        CloudFront caches identical /v2/trades URLs for up to 300s (checked Nov 7 2026), so a
        fixed poll URL can serve the same page for 5 minutes. `end` changes every second
        and is ignored on condition queries (honored on the user shape only), so it
        makes each poll a cache miss without changing the result. Uncached 1000-row pages
        timed out at 30s live, so polls use small pages.
        """
        out = []
        for t in self.iter_trades(condition_ids, end=int(self.server_time()) + 86400, page_size=page_size):
            if t.ts < since_ts:
                break
            out.append(t)
        return out


def main(argv: list[str] | None = None, client: PolymarketClient | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--games", nargs="+", default=["cs2"], choices=sorted(POLY_SERIES))
    p.add_argument("--closed", action="store_true", help="finished matches instead of open ones")
    p.add_argument("--days", type=float, default=3.0, help="look-back for --closed")
    p.add_argument("--trades", metavar="CONDITION_ID", help="print fills for one market instead")
    p.add_argument("--limit", type=int, default=10)
    args = p.parse_args(argv)
    client = client or PolymarketClient()
    if args.trades:
        for t in client.iter_trades([args.trades], max_rows=args.limit):
            print(f"{datetime.fromtimestamp(t.ts, timezone.utc):%Y-%m-%d %H:%M:%S}  {t.wallet[:10]}  {t.side:4} "
                  f"outcome {t.outcome_index} @ {t.price:.3f} x {t.size:,.2f}  {t.name}")
        return 0
    now = datetime.now(timezone.utc)
    for game in args.games:
        since = now - timedelta(days=args.days) if args.closed else now - timedelta(hours=3)
        ms = client.matches(game, closed=args.closed, since=since, max_events=None if args.closed else 500)
        print(f"{game}: {len(ms)} matches")
        for m in sorted(ms, key=lambda m: m.volume, reverse=True)[:args.limit]:
            won = "" if m.winner is None else f"  winner={m.outcomes[m.winner]}"
            print(f"  {m.start_time:%Y-%m-%d %H:%M}  ${m.volume:>12,.0f}  {m.outcomes[0]} vs {m.outcomes[1]}{won}"
                  f"  {m.condition_id}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
