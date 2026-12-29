"""Log Polymarket US esports prices next to global Polymarket, about once every 1.5 seconds. Read-only: no account, no
key, no orders.

    python pmus_logger.py --seconds 86400 --db pmus.db      # log (the server runs this as pmus-logger.service)
    python pmus_logger.py --report --db pmus.db             # progress against the fixed rule in pmus_score.py

Why these endpoints (checked from the server, Nov 25 2026): `/v1/markets/{slug}/book` is CDN-cached (Age up to 23s+ seen)
and answered 429 above roughly one request per two seconds, so polling it records stale prices. The event list
`/v2/sports/esports/events` is uncached (cf-cache-status DYNAMIC), returns every live match first with each market's best
bid / ask, and took 100 of 100 polls at 1/s. It has no sizes: those come from one /book read every 30s, plus one when a gap
appears (for the paper account, pmus_paper.py), stored with the book's own timestamp. The global side is Polymarket's CLOB `POST /books`, as in lagtrader.
"""

from __future__ import annotations

import argparse
import json
import logging
import signal
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Sequence

import pandas as pd
import requests

import pmus_cut
import pmus_paper
import pmus_pre_paper
import pmus_quick
import pmus_score
from lagtrader import ClobBooks, PolyQuote
from matcher import EventResolver, SharpEvent
from polymarket_client import DARTS_SERIES, ESPORTS_SERIES, GAMMA_BASE, MINOR_ESPORTS_SERIES, PolymarketClient
from polymarket_us import MATCH_WINNER_TYPES, POLY_US_BASE, parse_us_event

log = logging.getLogger(__name__)
MAIN_GAMES = tuple(sorted(ESPORTS_SERIES))
# Logged since Nov 27 2026 (the niche backtest's closest miss) but never part of the price rule, the paper, quick-sell or
# cut-losers verdicts, or the dashboard's numbers for them: those were fixed for MAIN_GAMES. report() shows them apart.
EXTRA_GAMES = tuple(sorted(MINOR_ESPORTS_SERIES)) + tuple(sorted(DARTS_SERIES))
DARTS_GAMES = tuple(sorted(DARTS_SERIES))           # logged since Nov 30 2026; US lists them under /v2/sports/darts
DARTS_EXTRA_AHEAD_S = 6 * 3600
GAMES = MAIN_GAMES + EXTRA_GAMES
SCHEMA = """
CREATE TABLE IF NOT EXISTS pmus_matches (
    cid TEXT PRIMARY KEY, slug TEXT NOT NULL, game TEXT NOT NULL, title TEXT, name0 TEXT, name1 TEXT,
    side0 INTEGER NOT NULL,         -- which US side (0 = long) is global outcome 0
    start_ts REAL, result INTEGER,  -- winning global outcome, -1 voided, NULL while open
    scored_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_quotes (
    ts REAL NOT NULL, g_ts REAL, cid TEXT NOT NULL, live INTEGER NOT NULL,
    us_bid REAL, us_ask REAL,       -- US long side
    g_bid REAL, g_ask REAL);        -- global outcome 0
CREATE INDEX IF NOT EXISTS idx_pmus_quotes ON pmus_quotes (cid, ts);
CREATE INDEX IF NOT EXISTS idx_pmus_quotes_ts ON pmus_quotes (ts);
CREATE TABLE IF NOT EXISTS pmus_sizes (
    ts REAL NOT NULL, cid TEXT NOT NULL, book_ts TEXT, bid REAL, bid_size REAL, ask REAL, ask_size REAL, bid_2c REAL, ask_2c REAL);
-- Pre-match log (since Dec 1 2026; research/pmus_prematch.py passed its rule on history). Kept in their own tables so the
-- frozen in-play rule, the paper accounts and the trader never see a pre-match row.
CREATE TABLE IF NOT EXISTS pmus_pre_quotes (
    ts REAL NOT NULL, g_ts REAL, cid TEXT NOT NULL, us_bid REAL, us_ask REAL, g_bid REAL, g_ask REAL);
CREATE INDEX IF NOT EXISTS idx_pmus_pre_quotes ON pmus_pre_quotes (cid, ts);
CREATE TABLE IF NOT EXISTS pmus_pre_sizes (
    ts REAL NOT NULL, cid TEXT NOT NULL, book_ts TEXT, bid REAL, bid_size REAL, ask REAL, ask_size REAL, bid_2c REAL, ask_2c REAL);
CREATE TABLE IF NOT EXISTS pmus_pre_signals (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, fair REAL, ask REAL, edge REAL, filled INTEGER, fill_ts REAL,
    fill_ask REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_pre_done (cid TEXT PRIMARY KEY, ts REAL);   -- pre-match signals computed (final once started)
CREATE TABLE IF NOT EXISTS pmus_pre_live (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, fee REAL, full_cost REAL,
    size_seen REAL, size_age REAL, status TEXT, result_ts REAL, payout REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_pre_paper (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, fee REAL, full_cost REAL,
    size_seen REAL, size_age REAL, status TEXT, result_ts REAL, payout REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_signals (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, fair REAL, ask REAL, cost REAL, edge REAL, filled INTEGER,
    fill_ts REAL, fill_ask REAL, fill_cost REAL, left10 REAL, left60 REAL, left300 REAL, result_ret REAL, start_ts REAL);
CREATE INDEX IF NOT EXISTS idx_pmus_signals ON pmus_signals (cid);
CREATE TABLE IF NOT EXISTS pmus_paper (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, fee REAL, full_cost REAL,
    size_seen REAL, size_age REAL, status TEXT, result_ts REAL, payout REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_paper_one_side (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, fee REAL, full_cost REAL,
    size_seen REAL, size_age REAL, status TEXT, result_ts REAL, payout REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_exits (cid TEXT NOT NULL, side INTEGER NOT NULL, fill_ts REAL NOT NULL, sell_ts REAL, bid REAL);
CREATE INDEX IF NOT EXISTS idx_pmus_exits ON pmus_exits (cid);
CREATE TABLE IF NOT EXISTS pmus_quick (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, full_cost REAL, size_seen REAL, status TEXT,
    exit_ts REAL, bid REAL, bid_seen REAL, payout REAL, payout_full REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_quick_preview (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, full_cost REAL, size_seen REAL, status TEXT,
    exit_ts REAL, bid REAL, bid_seen REAL, payout REAL, payout_full REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_cut (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, full_cost REAL, size_seen REAL, status TEXT,
    exit_ts REAL, bid REAL, bid_seen REAL, payout REAL, payout_full REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_cut_preview (
    cid TEXT NOT NULL, side INTEGER NOT NULL, ts REAL NOT NULL, price REAL, contracts INTEGER, cost REAL, full_cost REAL, size_seen REAL, status TEXT,
    exit_ts REAL, bid REAL, bid_seen REAL, payout REAL, payout_full REAL, pnl REAL, pnl_full REAL, start_ts REAL);
CREATE TABLE IF NOT EXISTS pmus_meta (key TEXT PRIMARY KEY, value REAL);
CREATE TABLE IF NOT EXISTS pmus_status (id INTEGER PRIMARY KEY CHECK (id = 1), started_ts REAL, updated_ts REAL,
    linked INTEGER, live INTEGER, polls INTEGER, errors INTEGER, limited INTEGER, note TEXT);
"""


TEXT_COLS = {"cid", "slug", "game", "title", "name0", "name1", "book_ts", "note", "status"}


def _numeric(df: pd.DataFrame) -> pd.DataFrame:
    """An all-NULL column comes back as Python None: make every number column a float / int with NaN."""
    for c in df.columns:
        if c not in TEXT_COLS:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


class PmusDB:
    def __init__(self, path: str):
        self._asked: dict[str, float] = {}                       # when each unsettled match's result was last looked up
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        if "result_ts" not in {r[1] for r in self.conn.execute("PRAGMA table_info(pmus_matches)")}:
            with self.conn:
                self.conn.execute("ALTER TABLE pmus_matches ADD COLUMN result_ts REAL")   # when the result became known
                self.conn.execute("UPDATE pmus_matches SET result_ts = ? WHERE result IS NOT NULL", (time.time(),))

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "PmusDB":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def upsert_match(self, r: dict) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO pmus_matches (cid, slug, game, title, name0, name1, side0, start_ts) VALUES (:cid, :slug, :game, :title, "
                ":name0, :name1, :side0, :start_ts) ON CONFLICT (cid) DO UPDATE SET slug = :slug, side0 = :side0, start_ts = :start_ts", r)

    def add_quotes(self, rows: Sequence[tuple]) -> None:
        with self.conn:
            self.conn.executemany("INSERT INTO pmus_quotes VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)

    def add_size(self, row: tuple, table: str = "pmus_sizes") -> None:
        assert table in ("pmus_sizes", "pmus_pre_sizes")
        with self.conn:
            self.conn.execute(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", row)

    def add_pre_quotes(self, rows: Sequence[tuple]) -> None:
        with self.conn:
            self.conn.executemany("INSERT INTO pmus_pre_quotes VALUES (?, ?, ?, ?, ?, ?, ?)", rows)

    def pre_start(self) -> float | None:
        """Day 0 of the pre-match paper rule: the first pre-match row."""
        # Rows are appended in time order, so the first row by rowid is the earliest (MIN(ts) scanned the table: 10s).
        r = self.conn.execute("SELECT ts FROM pmus_pre_quotes ORDER BY rowid LIMIT 1").fetchone()
        return r[0] if r else None

    def score_pre(self, now: float, limit: int = 20) -> int:
        """Pre-match signals for matches that have started (their pre-match rows are final), each once."""
        todo = self.conn.execute(
            "SELECT m.cid, m.side0, m.start_ts FROM pmus_matches m WHERE m.start_ts < ? AND m.game IN (%s) "
            "AND NOT EXISTS (SELECT 1 FROM pmus_pre_done d WHERE d.cid = m.cid) "
            "AND EXISTS (SELECT 1 FROM pmus_pre_quotes q WHERE q.cid = m.cid) LIMIT ?" % ",".join("?" * len(MAIN_GAMES)),
            (now - 60, *MAIN_GAMES, limit)).fetchall()
        for cid, side0, start in todo:
            q = _numeric(pd.read_sql_query("SELECT ts, us_bid, us_ask, g_bid, g_ask FROM pmus_pre_quotes WHERE cid = ? ORDER BY ts",
                                           self.conn, params=[cid]))
            s = pmus_pre_paper.pre_signals(q, int(side0), start)
            with self.conn:
                if len(s):
                    cols = list(s.columns)
                    self.conn.executemany(f"INSERT INTO pmus_pre_signals (cid, {', '.join(cols)}) VALUES (?, {', '.join('?' * len(cols))})",
                                          [(cid, *[None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in r])
                                           for r in s.itertuples(index=False)])
                self.conn.execute("INSERT INTO pmus_pre_done VALUES (?, ?)", (cid, now))
        return len(todo)

    def pre_signals(self) -> pd.DataFrame:
        return _numeric(pd.read_sql_query("SELECT * FROM pmus_pre_signals", self.conn))

    def rebuild_pre_paper(self) -> pd.DataFrame:
        sizes = _numeric(pd.read_sql_query("SELECT * FROM pmus_pre_sizes", self.conn))
        sig, ms = self.pre_signals(), self.matches()
        t = pmus_pre_paper.ledger(sig, sizes, ms)
        self._replace("pmus_pre_paper", pmus_paper.TRADE_COLS, t)
        self._replace("pmus_pre_live", pmus_paper.TRADE_COLS, pmus_pre_paper.ledger_live(sig, sizes, ms))
        return t

    def pre_paper(self, live_sized: bool = False) -> pd.DataFrame:
        table = "pmus_pre_live" if live_sized else "pmus_pre_paper"
        return _numeric(pd.read_sql_query(f"SELECT p.*, m.game, m.title, m.name0, m.name1 FROM {table} p JOIN pmus_matches m USING (cid) "
                                          "ORDER BY p.ts", self.conn))

    def pre_quotes(self, since_ts: float = 0.0) -> pd.DataFrame:
        return _numeric(pd.read_sql_query(
            "SELECT q.*, m.game, m.title, m.side0, m.start_ts, m.result FROM pmus_pre_quotes q JOIN pmus_matches m USING (cid) "
            "WHERE q.ts >= ? ORDER BY q.ts", self.conn, params=[since_ts]))

    def set_status(self, **s: Any) -> None:
        """One row. `started_ts` is the first time the logger ever ran on this DB: the fixed rule's day 0."""
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO pmus_status (id, started_ts) VALUES (1, ?)", (s["updated_ts"],))
            self.conn.execute("UPDATE pmus_status SET updated_ts = :updated_ts, linked = :linked, live = :live, polls = :polls, "
                              "errors = :errors, limited = :limited, note = :note WHERE id = 1", s)

    def quotes(self, cid: str) -> pd.DataFrame:
        return _numeric(pd.read_sql_query("SELECT ts, live, us_bid, us_ask, g_bid, g_ask FROM pmus_quotes WHERE cid = ? ORDER BY ts",
                                          self.conn, params=[cid]))

    def recent(self, since_ts: float) -> pd.DataFrame:
        return pd.read_sql_query(
            "SELECT q.*, m.slug, m.game, m.title, m.name0, m.name1, m.side0, m.start_ts FROM pmus_quotes q JOIN pmus_matches m USING (cid) "
            "WHERE q.ts >= ? ORDER BY q.ts", self.conn, params=[since_ts]).pipe(_numeric)

    def matches(self) -> pd.DataFrame:
        return _numeric(pd.read_sql_query("SELECT * FROM pmus_matches", self.conn))

    def signals(self, extra: bool = False) -> pd.DataFrame:
        """Signals on MAIN_GAMES (every verdict reads these), or with extra=True only on EXTRA_GAMES."""
        games = EXTRA_GAMES if extra else MAIN_GAMES
        return _numeric(pd.read_sql_query("SELECT s.*, m.game, m.title, m.name0, m.name1 FROM pmus_signals s JOIN pmus_matches m USING (cid) "
                                          f"WHERE m.game IN ({', '.join('?' * len(games))}) ORDER BY s.ts", self.conn, params=games))

    def sizes(self, since_ts: float = 0.0) -> pd.DataFrame:
        return _numeric(pd.read_sql_query("SELECT * FROM pmus_sizes WHERE ts >= ?", self.conn, params=[since_ts]))

    def status(self) -> dict | None:
        df = pd.read_sql_query("SELECT * FROM pmus_status", self.conn)
        return df.iloc[0].to_dict() if len(df) else None

    def set_result(self, cid: str, result: int, now: float) -> None:
        with self.conn:
            self.conn.execute("UPDATE pmus_matches SET result = ?, result_ts = ?, scored_ts = NULL WHERE cid = ?", (result, now, cid))

    def _start(self, key: str, now: float | None) -> float | None:
        if now is not None:
            with self.conn:
                self.conn.execute("INSERT OR IGNORE INTO pmus_meta VALUES (?, ?)", (key, now))
        r = self.conn.execute("SELECT value FROM pmus_meta WHERE key = ?", (key,)).fetchone()
        return None if r is None else float(r[0])

    def quick_start(self, now: float | None = None) -> float | None:
        """When the quick-sell account was set up. `now` sets it, once: only matches starting from then count."""
        return self._start("quick_start", now)

    def cut_start(self, now: float | None = None) -> float | None:
        """When the cut-losers account was set up (set once)."""
        return self._start("cut_start", now)

    def _first_seen(self) -> dict[str, float]:
        return {c: t for c, t in self.conn.execute("SELECT m.cid, (SELECT MIN(ts) FROM pmus_quotes q WHERE q.cid = m.cid) FROM pmus_matches m") if t is not None}

    def rebuild_cut(self) -> pd.DataFrame:
        start = self.cut_start()
        if start is None:
            return pd.DataFrame(columns=pmus_cut.TRADE_COLS)
        args = (self.signals(), self.sizes(), self.matches(), self.exits(), start)
        seen = self._first_seen()
        t = pmus_cut.ledger(*args, first_seen=seen)
        self._replace("pmus_cut", pmus_cut.TRADE_COLS, t)
        self._replace("pmus_cut_preview", pmus_cut.TRADE_COLS, pmus_cut.preview(*args, first_seen=seen))
        return t

    def cut(self, preview: bool = False) -> pd.DataFrame:
        table = "pmus_cut_preview" if preview else "pmus_cut"
        return _numeric(pd.read_sql_query(f"SELECT p.*, m.game, m.title, m.name0, m.name1 FROM {table} p JOIN pmus_matches m USING (cid) "
                                          "ORDER BY p.ts", self.conn))

    def exits(self) -> pd.DataFrame:
        return _numeric(pd.read_sql_query("SELECT * FROM pmus_exits", self.conn))

    def _replace(self, table: str, cols: Sequence[str], t: pd.DataFrame, where: str = "", args: tuple = ()) -> None:
        with self.conn:
            self.conn.execute(f"DELETE FROM {table}{where}", args)
            self.conn.executemany(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                  [tuple(None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in r)
                                   for r in t[list(cols)].itertuples(index=False)])

    def rebuild_quick(self) -> pd.DataFrame:
        """Replay the quick-sell account (the rules are fixed, so it's repeatable)."""
        start = self.quick_start()
        if start is None:
            return pd.DataFrame(columns=pmus_quick.TRADE_COLS)
        seen = self._first_seen()
        args = (self.signals(), self.sizes(), self.matches(), self.exits(), start)
        t = pmus_quick.ledger(*args, first_seen=seen)
        self._replace("pmus_quick", pmus_quick.TRADE_COLS, t)
        self._replace("pmus_quick_preview", pmus_quick.TRADE_COLS, pmus_quick.preview(*args, first_seen=seen))
        return t

    def quick(self, preview: bool = False) -> pd.DataFrame:
        """The counted trades, or (preview) the same rules on the matches that don't count."""
        table = "pmus_quick_preview" if preview else "pmus_quick"
        return _numeric(pd.read_sql_query(f"SELECT p.*, m.game, m.title, m.name0, m.name1 FROM {table} p JOIN pmus_matches m USING (cid) "
                                          "ORDER BY p.ts", self.conn))

    def rebuild_paper(self) -> pd.DataFrame:
        """Replay both paper accounts from the logged signals, sizes and results (the rules are fixed, so it's repeatable):
        the frozen one, and the one-side-per-match version."""
        args = (self.signals(), self.sizes(), self.matches())
        t = pmus_paper.ledger(*args)
        self._replace("pmus_paper", pmus_paper.TRADE_COLS, t)
        self._replace("pmus_paper_one_side", pmus_paper.TRADE_COLS, pmus_paper.ledger(*args, one_side=True))
        return t

    def paper(self, one_side: bool = False) -> pd.DataFrame:
        table = "pmus_paper_one_side" if one_side else "pmus_paper"
        return _numeric(pd.read_sql_query(f"SELECT p.*, m.game, m.title, m.name0, m.name1 FROM {table} p JOIN pmus_matches m USING (cid) "
                                          "ORDER BY p.ts", self.conn))

    def score(self, cid: str, now: float) -> int:
        """Recompute one match's signals from its quotes (idempotent)."""
        m = self.conn.execute("SELECT side0, result, start_ts FROM pmus_matches WHERE cid = ?", (cid,)).fetchone()
        q = self.quotes(cid)
        s = pmus_score.match_signals(q, m[0], m[1], m[2]) if len(q) else pd.DataFrame()
        cols = pmus_score.SIGNAL_COLS
        with self.conn:
            self.conn.execute("DELETE FROM pmus_signals WHERE cid = ?", (cid,))
            if len(s):
                s.insert(0, "cid", cid)
                self.conn.executemany(f"INSERT INTO pmus_signals ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                      [tuple(None if pd.isna(v) else (v.item() if hasattr(v, "item") else v) for v in r)
                                       for r in s[cols].itertuples(index=False)])
            self.conn.execute("UPDATE pmus_matches SET scored_ts = ? WHERE cid = ?", (now, cid))
        e = pmus_quick.exits(q, m[0], s) if len(s) else pd.DataFrame(columns=pmus_quick.EXIT_COLS[1:])
        self._replace("pmus_exits", pmus_quick.EXIT_COLS, e.assign(cid=cid), " WHERE cid = ?", (cid,))
        return len(s)

    def due_for_scoring(self, now: float, every_s: float = 300.0, limit: int = 4) -> list[str]:
        """Matches with quotes newer than their last scoring (at most every 5 min each), or never scored."""
        return [r[0] for r in self.conn.execute(
            "SELECT cid FROM pmus_matches m WHERE (m.scored_ts IS NULL OR (m.scored_ts < ? AND (SELECT MAX(ts) FROM pmus_quotes q "
            "WHERE q.cid = m.cid) > m.scored_ts)) AND EXISTS (SELECT 1 FROM pmus_quotes q WHERE q.cid = m.cid) "
            "ORDER BY COALESCE(m.scored_ts, 0) LIMIT ?", (now - every_s, limit))]

    def awaiting_result(self, now: float, limit: int = 10) -> list[str]:
        """Matches quiet for 10 minutes or 4h past their start, with no result yet. The ones asked about longest ago come first, so cancelled
        matches that never get a result can't hold up the rest (they did until Dec 28 2026, once ten of them were waiting)."""
        rows = [r[0] for r in self.conn.execute(
            "SELECT m.cid FROM pmus_matches m WHERE m.result IS NULL AND m.start_ts < ? AND (EXISTS (SELECT 1 FROM pmus_quotes q WHERE q.cid = m.cid) "
            "OR EXISTS (SELECT 1 FROM pmus_pre_quotes q WHERE q.cid = m.cid)) "
            "AND ((SELECT MAX(ts) FROM pmus_quotes q WHERE q.cid = m.cid AND q.live = 1) < ? OR m.start_ts < ?) "
            "AND m.start_ts > ? ORDER BY m.start_ts", (now - 1800, now - 600, now - 4 * 3600, now - 7 * 86400))]
        out = sorted(rows, key=lambda c: self._asked.get(c, 0.0))[:limit]          # a stable sort: oldest match first among equals
        self._asked = {c: self._asked[c] for c in rows if c in self._asked} | dict.fromkeys(out, now)
        return out


def top_quotes(event: dict[str, Any]) -> tuple[str, float | None, float | None] | None:
    """(market slug, best bid, best ask) of the match-winner market's long side in one event-list entry."""
    m = next((m for m in event.get("markets") or [] if m.get("sportsMarketType") in MATCH_WINNER_TYPES), None)
    if m is None:
        return None
    px = [float(v["value"]) if (v := m.get(k)) and v.get("value") not in (None, "") else None for k in ("bestBidQuote", "bestAskQuote")]
    return m["slug"], px[0] if px[0] and px[0] > 0 else None, px[1] if px[1] and px[1] > 0 else None


def outcome0_book(q0: PolyQuote | None, q1: PolyQuote | None) -> tuple[float | None, float | None]:
    """Global outcome 0's bid and ask; a missing side comes from outcome 1's book (bid0 = 1 - ask1)."""
    bid, ask = (q0.bid, q0.ask) if q0 else (None, None)
    if q1:
        bid = 1 - q1.ask if bid is None and q1.ask is not None else bid
        ask = 1 - q1.bid if ask is None and q1.bid is not None else ask
    return bid, ask


def gamma_result(market: dict[str, Any]) -> int | None:
    """Winning outcome of a closed Gamma market, -1 if voided, None while open."""
    if not market.get("closed"):
        return None
    try:
        p = [float(x) for x in json.loads(market["outcomePrices"])]
    except (KeyError, TypeError, ValueError):
        return None
    return 0 if p == [1.0, 0.0] else 1 if p == [0.0, 1.0] else -1 if p == [0.5, 0.5] else None


class PmusLogger:
    def __init__(self, db: PmusDB, poly: PolymarketClient, clob: ClobBooks, session: requests.Session | None = None,
                 poll_s: float = 1.5, refresh_s: float = 300.0, size_s: float = 30.0, ahead_s: float = 900.0, in_play_s: float = 4 * 3600.0,
                 pre_ahead_s: float = 48 * 3600.0, pre_poll_s: float = 15.0,
                 wall: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep, resolver: EventResolver | None = None,
                 on_poll: Callable[[list[tuple], dict[str, dict]], None] | None = None):
        self.db, self.poly, self.clob, self.session = db, poly, clob, session or requests.Session()
        self.poll_s, self.refresh_s, self.size_s, self.ahead_s, self.in_play_s = poll_s, refresh_s, size_s, ahead_s, in_play_s
        self.pre_ahead_s, self.pre_poll_s = pre_ahead_s, pre_poll_s     # pre-match log: link this far ahead, poll this often
        self._pre_polled, self.pre_rows = -1e18, 0
        self._pre_sized: dict[str, float] = {}
        self.wall, self.sleep, self.resolver = wall, sleep, resolver or EventResolver()
        self.on_poll = on_poll                # pmus_trader.py's decision hook: (this poll's rows, links); no order code here
        self.links: dict[str, dict] = {}      # US market slug -> match
        self.polls = self.errors = self.limited = 0
        self.page, self.live = 20, 0
        self.pause_until = self._refreshed = self._sized = self._kept = -1e18
        self._size_i = 0
        self._gap_sized: dict[str, float] = {}     # match -> when its book was last read for a gap
        self._sale_reads: list[tuple[float, str]] = []   # (when, match): a book read for the quick-sell account's sale

    def _get(self, path: str, **params: Any) -> Any:
        r = self.session.get(POLY_US_BASE + path, params=params, timeout=8)
        if r.status_code == 429:
            self.limited += 1
            try:
                wait = float(r.headers.get("Retry-After") or 10)
            except ValueError:
                wait = 10.0
            self.pause_until = self.wall() + min(max(wait, 2.0), 60.0)
        r.raise_for_status()
        return r.json()

    def refresh(self) -> None:
        """Link in-window global matches to Polymarket US match-winner markets (same matcher and safety rules as the bot)."""
        self._refreshed = self.wall()
        now = datetime.fromtimestamp(self.wall(), timezone.utc)
        others = [g for g in GAMES if g not in DARTS_GAMES]
        # Linked up to pre_ahead_s ahead for the pre-match log; the in-play log still writes a row only once a match is
        # live on US or past its global start (poll's `wanted`), so linking earlier changes nothing there.
        matches = self.poly.upcoming(others, now, max(self.ahead_s, self.pre_ahead_s), self.in_play_s)
        # Global lists darts hours later than Polymarket US does, so look further ahead for them (rows are still only
        # logged once US shows the match live or past its start).
        matches += self.poly.upcoming(list(DARTS_GAMES), now, self.ahead_s + DARTS_EXTRA_AHEAD_S, self.in_play_s)
        events, us_start = [], {}
        us = self._get("/v2/sports/esports/events", limit=100).get("events") or []
        us += self._try(lambda: self._get("/v2/sports/darts/events", limit=100).get("events") or [], "darts events") or []
        for e in us:
            game = str(e.get("slug") or "").split("-")[0]
            ke = parse_us_event(e, game) if game in GAMES else None
            if ke is not None:
                events.append(ke)
                if ke.start_time:
                    for o in ke.outcomes:
                        us_start[o.ticker.split(":")[1]] = ke.start_time.timestamp()
        by = {m.condition_id: m for m in matches}
        res = self.resolver.resolve([SharpEvent(m.condition_id, m.outcomes, m.start_time, m.league, m.game) for m in matches], events)
        links = {}
        for em in res.matches:
            m = by[em.sharp_event_id]
            t0 = next(k.ticker for k in em.kalshi_markets() if k.outcome_index == 0)   # PMUS:<slug>:<side>
            slug, side = t0.split(":", 1)[1].rsplit(":", 1)
            links[slug] = {"cid": m.condition_id, "slug": slug, "game": m.game, "title": m.title, "name0": m.outcomes[0], "name1": m.outcomes[1],
                           "side0": int(side), "start_ts": m.start_time.timestamp() if m.start_time else None, "tokens": m.token_ids,
                           "us_start_ts": us_start.get(slug)}
            self.db.upsert_match({k: v for k, v in links[slug].items() if k not in ("tokens", "us_start_ts")})
        self.links = links
        log.info("linked %d of %d global matches to Polymarket US (%d US markets)", len(links), len(matches), len(events))

    def poll(self) -> int:
        """One row per linked match on the board: both venues' best prices, seconds apart at most."""
        events = self._get("/v2/sports/esports/events", limit=self.page).get("events") or []
        if self._darts_due():                              # a second call only while a darts match is near or on
            events += self._try(lambda: self._get("/v2/sports/darts/events", limit=50).get("events") or [], "darts events") or []
        ts = self.wall()
        self.polls += 1
        on_air = [bool(e.get("live")) and not e.get("ended") for e in events]
        if events and on_air[-1] and self.page < 100:     # live matches come first: the page must reach past the last one
            self.page = min(100, self.page * 2)
        seen = {}
        for e, live in zip(events, on_air):
            tq = top_quotes(e)
            if tq and tq[0] in self.links:
                seen[tq[0]] = (live, tq[1], tq[2])
        self.live = sum(v[0] for v in seen.values())
        wanted = {s: v for s, v in seen.items() if v[0] or (self.links[s]["start_ts"] or 0) <= ts}
        if not wanted:
            return 0
        books = self.clob.books([t for s in wanted for t in self.links[s]["tokens"]])
        g_ts, rows = self.wall(), []
        for s, (live, b, a) in wanted.items():
            m = self.links[s]
            gb, ga = outcome0_book(*(books.get(t) for t in m["tokens"]))
            rows.append((ts, g_ts, m["cid"], int(live), b, a, gb, ga))
        self.db.add_quotes(rows)
        self.gap_size(rows, {m["cid"]: s for s, m in self.links.items()})
        if self.on_poll is not None:
            self._try(lambda: self.on_poll(rows, self.links), "trader hook")
        return len(rows)

    def poll_pre(self) -> int:
        """Pre-match log: one row per linked esports match that US quotes and that hasn't started (not live on US, before
        the global start), into pmus_pre_quotes. Every pre_poll_s; one US list call and one CLOB call. A pre-match gap
        (the frozen rule's gap and price band, evaluated as if live) reads that match's book into pmus_pre_sizes, each
        match at most every 10 min, at least 3s after any other book read."""
        self._pre_polled = ts = self.wall()
        events = self._get("/v2/sports/esports/events", limit=100).get("events") or []
        seen = {}
        for e in events:
            tq = top_quotes(e)
            m = self.links.get(tq[0]) if tq else None
            if m is None or e.get("live") or e.get("ended") or m["start_ts"] is None or m["start_ts"] <= ts:
                continue
            seen[tq[0]] = (tq[1], tq[2])
        if not seen:
            self.pre_rows = 0
            return 0
        books = self.clob.books([t for s in seen for t in self.links[s]["tokens"]])
        g_ts, rows = self.wall(), []
        for s, (b, a) in seen.items():
            m = self.links[s]
            gb, ga = outcome0_book(*(books.get(t) for t in m["tokens"]))
            rows.append((ts, g_ts, m["cid"], b, a, gb, ga))
        self.db.add_pre_quotes(rows)
        self.pre_rows = len(rows)
        now = self.wall()
        for s, (b, a) in seen.items():
            m = self.links[s]
            r = next(r for r in rows if r[2] == m["cid"])
            if None in r[3:] or now - self._pre_sized.get(m["cid"], -1e18) < 600 or now - self._sized < 3:
                continue
            x = pd.DataFrame([dict(ts=ts, live=1, us_bid=r[3], us_ask=r[4], g_bid=r[5], g_ask=r[6])])
            if len(pmus_score.match_signals(x, m["side0"], None, 0.0)):
                self._pre_sized[m["cid"]] = self._sized = now
                self._try(lambda: self.read_book(s, "pmus_pre_sizes"), "pre-match size")
                break
        return len(rows)

    def _darts_due(self) -> bool:
        now = self.wall()
        # The venues' listed start times differ by hours for darts (US 09:40, global 13:10 for one match), so use the earlier.
        first = lambda m: min(t for t in (m["start_ts"], m.get("us_start_ts"), float("inf")) if t is not None)
        return any(m["game"] in DARTS_GAMES and first(m) <= now + 300 for m in self.links.values())

    def gap_size(self, rows: list[tuple], slugs: dict[str, str]) -> None:
        """A gap just appeared: read that match's book once for the size on offer (each match at most every 60s, one
        read per poll, at least 3s after any other book read: the endpoint is rate-limited)."""
        now = self.wall()
        due = next((r for r in self._sale_reads if r[0] <= now), None)
        if due is not None and now - self._sized >= 3:
            self._sale_reads.remove(due)
            if due[1] in slugs and now - due[0] < 30:
                self._sized = now
                self._try(lambda: self.read_book(slugs[due[1]]), "sale size")
                return
        for ts, _, cid, live, b, a, gb, ga in rows:
            if not live or None in (b, a, gb, ga) or now - self._gap_sized.get(cid, -1e18) < 60:
                continue
            side0 = next(m["side0"] for m in self.links.values() if m["cid"] == cid)
            x = pd.DataFrame([dict(ts=ts, live=1, us_bid=b, us_ask=a, g_bid=gb, g_ask=ga)])
            if len(pmus_score.match_signals(x, side0, None, 0.0)):
                if now - self._sized < 3:
                    return
                self._gap_sized[cid] = self._sized = now
                self._sale_reads.append((now + pmus_quick.HOLD_S, cid))
                self._try(lambda: self.read_book(slugs[cid]), "gap size")
                return

    def sample_size(self) -> None:
        """Order sizes from one (cached, rate-limited) book. Kept with the book's own timestamp."""
        self._sized = self.wall()
        now = self.wall()
        slugs = sorted(s for s, m in self.links.items() if (m["start_ts"] or 0) <= now + self.ahead_s)   # as before pre-match linking
        if not slugs or not self.live:
            return
        self._size_i += 1
        self.read_book(slugs[(self._size_i - 1) % len(slugs)])

    def read_book(self, s: str, table: str = "pmus_sizes") -> None:
        d = self._get(f"/v1/markets/{s}/book")
        d = d.get("marketData") or d
        lv = lambda rows: [(float(r["px"]["value"]), float(r["qty"])) for r in rows or []]
        bids, asks = sorted(lv(d.get("bids")), reverse=True), sorted(lv(d.get("offers")))
        near = lambda rows: sum(q for p, q in rows if abs(p - rows[0][0]) <= 0.02 + 1e-9) if rows else None
        self.db.add_size((self.wall(), self.links[s]["cid"], d.get("transactTime"), *(bids[0] if bids else (None, None)),
                          *(asks[0] if asks else (None, None)), near(bids), near(asks)), table)

    def housekeeping(self) -> None:
        now = self.wall()
        self._kept = now
        changed = 0
        for cid in self.db.awaiting_result(now):
            page = self.poly._get(f"{GAMMA_BASE}/markets", _retries=1, condition_ids=cid, closed="true")
            r = gamma_result(page[0]) if page else None
            if r is not None:
                self.db.set_result(cid, r, now)
                changed += 1
        for cid in self.db.due_for_scoring(now):
            self.db.score(cid, now)
            changed += 1
        pre = self.db.score_pre(now)
        if changed or pre:
            self.db.rebuild_pre_paper()
        if changed:
            self.db.rebuild_paper()
            self.db.rebuild_quick()
            self.db.rebuild_cut()
        self.status()

    def status(self, note: str = "") -> None:
        self.db.set_status(updated_ts=self.wall(), linked=len(self.links), live=self.live, polls=self.polls, errors=self.errors,
                           limited=self.limited, note=note)

    def _try(self, fn: Callable[[], Any], what: str) -> Any:
        try:
            return fn()
        except Exception as exc:  # a bad response must not stop the log
            self.errors += 1
            if self.errors <= 5 or self.errors % 100 == 0:
                log.warning("%s failed (%d so far): %s", what, self.errors, str(exc)[:200])
            return None

    def run(self, seconds: float) -> None:
        end = self.wall() + seconds
        beat = -1e18
        self.status("starting")
        while self.wall() < end:
            t = self.wall()
            if t >= self.pause_until:
                if t - self._refreshed >= self.refresh_s:
                    self._refreshed = t
                    self._try(self.refresh, "refresh")
                if self.links:
                    self._try(self.poll, "poll")
                if self.links and t - self._pre_polled >= self.pre_poll_s and t >= self.pause_until:
                    self._pre_polled = t
                    self._try(self.poll_pre, "pre-match poll")
                if t - self._sized >= self.size_s:
                    self._sized = t
                    self._try(self.sample_size, "size sample")
            if t - self._kept >= 60:
                self._kept = t
                self._try(self.housekeeping, "housekeeping")
            if t - beat >= 10:
                beat = t
                self._try(self.status, "status")
            self.sleep(max(0.05, (self.poll_s if self.links else 5.0) - (self.wall() - t)))


def report(db: PmusDB, now: float) -> str:
    st, s = db.status(), db.signals()
    if st is None:
        return "The logger hasn't run on this database."
    v = pmus_score.verdict(s, st["started_ts"], now)
    p, r = v["stats"], pmus_score.pooled(s, "result_ret")
    out = [f"Polymarket US logger: day {v['days']:.1f}, {v['matches']} matches with a fill, verdict: {v['verdict']}",
           f"signals {len(s)}, still there 1s+ later {s['filled'].mean():.0%}" if len(s) else "no signals yet"]
    if p["matches"]:
        out.append(f"value left 60s after a fill: {p['mean']:+.2%} +/- {p['se']:.2%} (t {p['t']:.2f}) on {p['buys']} buys; halves {pmus_score.halves(s)[0]:+.2%} / {pmus_score.halves(s)[1]:+.2%}")
    if r["matches"]:
        out.append(f"held to the result: {r['mean']:+.2%} +/- {r['se']:.2%} on {r['matches']} matches (not part of the rule)")
    t = db.paper()
    v = pmus_paper.verdict(t, st["started_ts"], now)
    q = pmus_paper.stats(t)
    out.append(f"paper account: {len(t)} trades, ${t['cost'].sum():,.2f} bought, ${t.loc[t['status'] == 'open', 'cost'].sum():,.2f} open, settled P&L "
               f"${q['pnl']:+,.2f} on {q['matches']} matches" + (f" (ROI {q['roi']:+.1%} +/- {q['se']:.1%})" if q["matches"] > 1 else "") + f", verdict: {v['verdict']}")
    t1 = db.paper(one_side=True)
    v1, q1 = pmus_paper.verdict(t1, st["started_ts"], now), pmus_paper.stats(t1)
    out.append(f"paper, one side per match (the tradable version; not the verdict of record): {len(t1)} trades, ${t1['cost'].sum():,.2f} bought, "
               f"settled P&L ${q1['pnl']:+,.2f} on {q1['matches']} matches" + (f" (ROI {q1['roi']:+.1%} +/- {q1['se']:.1%})" if q1["matches"] > 1 else "")
               + f", same rule: {v1['verdict']}")
    if db.quick_start() is not None:
        t = db.quick()
        v, q = pmus_quick.verdict(t, db.quick_start(), now), pmus_quick.stats(t)
        out.append(f"quick-sell account (3 min): {len(t)} trades, {(t['status'] == 'sold').sum()} sold, {(t['status'] == 'held').sum()} held to the result, "
                   f"{(t['status'] == 'open').sum()} open, P&L ${q['pnl']:+,.2f} on {q['matches']} matches" +
                   (f" (ROI {q['roi']:+.1%} +/- {q['se']:.1%})" if q["matches"] > 1 else "") + f", verdict: {v['verdict']}")
    if db.cut_start() is not None:
        t = db.cut()
        v, q = pmus_cut.verdict(t, db.cut_start(), now), pmus_cut.stats(t)
        out.append(f"cut-losers account: {len(t)} trades, {(t['status'] == 'sold').sum()} cut, {(t['status'] == 'held').sum()} held to the result, "
                   f"{(t['status'] == 'open').sum()} open, P&L ${q['pnl']:+,.2f} on {q['matches']} matches" +
                   (f" (ROI {q['roi']:+.1%} +/- {q['se']:.1%})" if q["matches"] > 1 else "") + f", verdict: {v['verdict']}")
    xa = db.signals(extra=True)
    for label, games in (("minor esports", tuple(sorted(MINOR_ESPORTS_SERIES))), ("darts", DARTS_GAMES)):
        x = xa[xa["game"].isin(games)] if len(xa) else xa
        if len(x):
            p, r = pmus_score.pooled(x, "left60"), pmus_score.pooled(x, "result_ret")
            out.append(f"{label} ({'/'.join(games)}; in no verdict): {len(x)} signals on {x['cid'].nunique()} matches"
                       + (f", value left 60s {p['mean']:+.2%} +/- {p['se']:.2%} on {p['matches']} matches" if p["matches"] else "")
                       + (f", held to the result {r['mean']:+.2%} +/- {r['se']:.2%} on {r['matches']} matches" if r["matches"] else ""))
        else:
            out.append(f"{label} ({'/'.join(games)}; in no verdict): no signals yet")
    n, m, t0 = db.conn.execute("SELECT COUNT(*), COUNT(DISTINCT cid), MIN(ts) FROM pmus_pre_quotes").fetchone()
    k = db.conn.execute("SELECT COUNT(*) FROM pmus_pre_sizes").fetchone()[0]
    out.append(f"pre-match log (since {datetime.fromtimestamp(t0, timezone.utc):%b %d %H:%M} UTC; rule in pmus_pre_paper.py): "
               f"{n:,} rows on {m} matches, {k} book reads" if n else "pre-match log: no rows yet")
    if n:
        t = db.pre_paper()
        v, q = pmus_pre_paper.verdict(t, db.pre_start(), now), pmus_pre_paper.stats(t)
        out.append(f"pre-match paper account: {len(t)} trades, ${t['cost'].sum():,.2f} bought, settled P&L ${q['pnl']:+,.2f} on {q['matches']} matches"
                   + (f" (ROI {q['roi']:+.1%} +/- {q['se']:.1%})" if q["matches"] > 1 else "") + f", verdict: {v['verdict']}"
                   + (f" (next look at {v['next_look']} settled matches)" if v["verdict"] == "collecting" and v["next_look"] else ""))
        t1 = db.pre_paper(live_sized=True)
        q1 = pmus_pre_paper.stats(t1)
        out.append(f"pre-match, sized like the live trader (1% of ${pmus_pre_paper.LIVE_BANKROLL:.0f} per match; not a verdict): {len(t1)} trades, "
                   f"${t1['cost'].sum():,.2f} bought, settled P&L ${q1['pnl']:+,.2f} on {q1['matches']} matches"
                   + (f" (ROI {q1['roi']:+.1%} +/- {q1['se']:.1%})" if q1["matches"] > 1 else "")
                   + f", max drawdown {pmus_pre_paper.max_drawdown(t1):.1%}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="pmus.db")
    p.add_argument("--seconds", type=float, default=3600)
    p.add_argument("--poll", type=float, default=1.5)
    p.add_argument("--report", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    with PmusDB(args.db) as db:
        if args.report:
            print(report(db, time.time()))
            return 0
        db.quick_start(time.time())                  # each is set once, on the first run of the version that added it
        db.cut_start(time.time())
        lg = PmusLogger(db, PolymarketClient(), ClobBooks(), poll_s=max(1.0, args.poll))

        def stop(*_: Any) -> None:
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, stop)   # systemd stop
        try:
            lg.run(args.seconds)
        except KeyboardInterrupt:
            pass
        lg.status("stopped")
        print(report(db, time.time()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
