"""SQLite log of paper trades: one row per simulated fill, updated on settlement."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime
from typing import Literal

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
    def __init__(self, path: str = "paper_trades.db"):
        self.path = path
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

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

    def settle(self, trade_id: str, won: bool, settled_ts: datetime) -> float:
        """Mark an open trade settled; each contract pays $1.00 if it won. Returns P&L."""
        row = self.get(trade_id)
        if row is None:
            raise KeyError(trade_id)
        if row["status"] != "open":
            raise ValueError(f"trade {trade_id} is already settled")
        payout = float(row["contracts"]) if won else 0.0
        pnl = round(payout - row["total_cost"], 2)
        with self.conn:
            self.conn.execute(
                "UPDATE paper_trades SET status = 'settled', won = ?, payout = ?, pnl = ?, settled_ts = ? "
                "WHERE trade_id = ? AND status = 'open'",
                (int(won), payout, pnl, settled_ts.isoformat(), trade_id),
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

    def runs_df(self) -> pd.DataFrame:
        return pd.read_sql_query("SELECT * FROM runs ORDER BY started_ts", self.conn)

    def trades_df(self, run_id: str | None = None) -> pd.DataFrame:
        query, params = "SELECT * FROM paper_trades", ()
        if run_id is not None:
            query, params = query + " WHERE run_id = ?", (run_id,)
        return pd.read_sql_query(query + " ORDER BY fill_ts", self.conn, params=params)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> TradeDB:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
