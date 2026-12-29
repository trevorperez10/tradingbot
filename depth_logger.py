"""Full order book of global Polymarket for esports matches in play: every size change at every price. Read-only, public feed, no keys, no orders.

    python depth_logger.py --seconds 86400 --db depth.db --mm-db mm.db      # the server runs this as depth-logger.service
    python depth_logger.py --report --db depth.db
    python depth_logger.py --seconds 45 --db x.db --tokens TOKEN [TOKEN ...]   # try it on any market

Why: mm_logger keeps only global's best prices. Hedged quoting on Polymarket US loses when global moves right after a fill; this log can show whether the
size resting behind global's best price gives any warning. mm_logger is left alone because the forward test depends on it.

What is kept, for the token of team 0 only (team 1's book is its mirror: a bid at p is team 1's ask at 1 - p):
- gd_change: one row per changed level. ts = our receive time (ms), lag = ts minus the exchange's time (ms), level = price in tenths of a cent, positive for
  bids and negative for asks, size = the new total there (0 = gone), seq = the exchange's sequence number.
- gd_snap: the whole book when the feed sends it (each connection), and our own copy every SNAP_S, as {level: size}.
- gd_conn: when the socket was up. gd_status: counters. `gaps` = sequence numbers skipped, `bad_books` = our copy differed from a book the feed sent.
book_at() rebuilds the book at any time. Matches come from mm.db's links (read-only), from START_S before the listed start.
Recording pauses while the disk has less than MIN_FREE_GB left (a full disk stopped every program on Dec 15 2026).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import shutil
import signal
import sqlite3
import ssl
import time
from pathlib import Path
from typing import Any, Callable

from mm_logger import G_URL, IN_PLAY_S, ms_ts, num

log = logging.getLogger(__name__)
START_S, SNAP_S, REFRESH_S, FLUSH_S, MIN_FREE_GB = 600.0, 60.0, 60.0, 2.0, 5.0
SCHEMA = """
CREATE TABLE IF NOT EXISTS gd_tok (id INTEGER PRIMARY KEY, token TEXT UNIQUE NOT NULL, cid TEXT, start_ts REAL);
CREATE TABLE IF NOT EXISTS gd_change (ts INTEGER NOT NULL, lag INTEGER, tok INTEGER NOT NULL, seq INTEGER, level INTEGER NOT NULL, size REAL NOT NULL);
CREATE TABLE IF NOT EXISTS gd_snap (ts INTEGER NOT NULL, tok INTEGER NOT NULL, seq INTEGER, sent INTEGER NOT NULL, book TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_gd_snap ON gd_snap (tok, ts);
CREATE TABLE IF NOT EXISTS gd_conn (ts INTEGER NOT NULL, up INTEGER NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS gd_status (id INTEGER PRIMARY KEY CHECK (id = 1), started_ts REAL, updated_ts REAL, matches INTEGER, changes INTEGER, books INTEGER,
    gaps INTEGER, bad_books INTEGER, errors INTEGER, note TEXT);
"""


def level(price: Any, side: str) -> int:
    p = round(float(price) * 1000)
    return p if side == "BUY" else -p


def load_matches(mm_db: str, now: float) -> list[dict]:
    """Matches in play or about to start, from mm_logger's links (it refreshes them every 5 min)."""
    con = sqlite3.connect(f"file:{mm_db}?mode=ro", uri=True, timeout=30)
    try:
        return [dict(cid=c, token=t, start_ts=s) for c, t, s in con.execute(
            "SELECT cid, tok0, start_ts FROM mm_links WHERE start_ts BETWEEN ? AND ? AND seen_ts >= ? ORDER BY cid", (now - IN_PLAY_S, now + START_S, now - 1200))]
    finally:
        con.close()


class DepthLogger:
    def __init__(self, path: str, matches_fn: Callable[[], list[dict]], wall: Callable[[], float] = time.time, free_gb: Callable[[], float] | None = None):
        self.con = sqlite3.connect(path, timeout=30)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.executescript(SCHEMA)
        self.matches_fn, self.wall = matches_fn, wall
        self.free_gb = free_gb or (lambda: shutil.disk_usage(Path(path).resolve().parent).free / 1e9)
        self.ids: dict[str, int] = {}                             # token -> gd_tok.id, the ones subscribed now
        self.books: dict[int, dict[int, float]] = {}
        self.seq: dict[int, int] = {}
        self.changes: list[tuple] = []
        self.snaps: list[tuple] = []
        self.conns: list[tuple] = []
        self.n = dict(changes=0, books=0, gaps=0, bad_books=0, errors=0)
        self.version, self.started, self.paused = 0, wall(), False

    # -- parsing ------------------------------------------------------------------------------------
    def set_matches(self, matches: list[dict]) -> bool:
        ids = {}
        with self.con:
            for m in matches:
                self.con.execute("INSERT INTO gd_tok (token, cid, start_ts) VALUES (?,?,?) ON CONFLICT(token) DO UPDATE SET start_ts = excluded.start_ts",
                                 (m["token"], m["cid"], m["start_ts"]))
                ids[m["token"]] = self.con.execute("SELECT id FROM gd_tok WHERE token = ?", (m["token"],)).fetchone()[0]
        changed = set(ids) != set(self.ids)
        self.ids = ids
        self.version += changed
        return changed

    def on_message(self, raw: str, ts: float) -> None:
        if not raw or raw[0] not in "[{":
            return
        d, now = json.loads(raw), int(ts * 1000)
        for x in d if isinstance(d, list) else [d]:
            e = x.get("event_type")
            if e == "book":
                self._book(x, now)
            elif e == "price_change":
                ex = ms_ts(x.get("timestamp"))
                lag = None if ex is None else now - int(ex * 1000)
                for c in x.get("price_changes") or []:
                    tok = self.ids.get(str(c.get("asset_id")))
                    if tok is not None:
                        self._change(now, lag, tok, c)

    def _book(self, x: dict, now: int) -> None:
        tok = self.ids.get(str(x.get("asset_id")))
        if tok is None:
            return
        book = {level(l["price"], side): float(l["size"]) for side, k in (("BUY", "bids"), ("SELL", "asks")) for l in x.get(k) or [] if float(l["size"]) > 0}
        seq = x.get("seq")
        if tok in self.books and seq is not None and seq == self.seq.get(tok) and book != self.books[tok]:
            self.n["bad_books"] += 1
        self.books[tok] = book
        if seq is not None:
            self.seq[tok] = seq
        self.n["books"] += 1
        self._snap(tok, now, 1)

    def _change(self, now: int, lag: int | None, tok: int, c: dict) -> None:
        size, seq = num(c.get("size")), c.get("seq")
        if size is None or c.get("price") is None:
            return
        last = self.seq.get(tok)
        if seq is not None:
            if last is not None and seq > last + 1:
                self.n["gaps"] += seq - last - 1
            self.seq[tok] = max(seq, last or 0)
        lv = level(c["price"], c.get("side") or "")
        if tok in self.books:
            if size > 0:
                self.books[tok][lv] = size
            else:
                self.books[tok].pop(lv, None)
        self.changes.append((now, lag, tok, seq, lv, size))
        self.n["changes"] += 1

    def _snap(self, tok: int, now: int, sent: int) -> None:
        self.snaps.append((now, tok, self.seq.get(tok), sent, json.dumps(self.books[tok], separators=(",", ":"))))

    def conn(self, up: bool, note: str = "") -> None:
        if not up:
            self.books, self.seq = {}, {}                         # nothing is known until the next book
        self.conns.append((int(self.wall() * 1000), int(up), note[:200]))

    # -- saving -------------------------------------------------------------------------------------
    def flush(self) -> None:
        low = self.free_gb() < MIN_FREE_GB
        if low != self.paused:
            self.paused = low
            self.version += 1                                     # drops the socket, and connects again once there is room
            log.warning("disk nearly full: recording paused" if low else "disk has room: recording again")
        try:
            with self.con:
                if not low:
                    self.con.executemany("INSERT INTO gd_change VALUES (?,?,?,?,?,?)", self.changes)
                    self.con.executemany("INSERT INTO gd_snap VALUES (?,?,?,?,?)", self.snaps)
                    self.con.executemany("INSERT INTO gd_conn VALUES (?,?,?)", self.conns)
                s = dict(started_ts=self.started, updated_ts=self.wall(), matches=len(self.ids), **self.n, note="paused: disk nearly full" if low else None)
                self.con.execute(f"INSERT INTO gd_status (id, {', '.join(s)}) VALUES (1, {', '.join('?' * len(s))}) ON CONFLICT(id) DO UPDATE SET "
                                 + ", ".join(f"{k} = excluded.{k}" for k in s), tuple(s.values()))
        except sqlite3.Error as e:                                # keep the rows for the next flush, but never without bound
            log.warning("flush failed (%s)", e)
            if len(self.changes) < 500_000:
                return
            self.n["errors"] += 1
            self.version += 1                                     # reconnect: the hole is then visible in gd_conn
        self.changes, self.snaps, self.conns = [], [], []

    # -- the loop -----------------------------------------------------------------------------------
    async def _socket(self, ctx: ssl.SSLContext | None) -> None:
        import websockets
        while True:
            version, tokens = self.version, sorted(self.ids)
            if not tokens or self.paused:
                await asyncio.sleep(2)
                continue
            try:
                async with websockets.connect(G_URL, max_size=2 ** 24, ssl=ctx, ping_interval=None) as ws:
                    await ws.send(json.dumps({"assets_ids": tokens, "type": "market"}))
                    self.conn(True, f"{len(tokens)} tokens")
                    ping = time.monotonic()
                    while self.version == version:
                        if time.monotonic() - ping >= 10:
                            await ws.send("PING")
                            ping = time.monotonic()
                        try:
                            raw = await asyncio.wait_for(ws.recv(), 2)
                        except asyncio.TimeoutError:
                            continue
                        self.on_message(raw, self.wall())
                self.conn(False, "matches changed")
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001  (network trouble: mark the hole, back off, reconnect)
                self.n["errors"] += 1
                self.conn(False, f"{type(e).__name__}: {e}")
                await asyncio.sleep(3)

    async def run(self, seconds: float, ctx: ssl.SSLContext | None = None) -> None:
        task = asyncio.create_task(self._socket(ctx))
        stop = asyncio.Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig, stop.set)
        end, refreshed, snapped = time.monotonic() + seconds, -1e18, time.monotonic()
        while time.monotonic() < end and not stop.is_set():
            if time.monotonic() - refreshed >= REFRESH_S:
                refreshed = time.monotonic()
                try:
                    if self.set_matches(self.matches_fn()):
                        log.info("recording %d matches", len(self.ids))
                except sqlite3.Error as e:
                    self.n["errors"] += 1
                    log.warning("match refresh failed: %s", e)
            if time.monotonic() - snapped >= SNAP_S:
                snapped = time.monotonic()
                for tok in self.books:
                    self._snap(tok, int(self.wall() * 1000), 0)
            self.flush()
            try:
                await asyncio.wait_for(stop.wait(), FLUSH_S)
            except asyncio.TimeoutError:
                pass
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        self.conn(False, "stop")
        self.flush()
        self.con.close()


def book_at(con: sqlite3.Connection, tok: int, ts_ms: int) -> tuple[list[tuple[float, float]], list[tuple[float, float]]] | None:
    """(bids best first, asks best first) of team 0's token as of a time, or None if the socket was down or nothing was known."""
    s = con.execute("SELECT ts, book FROM gd_snap WHERE tok = ? AND ts <= ? ORDER BY ts DESC, rowid DESC LIMIT 1", (tok, ts_ms)).fetchone()
    if s is None or con.execute("SELECT 1 FROM gd_conn WHERE up = 0 AND ts BETWEEN ? AND ? LIMIT 1", (s[0], ts_ms)).fetchone():
        return None
    book = {int(k): v for k, v in json.loads(s[1]).items()}
    for lv, size in con.execute("SELECT level, size FROM gd_change WHERE tok = ? AND ts >= ? AND ts <= ? ORDER BY rowid", (tok, s[0], ts_ms)):
        if size > 0:
            book[lv] = size
        else:
            book.pop(lv, None)
    return sorted(((k / 1000, v) for k, v in book.items() if k > 0), reverse=True), sorted((-k / 1000, v) for k, v in book.items() if k < 0)


def report(path: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        st = con.execute("SELECT updated_ts, matches, changes, books, gaps, bad_books, errors, note FROM gd_status WHERE id = 1").fetchone()
        if st is None:
            return "Global depth log: not started"
        total, first = con.execute("SELECT COALESCE(MAX(rowid), 0) FROM gd_change").fetchone()[0], con.execute("SELECT MIN(ts) FROM gd_conn").fetchone()[0]
        size = con.execute("PRAGMA page_count").fetchone()[0] * con.execute("PRAGMA page_size").fetchone()[0] / 1e6
        seen = con.execute("SELECT COUNT(DISTINCT tok) FROM gd_snap").fetchone()[0]
    finally:
        con.close()
    age, days = now - st[0], (now - first / 1000) / 86400 if first else 0
    return (f"Global depth log ({'running' if age < 60 else f'NOT UPDATING for {age / 60:.0f} min'}{', ' + st[7] if st[7] else ''}): recording {st[1]} matches now; {total:,} changes on {seen} "
            f"matches in {days:.1f} days, {size:,.0f} MB; this run: {st[2]:,} changes, {st[3]} books, {st[4]} sequence gaps, {st[5]} books that didn't match, {st[6]} errors")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default="depth.db")
    ap.add_argument("--mm-db", default="mm.db")
    ap.add_argument("--seconds", type=float, default=3600.0)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--tokens", nargs="+")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if a.report:
        print(report(a.db))
        return 0
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = None
    fixed = [dict(cid=t, token=t, start_ts=None) for t in a.tokens or []]
    asyncio.run(DepthLogger(a.db, lambda: fixed or load_matches(a.mm_db, time.time())).run(a.seconds, ctx))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
