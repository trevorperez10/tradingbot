"""SQLite log of paper trades: one row per simulated fill, updated on settlement."""

from __future__ import annotations

import json
import math
import sqlite3
import time
import uuid
from datetime import datetime
from typing import Literal, Sequence

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_trades (
    trade_id         TEXT PRIMARY KEY,
    run_id           TEXT NOT NULL,
    signal_ts        TEXT NOT NULL,   -- when the edge was seen (ISO 8601, UTC)
    fill_ts          TEXT NOT NULL,   -- after the simulated latency
    latency_s        REAL NOT NULL,
    ticker           TEXT NOT NULL,
    event_id         TEXT NOT NULL,
    outcome_index    INTEGER NOT NULL,
    outcome_name     TEXT NOT NULL,
    sport            TEXT NOT NULL,
    sharp_book       TEXT NOT NULL,
    sharp_source     TEXT,            -- pinnacle | fallback | mock (NULL on older rows)
    sharp_odds       REAL NOT NULL,   -- decimal odds of this outcome at the sharp book
    fair_prob        REAL NOT NULL,   -- devigged probability at signal time
    signal_ask       REAL NOT NULL,   -- Kalshi best ask before latency
    fill_price       REAL NOT NULL,   -- average fill price after latency
    depth_contracts  INTEGER NOT NULL,-- ask depth seen after latency
    depth_dollars    REAL NOT NULL,
    contracts        INTEGER NOT NULL,
    stake            REAL NOT NULL,   -- contract cost excluding fees
    fee              REAL NOT NULL,
    total_cost       REAL NOT NULL,
    edge             REAL NOT NULL,   -- fee-inclusive expected return at fill
    size_reason      TEXT NOT NULL,   -- what bound the size (kelly / max_stake / depth)
    status           TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'settled')),
    won              INTEGER,         -- 1 / 0 once settled
    payout           REAL,
    pnl              REAL,
    settled_ts       TEXT
);
CREATE INDEX IF NOT EXISTS idx_paper_trades_status ON paper_trades (status);
CREATE INDEX IF NOT EXISTS idx_paper_trades_run ON paper_trades (run_id);

CREATE TABLE IF NOT EXISTS runs (
    run_id       TEXT PRIMARY KEY,
    seed         INTEGER,          -- NULL for live / unseeded runs
    started_ts   TEXT NOT NULL,
    duration_s   REAL NOT NULL,
    simulated    INTEGER NOT NULL, -- 1 = SimClock, 0 = wall clock
    bankroll     REAL NOT NULL,
    signals      INTEGER NOT NULL,
    fills        INTEGER NOT NULL,
    skips_json   TEXT NOT NULL,    -- {reason: count}
    config_json  TEXT NOT NULL
);

-- Matcher coverage diagnostics: one scan = one pass of Kalshi events vs sharp markets.
CREATE TABLE IF NOT EXISTS match_scans (
    scan_id        TEXT PRIMARY KEY,
    scanned_ts     TEXT NOT NULL,
    sharp_source   TEXT NOT NULL,
    kalshi_events  INTEGER NOT NULL,
    sharp_events   INTEGER NOT NULL,
    matched        INTEGER NOT NULL,
    threshold      REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS match_results (
    scan_id        TEXT NOT NULL REFERENCES match_scans (scan_id),
    side           TEXT NOT NULL CHECK (side IN ('kalshi', 'sharp')),  -- whose event this row is about
    event_key      TEXT NOT NULL,   -- Kalshi event ticker or sharp event id
    title          TEXT NOT NULL,
    game           TEXT,
    start_ts       TEXT,
    status         TEXT NOT NULL CHECK (status IN ('matched', 'unmatched')),
    reason         TEXT,            -- matched | no_sharp_line | below_threshold | ambiguous | ...
    score          REAL,
    counterpart    TEXT             -- the linked (or best candidate) event on the other side
);
CREATE INDEX IF NOT EXISTS idx_match_results_scan ON match_results (scan_id);

-- Latest Kalshi vs book comparison for each linked market (one row per ticker, overwritten).
CREATE TABLE IF NOT EXISTS market_quotes (
    ticker               TEXT PRIMARY KEY,
    run_id               TEXT NOT NULL,
    updated_ts           TEXT NOT NULL,
    match_title          TEXT NOT NULL,
    side                 TEXT NOT NULL,
    start_ts             TEXT,
    sharp_source         TEXT,            -- pinnacle | fallback | NULL when no book prices it yet
    sharp_book           TEXT,
    book_lines           TEXT,            -- each book's decimal odds for this side
    fair_prob            REAL,
    kalshi_bid           REAL,
    kalshi_ask           REAL,
    ask_depth_dollars    REAL,
    edge                 REAL,            -- fee-inclusive, at the best ask
    min_edge             REAL
);

-- Every Kalshi-vs-Polymarket comparison in a lagtrader.py session (traded or not), for grading the whole
-- opportunity set rather than only the fills.
CREATE TABLE IF NOT EXISTS lag_quotes (
    run_id        TEXT NOT NULL,
    ts            REAL NOT NULL,     -- epoch seconds
    ticker        TEXT NOT NULL,
    event_id      TEXT NOT NULL,
    outcome_index INTEGER NOT NULL,
    in_play       INTEGER NOT NULL,
    fair_prob     REAL NOT NULL,     -- Polymarket mid for this side
    poly_spread   REAL,
    poly_age_s    REAL,              -- seconds since Polymarket's book timestamp
    kalshi_ask    REAL,
    ask_size      INTEGER,           -- contracts at the best ask
    kalshi_bid    REAL,
    edge          REAL,              -- fee-inclusive, at the best ask, against the Polymarket mid
    match_title   TEXT,
    side          TEXT,
    start_ts      REAL,              -- scheduled start (Polymarket), epoch seconds
    poly_bid      REAL,              -- this side's own Polymarket book
    poly_ask      REAL,
    poly_last     REAL,              -- last trade price on this side's token
    ask_size_2c   INTEGER,           -- Kalshi contracts at or within 2c of the best ask
    bid_size      INTEGER            -- Kalshi contracts at the best bid
);
CREATE INDEX IF NOT EXISTS idx_lag_quotes_run ON lag_quotes (run_id, ticker, ts);
CREATE INDEX IF NOT EXISTS idx_lag_quotes_ts ON lag_quotes (ts);
CREATE INDEX IF NOT EXISTS idx_lag_quotes_ticker ON lag_quotes (ticker, ts);

-- Shadow mode (shadow.py): the orders a live bot would have sent, never sent. One row per paper signal.
CREATE TABLE IF NOT EXISTS demo_orders (
    demo_id          TEXT PRIMARY KEY,
    shadow_order_id  TEXT,              -- the shadow_orders decision this order came from
    run_id           TEXT NOT NULL,
    created_ts       REAL NOT NULL,
    ticker           TEXT NOT NULL,
    client_order_id  TEXT,
    price            REAL,
    count            REAL,
    status           TEXT NOT NULL CHECK (status IN ('accepted', 'error', 'stopped')),
    http_status      INTEGER,
    order_id         TEXT,              -- the demo exchange's id
    fill_count       REAL,
    remaining_count  REAL,
    avg_fill_price   REAL,
    avg_fee          REAL,
    latency_ms       REAL,
    error            TEXT,
    request          TEXT,              -- the Create Order (V2) body sent
    response         TEXT
);
CREATE INDEX IF NOT EXISTS idx_demo_orders_ts ON demo_orders (created_ts);

-- Real-money orders (executor.LiveExecutor, the tiny live stage). Same shape as demo_orders, plus what the loss
-- stops and caps need: the match, the real cost, and settlement.
CREATE TABLE IF NOT EXISTS live_orders (
    live_id          TEXT PRIMARY KEY,
    shadow_order_id  TEXT,
    run_id           TEXT NOT NULL,
    created_ts       REAL NOT NULL,
    ticker           TEXT NOT NULL,
    event_id         TEXT,
    client_order_id  TEXT,
    price            REAL,
    count            REAL,
    status           TEXT NOT NULL CHECK (status IN ('accepted', 'error', 'stopped')),
    http_status      INTEGER,
    order_id         TEXT,
    fill_count       REAL,
    remaining_count  REAL,
    avg_fill_price   REAL,
    avg_fee          REAL,
    fee              REAL,
    cost             REAL,              -- dollars paid, fees included (0 when nothing filled)
    latency_ms       REAL,
    error            TEXT,
    request          TEXT,
    response         TEXT,
    result           TEXT,
    pnl              REAL,
    settled_ts       REAL
);
CREATE INDEX IF NOT EXISTS idx_live_orders_ts ON live_orders (created_ts);

CREATE TABLE IF NOT EXISTS shadow_orders (
    order_id        TEXT PRIMARY KEY,
    run_id          TEXT NOT NULL,
    created_ts      REAL NOT NULL,      -- epoch seconds, when the order would have reached Kalshi
    ticker          TEXT NOT NULL,
    event_id        TEXT NOT NULL,
    outcome_index   INTEGER NOT NULL,
    side_name       TEXT,
    fair            REAL,
    signal_ask      REAL,
    status          TEXT NOT NULL CHECK (status IN ('would_send', 'blocked')),
    block_reason    TEXT,
    limit_price     REAL,
    intended_count  INTEGER,
    edge            REAL,
    payload         TEXT,               -- the Create Order (V2) JSON body
    filled_count    INTEGER,            -- simulated IOC fill against the book at that moment
    avg_price       REAL,
    fee             REAL,
    cost            REAL,
    result          TEXT,
    pnl             REAL,
    settled_ts      REAL
);
CREATE INDEX IF NOT EXISTS idx_shadow_orders_open ON shadow_orders (status, settled_ts);

-- Kalshi market results, cached so replays don't refetch settled markets ("yes" / "no"; "" while open).
CREATE TABLE IF NOT EXISTS market_results (
    ticker      TEXT PRIMARY KEY,
    result      TEXT,
    fetched_ts  REAL NOT NULL
);

-- Latest state of each live sharp feed (one row per source, overwritten by the live loop).
CREATE TABLE IF NOT EXISTS feed_status (
    source           TEXT PRIMARY KEY,
    updated_ts       TEXT NOT NULL,
    run_id           TEXT,
    halted           INTEGER NOT NULL,
    halt_reason      TEXT,
    fetches          INTEGER NOT NULL,
    errors           INTEGER NOT NULL,
    last_fetch_at    TEXT,
    cache_age_s      REAL,
    next_fetch_in_s  REAL,
    quota_remaining  INTEGER,
    cached_markets   INTEGER NOT NULL,
    linked_markets   INTEGER,
    target_fixtures  INTEGER,
    last_error       TEXT
);
-- Polymarket esports history for copy-trader discovery (copytrader.py).
CREATE TABLE IF NOT EXISTS poly_matches (
    condition_id     TEXT PRIMARY KEY,  -- the match-winner market
    event_id         TEXT NOT NULL,
    slug             TEXT NOT NULL,
    title            TEXT NOT NULL,
    game             TEXT NOT NULL,
    league           TEXT,
    outcome0         TEXT NOT NULL,
    outcome1         TEXT NOT NULL,
    token0           TEXT NOT NULL,
    token1           TEXT NOT NULL,
    start_ts         INTEGER,           -- scheduled start, epoch seconds
    closed           INTEGER NOT NULL,
    winner           INTEGER,           -- 0 / 1, NULL while open or voided
    volume           REAL NOT NULL,
    trades_complete  INTEGER NOT NULL DEFAULT 0,  -- 1 once every fill of a closed market is stored
    updated_ts       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS poly_trades (
    trade_key      TEXT PRIMARY KEY,
    wallet         TEXT NOT NULL,
    condition_id   TEXT NOT NULL,
    token_id       TEXT NOT NULL,
    outcome_index  INTEGER NOT NULL,
    side           TEXT NOT NULL,     -- BUY | SELL from this wallet's side
    price          REAL NOT NULL,
    size           REAL NOT NULL,     -- shares
    ts             INTEGER NOT NULL,  -- epoch seconds
    name           TEXT
);
CREATE INDEX IF NOT EXISTS idx_poly_trades_cond ON poly_trades (condition_id, ts);
CREATE INDEX IF NOT EXISTS idx_poly_trades_wallet ON poly_trades (wallet);

-- One row per wallet per scoring pass. copy_edge is set only for qualified wallets.
CREATE TABLE IF NOT EXISTS trader_scores (
    score_id     TEXT NOT NULL,
    scored_ts    TEXT NOT NULL,
    wallet       TEXT NOT NULL,
    name         TEXT,
    qualified    INTEGER NOT NULL,
    copy_edge    REAL,
    reasons      TEXT,
    matches      INTEGER NOT NULL,
    test_matches INTEGER NOT NULL,
    mean_ret     REAL,
    test_ret     REAL,
    stats_json   TEXT NOT NULL,     -- every scoring column
    config_json  TEXT NOT NULL,
    PRIMARY KEY (score_id, wallet)
);

-- Every leader buy the live copy loop saw, whether or not it became a Kalshi paper trade.
CREATE TABLE IF NOT EXISTS copy_signals (
    trade_key      TEXT NOT NULL,
    run_id         TEXT NOT NULL,
    wallet         TEXT NOT NULL,
    condition_id   TEXT NOT NULL,
    match_title    TEXT NOT NULL,
    outcome_index  INTEGER NOT NULL,
    outcome_name   TEXT NOT NULL,
    leader_price   REAL NOT NULL,
    leader_dollars REAL NOT NULL,
    leader_ts      TEXT NOT NULL,
    seen_ts        TEXT NOT NULL,
    lag_s          REAL NOT NULL,     -- seen - leader fill: the real copy delay
    poly_price     REAL,              -- latest Polymarket price of that outcome when seen
    fair_prob      REAL,              -- what the Kalshi side is sized against
    copy_edge      REAL NOT NULL,
    kalshi_ticker  TEXT,              -- NULL when the match has no linked Kalshi market
    polyus_ticker  TEXT,              -- same for the Polymarket US paper leg
    status         TEXT NOT NULL,     -- active | unlinked | conflict
    PRIMARY KEY (run_id, trade_key)
);
"""


class PaperTrade(BaseModel):
    model_config = ConfigDict(frozen=True)

    trade_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    run_id: str
    signal_ts: datetime
    fill_ts: datetime
    latency_s: float
    ticker: str
    event_id: str
    outcome_index: int
    outcome_name: str
    sport: str
    sharp_book: str
    sharp_source: str | None = None
    sharp_odds: float = Field(gt=1.0)
    fair_prob: float = Field(gt=0.0, lt=1.0)
    signal_ask: float
    fill_price: float
    depth_contracts: int = Field(ge=0)
    depth_dollars: float = Field(ge=0.0)
    contracts: int = Field(gt=0)
    stake: float
    fee: float
    total_cost: float
    edge: float
    size_reason: str
    status: Literal["open", "settled"] = "open"


class TradeDB:
    LAG_QUOTE_ADDED = (("match_title", "TEXT"), ("side", "TEXT"), ("start_ts", "REAL"), ("poly_bid", "REAL"),
                       ("poly_ask", "REAL"), ("poly_last", "REAL"), ("ask_size_2c", "INTEGER"), ("bid_size", "INTEGER"))

    def __init__(self, path: str = "paper_trades.db"):
        self.path = path
        # Wait up to 30s for a lock instead of the default 5s (a live bot and the dashboard share lag_trades.db).
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        if path != ":memory:":
            try:   # WAL: readers never block the writer, so a slow dashboard query can't stall the bot. Persistent.
                self.conn.execute("PRAGMA journal_mode=WAL")
            except sqlite3.OperationalError:   # another connection holds it; the next open switches it
                pass
        self.conn.executescript(SCHEMA)
        columns = {r["name"] for r in self.conn.execute("PRAGMA table_info(paper_trades)")}
        if "sharp_source" not in columns:  # databases created before fallback pricing
            with self.conn:
                self.conn.execute("ALTER TABLE paper_trades ADD COLUMN sharp_source TEXT")
        lag_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(lag_quotes)")}
        for col, kind in self.LAG_QUOTE_ADDED:  # databases created before these were logged
            if col not in lag_cols:
                with self.conn:
                    self.conn.execute(f"ALTER TABLE lag_quotes ADD COLUMN {col} {kind}")
        triggers = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        if "lag_sessions_upkeep" not in triggers:
            self.migrate_lag_sessions()
        if "lag_minute_asks_upkeep" not in triggers:
            self.migrate_lag_minute_asks()
        signal_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(copy_signals)")}
        if "polyus_ticker" not in signal_cols:  # databases created before the Polymarket US leg
            with self.conn:
                self.conn.execute("ALTER TABLE copy_signals ADD COLUMN polyus_ticker TEXT")

    def migrate_lag_sessions(self) -> None:
        """One row per lag session (first / last quote time, quote count), kept current by a trigger on every
        lag_quotes insert, so listing sessions doesn't scan millions of quotes (14s+ for 7M rows). Created and
        back-filled in one transaction, so no insert is missed; the trigger also covers older code still writing.
        On a big DB this holds the write lock for a while: deploy.sh runs it before restarting the services."""
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute("CREATE TABLE IF NOT EXISTS lag_sessions (run_id TEXT PRIMARY KEY, start REAL, "
                              "last REAL, quotes INTEGER NOT NULL DEFAULT 0)")
            self.conn.execute(
                "CREATE TRIGGER IF NOT EXISTS lag_sessions_upkeep AFTER INSERT ON lag_quotes BEGIN "
                "INSERT INTO lag_sessions (run_id, start, last, quotes) VALUES (NEW.run_id, NEW.ts, NEW.ts, 1) "
                "ON CONFLICT(run_id) DO UPDATE SET start = MIN(start, excluded.start), "
                "last = MAX(last, excluded.last), quotes = quotes + 1; END")
            self.conn.execute("INSERT OR REPLACE INTO lag_sessions (run_id, start, last, quotes) "
                              "SELECT run_id, MIN(ts), MAX(ts), COUNT(*) FROM lag_quotes GROUP BY run_id")

    MINUTE_ASK_COLS = ("run_id", "ts", "event_id", "fair_prob", "poly_spread", "kalshi_ask", "edge", "match_title",
                       "side")

    def migrate_lag_minute_asks(self) -> None:
        """The every-ask sample (first in-play quote with a Kalshi ask per market per minute), kept by a trigger so
        reading it doesn't scan every quote (5.5s for 1.5M tennis quotes on the server, growing daily)."""
        cols = ", ".join(self.MINUTE_ASK_COLS)
        new = ", ".join(f"NEW.{c}" for c in self.MINUTE_ASK_COLS)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            self.conn.execute(
                "CREATE TABLE IF NOT EXISTS lag_minute_asks (ticker TEXT NOT NULL, minute INTEGER NOT NULL, run_id TEXT, "
                "ts REAL, event_id TEXT, fair_prob REAL, poly_spread REAL, kalshi_ask REAL, edge REAL, match_title TEXT, "
                "side TEXT, PRIMARY KEY (ticker, minute))")
            self.conn.execute(
                "CREATE TRIGGER IF NOT EXISTS lag_minute_asks_upkeep AFTER INSERT ON lag_quotes "
                "WHEN NEW.in_play = 1 AND NEW.kalshi_ask IS NOT NULL BEGIN "
                f"INSERT OR IGNORE INTO lag_minute_asks (ticker, minute, {cols}) "
                f"VALUES (NEW.ticker, CAST(NEW.ts / 60 AS INTEGER), {new}); END")
            self.conn.execute(
                f"INSERT OR IGNORE INTO lag_minute_asks (ticker, minute, {cols}) "
                f"SELECT ticker, CAST(ts / 60 AS INTEGER), {cols} FROM lag_quotes "
                "WHERE in_play = 1 AND kalshi_ask IS NOT NULL ORDER BY rowid")

    def rebuild_lag_sessions(self) -> None:
        """Recount lag_sessions from lag_quotes. Only needed after quotes are edited in place (tests, repairs): the
        trigger tracks inserts."""
        with self.conn:
            self.conn.execute("DELETE FROM lag_sessions")
            self.conn.execute("INSERT INTO lag_sessions (run_id, start, last, quotes) "
                              "SELECT run_id, MIN(ts), MAX(ts), COUNT(*) FROM lag_quotes GROUP BY run_id")

    def insert(self, trade: PaperTrade) -> str:
        row = trade.model_dump()
        for key in ("signal_ts", "fill_ts"):
            row[key] = row[key].isoformat()
        cols = ", ".join(row)
        marks = ", ".join(f":{k}" for k in row)
        with self.conn:
            self.conn.execute(f"INSERT INTO paper_trades ({cols}) VALUES ({marks})", row)
        return trade.trade_id

    def get(self, trade_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM paper_trades WHERE trade_id = ?", (trade_id,)).fetchone()

    def open_trades(self, run_id: str | None = None) -> list[sqlite3.Row]:
        where, params = self._open_filter(run_id)
        return self.conn.execute(f"SELECT * FROM paper_trades WHERE {where} ORDER BY fill_ts", params).fetchall()

    def open_exposure_by_ticker(self, run_id: str | None = None) -> dict[str, float]:
        where, params = self._open_filter(run_id)
        rows = self.conn.execute(
            f"SELECT ticker, SUM(total_cost) AS cost FROM paper_trades WHERE {where} GROUP BY ticker", params
        )
        return {r["ticker"]: r["cost"] for r in rows}

    @staticmethod
    def _open_filter(run_id: str | None) -> tuple[str, tuple]:
        if run_id is None:
            return "status = 'open'", ()
        return "status = 'open' AND run_id = ?", (run_id,)

    def settle(self, trade_id: str, won: bool | None, settled_ts: datetime, payout_per_contract: float | None = None
               ) -> float:
        """Mark an open trade settled; each contract pays $1.00 if it won. A voided (scalar) market passes
        `payout_per_contract` (Kalshi's settlement value) and `won=None`. Returns P&L."""
        row = self.get(trade_id)
        if row is None:
            raise KeyError(trade_id)
        if row["status"] != "open":
            raise ValueError(f"trade {trade_id} is already settled")
        if payout_per_contract is None:
            payout_per_contract = 1.0 if won else 0.0
        payout = float(row["contracts"]) * payout_per_contract
        pnl = round(payout - row["total_cost"], 2)
        with self.conn:
            self.conn.execute(
                "UPDATE paper_trades SET status = 'settled', won = ?, payout = ?, pnl = ?, settled_ts = ? "
                "WHERE trade_id = ? AND status = 'open'",
                (None if won is None else int(won), payout, pnl, settled_ts.isoformat(), trade_id),
            )
        return pnl

    def record_run(
        self, run_id: str, *, seed: int | None, started_ts: datetime, duration_s: float, simulated: bool,
        bankroll: float, signals: int, fills: int, skips: dict[str, int], config: dict,
    ) -> None:
        """Insert or replace one row of run metadata (seed, config, signal/skip counts)."""
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (run_id, seed, started_ts.isoformat(), duration_s, int(simulated), bankroll,
                 signals, fills, json.dumps(dict(skips), sort_keys=True), json.dumps(config, sort_keys=True)),
            )

    def record_scan(self, scan: dict, rows: list[dict]) -> None:
        """Insert one matcher scan (match_scans columns) and its per-event rows (match_results columns)."""
        with self.conn:
            self.conn.execute(
                "INSERT INTO match_scans VALUES (:scan_id, :scanned_ts, :sharp_source, :kalshi_events, "
                ":sharp_events, :matched, :threshold)", scan)
            self.conn.executemany(
                "INSERT INTO match_results VALUES (:scan_id, :side, :event_key, :title, :game, :start_ts, "
                ":status, :reason, :score, :counterpart)", [{"scan_id": scan["scan_id"]} | r for r in rows])

    def upsert_feed_status(self, row: dict) -> None:
        cols = ["source", "updated_ts", "run_id", "halted", "halt_reason", "fetches", "errors", "last_fetch_at",
                "cache_age_s", "next_fetch_in_s", "quota_remaining", "cached_markets", "linked_markets",
                "target_fixtures", "last_error"]
        values = {c: row.get(c) for c in cols}
        with self.conn:
            self.conn.execute(f"INSERT OR REPLACE INTO feed_status ({', '.join(cols)}) "
                              f"VALUES ({', '.join(':' + c for c in cols)})", values)

    def upsert_quote(self, row: dict) -> None:
        cols = ["ticker", "run_id", "updated_ts", "match_title", "side", "start_ts", "sharp_source", "sharp_book",
                "book_lines", "fair_prob", "kalshi_bid", "kalshi_ask", "ask_depth_dollars", "edge", "min_edge"]
        values = {c: row.get(c) for c in cols}
        with self.conn:
            self.conn.execute(f"INSERT OR REPLACE INTO market_quotes ({', '.join(cols)}) "
                              f"VALUES ({', '.join(':' + c for c in cols)})", values)

    LAG_QUOTE_COLS = ("run_id", "ts", "ticker", "event_id", "outcome_index", "in_play", "fair_prob", "poly_spread",
                      "poly_age_s", "kalshi_ask", "ask_size", "kalshi_bid", "edge", "match_title", "side", "start_ts",
                      "poly_bid", "poly_ask", "poly_last", "ask_size_2c", "bid_size")

    def insert_lag_quotes(self, rows: list[dict]) -> None:
        if not rows:
            return
        cols = self.LAG_QUOTE_COLS
        with self.conn:
            self.conn.executemany(f"INSERT INTO lag_quotes ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                                  [{c: r.get(c) for c in cols} for r in rows])

    def upsert_results(self, results: dict[str, str | None], fetched_ts: float) -> None:
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO market_results (ticker, result, fetched_ts) VALUES (?, ?, ?)",
                                  [(t, r, fetched_ts) for t, r in results.items()])

    def results(self) -> dict[str, str | None]:
        return {r["ticker"]: r["result"] for r in self.conn.execute("SELECT ticker, result FROM market_results")}

    SHADOW_COLS = ("order_id", "run_id", "created_ts", "ticker", "event_id", "outcome_index", "side_name", "fair",
                   "signal_ask", "status", "block_reason", "limit_price", "intended_count", "edge", "payload",
                   "filled_count", "avg_price", "fee", "cost", "result", "pnl", "settled_ts")

    DEMO_COLS = ("demo_id", "shadow_order_id", "run_id", "created_ts", "ticker", "client_order_id", "price", "count",
                 "status", "http_status", "order_id", "fill_count", "remaining_count", "avg_fill_price", "avg_fee",
                 "latency_ms", "error", "request", "response")

    def insert_demo_order(self, row: dict) -> None:
        cols = self.DEMO_COLS
        with self.conn:
            self.conn.execute(f"INSERT INTO demo_orders ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                              {c: row.get(c) for c in cols})

    def demo_orders_sent_since(self, ts: float) -> int:
        """Orders actually sent (accepted or failed), not ones the stop file or a cap held back."""
        return self.conn.execute("SELECT COUNT(*) FROM demo_orders WHERE created_ts >= ? AND status != 'stopped'",
                                 (ts,)).fetchone()[0]

    def demo_orders_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM demo_orders ORDER BY created_ts", self.conn)

    LIVE_COLS = ("live_id", "shadow_order_id", "run_id", "created_ts", "ticker", "event_id", "client_order_id", "price",
                 "count", "status", "http_status", "order_id", "fill_count", "remaining_count", "avg_fill_price",
                 "avg_fee", "fee", "cost", "latency_ms", "error", "request", "response", "result", "pnl", "settled_ts")

    def insert_live_order(self, row: dict) -> None:
        cols = self.LIVE_COLS
        with self.conn:
            self.conn.execute(f"INSERT INTO live_orders ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                              {c: row.get(c) for c in cols})

    def live_orders_sent_since(self, ts: float) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM live_orders WHERE created_ts >= ? AND status != 'stopped'",
                                 (ts,)).fetchone()[0]

    def live_orders_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM live_orders ORDER BY created_ts", self.conn)

    def live_unsettled(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT live_id, ticker, fill_count, cost FROM live_orders WHERE status = 'accepted' "
                                 "AND fill_count > 0 AND settled_ts IS NULL").fetchall()

    def live_open_cost(self, since_ts: float) -> tuple[float, dict[str, float]]:
        """Real dollars at risk: unsettled filled orders at cost, plus orders whose fate is unknown (`error`, sent in
        the last `since_ts` window) at their worst case, price x count + 2c a contract. Returns (total, by event)."""
        rows = self.conn.execute(
            "SELECT event_id, cost AS usd FROM live_orders WHERE status = 'accepted' AND fill_count > 0 "
            "AND settled_ts IS NULL UNION ALL SELECT event_id, price * count + 0.02 * count FROM live_orders "
            "WHERE status = 'error' AND created_ts >= ?", (since_ts,)).fetchall()
        by_event: dict[str, float] = {}
        for r in rows:
            by_event[r["event_id"]] = by_event.get(r["event_id"], 0.0) + (r["usd"] or 0.0)
        return sum(by_event.values()), by_event

    def live_settled_count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM live_orders WHERE settled_ts IS NOT NULL").fetchone()[0])

    def live_settled_pnl(self, since_ts: float | None = None) -> float:
        sql, params = "SELECT COALESCE(SUM(pnl), 0) FROM live_orders WHERE settled_ts IS NOT NULL", ()
        if since_ts is not None:
            sql, params = sql + " AND settled_ts >= ?", (since_ts,)
        return float(self.conn.execute(sql, params).fetchone()[0])

    def settle_live_order(self, live_id: str, result: str, pnl: float, settled_ts: float) -> None:
        with self.conn:
            self.conn.execute("UPDATE live_orders SET result = ?, pnl = ?, settled_ts = ? WHERE live_id = ?",
                              (result, pnl, settled_ts, live_id))

    def insert_shadow_order(self, row: dict) -> None:
        cols = self.SHADOW_COLS
        with self.conn:
            self.conn.execute(f"INSERT INTO shadow_orders ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})",
                              {c: row.get(c) for c in cols})

    def shadow_open_positions(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT ticker, event_id, cost FROM shadow_orders WHERE status = 'would_send' "
                                 "AND filled_count > 0 AND settled_ts IS NULL").fetchall()

    def shadow_unsettled(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT order_id, ticker, filled_count, cost FROM shadow_orders WHERE status = "
                                 "'would_send' AND filled_count > 0 AND settled_ts IS NULL").fetchall()

    def shadow_settled_pnl(self, since_ts: float | None = None) -> float:
        sql = "SELECT COALESCE(SUM(pnl), 0) FROM shadow_orders WHERE settled_ts IS NOT NULL"
        params: tuple = ()
        if since_ts is not None:
            sql += " AND settled_ts >= ?"
            params = (since_ts,)
        return float(self.conn.execute(sql, params).fetchone()[0])

    def settle_shadow_order(self, order_id: str, result: str, pnl: float, settled_ts: float) -> None:
        with self.conn:
            self.conn.execute("UPDATE shadow_orders SET result = ?, pnl = ?, settled_ts = ? WHERE order_id = ?",
                              (result, pnl, settled_ts, order_id))

    def shadow_orders_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM shadow_orders ORDER BY created_ts", self.conn)

    def lag_quoted_tickers(self, since_ts: float, quiet_s: float = 0.0, now: float | None = None) -> list[str]:
        """Markets quoted since `since_ts` whose last quote is at least `quiet_s` old (their match is likely over)."""
        cutoff = (time.time() if now is None else now) - quiet_s
        return [r[0] for r in self.conn.execute(
            "SELECT ticker FROM lag_quotes WHERE ts >= ? GROUP BY ticker HAVING MAX(ts) <= ?", (since_ts, cutoff))]

    def lag_minute_asks_df(self, since_ts: float | None = None) -> pd.DataFrame:
        """The first in-play quote with a Kalshi ask per market per minute, with the market's cached result: the
        every-ask sample (quotes repeat every tick, so one a minute). Read from lag_minute_asks (trigger-kept)."""
        where = " WHERE a.ts >= ?" if since_ts is not None else ""
        return pd.read_sql_query(
            "SELECT a.run_id, a.ts, a.ticker, a.event_id, a.fair_prob, a.poly_spread, a.kalshi_ask, a.edge, "
            f"a.match_title, a.side, r.result FROM lag_minute_asks a LEFT JOIN market_results r ON r.ticker = a.ticker"
            f"{where} ORDER BY a.ts", self.conn, params=[since_ts] if since_ts is not None else [])

    def lag_sessions_df(self) -> pd.DataFrame:
        """One row per lagtrader session: first and last quote time, quote count. Cheap next to loading quotes."""
        return pd.read_sql_query("SELECT run_id, start, last, quotes FROM lag_sessions WHERE quotes > 0 ORDER BY start",
                                 self.conn)

    def latest_lag_quotes_df(self, tickers: list[str]) -> pd.DataFrame:
        """The newest logged quote for each of `tickers`, across every session (marks positions from older days)."""
        if not tickers:
            return pd.DataFrame(columns=["ticker", "ts", "fair_prob", "kalshi_bid", "kalshi_ask"])
        # One index lookup per ticker: a GROUP BY over the IN list scanned far more (8.5s for 481 tickers).
        rows = [self.conn.execute("SELECT ticker, ts, fair_prob, kalshi_bid, kalshi_ask FROM lag_quotes "
                                  "WHERE ticker = ? ORDER BY ts DESC LIMIT 1", (t,)).fetchone() for t in tickers]
        return pd.DataFrame([dict(r) for r in rows if r is not None],
                            columns=["ticker", "ts", "fair_prob", "kalshi_bid", "kalshi_ask"])

    def lag_quotes_df(self, run_id: str | None = None, since_ts: float | None = None,
                      columns: Sequence[str] | None = None, after_rowid: int | None = None) -> pd.DataFrame:
        """Logged quotes, optionally one session, only rows at or after `since_ts`, and only `columns`.
        A busy day is ~800k rows, so the dashboard asks for a window and the columns it shows.
        `after_rowid`: only rows inserted after that one (quotes are append-only), returned with a `_rowid`
        column, so a reader can top up what it already holds instead of reloading."""
        where, params = [], []
        if after_rowid is not None:
            where.append("rowid > ?")
            params.append(after_rowid)
        if run_id is not None:
            where.append("run_id = ?")
            params.append(run_id)
        if since_ts is not None:
            where.append("ts >= ?")
            params.append(since_ts)
        cols = ", ".join(columns) if columns else "*"
        if after_rowid is not None:
            cols = "rowid AS _rowid, " + cols
        sql = f"SELECT {cols} FROM lag_quotes" + (f" WHERE {' AND '.join(where)}" if where else "")
        # Chunked: one-shot read_sql_query peaked at 5x the frame's size (1.1 GB for a 211 MB session).
        chunks = list(pd.read_sql_query(sql, self.conn, params=params, chunksize=50_000))
        return pd.concat(chunks, ignore_index=True) if chunks else pd.read_sql_query(sql, self.conn, params=params)

    def quotes_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM market_quotes", self.conn)

    def feed_status_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM feed_status ORDER BY updated_ts DESC", self.conn)

    def scans_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM match_scans ORDER BY scanned_ts DESC", self.conn)

    def match_results_df(self, scan_id: str) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM match_results WHERE scan_id = ?", self.conn, params=(scan_id,))

    def runs_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM runs ORDER BY started_ts", self.conn)

    def trades_df(self, run_id: str | None = None) -> pd.DataFrame:
        query, params = "SELECT * FROM paper_trades", ()
        if run_id is not None:
            query, params = query + " WHERE run_id = ?", (run_id,)
        return pd.read_sql_query(query + " ORDER BY fill_ts", self.conn, params=params)

    # ---- Polymarket copy-trader history -------------------------------------

    def upsert_poly_match(self, m, updated_ts: datetime) -> None:
        """Insert or refresh a PolyMatch. Keeps trades_complete unless the market reopened."""
        row = {"condition_id": m.condition_id, "event_id": m.event_id, "slug": m.slug, "title": m.title,
               "game": m.game, "league": m.league, "outcome0": m.outcomes[0], "outcome1": m.outcomes[1],
               "token0": m.token_ids[0], "token1": m.token_ids[1],
               "start_ts": int(m.start_time.timestamp()) if m.start_time else None, "closed": int(m.closed),
               "winner": m.winner, "volume": m.volume, "updated_ts": updated_ts.isoformat()}
        cols = ", ".join(row)
        with self.conn:
            self.conn.execute(
                f"INSERT INTO poly_matches ({cols}) VALUES ({', '.join(':' + k for k in row)}) "
                "ON CONFLICT (condition_id) DO UPDATE SET "
                + ", ".join(f"{k} = excluded.{k}" for k in row if k != "condition_id")
                + ", trades_complete = CASE WHEN excluded.closed = 1 THEN trades_complete ELSE 0 END", row)

    def insert_poly_trades(self, trades) -> int:
        """Insert PolyTrades, ignoring rows already stored. Returns rows added."""
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                "INSERT OR IGNORE INTO poly_trades VALUES (:trade_key, :wallet, :condition_id, :token_id, "
                ":outcome_index, :side, :price, :size, :ts, :name)", [t.__dict__ for t in trades])
        return self.conn.total_changes - before

    def mark_trades_complete(self, condition_id: str) -> None:
        with self.conn:
            self.conn.execute("UPDATE poly_matches SET trades_complete = 1 WHERE condition_id = ?", (condition_id,))

    def poly_matches_df(self, games: list[str] | None = None) -> pd.DataFrame:
        query, params = "SELECT * FROM poly_matches", ()
        if games:
            query, params = query + f" WHERE game IN ({', '.join('?' * len(games))})", tuple(games)
        return pd.read_sql_query(query, self.conn, params=params)

    def poly_trades_df(self, condition_ids: list[str] | None = None) -> pd.DataFrame:
        if condition_ids is None:
            return pd.read_sql_query("SELECT * FROM poly_trades", self.conn)
        frames = [pd.read_sql_query(f"SELECT * FROM poly_trades WHERE condition_id IN ({', '.join('?' * len(chunk))})",
                                    self.conn, params=tuple(chunk))
                  for chunk in (condition_ids[i:i + 500] for i in range(0, len(condition_ids), 500))]
        return pd.concat(frames, ignore_index=True) if frames else pd.read_sql_query(
            "SELECT * FROM poly_trades WHERE 0", self.conn)

    def record_scores(self, score_id: str, scored_ts: datetime, scores: pd.DataFrame, names: dict[str, str],
                      config: dict) -> None:
        rows = []
        for r in scores.to_dict("records"):
            stats = {k: (None if isinstance(v, float) and math.isnan(v) else v) for k, v in r.items()}
            rows.append((score_id, scored_ts.isoformat(), r["wallet"], names.get(r["wallet"]), int(r["qualified"]),
                         stats["copy_edge"], r["reasons"], int(r["all_matches"]), int(r["test_matches"]),
                         stats["all_mean_ret"], stats["test_mean_ret"], json.dumps(stats, default=float),
                         json.dumps(config, sort_keys=True)))
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO trader_scores VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                  rows)

    def insert_copy_signal(self, row: dict) -> None:
        cols = ["trade_key", "run_id", "wallet", "condition_id", "match_title", "outcome_index", "outcome_name",
                "leader_price", "leader_dollars", "leader_ts", "seen_ts", "lag_s", "poly_price", "fair_prob",
                "copy_edge", "kalshi_ticker", "polyus_ticker", "status"]
        with self.conn:
            self.conn.execute(f"INSERT OR IGNORE INTO copy_signals ({', '.join(cols)}) "
                              f"VALUES ({', '.join(':' + c for c in cols)})", {c: row.get(c) for c in cols})

    def copy_signals_df(self, run_id: str | None = None) -> pd.DataFrame:
        query, params = "SELECT * FROM copy_signals", ()
        if run_id is not None:
            query, params = query + " WHERE run_id = ?", (run_id,)
        return pd.read_sql_query(query + " ORDER BY seen_ts", self.conn, params=params)

    def latest_scores_df(self) -> pd.DataFrame:
        """The most recent scoring pass, best first."""
        return pd.read_sql_query(
            "SELECT * FROM trader_scores WHERE score_id = (SELECT score_id FROM trader_scores "
            "ORDER BY scored_ts DESC LIMIT 1) ORDER BY qualified DESC, copy_edge DESC", self.conn)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> TradeDB:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
