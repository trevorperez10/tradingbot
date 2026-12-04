"""Kalshi-anchored maker log: Kalshi books (the fair value) next to the Polymarket US book and trades, for the resting-order
test in mmk_sim.py. Read-only: public Kalshi REST, the Polymarket US market-data WebSocket, no order code.

    python mmk_logger.py --seconds 86400 --db mmk.db        # the server runs this as mmk-logger.service
    python mmk_logger.py --report --db mmk.db

Why: mm_logger / mm_sim test resting US bids priced off global Polymarket, which leads only in esports. Outside esports
the leader is Kalshi (research/leader_follower.py: US does ~96% of the closing after a gap in non-sports, PM US follows
Kalshi in tennis, and US sports quote off Kalshi within the minute). A maker priced off the leader is only picked off when
it can't move before the follower's takers arrive; this log measures that with Kalshi as the anchor.

Feeds:
- Kalshi: public `/markets/orderbooks` (batched, <= 100 tickers a call as a repeated param, 10 rate-limit tokens). Markets
  in play (US start passed, under `IN_PLAY_S` ago) every `K_INPLAY_S` (1s), pre-match ones (start within `AHEAD_S`) every
  `K_PRE_S` (5s). Calls >= `K_MIN_GAP_S` apart; pause when the headers show under half the IP's budget left (the lag bot
  and the arb logger share the IP), 60s after a 429. A row in `mk_k` per change of best bid / ask / their sizes, stamped
  with our receive time: the simulation sees Kalshi only as this poll did (up to ~1s late), which is the honest handicap.
  The feed counts as up (mm_conn feed 'kalshi') while a successful in-play poll is under 3s old.
- Polymarket US: the markets WebSocket as mm_logger (MARKET_DATA top 5 levels a side + TRADE with taker side), the user's
  key used read-only for the handshake. A connection takes about 10 subscriptions ("max subscriptions per connection
  reached" on the 11th, Dec 3 2026), so markets are split over sockets of `US_PER_SOCKET`; feed 'us' is up only while all are.
Links: arb_logger's linker (US sport events x Kalshi game / match series, matcher.py safety rules), every 10 min, groups
`GROUPS` (esports as the control, where Kalshi is NOT the leader). One `mk_links` row per US market: `k_long` is the Kalshi
YES market of the US long outcome, `k_short` that of the short outcome (None for soccer's yes/no markets: its fair is
1 - the long one's).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sqlite3
import ssl
import time
from datetime import datetime, timezone
from typing import Any, Callable

import requests

import arb_logger
import mm_logger
from kalshi_client import KALSHI_API_BASE, parse_orderbook

log = logging.getLogger(__name__)

AHEAD_S, IN_PLAY_S = 6 * 3600.0, 5 * 3600.0
K_INPLAY_S, K_PRE_S, K_MIN_GAP_S, K_RESERVE, K_UP_S = 1.0, 5.0, 0.25, 0.5, 3.0
RELINK_S = 600.0
US_PER_SOCKET = 200            # 2 x 2 subscriptions a socket; Polymarket US refused the 11th on one connection
GROUPS = tuple(arb_logger.GROUPS)
SCHEMA = mm_logger.SCHEMA + """
CREATE TABLE IF NOT EXISTS mk_links (slug TEXT PRIMARY KEY, us_event TEXT NOT NULL, grp TEXT, title TEXT, start_ts REAL,
    k_long TEXT NOT NULL, k_short TEXT, name_long TEXT, name_short TEXT, method TEXT, score REAL, seen_ts REAL);
CREATE TABLE IF NOT EXISTS mk_k (ts REAL NOT NULL, ticker TEXT NOT NULL, bid REAL, bid_size REAL, ask REAL, ask_size REAL);
CREATE INDEX IF NOT EXISTS idx_mk_k ON mk_k (ticker, ts);
"""


class MmkDB(mm_logger.MmDB):
    def __init__(self, path: str):
        self.con = sqlite3.connect(path, timeout=30)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)

    def write(self, buf: dict[str, list[tuple]]) -> None:
        k = buf.pop("mk_k", [])
        with self.con:
            if k:
                self.con.executemany("INSERT INTO mk_k VALUES (?,?,?,?,?,?)", k)
        super().write(buf)
        buf["mk_k"] = k

    def upsert_links(self, links: list[dict], now: float) -> None:
        with self.con:
            for m in links:
                self.con.execute("INSERT INTO mk_links VALUES (?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(slug) DO UPDATE SET "
                                 "seen_ts=excluded.seen_ts, start_ts=excluded.start_ts",
                                 (m["slug"], m["us_event"], m["grp"], m["title"], m["start_ts"], m["k_long"], m["k_short"],
                                  m["name_long"], m["name_short"], m["method"], m["score"], now))


def links_from(arb_links: list[arb_logger.Link]) -> list[dict]:
    """One row per US market: the Kalshi tickers of its long and short outcomes."""
    out = []
    for l in arb_links:
        by: dict[str, dict[str, arb_logger.Pair]] = {}
        for p in l.pairs:
            by.setdefault(p.outcome.market, {})[p.outcome.x_leg] = p
        for slug, legs in by.items():
            lo, sh = legs.get("long_ask"), legs.get("short_bid")
            if lo is None:
                continue
            out.append(dict(slug=slug, us_event=l.us.slug, grp=l.us.grp, title=l.us.title, start_ts=l.us.start_ts,
                            k_long=lo.k_ticker, k_short=sh.k_ticker if sh else None, name_long=lo.k_label,
                            name_short=sh.k_label if sh else None, method=l.method, score=l.score))
    return out


class _ThreadDB(arb_logger.ArbDB):
    """arb_logger's linker writes its own tables; keep them in memory, usable from the worker thread."""

    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:", check_same_thread=False)
        self.conn.executescript(arb_logger.SCHEMA)


def make_linker(groups: tuple[str, ...] = GROUPS) -> Callable[[], list[dict]]:
    arb = arb_logger.ArbLogger(_ThreadDB(), None, groups=groups)

    def links() -> list[dict]:
        arb.relink()
        return links_from(list(arb.links.values()))
    return links


class MmkLogger(mm_logger.MmLogger):
    """Kalshi poll + Polymarket US socket in one asyncio loop, a flush every 2s, links every 10 min."""

    def __init__(self, db: MmkDB, links_fn: Callable[[], list[dict]], us_headers: Callable[[], dict[str, str]],
                 k_get: Callable[[list[str]], tuple[dict, dict]] | None = None, refresh_s: float = RELINK_S,
                 flush_s: float = 2.0, wall: Callable[[], float] = time.time):
        super().__init__(db, links_fn, us_headers, refresh_s, flush_s, wall)
        self.buf["mk_k"] = []
        self.k_last: dict[str, tuple] = {}
        self.k_polled: dict[str, float] = {}
        self.k_ok_ts = -1e18
        self.k_up = False
        self.k_pause_until = -1e18
        self.k_get = k_get or self._k_get_http
        self.k_session = requests.Session()
        self.counts.update(k_calls=0, k_rows=0, k_limited=0)
        self._us_need: set[int] = set()
        self._us_up: set[int] = set()

    def set_links(self, links: list[dict]) -> bool:
        key = sorted(m["slug"] for m in links)
        changed = key != sorted(m["slug"] for m in self.links)
        self.links = links
        if changed:
            self.version += 1
        return changed

    def flush(self) -> None:
        if "mk_k" not in self.buf:
            self.buf["mk_k"] = []
        super().flush()
        self.buf.setdefault("mk_k", [])

    # -- Kalshi -------------------------------------------------------------------------------------
    def due(self, now: float) -> list[str]:
        """Tickers to poll now: in-play every K_INPLAY_S, pre-match every K_PRE_S."""
        out = []
        for m in self.links:
            st = m.get("start_ts")
            if st is None:
                continue
            if st <= now:
                every = K_INPLAY_S if now - st < IN_PLAY_S else None
            else:
                every = K_PRE_S if st - now <= AHEAD_S else None
            if every is None:
                continue
            for t in (m["k_long"], m["k_short"]):
                if t and now - self.k_polled.get(t, -1e18) >= every - 0.05 and t not in out:
                    out.append(t)
        return out

    def in_play_tickers(self, now: float) -> set[str]:
        return {t for m in self.links if m.get("start_ts") is not None and 0 <= now - m["start_ts"] < IN_PLAY_S
                for t in (m["k_long"], m["k_short"]) if t}

    def on_kalshi(self, books: dict[str, Any], ts: float) -> None:
        """books: ticker -> OrderBook. Logs a row per change of best bid / ask / sizes."""
        for t, ob in books.items():
            self.k_polled[t] = ts
            b = ob.yes_bids[0] if ob.yes_bids else None
            a = ob.yes_asks[0] if ob.yes_asks else None
            row = (None if b is None else b.price, None if b is None else float(b.size),
                   None if a is None else a.price, None if a is None else float(a.size))
            if self.k_last.get(t) != row:
                self.k_last[t] = row
                self.buf["mk_k"].append((ts, t) + row)
                self.counts["k_rows"] += 1

    def k_health(self, now: float, ok: bool) -> None:
        if ok:
            self.k_ok_ts = now
        up = now - self.k_ok_ts <= K_UP_S
        if up != self.k_up:
            self.k_up = up
            self.conn("kalshi", up, "" if up else "no successful poll for 3s")

    def _k_get_http(self, tickers: list[str]) -> tuple[dict, dict]:
        r = self.k_session.get(KALSHI_API_BASE + "/markets/orderbooks", params={"tickers": tickers}, timeout=5)
        h = {k.lower(): v for k, v in (r.headers or {}).items()}
        if r.status_code == 429:
            return {}, {"limited": True}
        r.raise_for_status()
        out = {row["ticker"]: parse_orderbook(row["ticker"], row) for row in r.json().get("orderbooks") or []}
        return out, h

    async def _kalshi(self) -> None:
        last_call = -1e18
        while True:
            now = self.wall()
            if now < self.k_pause_until:
                self.k_health(now, False)
                await asyncio.sleep(1)
                continue
            due = self.due(now)
            if not due:
                if not self.in_play_tickers(now):                  # nothing in play: the feed isn't needed, keep it "up"
                    self.k_health(now, True)
                await asyncio.sleep(0.2)
                continue
            ok = True
            for i in range(0, len(due), 100):
                wait = K_MIN_GAP_S - (time.monotonic() - last_call)
                if wait > 0:
                    await asyncio.sleep(wait)
                last_call = time.monotonic()
                self.counts["k_calls"] += 1
                try:
                    books, h = await asyncio.to_thread(self.k_get, due[i:i + 100])
                except Exception as e:  # noqa: BLE001 - network trouble: mark it, try again next round
                    self.counts["errors"] += 1
                    ok = False
                    log.debug("Kalshi books failed: %s", str(e)[:120])
                    continue
                if h.get("limited"):
                    self.counts["k_limited"] += 1
                    self.k_pause_until = self.wall() + 60
                    log.warning("Kalshi 429: pausing book reads 60s")
                    ok = False
                    break
                try:
                    left, limit = float(h["x-ratelimit-remaining"]), float(h["x-ratelimit-limit"])
                    if left < K_RESERVE * limit:
                        self.k_pause_until = self.wall() + float(h.get("x-ratelimit-reset") or 5) + 1
                except (KeyError, ValueError, TypeError):
                    pass
                self.on_kalshi(books, self.wall())
            self.k_health(self.wall(), ok)
            await asyncio.sleep(0.05)

    # -- Polymarket US: several sockets (the venue allows ~10 subscriptions a connection) ------------------
    def us_mark(self, idx: int, up: bool, note: str = "") -> None:
        """Feed 'us' counts as up only while every socket of the current link set is up."""
        was = bool(self._us_need) and self._us_up >= self._us_need
        (self._us_up.add if up else self._us_up.discard)(idx)
        now_up = bool(self._us_need) and self._us_up >= self._us_need
        if now_up != was:
            self.conn("us", now_up, note)

    async def _us_one(self, idx: int, slugs: list[str], version: int, ssl_ctx: ssl.SSLContext | None) -> None:
        import json

        import websockets
        while self.version == version:
            try:
                async with websockets.connect(mm_logger.US_HOST + mm_logger.US_PATH, additional_headers=self.us_headers(),
                                              max_size=2 ** 24, ssl=ssl_ctx, ping_interval=20) as ws:
                    for i in range(0, len(slugs), 100):
                        part = slugs[i:i + 100]
                        for kind, rid in (("SUBSCRIPTION_TYPE_MARKET_DATA", "md"), ("SUBSCRIPTION_TYPE_TRADE", "tr")):
                            await ws.send(json.dumps({"subscribe": {"requestId": f"{rid}{idx}-{i}", "subscriptionType": kind,
                                                                    "marketSlugs": part}}))
                    self.us_mark(idx, True, f"{len(self.links)} markets, {len(self._us_need)} sockets")
                    while self.version == version:
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 2)
                        except asyncio.TimeoutError:
                            continue
                        self.on_us(raw, self.wall())
                self.us_mark(idx, False, "links changed")
            except asyncio.CancelledError:
                self.us_mark(idx, False, "links changed")
                raise
            except Exception as e:  # noqa: BLE001
                self.counts["errors"] += 1
                self.us_mark(idx, False, f"socket {idx}: {type(e).__name__}: {e}")
                await asyncio.sleep(5)

    async def _us(self, ssl_ctx: ssl.SSLContext | None) -> None:
        self._us_need, self._us_up = set(), set()
        while True:
            version, slugs = self.version, sorted({m["slug"] for m in self.links})
            if not slugs:
                await asyncio.sleep(5)
                continue
            parts = [slugs[i:i + US_PER_SOCKET] for i in range(0, len(slugs), US_PER_SOCKET)]
            self._us_need, self._us_up = set(range(len(parts))), set()
            tasks = [asyncio.create_task(self._us_one(i, p, version, ssl_ctx)) for i, p in enumerate(parts)]
            try:
                while self.version == version:
                    await asyncio.sleep(1)
            finally:
                for t in tasks:
                    t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    # -- loop -----------------------------------------------------------------------------------------
    async def _links(self) -> None:
        while True:
            try:
                links = await asyncio.to_thread(self.links_fn)
                if self.set_links(links):
                    log.info("links: %d US markets, %s", len(links),
                             {g: sum(m["grp"] == g for m in links) for g in sorted({m["grp"] for m in links})})
                self.db.upsert_links(links, self.wall())
            except Exception as e:  # noqa: BLE001
                self.counts["errors"] += 1
                log.warning("link refresh failed: %s", e)
            await asyncio.sleep(self.refresh_s)

    async def _housekeeping(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.flush()
            self.db.set_status(started_ts=self.started, updated_ts=self.wall(), links=len(self.links),
                               g_msgs=self.counts["k_calls"], us_msgs=self.counts["us_msgs"], g_rows=self.counts["k_rows"],
                               us_rows=self.counts["us_rows"], us_trades=self.counts["us_trades"], errors=self.counts["errors"],
                               note=f"kalshi 429s {self.counts['k_limited']}")
            await asyncio.sleep(self.flush_s)

    async def run(self, seconds: float, ssl_ctx: ssl.SSLContext | None = None) -> None:
        import signal
        tasks = [asyncio.create_task(self._kalshi()), asyncio.create_task(self._us(ssl_ctx)), asyncio.create_task(self._links())]
        loop = asyncio.get_running_loop()
        hk = asyncio.create_task(self._housekeeping(seconds))
        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(sig, hk.cancel)
            except (NotImplementedError, RuntimeError):
                pass
        try:
            await hk
        except asyncio.CancelledError:
            pass
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self.conn("kalshi", False, "stop")
            self.conn("us", False, "stop")
            self.flush()


def report(db_path: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
    try:
        st = con.execute("SELECT started_ts, updated_ts, links, g_msgs, errors, note FROM mm_status WHERE id = 1").fetchone()
        if st is None:
            return "Kalshi-anchored maker log: not started"
        first = con.execute("SELECT MIN(ts) FROM mm_conn").fetchone()[0] or st[0]
        n = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("mk_k", "mm_us", "mm_us_trades")}
        by = con.execute("SELECT l.grp, COUNT(DISTINCT t.slug), COUNT(*) FROM mm_us_trades t JOIN mk_links l ON l.slug = t.slug "
                         "GROUP BY l.grp").fetchall()
        links = con.execute("SELECT grp, COUNT(*) FROM mk_links GROUP BY grp").fetchall()
        drops = con.execute("SELECT feed, COUNT(*) FROM mm_conn WHERE up = 0 AND note NOT IN ('links changed', 'stop') "
                            "GROUP BY feed").fetchall()
    finally:
        con.close()
    age = now - st[1]
    return "\n".join([
        f"Kalshi-anchored maker log (since {datetime.fromtimestamp(first, timezone.utc):%b %d %H:%M} UTC, {(now - first) / 86400:.1f} "
        f"days; {'running' if age < 60 else f'NOT UPDATING for {age / 60:.0f} min'}): {st[2]} US markets linked now",
        f"links ever by group: {dict(links)}",
        f"rows: Kalshi best prices {n['mk_k']:,} ({st[3]:,} calls this run, {st[5]}), US books {n['mm_us']:,}, US trades "
        f"{n['mm_us_trades']:,}; trades by group (markets, trades): { {g: (a, b) for g, a, b in by} }",
        f"drops {dict(drops) or 0}; errors {st[4]}"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default="mmk.db")
    ap.add_argument("--seconds", type=float, default=3600.0)
    ap.add_argument("--groups", nargs="*", default=list(GROUPS))
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.report:
        print(report(a.db))
        return 0
    from executor import pmus_auth_from_env          # read-only use: signs the market-data handshake, nothing else
    auth = pmus_auth_from_env()
    db = MmkDB(a.db)
    lg = MmkLogger(db, make_linker(tuple(a.groups)), lambda: auth.headers("GET", mm_logger.US_PATH))
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = None
    try:
        asyncio.run(lg.run(a.seconds, ctx))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
