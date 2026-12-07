"""Streamlit command center for the paper-trading bot.

    streamlit run dashboard.py
    DASHBOARD_DB=seeds_50.db streamlit run dashboard.py
    DASHBOARD_PMUS_DB=/var/lib/tradingbot/pmus.db ...   # the Polymarket US tab's DB (default: ./pmus*.db)
    DASHBOARD_MM_DB=/var/lib/tradingbot/mm.db ...       # the Maker test tab's DB (default: ./mm*.db)
    DASHBOARD_MMK_DB=/var/lib/tradingbot/mmk.db ...     # its Kalshi-anchored section (default: ./mmk*.db)

Tabs: Overview (is everything running, real money, experiments), Real money, Lag bot (the Kalshi paper bot),
Polymarket US (pmus_logger.py), Archive (the older odds-based tools). Reads SQLite directly.
"""

from __future__ import annotations

import contextlib
import glob
import io
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Callable

import altair as alt
import pandas as pd
import streamlit as st

import engine
import lagtrader
import metrics
import paper_trader
import mm_sim
import mmk_sim
import pmus_cut
import pmus_paper
import pmus_pre_paper
import pmus_quick
import pmus_score
import pmus_trader
from database import TradeDB
from executor import LiveLimits
from games import KALSHI_SERIES_GAMES
from pmus_logger import PmusDB

SERIES = "#2a78d6"      # categorical slot 1 (blue)
KALSHI = "#eb6834"      # categorical slot 2 (orange)
MUTED = "#8a8985"       # neutral for "unmatched" / baselines
GAMES = ["lol", "cs2", "dota2", "valorant"]

st.set_page_config(page_title="Paper Desk", page_icon="📈", layout="wide")


# --------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------

@st.cache_data(ttl=5, show_spinner=False)
def load(path: str, mtime: float) -> dict[str, pd.DataFrame]:
    """All tables for one DB file. `mtime` is part of the cache key so writes show up at once."""
    with TradeDB(path) as db:
        trades = db.trades_df()
        runs = db.runs_df()
        scans = db.scans_df()
        results = {sid: db.match_results_df(sid) for sid in scans["scan_id"]}
        feed = db.feed_status_df()
        quotes = db.quotes_df()
    for col in ("signal_ts", "fill_ts", "settled_ts"):
        trades[col] = pd.to_datetime(trades[col], utc=True, format="ISO8601")
    if len(runs):
        runs["started_ts"] = pd.to_datetime(runs["started_ts"], utc=True, format="ISO8601")
    return {"trades": trades, "runs": runs, "scans": scans, "results": results, "feed": feed, "quotes": quotes}


@st.cache_data(ttl=5, show_spinner=False)
def load_lag(path: str, mtime: float) -> tuple[pd.DataFrame, pd.DataFrame, dict | None, pd.DataFrame]:
    """lagtrader.py sessions (one row each) and paper trades. Quotes load per session: a week of them is millions
    of rows, too many to hold at once on a small server."""
    with TradeDB(path) as db:
        feed = db.feed_status_df()
        beat = feed[feed["source"] == "lagtrader"]
        return (db.lag_sessions_df(), db.trades_df(), (beat.iloc[0].to_dict() if len(beat) else None),
                db.shadow_orders_df())


# What the Lag bot tab reads from lag_quotes. The replay-only columns (Polymarket bid/ask/last, depth) stay on disk.
LAG_VIEW_COLS = ("run_id", "ts", "ticker", "event_id", "outcome_index", "in_play", "fair_prob", "poly_spread",
                 "kalshi_ask", "ask_size", "kalshi_bid", "edge", "match_title", "side", "start_ts")
# A busy day is ~80k quotes an hour. On the server (900 MB cap) 6 busy hours peaked at 783 MB, so the largest
# window is 4 hours to leave room for busier weekends. Full history is for lag_replay.py on the laptop.
WINDOWS = {"Last 30 min": 1800.0, "Last 2 hours": 7200.0, "Last 4 hours": 14400.0}


class QuoteWindow:
    """One session's quotes from `since` on, held in memory and topped up with only the rows logged since the last
    read. Reloading the whole window on every refresh took ~5s for 2 busy hours (265k rows), and the DB changes
    every 15s, so every page load paid it."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.frame: pd.DataFrame | None = None
        self.since: float | None = None
        self.last_rowid = 0

    def get(self, path: str, run_id: str, since: float | None) -> pd.DataFrame:
        with self.lock, TradeDB(path) as db:
            if self.frame is None or (since or 0) < (self.since or 0) - 1:     # first read, or a longer window
                db.conn.execute("BEGIN")          # one snapshot: the frame and its last rowid agree
                try:
                    frame = db.lag_quotes_df(run_id, since_ts=since, columns=LAG_VIEW_COLS)
                    self.last_rowid = db.conn.execute("SELECT COALESCE(MAX(rowid), 0) FROM lag_quotes").fetchone()[0]
                finally:
                    db.conn.commit()
            else:
                new = db.lag_quotes_df(run_id, columns=LAG_VIEW_COLS, after_rowid=self.last_rowid)
                if len(new):
                    self.last_rowid = int(new["_rowid"].max())
                    frame = pd.concat([self.frame, new.drop(columns="_rowid")], ignore_index=True)
                else:
                    frame = self.frame
            if since is not None and len(frame) and frame["ts"].iloc[0] < since:
                frame = frame[frame["ts"] >= since].reset_index(drop=True)
            self.frame, self.since = frame, since
            return frame


@st.cache_resource(show_spinner=False, max_entries=1)
def _quote_window(path: str, run_id: str) -> QuoteWindow:
    return QuoteWindow()


def load_lag_quotes(path: str, run_id: str, since_ts: float | None, mtime: float | None = None) -> pd.DataFrame:
    """One session's quotes from `since_ts` on. One shared frame (cache_resource, a single entry: cache_data copies
    frames on every read, which pushed a 6-hour load past the server's 900 MB cap). Callers must not modify the
    returned frame in place."""
    return _quote_window(path, run_id).get(path, run_id, since_ts)


@st.cache_data(ttl=5, show_spinner=False, max_entries=2)
def load_lag_marks(path: str, tickers: tuple[str, ...], mtime: float) -> pd.DataFrame:
    with TradeDB(path) as db:
        return db.latest_lag_quotes_df(list(tickers))


def trade_dbs() -> list[str]:
    """Database files the sidebar and the Lag bot tab may open. The tennis test is retired and the Polymarket US
    logger has its own format and tab."""
    return [f for f in sorted(glob.glob("*.db")) if not any(x in Path(f).name for x in ("tennis", "pmus", "arb"))
            and not Path(f).name.startswith("mm")]


def lag_db(selected: str) -> str | None:
    """The DB the Lag bot tab reads: the selected one if it has lag quotes, else whichever DB here has the newest
    quote (a fresh `deploy/pull_db.sh` copy of the server's beats an old local session)."""
    newest: dict[str, float] = {}
    for path in dict.fromkeys([selected, *trade_dbs()]):
        if selected in newest:
            break
        if not os.path.exists(path):
            continue
        try:
            with contextlib.closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True)) as con:
                if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'lag_quotes'").fetchone():
                    last = con.execute("SELECT MAX(ts) FROM lag_quotes").fetchone()[0]
                    if last is not None:
                        newest[path] = last
        except sqlite3.Error:
            continue
    if selected in newest:
        return selected
    return max(newest, key=newest.get) if newest else None


def db_mtime(path: str) -> float:
    return max((os.path.getmtime(p) for p in (path, path + "-wal") if os.path.exists(p)), default=0.0)


def time_bucket(seconds: float) -> int:
    """A cache key that changes every `seconds`. The live logs write every second, so their mtime would miss the cache
    on every page run; summaries that only change hourly (the maker tests) are keyed on this instead."""
    return int(time.time() // seconds)


def first_rowid_since(con: sqlite3.Connection, table: str, since: float) -> int | None:
    """Smallest rowid whose ts >= since, by binary search on rowid. The loggers append rows in time order (checked
    Dec 7 2026), so this replaces a `WHERE ts >= ?` full scan of a multi-GB table (~20s) with ~30 index lookups."""
    hi = con.execute(f"SELECT MAX(rowid) FROM {table}").fetchone()[0]
    if hi is None:
        return None
    last = con.execute(f"SELECT ts FROM {table} WHERE rowid = ?", (hi,)).fetchone()
    if last is None or last[0] < since:
        return None
    lo = con.execute(f"SELECT MIN(rowid) FROM {table}").fetchone()[0]
    while lo < hi:
        mid = (lo + hi) // 2
        r = con.execute(f"SELECT ts FROM {table} WHERE rowid >= ? ORDER BY rowid LIMIT 1", (mid,)).fetchone()
        if r[0] >= since:
            hi = mid
        else:
            lo = mid + 1
    return lo


def rows_since(con: sqlite3.Connection, table: str, since: float) -> int:
    """Rows written since `since` (rowids are contiguous: the logs never delete)."""
    first = first_rowid_since(con, table, since)
    return 0 if first is None else con.execute(f"SELECT MAX(rowid) FROM {table}").fetchone()[0] - first + 1


def ordered_settled(trades: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    """Settled trades in run order, then fill order, with cumulative P&L. Simulated runs
    overlap in wall time, so a trade sequence is the honest x-axis across runs."""
    settled = trades[trades["status"] == "settled"].copy()
    if settled.empty:
        return settled
    run_start = settled.groupby("run_id")["signal_ts"].min()
    if len(runs):
        run_start = runs.set_index("run_id")["started_ts"].combine_first(run_start)
    settled["run_start"] = settled["run_id"].map(run_start)
    settled = settled.sort_values(["run_start", "fill_ts"]).reset_index(drop=True)
    settled["trade_no"] = settled.index + 1
    settled["cum_pnl"] = settled["pnl"].cumsum()
    return settled


# --------------------------------------------------------------------------
# Sidebar
# --------------------------------------------------------------------------

def sidebar() -> tuple[str, list[str] | None, bool, int]:
    st.sidebar.title("Paper Desk")
    dbs = sorted({*trade_dbs(), os.environ.get("DASHBOARD_DB", "paper_trades.db")})
    default = os.environ.get("DASHBOARD_DB", "paper_trades.db")
    path = st.sidebar.selectbox("Database", dbs, index=dbs.index(default))
    data = load(path, db_mtime(path))

    runs = data["runs"]
    run_ids = list(dict.fromkeys([*runs["run_id"], *data["trades"]["run_id"]]))
    labels = {r: f"seed {int(s)} · {r}" if pd.notna(s) else r
              for r, s in zip(runs["run_id"], runs["seed"])} if len(runs) else {}
    scope = st.sidebar.radio("Runs", ["All", "Latest", "Pick"], horizontal=True,
                             help="Which runs the Archive tab counts. The other tabs have their own controls.")
    selected: list[str] | None = None
    if scope == "Latest" and run_ids:
        selected = run_ids[-1:]
    elif scope == "Pick":
        selected = st.sidebar.multiselect("Run ids", run_ids, default=run_ids[-1:],
                                          format_func=lambda r: labels.get(r, r))

    live = st.sidebar.toggle("Auto-refresh", value=False)
    every = st.sidebar.select_slider("Every (s)", [5, 10, 30, 60], value=10, disabled=not live)

    if not os.environ.get("DASHBOARD_READONLY"):   # the server copy hides tools that write mock runs or spend quota
        simulation_controls(path)
        scan_controls(path)
    return path, selected, live, every


def simulation_controls(path: str) -> None:
    with st.sidebar.expander("Run simulation", expanded=False):
        with st.form("sim"):
            c1, c2 = st.columns(2)
            seconds = c1.number_input("Seconds", 30, 3600, 600, step=30)
            seeds = c2.number_input("Seeds", 1, 100, 1)
            first = c1.number_input("First seed", 0, 10_000, 0)
            min_edge = c2.number_input("Min edge", 0.0, 0.5, 0.04, step=0.01, format="%.2f")
            noise = c1.number_input("Quote noise", 0.0, 1.0, 0.0, step=0.05, format="%.2f")
            lag = c2.number_input("Kalshi lag (s)", 1.0, 300.0, 30.0, step=5.0)
            go = st.form_submit_button("Run", type="primary", width="stretch")
        if go:
            argv = ["--db", path, "--seconds", str(seconds), "--seeds", str(seeds), "--seed", str(first),
                    "--min-edge", str(min_edge), "--quote-noise", str(noise), "--kalshi-lag", str(lag)]
            out = io.StringIO()
            with st.spinner(f"Simulating {seeds} × {seconds}s…"), contextlib.redirect_stdout(out):
                summaries = paper_trader.main(argv)
            st.session_state["sim_log"] = (f"{len(summaries)} run(s), {sum(s.fills for s in summaries)} fills, "
                                           f"P&L ${sum(s.pnl for s in summaries):+,.2f}")
            load.clear()
        if "sim_log" in st.session_state:
            st.caption(st.session_state["sim_log"])


def scan_controls(path: str) -> None:
    with st.sidebar.expander("Coverage scan", expanded=False):
        if not os.environ.get("ODDSPAPI_API_KEY"):
            st.caption("Set ODDSPAPI_API_KEY before `streamlit run` to scan live. "
                       "Or run `python coverage.py --games cs2` in a terminal.")
            return
        games = st.multiselect("Games", GAMES, default=["cs2"])
        st.caption(f"Costs about {len(games)} fixture call(s) + 1 odds call per 3 tournaments "
                   "from the OddsPapi monthly quota. Kalshi is free.")
        ok = st.checkbox("Spend OddsPapi requests")
        if st.button("Scan now", disabled=not (ok and games), width="stretch"):
            import coverage
            with st.spinner("Scanning Kalshi vs Pinnacle…"), TradeDB(path) as db:
                coverage.live_scan(db, games)
            load.clear()


# --------------------------------------------------------------------------
# Views
# --------------------------------------------------------------------------

def performance(trades: pd.DataFrame, runs: pd.DataFrame) -> None:
    if trades.empty:
        st.info("No paper trades yet. Use **Run simulation** in the sidebar, or `python paper_trader.py`.")
        return
    bankroll = float(runs["bankroll"].iloc[0]) if len(runs) else metrics.DEFAULT_BANKROLL
    s = metrics.summarize(trades, bankroll)
    row = st.container(horizontal=True, gap="medium")  # wraps on narrow screens
    k = [row] * 5
    k[0].metric("Trades", f"{s['trades']:,}", f"{s['settled']:,} settled", delta_color="off", delta_arrow="off")
    k[1].metric("Realized P&L", _usd(s['pnl']), f"expected {_usd(s['exp_pnl'])}", delta_color="off", delta_arrow="off")
    k[2].metric("ROI", f"{s['roi']:+.1%}" if pd.notna(s["roi"]) else "–",
                f"expected edge {s['exp_roi']:+.1%}" if pd.notna(s["exp_roi"]) else None, delta_color="off", delta_arrow="off")
    k[3].metric("Win rate", f"{s['win_rate']:.1%}" if pd.notna(s["win_rate"]) else "–",
                f"expected {s['exp_win_rate']:.1%}" if pd.notna(s["exp_win_rate"]) else None, delta_color="off", delta_arrow="off")
    k[4].metric("Avg latency", f"{s['avg_latency']:.2f}s", f"cost ${s['cost']:,.0f}", delta_color="off", delta_arrow="off")

    by_source = trades.groupby(trades["sharp_source"].fillna("unknown"))
    if by_source.ngroups > 1 or "fallback" in by_source.groups:
        st.subheader("Graded by price source")
        rows = [{"Source": name, **{k: metrics.summarize(g, bankroll)[k] for k in
                                    ("trades", "settled", "win_rate", "exp_win_rate", "pnl", "roi", "exp_roi")}}
                for name, g in by_source]
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
            "trades": "Trades", "settled": "Settled",
            "win_rate": st.column_config.NumberColumn("Win rate", format="percent"),
            "exp_win_rate": st.column_config.NumberColumn("Expected", format="percent"),
            "pnl": st.column_config.NumberColumn("P&L", format="$%+.2f"),
            "roi": st.column_config.NumberColumn("ROI", format="percent"),
            "exp_roi": st.column_config.NumberColumn("Expected edge", format="percent"),
        })

    settled = ordered_settled(trades, runs)
    if settled.empty:
        st.info("Trades are open: the P&L chart appears once they settle.")
        return
    left, right = st.columns([3, 2])
    with left:
        st.subheader("Cumulative realized P&L")
        axis = st.radio("x-axis", ["Trade #", "Fill time"], horizontal=True, label_visibility="collapsed")
        x = alt.X("trade_no:Q", title="Settled trade #") if axis == "Trade #" else \
            alt.X("fill_ts:T", title="Fill time (UTC)")
        base = alt.Chart(settled)
        line = base.mark_line(color=SERIES, strokeWidth=2).encode(
            x=x, y=alt.Y("cum_pnl:Q", title="Cumulative P&L ($)"),
            tooltip=[alt.Tooltip("trade_no:Q", title="Trade #"), alt.Tooltip("fill_ts:T", title="Filled"),
                     alt.Tooltip("ticker:N"), alt.Tooltip("pnl:Q", title="Trade P&L", format="+$,.2f"),
                     alt.Tooltip("cum_pnl:Q", title="Cumulative", format="+$,.2f")])
        zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=MUTED, strokeDash=[4, 4]).encode(y="y:Q")
        st.altair_chart((zero + line + line.mark_point(opacity=0, size=80)).interactive(bind_y=False),
                        width="stretch")
    with right:
        by_run = metrics.per_run(trades, runs)
        if len(by_run) > 1:
            st.subheader("Return by run")
            by_run["label"] = [f"seed {int(s)}" if pd.notna(s) else r for s, r in zip(by_run["seed"], by_run["run_id"])]
            bars = alt.Chart(by_run).mark_bar(color=SERIES, cornerRadiusEnd=4).encode(
                x=alt.X("label:N", sort=None, title=None, axis=alt.Axis(labels=len(by_run) <= 20)),
                y=alt.Y("return:Q", title="Return on bankroll", axis=alt.Axis(format="%")),
                tooltip=[alt.Tooltip("label:N", title="Run"), alt.Tooltip("run_id:N"),
                         alt.Tooltip("return:Q", format="+.1%"), alt.Tooltip("trades:Q"),
                         alt.Tooltip("max_dd_pct:Q", title="Max DD", format=".1%")])
            st.altair_chart(bars, width="stretch")
            d = metrics.distribution(by_run["return"].fillna(0.0))
            row = st.container(horizontal=True)
            c = [row] * 4
            c[0].metric("Mean return", f"{d['mean']:+.1%}")
            c[1].metric("Std dev", f"{d['std']:.1%}")
            c[2].metric("t-stat", f"{d['t_stat']:.2f}" if pd.notna(d["t_stat"]) else "–")
            c[3].metric("Worst max DD", f"{by_run['max_dd_pct'].max():.1%}")
        else:
            st.subheader("Run")
            r = by_run.iloc[0]
            st.metric("Return on bankroll", f"{r['return']:+.1%}")
            st.metric("Max drawdown", f"{r['max_dd_pct']:.1%}")
            st.metric("Signal fill rate", f"{r['fill_rate']:.0%}" if pd.notna(r.get("fill_rate")) else "–")


def trades_view(trades: pd.DataFrame, runs: pd.DataFrame) -> None:
    if trades.empty:
        st.info("No paper trades yet.")
        return
    open_ = trades[trades["status"] == "open"]
    bankroll = float(runs["bankroll"].iloc[0]) if len(runs) else metrics.DEFAULT_BANKROLL
    if len(open_):
        st.subheader("Open exposure")
        per_run_cash = bankroll * open_["run_id"].nunique() - open_["total_cost"].sum()
        row = st.container(horizontal=True, gap="medium")
        c = [row] * 3
        c[0].metric("Open positions", len(open_))
        c[1].metric("Open exposure", f"${open_['total_cost'].sum():,.2f}")
        c[2].metric("Cash reserve", f"${per_run_cash:,.2f}")
        exp = open_.groupby("ticker", as_index=False)["total_cost"].sum().sort_values("total_cost", ascending=False)
        st.altair_chart(alt.Chart(exp.head(25)).mark_bar(color=SERIES, cornerRadiusEnd=4).encode(
            y=alt.Y("ticker:N", sort="-x", title=None), x=alt.X("total_cost:Q", title="Open exposure ($)"),
            tooltip=["ticker", alt.Tooltip("total_cost:Q", format="$,.2f")]), width="stretch")

    st.subheader("Executed paper trades")
    f = st.columns(4)
    status = f[0].selectbox("Status", ["All", "open", "settled"])
    sports = f[1].multiselect("Sport", sorted(trades["sport"].unique()))
    min_edge = f[2].number_input("Min edge", value=0.0, step=0.01, format="%.2f")
    query = f[3].text_input("Ticker / outcome contains")
    view = trades
    if status != "All":
        view = view[view["status"] == status]
    if sports:
        view = view[view["sport"].isin(sports)]
    view = view[view["edge"] >= min_edge]
    if query:
        q = query.lower()
        view = view[view["ticker"].str.lower().str.contains(q) | view["outcome_name"].str.lower().str.contains(q)]
    view = view.sort_values("fill_ts", ascending=False).assign(
        result=lambda d: d["won"].map({1: "won", 0: "lost"}).fillna(d["status"].map({"settled": "void"})).fillna("open"),
        kalshi_odds=lambda d: 1.0 / d["fill_price"])
    st.dataframe(
        view[["fill_ts", "run_id", "sport", "ticker", "outcome_name", "sharp_source", "sharp_book", "sharp_odds", "fair_prob", "signal_ask",
              "fill_price", "kalshi_odds", "edge", "latency_s", "contracts", "fee", "total_cost", "size_reason", "result", "pnl"]],
        hide_index=True, width="stretch", height=480,
        column_config={
            "fill_ts": st.column_config.DatetimeColumn("Filled (UTC)", format="YYYY-MM-DD HH:mm:ss"),
            "run_id": "Run", "sport": "Sport", "ticker": "Kalshi ticker", "outcome_name": "Side",
            "sharp_source": "Price source", "sharp_book": "Book",
            "sharp_odds": st.column_config.NumberColumn("Book odds", format="%.3f"),
            "fair_prob": st.column_config.NumberColumn("Books: fair chance", format="percent"),
            "signal_ask": st.column_config.NumberColumn("Kalshi: ask at signal", format="percent"),
            "fill_price": st.column_config.NumberColumn("Kalshi: fill", format="percent"),
            "kalshi_odds": st.column_config.NumberColumn("Kalshi: odds at fill", format="%.2f"),
            "edge": st.column_config.NumberColumn("Edge", format="percent"),
            "latency_s": st.column_config.NumberColumn("Latency", format="%.2fs"),
            "contracts": "Contracts",
            "fee": st.column_config.NumberColumn("Fee", format="$%.2f"),
            "total_cost": st.column_config.NumberColumn("Cost", format="$%.2f"),
            "size_reason": "Sized by", "result": "Result",
            "pnl": st.column_config.NumberColumn("P&L", format="$%+.2f"),
        })
    st.caption(f"{len(view):,} of {len(trades):,} trades")


def compare_view(quotes: pd.DataFrame) -> None:
    """Kalshi and the books on one scale: chance of winning, in %."""
    if quotes.empty:
        st.info("No prices yet. A running `sweep.py` or `paper_trader.py --live` fills this in within a minute.")
        return
    latest = quotes.loc[quotes["updated_ts"].idxmax(), "run_id"]
    q = quotes[quotes["run_id"] == latest].copy()
    q["start"] = pd.to_datetime(q["start_ts"], utc=True, format="ISO8601")
    q["updated"] = pd.to_datetime(q["updated_ts"], utc=True, format="ISO8601")
    now = pd.Timestamp.now(tz="UTC")
    upcoming = q[q["start"] > now].copy()
    if upcoming.empty:
        st.info(f"Every match in run `{latest}` has started, so there is nothing left to compare.")
        return
    upcoming["gap"] = upcoming["fair_prob"] - upcoming["kalshi_ask"]
    upcoming["kalshi_odds"] = 1.0 / upcoming["kalshi_ask"]
    upcoming["book_fair_odds"] = 1.0 / upcoming["fair_prob"]
    upcoming["starts_in_h"] = (upcoming["start"] - now).dt.total_seconds() / 3600
    upcoming["age_s"] = (now - upcoming["updated"]).dt.total_seconds()
    upcoming["verdict"] = [_verdict(r) for r in upcoming.to_dict("records")]
    upcoming["source"] = upcoming["sharp_source"].fillna("no book line")
    upcoming["against"] = [_opponent(r["match_title"], r["side"]) for r in upcoming.to_dict("records")]

    priced = upcoming[upcoming["fair_prob"].notna() & upcoming["kalshi_ask"].notna()]
    row = st.container(horizontal=True, gap="medium")
    row.metric("Upcoming matches", upcoming["match_title"].nunique())
    row.metric("Sides with both prices", len(priced), f"of {len(upcoming)}", delta_color="off", delta_arrow="off")
    row.metric("Best edge after fees", f"{priced['edge'].max():+.1%}" if len(priced) else "–",
               f"needs {upcoming['min_edge'].iloc[0]:+.0%}", delta_color="off", delta_arrow="off")
    row.metric("Clearing the threshold", int((priced["edge"] >= priced["min_edge"]).sum()))

    st.subheader("Kalshi price vs book fair value")
    st.caption("Both are the implied chance of winning. A bet needs the Kalshi dot to the left of the book dot, "
               "by enough to cover fees.")
    if len(priced):
        chart = priced.assign(label=priced["side"] + " (vs " + priced["against"] + ")").sort_values(
            ["start", "match_title", "side"])
        long = chart.melt(id_vars=["label", "edge", "sharp_book"], value_vars=["fair_prob", "kalshi_ask"],
                          var_name="price", value_name="prob")
        long["price"] = long["price"].map({"fair_prob": "Books (fair)", "kalshi_ask": "Kalshi (ask)"})
        order = list(chart["label"])
        y = alt.Y("label:N", sort=order, title=None, axis=alt.Axis(labelLimit=240, grid=True))
        x = alt.X("prob:Q", title="Implied chance of winning", axis=alt.Axis(format="%"), scale=alt.Scale(zero=False))
        tips = [alt.Tooltip("label:N", title="Side"), alt.Tooltip("price:N", title="Price"),
                alt.Tooltip("prob:Q", title="Implied", format=".1%"),
                alt.Tooltip("edge:Q", title="Edge after fees", format="+.1%"), alt.Tooltip("sharp_book:N", title="Book")]
        link = alt.Chart(long).mark_line(color=MUTED, strokeWidth=2).encode(y=y, x=x, detail="label:N")
        dots = alt.Chart(long).mark_circle(size=130, opacity=1, stroke="#ffffff", strokeWidth=1.5).encode(
            y=y, x=x, tooltip=tips,
            color=alt.Color("price:N", scale=alt.Scale(domain=["Books (fair)", "Kalshi (ask)"], range=[SERIES, KALSHI]),
                            legend=alt.Legend(title=None, orient="top")))
        st.altair_chart((link + dots).properties(height=alt.Step(36)), width="stretch")

    st.subheader("Side by side")
    order = upcoming.groupby("match_title")["edge"].transform("max").fillna(-9)
    table = upcoming.assign(_o=order).sort_values(["_o", "match_title", "side"], ascending=[False, True, True])
    st.dataframe(
        table[["side", "fair_prob", "kalshi_ask", "edge", "verdict", "against", "starts_in_h", "gap",
               "book_fair_odds", "kalshi_odds", "book_lines", "source", "kalshi_bid", "ask_depth_dollars", "age_s", "ticker"]],
        hide_index=True, width="stretch",
        column_config={
            "side": "Bet on", "against": "Against",
            "starts_in_h": st.column_config.NumberColumn("Starts in", format="%.1f h"),
            "fair_prob": st.column_config.NumberColumn("Books", format="percent", help="Fair chance, margin removed"),
            "kalshi_ask": st.column_config.NumberColumn("Kalshi", format="percent", help="Best ask: the price to buy"),
            "gap": st.column_config.NumberColumn("Gap (books − Kalshi)", format="percent"),
            "edge": st.column_config.NumberColumn("Edge after fees", format="percent"),
            "verdict": "Verdict",
            "book_fair_odds": st.column_config.NumberColumn("Books: fair odds", format="%.2f"),
            "kalshi_odds": st.column_config.NumberColumn("Kalshi: odds at ask", format="%.2f"),
            "book_lines": "Each book's raw odds (with its margin)", "source": "Price source",
            "kalshi_bid": st.column_config.NumberColumn("Kalshi: bid", format="percent"),
            "ask_depth_dollars": st.column_config.NumberColumn("Kalshi depth", format="$%.0f"),
            "age_s": st.column_config.NumberColumn("Updated", format="%.0f s ago"),
            "ticker": "Kalshi ticker",
        })
    st.caption("A Kalshi ask of 52% means 52¢ for a contract paying $1. Fair chance removes each book's margin; "
               "fallback prices are the median of 2+ non-Pinnacle books, so trust them less. Edge is at the best ask: "
               "an order across thin levels can still fall short after per-fill fee rounding.")


def _opponent(match_title: str, side: str) -> str:
    names = match_title.split(" vs ")
    return next((n for n in names if n != side), "")


def _verdict(r: dict) -> str:
    if pd.isna(r.get("fair_prob")):
        return "No book line"
    if pd.isna(r.get("kalshi_ask")):
        return "No Kalshi offer"
    return "Clears threshold" if r["edge"] >= r["min_edge"] else "No edge"


def feed_view(feed: pd.DataFrame, scans: pd.DataFrame, results: dict[str, pd.DataFrame]) -> None:
    if feed.empty:
        st.info("No live session has reported yet. Start one with "
                "`ODDSPAPI_API_KEY=... python paper_trader.py --live --seconds 3600`; it writes feed status "
                "every 30s and a matcher scan before every sharp fetch.")
        return
    f = feed.iloc[0]
    updated = pd.to_datetime(f["updated_ts"], utc=True)
    last = pd.to_datetime(f["last_fetch_at"], utc=True) if f["last_fetch_at"] else None
    age = (pd.Timestamp.now(tz="UTC") - updated).total_seconds()
    if f["halted"]:
        st.error(f"Sharp feed halted: {f['halt_reason']}. Kalshi polling continues but nothing new is priced.")
    elif age > 120:
        st.warning(f"No status update for {age / 60:.0f} min: the live loop is probably not running.")
    else:
        st.success(f"Live loop running · run `{f['run_id']}` · source `{f['source']}`")
    row = st.container(horizontal=True, gap="medium")
    row.metric("Last sharp fetch", last.strftime("%H:%M:%S UTC") if last is not None else "never",
               f"{f['cache_age_s'] / 60:.1f} min old at last update" if pd.notna(f["cache_age_s"]) else None,
               delta_color="off", delta_arrow="off")
    row.metric("OddsPapi quota left", "–" if pd.isna(f["quota_remaining"]) else f"{int(f['quota_remaining'])}",
               "halt below 10", delta_color="off", delta_arrow="off")
    row.metric("Next sharp check", "halted" if f["halted"] else f"{(f['next_fetch_in_s'] or 0) / 60:.1f} min",
               f"{int(f['fetches'])} fetches · {int(f['errors'])} errors", delta_color="off", delta_arrow="off")
    row.metric("Linked Kalshi markets", int(f["linked_markets"] or 0),
               f"{int(f['target_fixtures'] or 0)} matches in window", delta_color="off", delta_arrow="off")
    if f["last_error"]:
        st.caption(f"Last error: {f['last_error']}")

    live_scans = scans[scans["sharp_source"] == f["source"]]
    if live_scans.empty:
        return
    latest = live_scans.iloc[0]
    rows = results[latest["scan_id"]]
    st.subheader("Active matched markets")
    matched = rows[(rows["side"] == "kalshi") & (rows["status"] == "matched")]
    st.dataframe(matched[["event_key", "title", "game", "start_ts", "score", "counterpart"]], hide_index=True,
                 width="stretch", column_config=_match_columns("Sharp fixture"))
    st.subheader("Unlinked in-window sharp matches")
    unlinked = rows[(rows["side"] == "sharp") & (rows["status"] == "unmatched")]
    st.dataframe(unlinked[["event_key", "title", "game", "start_ts", "reason", "score", "counterpart"]],
                 hide_index=True, width="stretch", column_config=_match_columns("Closest Kalshi event"))
    st.caption(f"From matcher scan `{latest['scan_id']}` at {latest['scanned_ts'][:19]} UTC. "
               "Full history is on the Coverage & matcher tab.")


def coverage_view(scans: pd.DataFrame, results: dict[str, pd.DataFrame]) -> None:
    if scans.empty:
        st.info("No matcher scans in this database yet. Run `ODDSPAPI_API_KEY=... python coverage.py "
                "--games cs2` (about 2 OddsPapi requests), or start the dashboard with the key set and use "
                "**Coverage scan** in the sidebar.")
        return
    labels = {r.scan_id: f"{r.scanned_ts[:16].replace('T', ' ')} · {r.sharp_source} · {r.scan_id}"
              for r in scans.itertuples()}
    scan_id = st.selectbox("Scan", list(labels), format_func=labels.get)
    scan = scans.set_index("scan_id").loc[scan_id]
    rows = results[scan_id]
    kal, sharp = rows[rows["side"] == "kalshi"], rows[rows["side"] == "sharp"]

    row = st.container(horizontal=True, gap="medium")
    c = [row] * 4
    c[0].metric("Kalshi events scanned", int(scan["kalshi_events"]))
    c[1].metric("Linked to a sharp line", int(scan["matched"]),
                f"{scan['matched'] / scan['kalshi_events']:.0%} coverage" if scan["kalshi_events"] else None,
                delta_color="off", delta_arrow="off")
    c[2].metric("Sharp events", int(scan["sharp_events"]))
    c[3].metric("Sharp events unlinked", int((sharp["status"] == "unmatched").sum()),
                f"threshold {scan['threshold']:.0f}", delta_color="off", delta_arrow="off")

    left, right = st.columns(2)
    with left:
        st.subheader("Kalshi coverage by game")
        by_game = kal.assign(game=kal["game"].fillna("unknown")).groupby(["game", "status"], as_index=False).size()
        st.altair_chart(alt.Chart(by_game).mark_bar(cornerRadiusEnd=4).encode(
            y=alt.Y("game:N", title=None), x=alt.X("size:Q", title="Kalshi events", stack=True),
            color=alt.Color("status:N", scale=alt.Scale(domain=["matched", "unmatched"], range=[SERIES, MUTED]),
                            legend=alt.Legend(title=None, orient="top")),
            tooltip=["game", "status", alt.Tooltip("size:Q", title="events")]), width="stretch")
    with right:
        st.subheader("Why events are unlinked")
        reasons = rows[rows["status"] == "unmatched"].groupby(["side", "reason"], as_index=False).size()
        st.dataframe(reasons.sort_values("size", ascending=False), hide_index=True, width="stretch",
                     column_config={"side": "Side", "reason": "Reason code", "size": "Events"})

    st.subheader("Kalshi events")
    show = st.radio("Show", ["All", "matched", "unmatched"], horizontal=True, key="kal_filter")
    table = kal if show == "All" else kal[kal["status"] == show]
    st.dataframe(table.drop(columns=["scan_id", "side"]).sort_values(["status", "score"], ascending=[True, False]),
                 hide_index=True, width="stretch", column_config=_match_columns("Sharp event"))
    st.subheader("Sharp events")
    st.dataframe(sharp.drop(columns=["scan_id", "side"]).sort_values(["status", "score"], ascending=[True, False]),
                 hide_index=True, width="stretch", column_config=_match_columns("Kalshi event"))


def _usd(x: float) -> str:
    return f"{'-' if x < 0 else '+'}${abs(x):,.0f}"


def _cents(x: float) -> str:
    return f"{'-' if x < 0 else '+'}${abs(x):,.2f}"


def _match_columns(counterpart: str) -> dict:
    return {"event_key": "Event", "title": "Title", "game": "Game", "start_ts": "Start (UTC)",
            "status": "Status", "reason": "Reason", "counterpart": counterpart,
            "score": st.column_config.ProgressColumn("Match score", min_value=0, max_value=100, format="%.0f")}


# --------------------------------------------------------------------------
# Lag test (lagtrader.py)
# --------------------------------------------------------------------------

LIVE_WINDOW_S = 120      # a market counts as "on the board" if quoted in the last 2 min of data
STALE_AFTER_S = 90       # quotes are flushed every ~15s; longer silence means the loop stopped
GAME_NAMES = {"cs2": "CS2", "dota2": "Dota 2", "lol": "LoL", "valorant": "Valorant"}
GAIN, LOSS = "#1f9d55", "#d64545"


def game_of(ticker: str) -> str:
    """Display name of a Kalshi match-winner ticker's game, from its series prefix."""
    return GAME_NAMES.get(KALSHI_SERIES_GAMES.get(str(ticker).split("-", 1)[0], ""), "Other")


def _names(q: pd.DataFrame, trades: pd.DataFrame) -> pd.DataFrame:
    """Fill side / match names and the game. Worked out once per market and mapped back: per-row string work on a
    busy session (hundreds of thousands of quotes) ran the server dashboard out of memory.

    Sessions started before names were logged only have tickers: their side names come from this session's fills
    when it traded that market, else from the ticker's parts."""
    if q.empty:
        return q.assign(game=pd.Series(dtype=object))
    first = q.drop_duplicates("ticker").set_index("ticker")
    tickers = first.index.to_series()
    side = tickers.str.rsplit("-", n=1).str[-1]
    event = tickers.str.rsplit("-", n=1).str[0]
    if len(trades):
        side = tickers.map(trades.drop_duplicates("ticker").set_index("ticker")["outcome_name"]).fillna(side)
    if "side" in first:
        side = first["side"].fillna(side)
    if "match_title" in first:
        event = first["match_title"].fillna(event)
    names = pd.DataFrame({"side": side, "match_title": event, "game": tickers.map(game_of)})
    return q.drop(columns=[c for c in ("side", "match_title") if c in q]).join(names, on="ticker")


BOT_MAX_SPREAD = lagtrader.LagConfig.max_spread   # the bot ignores wider Polymarket books
BOT_MIN_SIDE_FAIR = lagtrader.MIN_SIDE_FAIR      # ... and, from Nov 12 2026, sides Polymarket rates below this


def tradable_quotes(q: pd.DataFrame) -> pd.DataFrame:
    """Quotes the live bot could act on: in-play, a tight enough Polymarket book, not an underdog. The log also
    keeps pre-match, wide-book and underdog quotes for lag_replay.py."""
    spread_ok = q["poly_spread"].isna() | (q["poly_spread"] <= BOT_MAX_SPREAD + 1e-9)
    return q[(q["in_play"] == 1) & spread_ok & (q["fair_prob"] >= BOT_MIN_SIDE_FAIR - 1e-9)]


def _status(edge: float | None, lo: float, hi: float, in_play: int = 1, spread: float | None = None,
            fair: float | None = None) -> str:
    if not in_play:
        return "Pre-match (logged only)"
    if fair is not None and pd.notna(fair) and fair < BOT_MIN_SIDE_FAIR - 1e-9:
        return "Underdog (skipped)"
    if spread is not None and pd.notna(spread) and spread > BOT_MAX_SPREAD + 1e-9:
        return "Polymarket too wide"
    if edge is None or pd.isna(edge):
        return "No ask"
    if edge > hi:
        return "Gap too big (stale fair?)"
    return "Would buy" if edge >= lo else "No edge"


def mark_positions(trades: pd.DataFrame, latest: pd.DataFrame) -> pd.DataFrame:
    """Each paper fill with its P&L three ways.

    expected_pnl: edge at fill × cost, what the fill was worth when taken if Polymarket was right.
    ev_now: contracts × latest Polymarket fair − cost, for open fills (settled ones use their real P&L).
    exit_now: what selling into the latest Kalshi bid would net after the taker fee, minus cost.
    """
    if trades.empty:
        return trades.assign(expected_pnl=[], fair_now=[], bid_now=[], ev_now=[], exit_now=[], pnl_now=[])
    last = latest.set_index("ticker")
    t = trades.assign(expected_pnl=trades["edge"] * trades["total_cost"],
                      fair_now=trades["ticker"].map(last["fair_prob"]), bid_now=trades["ticker"].map(last["kalshi_bid"]))
    bid = t["bid_now"]
    t["ev_now"] = t["contracts"] * t["fair_now"] - t["total_cost"]
    t["exit_now"] = t["contracts"] * (bid - engine.KALSHI_TAKER_FEE_RATE * bid * (1 - bid)) - t["total_cost"]
    settled = t["status"] == "settled"
    t.loc[settled, ["ev_now", "exit_now"]] = float("nan")
    t["pnl_now"] = t["pnl"].where(settled, t["ev_now"])
    return t


def all_sessions_line(trades: pd.DataFrame, sessions: pd.DataFrame) -> None:
    """Running total over every lag session: the bot starts a new session (run id) each day."""
    t = trades[trades["run_id"].isin(set(sessions["run_id"]))] if len(trades) else trades
    if t.empty:
        return
    done = t[t["status"] == "settled"]
    days = (sessions["last"].max() - sessions["start"].min()) / 86400
    roi = f" (ROI {done['pnl'].sum() / done['total_cost'].sum():+.1%})" if len(done) else ""
    st.markdown(f"**All {len(sessions)} sessions, {days:.1f} days:** {len(t)} fills on {t['event_id'].nunique()} matches, "
                f"${t['total_cost'].sum():,.2f} spent · settled {len(done)}: {_cents(done['pnl'].sum())}{roi} · "
                f"{len(t) - len(done)} still open · expected at fill {_cents((t['edge'] * t['total_cost']).sum())}")


def pnl_view(t: pd.DataFrame, path: str | None, run: str) -> None:
    st.subheader("P&L monitor")
    open_ = t[t["status"] != "settled"]
    done = t[t["status"] == "settled"]
    row = st.container(horizontal=True, gap="medium")
    row.metric("Settled P&L", _cents(done["pnl"].sum()) if len(done) else "–",
               f"{len(done)} settled · ROI {done['pnl'].sum() / done['total_cost'].sum():+.1%}" if len(done)
               else "nothing settled yet", delta_color="off", delta_arrow="off")
    row.metric("Open positions", len(open_), f"${open_['total_cost'].sum():,.2f} at risk", delta_color="off", delta_arrow="off")
    row.metric("Open, valued at Polymarket", _cents(open_["ev_now"].sum()) if open_["ev_now"].notna().any() else "–",
               "expected if held to the result", delta_color="off", delta_arrow="off")
    row.metric("Open, if sold at Kalshi bid", _cents(open_["exit_now"].sum()) if open_["exit_now"].notna().any() else "–",
               "after the exit fee", delta_color="off", delta_arrow="off")
    row.metric("Expected at fill", _cents(t["expected_pnl"].sum()) if len(t) else "–",
               f"edge {t['expected_pnl'].sum() / t['total_cost'].sum():+.1%} on ${t['total_cost'].sum():,.2f}" if len(t)
               else None, delta_color="off", delta_arrow="off")
    if path is not None and st.button("Settle finished matches", help="Reads each open fill's Kalshi result (free)"):
        from kalshi_client import KalshiRestClient
        from live import settle_live_trades
        with TradeDB(path) as db:
            n, pnl = settle_live_trades(db, KalshiRestClient(), run)
        st.toast(f"Settled {n} fills, P&L {_cents(pnl)}")
        load_lag.clear()
        st.rerun()
    if t.empty:
        st.info("No paper fills yet in this session.")
        return

    fills = t.assign(time=pd.to_datetime(t["fill_ts"], utc=True, format="ISO8601")).sort_values("time")
    lines = [fills.assign(series="Expected at fill", value=fills["expected_pnl"].cumsum())[["time", "series", "value"]]]
    marked = fills.assign(series="Marked now (settled + open at Polymarket)",
                          value=fills["pnl_now"].fillna(0).cumsum())[["time", "series", "value"]]
    lines.append(marked)
    if len(done):
        d = done.assign(time=pd.to_datetime(done["settled_ts"], utc=True, format="ISO8601")).sort_values("time")
        lines.append(d.assign(series="Realized", value=d["pnl"].cumsum())[["time", "series", "value"]])
    curve = pd.concat(lines)
    domain = ["Expected at fill", "Marked now (settled + open at Polymarket)", "Realized"]
    chart = alt.Chart(curve).mark_line(interpolate="step-after", strokeWidth=2, point=True).encode(
        x=alt.X("time:T", title="UTC", scale=alt.Scale(type="utc"), axis=alt.Axis(format="%H:%M")), y=alt.Y("value:Q", title="Cumulative P&L ($)"),
        color=alt.Color("series:N", title=None, legend=alt.Legend(orient="top"),
                        scale=alt.Scale(domain=domain, range=[MUTED, SERIES, GAIN])),
        tooltip=[alt.Tooltip("time:T", format="%H:%M:%S UTC", formatType="utc"), "series:N", alt.Tooltip("value:Q", format="$,.2f")])
    zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color=MUTED, strokeDash=[2, 2]).encode(y="y:Q")
    st.altair_chart((zero + chart).properties(height=260), width="stretch")
    st.caption("Expected is the edge the bot claimed when it bought. It has proved far too optimistic: measured a minute later, about nothing is left of it (Nov 25). Marked uses real P&L for settled fills and the latest "
               "Polymarket price for open ones. Only Realized is money; the others are estimates. Fills on one match "
               "move together, so a single match can swing all three.")

    st.markdown("**Positions**")
    view = fills.sort_values("time", ascending=False).assign(
        settled_pnl=fills["pnl"].where(fills["status"] == "settled"))
    st.dataframe(view[["time", "game", "outcome_name", "fill_price", "fair_prob", "edge", "contracts", "total_cost",
                       "fair_now", "bid_now", "status", "settled_pnl", "ev_now", "exit_now"]],
                 hide_index=True, width="stretch",
                 column_config={
                     "time": st.column_config.DatetimeColumn("Filled (UTC)", format="HH:mm:ss"),
                     "game": "Game", "outcome_name": "Bought",
                     "fill_price": st.column_config.NumberColumn(
                         "Kalshi at purchase", format="percent", help="Average price paid per contract, before fees"),
                     "fair_prob": st.column_config.NumberColumn(
                         "Polymarket at purchase", format="percent", help="Polymarket mid for this side when the signal fired"),
                     "edge": st.column_config.NumberColumn("Edge at fill", format="percent",
                                                          help="Expected return after Kalshi's fee if Polymarket was right"),
                     "contracts": "Contracts",
                     "total_cost": st.column_config.NumberColumn("Cost", format="$%.2f", help="Price × contracts + fee"),
                     "fair_now": st.column_config.NumberColumn("Polymarket now", format="percent"),
                     "bid_now": st.column_config.NumberColumn("Kalshi bid now", format="percent"),
                     "status": "Status",
                     "settled_pnl": st.column_config.NumberColumn(
                         "Settled P&L", format="dollar", help="Real result once the match is settled: $1 per contract if won, minus cost"),
                     "ev_now": st.column_config.NumberColumn(
                         "Est. if held", format="dollar",
                         help="Open positions only: contracts × Polymarket's current price − cost. "
                              "What it's worth on average if held to the result"),
                     "exit_now": st.column_config.NumberColumn(
                         "If sold now", format="dollar",
                         help="Open positions only: selling into the current Kalshi bid, after the fee, minus cost")})
    st.caption("Settled P&L is real. For open positions, *Est. if held* uses Polymarket's current price as the chance "
               "of winning, and *If sold now* is what Kalshi's bid would pay today. Kalshi's bid-ask spread makes the "
               "second lower.")


def games_view(q: pd.DataFrame, board: pd.DataFrame, ep: pd.DataFrame, t: pd.DataFrame) -> None:
    st.subheader("By game")
    g = pd.DataFrame({
        "live_matches": board.groupby("game")["event_id"].nunique(),
        "markets": board.groupby("game")["ticker"].nunique(),
        "seen": q.groupby("game")["event_id"].nunique(),
        "quotes": q.groupby("game").size(),
        "would_buy": ep.groupby("game").size() if len(ep) else pd.Series(dtype=int),
        "fills": t.groupby("game").size() if len(t) else pd.Series(dtype=int),
        "cost": t.groupby("game")["total_cost"].sum() if len(t) else pd.Series(dtype=float),
        "expected": t.groupby("game")["expected_pnl"].sum() if len(t) else pd.Series(dtype=float),
        "marked": t.groupby("game")["pnl_now"].sum() if len(t) else pd.Series(dtype=float),
        "realized": t[t["status"] == "settled"].groupby("game")["pnl"].sum() if len(t) else pd.Series(dtype=float),
    }).fillna(0).reset_index(names="game").sort_values("quotes", ascending=False)
    st.dataframe(g, hide_index=True, width="stretch", column_config={
        "game": "Game", "live_matches": "Live matches", "markets": "Markets on board", "seen": "Matches seen",
        "quotes": "Quotes", "would_buy": "Would-buy stretches", "fills": "Fills",
        "cost": st.column_config.NumberColumn("Cost", format="$%.2f"),
        "expected": st.column_config.NumberColumn("Expected P&L", format="dollar"),
        "marked": st.column_config.NumberColumn("Marked P&L", format="dollar"),
        "realized": st.column_config.NumberColumn("Realized P&L", format="dollar")})


ALL_SESSIONS = "All sessions"
SINCE_RULES = "Since current rules"
# When the live bot's rules last changed (lagtrader.py). The default view counts only sessions from here on, so
# results under the old rules don't mix in. Earlier sessions stay under "All sessions" and in the list.
RULES_SINCE = pd.Timestamp("2026-11-12 04:00:00", tz="UTC").timestamp()
RULES_LABEL = "underdog rule (Nov 12)"


@st.cache_data(ttl=5, show_spinner=False)
def load_live(path: str, mtime: float) -> pd.DataFrame:
    with TradeDB(path) as db:
        return db.live_orders_df()


def real_pnl(orders: pd.DataFrame) -> pd.DataFrame:
    """Settled real-money orders in settlement order, with the running total."""
    done = orders[(orders["fill_count"].fillna(0) > 0) & orders["settled_ts"].notna()].sort_values("settled_ts")
    return done.assign(time=pd.to_datetime(done["settled_ts"], unit="s", utc=True), total=done["pnl"].cumsum())


def real_money_metrics(orders: pd.DataFrame) -> dict:
    lim, done = LiveLimits(), real_pnl(orders)
    midnight = pd.Timestamp.now(tz="UTC").normalize().timestamp()
    today = float(done.loc[done["settled_ts"] >= midnight, "pnl"].sum())
    filled = orders[orders["fill_count"].fillna(0) > 0]
    g = done.groupby("event_id")[["cost", "pnl"]].sum()
    roi = g["pnl"].sum() / g["cost"].sum() if len(g) and g["cost"].sum() > 0 else float("nan")
    se = (((g["pnl"] - roi * g["cost"]) ** 2).sum() ** 0.5 / g["cost"].sum()) if len(g) > 2 else float("nan")
    return {"total": float(done["pnl"].sum()), "today": today, "open": float(filled.loc[filled["settled_ts"].isna(), "cost"].sum()),
            "matches": len(g), "roi": roi, "se": se, "to_stop": lim.max_total_loss + float(done["pnl"].sum()),
            "to_daily_stop": lim.max_daily_loss + today, "last": float(orders["created_ts"].max()) if len(orders) else None,
            "paused": os.path.exists(lim.stop_file)}


def real_pnl_chart(orders: pd.DataFrame, height: int = 220) -> None:
    d = real_pnl(orders)
    if d.empty:
        st.info("No real-money order has settled yet.")
        return
    line = alt.Chart(d).mark_line(interpolate="step-after", strokeWidth=2, color=SERIES).encode(
        x=alt.X("time:T", title="Settled (UTC)", scale=alt.Scale(type="utc")), y=alt.Y("total:Q", title="Real P&L ($)"),
        tooltip=[alt.Tooltip("time:T", format="%b %d %H:%M", formatType="utc"), "ticker:N", alt.Tooltip("pnl:Q", format="+.2f"),
                 alt.Tooltip("total:Q", format="+.2f")])
    zero = alt.Chart(pd.DataFrame({"y": [0.0]})).mark_rule(color=MUTED, strokeDash=[3, 3]).encode(y="y:Q")
    st.altair_chart((zero + line).properties(height=height), width="stretch")


def live_view(orders: pd.DataFrame) -> None:
    """Real-money orders (executor.LiveExecutor): what was sent to Kalshi production, what filled, what it made."""
    if orders.empty:
        st.info("No real-money orders in this database.")
        return
    lim, m = LiveLimits(), real_money_metrics(orders)
    st.subheader("Real money (tiny live stage)")
    st.caption(f"Orders sent to Kalshi with real money, the same decisions as shadow mode, within hard limits: ${lim.max_order_usd:.2f} an "
               f"order, ${lim.max_match_usd:.0f} a match, ${lim.max_open_usd:.0f} open, ${lim.max_daily_loss:.0f} daily loss, and a "
               f"permanent stop once settled P&L is back to ${-lim.max_total_loss:+.0f} (the $159.98 starting balance). Halt at once with `touch {lim.stop_file}` on the server.")
    if m["paused"]:
        st.warning("Paused: the stop file is present, so no real orders are sent.")
    sent = orders[orders["status"] != "stopped"]
    ok = orders[orders["status"] == "accepted"]
    filled = ok[ok["fill_count"].fillna(0) > 0]
    done = filled[filled["settled_ts"].notna()]
    row = st.container(horizontal=True, gap="medium")
    row.metric("Orders sent", len(sent), f"{(orders['status'] == 'error').sum()} errors, "
               f"{(orders['status'] == 'stopped').sum()} held by limits", delta_color="off", delta_arrow="off")
    row.metric("Filled", f"{len(filled) / len(ok):.0%}" if len(ok) else "–",
               f"{filled['fill_count'].sum():.0f} of {ok['count'].sum():.0f} contracts", delta_color="off",
               delta_arrow="off")
    row.metric("Spent", f"${filled['cost'].sum():,.2f}",
               f"${filled.loc[filled['settled_ts'].isna(), 'cost'].sum():,.2f} open", delta_color="off", delta_arrow="off")
    row.metric("Real P&L", _cents(done["pnl"].sum()) if len(done) else "–",
               f"ROI {done['pnl'].sum() / done['cost'].sum():+.1%} on {done['event_id'].nunique()} matches"
               if len(done) else "nothing settled yet", delta_color="off", delta_arrow="off")
    real_pnl_chart(orders)
    if len(done):
        day = done.assign(day=pd.to_datetime(done["created_ts"], unit="s", utc=True).dt.strftime("%b %d"),
                          first=done["created_ts"]).groupby("day").agg(
            first=("first", "min"), orders=("cost", "size"), matches=("event_id", "nunique"), cost=("cost", "sum"), pnl=("pnl", "sum")).reset_index()
        st.markdown("**By day** (UTC, by when the order was sent)")
        st.dataframe(day.sort_values("first", ascending=False).assign(roi=lambda d: d["pnl"] / d["cost"]).drop(columns="first"), hide_index=True,
                     width="stretch", column_config={
            "day": "Day", "orders": "Filled orders", "matches": "Matches", "cost": st.column_config.NumberColumn("Cost", format="dollar"),
            "pnl": st.column_config.NumberColumn("P&L", format="dollar"), "roi": st.column_config.NumberColumn("ROI", format="percent")})
    recent = orders.sort_values("created_ts", ascending=False).head(50).assign(
        time=lambda d: pd.to_datetime(d["created_ts"], unit="s", utc=True))
    st.markdown("**Last 50 orders**")
    st.dataframe(recent[["time", "ticker", "status", "price", "count", "fill_count", "avg_fill_price", "cost",
                         "latency_ms", "error", "result", "pnl"]], hide_index=True, width="stretch", column_config={
        "time": st.column_config.DatetimeColumn("Time (UTC)", format="MMM D HH:mm:ss"), "status": "Status",
        "price": st.column_config.NumberColumn("Limit", format="%.2f"), "count": "Sent", "fill_count": "Filled",
        "avg_fill_price": st.column_config.NumberColumn("Avg price", format="%.3f"),
        "cost": st.column_config.NumberColumn("Cost", format="dollar"),
        "latency_ms": st.column_config.NumberColumn("ms", format="%.0f"), "error": "Error / held by",
        "result": "Result", "pnl": st.column_config.NumberColumn("P&L", format="dollar")})


def shadow_view(orders: pd.DataFrame) -> None:
    """What a live bot would have sent (shadow.py). Nothing is ever sent; fills are simulated against the real book."""
    if orders.empty:
        return
    st.subheader("Shadow mode: what a live bot would send")
    st.caption("A dry run of a real-money bot with small limits, on the same signals as the paper bot. Each order is the "
               "exact Kalshi request it would send (an immediate-or-cancel buy at the signal price); the fill is simulated "
               "against the order book read at that moment. **Nothing is sent.**")
    sent = orders[orders["status"] == "would_send"]
    filled = sent[sent["filled_count"].fillna(0) > 0]
    done = filled[filled["settled_ts"].notna()]
    blocked = orders[orders["status"] == "blocked"]
    row = st.container(horizontal=True, gap="medium")
    row.metric("Orders it would send", len(sent), f"{len(blocked)} blocked by limits", delta_color="off", delta_arrow="off")
    row.metric("Filled", f"{len(filled) / len(sent):.0%}" if len(sent) else "–",
               f"{int(filled['filled_count'].sum())} of {int(sent['intended_count'].fillna(0).sum())} contracts",
               delta_color="off", delta_arrow="off")
    row.metric("Spent", f"${filled['cost'].sum():,.2f}", f"${filled.loc[filled['settled_ts'].isna(), 'cost'].sum():,.2f} open",
               delta_color="off", delta_arrow="off")
    row.metric("Settled P&L", _cents(done["pnl"].sum()) if len(done) else "–",
               f"ROI {done['pnl'].sum() / done['cost'].sum():+.1%} on {len(done)}" if len(done) else "nothing settled yet",
               delta_color="off", delta_arrow="off")
    if len(blocked):
        reasons = blocked["block_reason"].value_counts().rename_axis("reason").reset_index(name="orders")
        st.markdown("**Why orders were blocked**")
        st.dataframe(reasons, hide_index=True, width="stretch")
    recent = orders.sort_values("created_ts", ascending=False).head(50).assign(
        time=lambda d: pd.to_datetime(d["created_ts"], unit="s", utc=True))
    st.dataframe(recent[["time", "side_name", "status", "block_reason", "limit_price", "intended_count", "filled_count",
                         "cost", "result", "pnl"]], hide_index=True, width="stretch", column_config={
        "time": st.column_config.DatetimeColumn("Time (UTC)", format="MMM D HH:mm:ss"), "side_name": "Buy",
        "status": "Decision", "block_reason": "Blocked by",
        "limit_price": st.column_config.NumberColumn("Limit", format="%.2f"),
        "intended_count": "Wanted", "filled_count": "Filled",
        "cost": st.column_config.NumberColumn("Cost", format="dollar"), "result": "Result",
        "pnl": st.column_config.NumberColumn("P&L", format="dollar")})


def beat_age(beat: dict | None) -> float | None:
    """Seconds since the bot's last heartbeat (feed_status, source "lagtrader"), or None if it never wrote one."""
    if not beat or not beat.get("updated_ts"):
        return None
    return (pd.Timestamp.now(tz="UTC") - pd.to_datetime(beat["updated_ts"], utc=True, format="ISO8601")).total_seconds()


def lag_view(sessions: pd.DataFrame, trades: pd.DataFrame, load_quotes: Callable[[str, float | None], pd.DataFrame],
             path: str | None = None, load_marks: Callable[[list[str]], pd.DataFrame] | None = None,
             beat: dict | None = None) -> None:
    """One session, or (default) all of them: P&L and positions over every fill since the start, while the board,
    stretches and charts show the current session. Sessions roll daily, so one session is only one day."""
    if sessions.empty:
        st.info("No lag-test sessions found in any database here. Start one with "
                "`caffeinate -i python lagtrader.py --seconds 3600` and pick `lag_trades.db` in the sidebar.")
        return
    starts = sessions.set_index("run_id")["start"].sort_values()
    runs = list(starts.index)[::-1]
    top = st.container(horizontal=True, gap="medium", vertical_alignment="bottom")
    span = (sessions["last"].max() - sessions["start"].min()) / 86400
    current = [r for r in runs if starts[r] >= RULES_SINCE]
    options = ([SINCE_RULES] if current else []) + [ALL_SESSIONS, *runs]
    pick = top.selectbox("Session", options, index=0, format_func=lambda r: (
        f"Since {RULES_LABEL}: {len(current)} session{'s' if len(current) != 1 else ''}" if r == SINCE_RULES else
        f"All {len(runs)} sessions ({span:.1f} days)" if r == ALL_SESSIONS else
        f"{r} · started {pd.to_datetime(starts[r], unit='s', utc=True):%b %d %H:%M} UTC"))
    every = pick in (ALL_SESSIONS, SINCE_RULES)
    scope = current if pick == SINCE_RULES else runs
    run = runs[0] if every else pick          # quotes: the current session when viewing a group
    lag_trades = trades[trades["run_id"].isin(set(scope if every else runs))] if len(trades) else trades
    t = lag_trades if every else (lag_trades[lag_trades["run_id"] == run] if len(lag_trades) else lag_trades)
    window = top.selectbox("Quotes", list(WINDOWS), index=1,
                           help="How much of the session's quote history to load for the board, stretches and chart. "
                                "P&L and positions always cover every fill.")
    info = sessions.set_index("run_id").loc[run]
    since = None if WINDOWS[window] is None else max(info["start"], info["last"] - WINDOWS[window])
    q = _names(load_quotes(run, since), t)
    # Every game the bot covers, not only those in the loaded window: the schedule decides what's live (LoL can go a
    # day without a linked match), and the filter shouldn't change with it.
    games = sorted(set(GAME_NAMES.values()) | set(q["game"]) | (set(t["ticker"].map(game_of)) if len(t) else set()))
    # Own full-width row: in the shared row the box was too narrow to show more than two game tags.
    shown = st.multiselect("Games", games, default=games, help="Every table and number below follows this filter")
    lo = top.number_input("Min edge", value=1.0, step=0.5, format="%.1f", help="% after fees, same as --min-edge") / 100
    hi = top.number_input("Max edge", value=4.0, step=0.5, format="%.1f", help="% after fees, same as --max-edge") / 100

    last_all = info["last"]
    age = time.time() - last_all
    dur = last_all - info["start"]
    ended_at = pd.to_datetime(last_all, unit="s", utc=True)
    if run != runs[0]:
        st.info(f"Session `{run}` ended at {ended_at:%b %d %H:%M} UTC after {dur / 60:.0f} min. "
                f"The latest is `{runs[0]}` (top of the Session list).")
    elif age <= STALE_AFTER_S:
        st.success(f"Session `{run}` is running · last quote {age:.0f}s ago · {dur / 60:.0f} min so far")
    elif beat_age(beat) is not None and beat_age(beat) <= STALE_AFTER_S:
        # The bot is alive (heartbeat) but has nothing to quote: no Polymarket match linked to Kalshi right now.
        st.info(f"Bot running (checked in {beat_age(beat):.0f}s ago), but no match is linked between Polymarket and "
                f"Kalshi right now: {int(beat.get('target_fixtures') or 0)} Polymarket matches in the window, "
                f"{int(beat.get('linked_markets') or 0)} on Kalshi. Last quote {age / 60:.0f} min ago; it re-checks "
                "every 5 min and resumes on its own.")
    else:
        st.warning(f"Session `{run}` isn't writing: last quote {age / 60:.0f} min ago, after {dur / 60:.0f} min"
                   + (f", and the bot last checked in {beat_age(beat) / 60:.0f} min ago" if beat_age(beat) else "")
                   + ". It may have stopped: see `deploy/status.sh`.")

    q = q[q["game"].isin(shown)]
    if q.empty:
        st.info("No quotes for the selected games.")
        return
    board = q[q["ts"] >= last_all - LIVE_WINDOW_S].sort_values("ts").groupby("ticker").tail(1)
    latest = q.sort_values("ts").groupby("ticker").tail(1)
    if len(t):
        t = t.assign(game=t["ticker"].map(game_of))
        t = t[t["game"].isin(shown)]
    if every and load_marks is not None and len(t):     # older fills are marked by their market's last quote
        older = sorted(set(t["ticker"]) - set(latest["ticker"]))
        if older:
            latest = pd.concat([latest, load_marks(older)], ignore_index=True)
    t = mark_positions(t, latest)
    ep = lagtrader.opportunity_episodes(tradable_quotes(q), lo, hi)
    ep = ep.assign(game=ep["ticker"].map(game_of)) if len(ep) else ep.assign(game=[])
    results = st.session_state.get("lag_results", {})

    live_board = board[board["in_play"] == 1]
    now_games = ", ".join(f"{g} ({n} match{'es' if n > 1 else ''})"
                          for g, n in live_board.groupby("game")["event_id"].nunique().items()) or "none"
    soon = board.loc[board["in_play"] == 0, "event_id"].nunique()
    st.markdown(f"**Trading now:** {now_games} &nbsp;·&nbsp; in-play matches linked between Polymarket and Kalshi"
                + (f" &nbsp;·&nbsp; {soon} more starting within 2h (logged, not traded)" if soon else ""))
    row = st.container(horizontal=True, gap="medium")
    row.metric("Markets on the board", board["ticker"].nunique(), f"{board['event_id'].nunique()} matches",
               delta_color="off", delta_arrow="off")
    row.metric("Quotes logged", f"{int(info['quotes']):,}",
               f"{q['event_id'].nunique()} matches in the {window.lower()}" if WINDOWS[window] else
               f"{q['event_id'].nunique()} matches seen", delta_color="off", delta_arrow="off")
    row.metric("Would-buy stretches", f"{len(ep):,}", f"{ep['event_id'].nunique()} matches" if len(ep) else None,
               delta_color="off", delta_arrow="off")
    row.metric("Paper fills" + ((" (since rules)" if pick == SINCE_RULES else " (all sessions)") if every else ""),
               len(t), f"${t['total_cost'].sum():,.2f} cost",
               delta_color="off", delta_arrow="off")
    if pick == SINCE_RULES:
        st.caption(f"P&L, positions and fills count only the {len(current)} session(s) since the {RULES_LABEL} went live "
                   f"({pd.to_datetime(RULES_SINCE, unit='s', utc=True):%b %d %H:%M} UTC). Earlier results are under "
                   f"**All sessions**. The board, stretches and price chart are the current session (`{run}`).")
    elif every:
        st.caption(f"P&L, positions and fills cover all {len(runs)} sessions. The board, would-buy stretches, price "
                   f"chart and quote counts are the current session (`{run}`); pick one in Session to see its own.")
    else:
        all_sessions_line(trades, sessions)
    pnl_view(t, path, None if every else run)
    games_view(q, board, ep, t)

    st.subheader("Live board")
    st.caption("Latest comparison for every linked Kalshi market: in-play ones the bot trades, plus matches starting "
               "within 2h, which are logged for replay only. Polymarket is the order-book mid; edge is what buying "
               "the Kalshi ask is worth after Kalshi's fee if Polymarket is right.")
    if board.empty:
        st.info("Nothing quoted in the last 2 minutes of data.")
    else:
        b = board.assign(gap=board["fair_prob"] - board["kalshi_ask"], ago=last_all - board["ts"],
                         status=[_status(r["edge"], lo, hi, r["in_play"], r["poly_spread"], r["fair_prob"])
                                 for r in board.to_dict("records")])
        b = b.sort_values(["game", "match_title", "side"])
        st.dataframe(b[["game", "match_title", "side", "status", "fair_prob", "kalshi_ask", "kalshi_bid", "gap", "edge",
                        "ask_size", "poly_spread", "ago", "ticker"]], hide_index=True, width="stretch",
                     column_config={
                         "game": "Game", "match_title": "Match", "side": "Side", "status": "Status",
                         "fair_prob": st.column_config.NumberColumn("Polymarket", format="percent"),
                         "kalshi_ask": st.column_config.NumberColumn("Kalshi ask", format="percent"),
                         "kalshi_bid": st.column_config.NumberColumn("Kalshi bid", format="percent"),
                         "gap": st.column_config.NumberColumn("Gap", format="percent", help="Polymarket − Kalshi ask"),
                         "edge": st.column_config.NumberColumn("Edge after fee", format="percent"),
                         "ask_size": st.column_config.NumberColumn("Ask size", format="%d"),
                         "poly_spread": st.column_config.NumberColumn("Poly spread", format="percent"),
                         "ago": st.column_config.NumberColumn("Updated", format="%.0f s before last"),
                         "ticker": "Kalshi ticker"})

    st.subheader("Trades it would have taken")
    st.caption(f"Each row is a stretch where an in-play market's ask stayed between {lo:.1%} and {hi:.1%} edge after "
               f"fees, with Polymarket's spread at most {BOT_MAX_SPREAD * 100:.0f}c and its chance for that side at least "
               f"{BOT_MIN_SIDE_FAIR:.0%} (underdogs are skipped from Nov 12): one buy opportunity. *Paper fill* says whether the bot actually traded it (Kelly sizing, the "
               "per-market cap and the re-check after latency can stop it). Results need **Fetch results** below.")
    if ep.empty:
        st.info("No ask has been inside the band yet.")
    else:
        fills = t.assign(fts=(pd.to_datetime(t["fill_ts"], utc=True, format="ISO8601") - pd.Timestamp(0, tz="UTC"))
                         / pd.Timedelta(seconds=1)) if len(t) else t
        def filled(r):
            if fills.empty:
                return False
            f = fills[(fills["ticker"] == r["ticker"]) & (fills["fts"] >= r["start"] - 5) & (fills["fts"] <= r["end"] + 10)]
            return len(f) > 0
        e = ep.assign(when=pd.to_datetime(ep["start"], unit="s", utc=True), filled=[filled(r) for r in ep.to_dict("records")])
        side_names = q.drop_duplicates("ticker").set_index("ticker")
        e["match_title"] = e["ticker"].map(side_names["match_title"])
        e["side"] = e["ticker"].map(side_names["side"])
        e["result"] = e["ticker"].map(lambda tk: {"yes": "Won", "no": "Lost"}.get(results.get(tk), "Open"))
        cost = e["entry_ask"] + engine.KALSHI_TAKER_FEE_RATE * e["entry_ask"] * (1 - e["entry_ask"])
        e["ret"] = (e["result"] == "Won") / cost - 1
        e.loc[e["result"] == "Open", "ret"] = float("nan")
        st.dataframe(e.sort_values("start", ascending=False)[
            ["when", "game", "match_title", "side", "entry_ask", "fair_at_entry", "first_edge", "best_edge", "duration_s",
             "entry_size", "filled", "result", "ret"]], hide_index=True, width="stretch",
            column_config={
                "when": st.column_config.DatetimeColumn("Started (UTC)", format="HH:mm:ss"),
                "game": "Game", "match_title": "Match", "side": "Buy",
                "entry_ask": st.column_config.NumberColumn("Kalshi ask", format="percent"),
                "fair_at_entry": st.column_config.NumberColumn("Polymarket", format="percent"),
                "first_edge": st.column_config.NumberColumn("Edge", format="percent"),
                "best_edge": st.column_config.NumberColumn("Best edge", format="percent"),
                "duration_s": st.column_config.NumberColumn("Lasted", format="%.0f s"),
                "entry_size": st.column_config.NumberColumn("Ask size", format="%d"),
                "filled": st.column_config.CheckboxColumn("Paper fill"),
                "result": "Result",
                "ret": st.column_config.NumberColumn("1-contract return", format="percent")})
        done = e[e["result"] != "Open"]
        if len(done):
            st.caption(f"Resolved stretches: {len(done)} on {done['event_id'].nunique()} matches, mean 1-contract return "
                       f"{done['ret'].mean():+.1%} after fees. Stretches on one match are correlated: count matches.")

    st.subheader("Prices over time")
    labels = (q.drop_duplicates("ticker").set_index("ticker")
              .apply(lambda r: f"{r['game']} · {r['side']} · {r['match_title']}", axis=1))
    order = list(ep["ticker"].value_counts().index) + [tk for tk in labels.index if tk not in set(ep["ticker"])]
    pick = st.selectbox("Market", order, format_func=lambda tk: labels.get(tk, tk))
    m = q[q["ticker"] == pick].sort_values("ts")
    m = m.assign(time=pd.to_datetime(m["ts"], unit="s", utc=True),
                 buy_below=[engine.limit_price_for_edge(f, lo) if 0 < f < 1 else None for f in m["fair_prob"]])
    long = m.melt(id_vars=["time", "edge"], value_vars=["fair_prob", "kalshi_ask", "kalshi_bid", "buy_below"],
                  var_name="line", value_name="price").dropna(subset=["price"])
    names = {"fair_prob": "Polymarket mid", "kalshi_ask": "Kalshi ask", "kalshi_bid": "Kalshi bid",
             "buy_below": f"Buy if ask ≤ ({lo:.0%} edge)"}
    long["line"] = long["line"].map(names)
    color = alt.Color("line:N", title=None, legend=alt.Legend(orient="top"),
                      scale=alt.Scale(domain=list(names.values()), range=[SERIES, KALSHI, "#f2b38f", MUTED]))
    base = alt.Chart(long).encode(x=alt.X("time:T", title="UTC", scale=alt.Scale(type="utc"), axis=alt.Axis(format="%H:%M")),
                                  y=alt.Y("price:Q", title="Price (chance of winning)", axis=alt.Axis(format="%"),
                                          scale=alt.Scale(zero=False)), color=color,
                                  tooltip=[alt.Tooltip("time:T", format="%H:%M:%S UTC", formatType="utc"), "line:N",
                                           alt.Tooltip("price:Q", format=".1%"), alt.Tooltip("edge:Q", format="+.1%")])
    lines = base.mark_line(interpolate="step-after", strokeWidth=1.8).encode(
        strokeDash=alt.condition(alt.datum.line == names["buy_below"], alt.value([4, 3]), alt.value([1, 0])))
    layers = [lines]
    mf = t[t["ticker"] == pick] if len(t) else t
    if len(mf):
        pts = mf.assign(time=pd.to_datetime(mf["fill_ts"], utc=True, format="ISO8601"))
        layers.append(alt.Chart(pts).mark_point(shape="triangle-up", size=140, filled=True, color=GAIN).encode(
            x=alt.X("time:T", scale=alt.Scale(type="utc")), y="fill_price:Q",
            tooltip=[alt.Tooltip("time:T", format="%H:%M:%S UTC", formatType="utc"), alt.Tooltip("fill_price:Q", format=".2f"),
                     "contracts:Q", alt.Tooltip("edge:Q", format="+.1%")]))
    st.altair_chart(alt.layer(*layers).properties(height=320), width="stretch")
    st.caption("Green triangles are paper fills. The bot buys when the Kalshi ask drops under the dashed line "
               "(and stays under the max-edge cap).")

    st.subheader("Grade")
    if st.button("Fetch results from Kalshi", help="One free Kalshi call per market in this session"):
        from kalshi_client import KalshiRestClient
        rest = KalshiRestClient()
        got = dict(results)
        for tk in q["ticker"].unique():
            if got.get(tk) in ("yes", "no"):
                continue
            try:
                got[tk] = rest.get_market(tk).get("result")
            except Exception as exc:  # one bad market shouldn't hide the rest
                st.caption(f"{tk}: {exc}")
        st.session_state["lag_results"] = got
        results = got
    if results:
        g = lagtrader.grade_quotes(q, results, bands=[-1, 0, 0.01, 0.02, 0.04, 0.06, 0.10, 10])
        done = sum(results.get(tk) in ("yes", "no") for tk in q["ticker"].unique())
        st.caption(f"{done} of {q['ticker'].nunique()} markets resolved. Every logged ask, one 1-contract buy per "
                   "market per minute, held to the result, after Kalshi's fee.")
        if g.empty:
            st.info("No resolved markets yet: matches settle after they finish.")
        else:
            st.dataframe(g, hide_index=True, width="stretch", column_config={
                "edge band": "Edge band", "quotes": "Quotes", "matches": "Matches",
                "exp_edge": st.column_config.NumberColumn("Expected edge", format="percent"),
                "realised": st.column_config.NumberColumn("Realised return", format="percent"),
                "t (by match)": st.column_config.NumberColumn("t (by match)", format="%.2f")})


# --------------------------------------------------------------------------
# Polymarket US logger (pmus_logger.py): does a gap last long enough to buy?
# --------------------------------------------------------------------------

def pmus_db() -> str | None:
    env = os.environ.get("DASHBOARD_PMUS_DB")
    if env:
        return env if os.path.exists(env) else None
    found = [p for p in glob.glob("pmus*.db") if os.path.exists(p)]
    return max(found, key=db_mtime) if found else None


@st.cache_data(ttl=5, show_spinner=False, max_entries=2)
def load_pmus(path: str, mtime: float) -> dict:
    with PmusDB(path) as db:
        now = time.time()
        return {"status": db.status(), "signals": db.signals(), "recent": db.recent(now - 60), "sizes": db.sizes(now - 86400),
                "matches": db.matches(), "paper": db.paper(), "paper_one_side": db.paper(one_side=True), "quick": db.quick(), "quick_start": db.quick_start(), "cut": db.cut(), "cut_start": db.cut_start(),
                "pre_paper": db.pre_paper(), "pre_live": db.pre_paper(live_sized=True), "pre_start": db.pre_start(), "pre_sizes": db.conn.execute(
                    "SELECT COUNT(*), COUNT(DISTINCT cid) FROM pmus_pre_quotes").fetchone() + db.conn.execute(
                    "SELECT COUNT(*) FROM pmus_pre_sizes").fetchone(),
                "orders": pmus_trader.OrderDB(db.conn).frame()}


@st.cache_data(ttl=5, show_spinner=False, max_entries=2)
def load_pmus_quotes(path: str, cid: str, mtime: float) -> pd.DataFrame:
    with PmusDB(path) as db:
        q = db.quotes(cid)
    return q[q["ts"] >= q["ts"].max() - 3600] if len(q) else q


def pmus_age(status: dict | None) -> float | None:
    return None if not status else time.time() - status["updated_ts"]


def pmus_verdict_line(v: dict) -> tuple[str, str]:
    """(short label, one sentence) for the fixed rule's state."""
    if v["verdict"] == "PASS":
        return "PASS", f"Passed at look {v['look']}: gaps lasted and kept value. This earns a paper test on match results, nothing more."
    if v["verdict"] == "FAIL":
        return "FAIL", f"Failed at look {v['look']}: what's left after a second isn't worth {pmus_score.MIN_LEFT:.0%}."
    return "Collecting", (f"Day {v['days']:.1f} of {pmus_score.MIN_DAYS:.0f}, {v['matches']} of {pmus_score.MIN_MATCHES} matches with a fill. "
                          f"No decision before both are reached (final look at day {pmus_score.MAX_DAYS:.0f}).")


def paper_verdict_line(v: dict) -> tuple[str, str]:
    if v["verdict"] == "PASS":
        return "PASS", f"Passed on match results (look at {v['look']} matches). Real money would still need the price rule to pass and your decision."
    if v["verdict"] == "FAIL":
        return "FAIL", f"Failed on match results (look at {v['look']} matches)."
    nxt = next((n for n in pmus_paper.LOOKS if v["matches"] < n), pmus_paper.LOOKS[-1])
    return "Collecting", f"{v['matches']} of {nxt} settled matches to the next look, day {v['days']:.1f} of {pmus_paper.MAX_DAYS:.0f}."


def paper_view(t: pd.DataFrame, start: float, one: pd.DataFrame | None = None) -> None:
    """The $1,000 paper account (pmus_paper.py), with the one-side-per-match version beside it."""
    st.caption(f"Pretend buys of every gap that was still there a second later: the contracts actually on offer (at most {pmus_paper.MAX_CONTRACTS}, or "
               f"{pmus_paper.FALLBACK} when the size is unknown), at most ${pmus_paper.MATCH_CAP:.0f} open per match, held to the result, after the rebated fee. "
               "Updated about every 5 minutes. It ignores our own effect on prices and other bots. Rules fixed before any trade settled (`pmus_paper.py`).")
    s, full = pmus_paper.stats(t), pmus_paper.stats(t, "pnl_full", "full_cost")
    label, text = paper_verdict_line(pmus_paper.verdict(t, start, time.time()))
    (st.success if label == "PASS" else st.error if label == "FAIL" else st.info)(f"**{label}.** {text}")
    if t.empty:
        st.caption("No paper trade yet.")
        return
    open_ = t[t["status"] == "open"]
    cash = pmus_paper.BANKROLL + s["pnl"] - open_["cost"].sum()
    row = st.container(horizontal=True, gap="medium")
    row.metric("Paper P&L (settled)", _cents(s["pnl"]), f"ROI {s['roi']:+.1%} ± {s['se']:.1%}, {s['matches']} matches" if s["matches"] > 1 else f"{s['matches']} matches",
               delta_color="off", delta_arrow="off", help="± is one standard error by match")
    row.metric("Paper trades", len(t), f"${t['cost'].sum():,.2f} bought", delta_color="off", delta_arrow="off")
    row.metric("Open", f"${open_['cost'].sum():,.2f}", f"${cash:,.2f} cash", delta_color="off", delta_arrow="off")
    row.metric("Typical trade", f"{t['contracts'].median():.0f} contracts", f"{t['size_seen'].notna().mean():.0%} with a size reading", delta_color="off", delta_arrow="off")
    row.metric("Without the fee rebate", _cents(full["pnl"]) if full["matches"] else "–", "same trades, full fee", delta_color="off", delta_arrow="off")
    if one is not None:
        o = pmus_paper.stats(one)
        ov = pmus_paper.verdict(one, start, time.time())["verdict"]
        st.caption(f"**One side per match** (what Polymarket US allows, and what the trader does: no buying the other team while holding one): "
                   f"{len(one)} trades ({len(t) - len(one)} fewer), settled P&L {_cents(o['pnl'])}"
                   + (f", ROI {o['roi']:+.1%} ± {o['se']:.1%} on {o['matches']} matches" if o["matches"] > 1 else "")
                   + f"; same rule: {ov}. The account above stays the verdict of record (its rule was fixed first).")
    d = t[t["status"] == "settled"].sort_values("result_ts")
    if len(d):
        d = d.assign(time=pd.to_datetime(d["result_ts"], unit="s", utc=True), balance=pmus_paper.BANKROLL + d["pnl"].cumsum())
        st.altair_chart(alt.Chart(d).mark_line(interpolate="step-after", strokeWidth=2, color=KALSHI).encode(
            x=alt.X("time:T", title="Settled (UTC)", scale=alt.Scale(type="utc")), y=alt.Y("balance:Q", title="Settled balance ($)", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("time:T", format="%b %d %H:%M", formatType="utc"), "title:N", alt.Tooltip("pnl:Q", format="+.2f"), alt.Tooltip("balance:Q", format=",.2f")]
        ).properties(height=200), width="stretch")
    x = t.sort_values("ts", ascending=False).head(50)
    x = x.assign(when=pd.to_datetime(x["ts"], unit="s", utc=True), buy=x["name0"].where(x["side"] == 0, x["name1"]))
    st.dataframe(x[["when", "game", "buy", "price", "contracts", "size_seen", "cost", "status", "pnl"]], hide_index=True, width="stretch", column_config={
        "when": st.column_config.DatetimeColumn("Bought (UTC)", format="MMM D HH:mm:ss"), "game": "Game", "buy": "Buy",
        "price": st.column_config.NumberColumn("Price", format="%.2f"), "contracts": "Contracts", "size_seen": st.column_config.NumberColumn("On offer", format="%.0f"),
        "cost": st.column_config.NumberColumn("Cost", format="dollar"), "status": "Status", "pnl": st.column_config.NumberColumn("P&L", format="dollar")})


def quick_verdict_line(v: dict) -> tuple[str, str]:
    if v["verdict"] == "PASS":
        return "PASS", f"Passed at look {v['look']}: the gap could be bought and sold back at a profit on paper. Real money still needs your decision."
    if v["verdict"] == "FAIL":
        return "FAIL", f"Failed at look {v['look']}: selling after 3 minutes doesn't clear {pmus_quick.MIN_ROI:.0%}."
    nxt = next((n for n in pmus_quick.LOOKS if v["matches"] < n), pmus_quick.LOOKS[-1])
    return "Collecting", (f"Day {v['days']:.1f}, {v['matches']} of {nxt} matches bought. No decision before day {pmus_quick.MIN_DAYS:.0f} "
                          f"(last one at day {pmus_quick.MAX_DAYS:.0f}).")


def quick_table(t: pd.DataFrame) -> None:
    x = t.sort_values("ts", ascending=False).head(50)
    x = x.assign(when=pd.to_datetime(x["ts"], unit="s", utc=True), buy=x["name0"].where(x["side"] == 0, x["name1"]), held=x["exit_ts"] - x["ts"])
    st.dataframe(x[["when", "game", "buy", "price", "contracts", "bid", "held", "status", "pnl"]], hide_index=True, width="stretch", column_config={
        "when": st.column_config.DatetimeColumn("Bought (UTC)", format="MMM D HH:mm:ss"), "game": "Game", "buy": "Buy",
        "price": st.column_config.NumberColumn("Bought at", format="%.2f"), "contracts": "Contracts", "bid": st.column_config.NumberColumn("Bid when sold", format="%.2f"),
        "held": st.column_config.NumberColumn("Held", format="%.0f s"), "status": "Status", "pnl": st.column_config.NumberColumn("P&L", format="dollar")})


def quick_view(t: pd.DataFrame, start: float | None) -> None:
    """The quick-sell paper account (pmus_quick.py)."""
    if start is None:
        st.info("Not set up in this database yet: the logger starts it on its next run.")
        return
    st.caption(f"The same pretend buys, sold on Polymarket US {pmus_quick.HOLD_S / 60:.0f} minutes later at the price someone was bidding, after both fees. Only matches scheduled "
               f"to start after {pd.to_datetime(start, unit='s', utc=True):%b %d %H:%M} UTC count, because 3 minutes was chosen from earlier ones. If no one bids, the trade is "
               "held to the result. Rules fixed before any counted trade (`pmus_quick.py`).")
    label, text = quick_verdict_line(pmus_quick.verdict(t, start, time.time()))
    (st.success if label == "PASS" else st.error if label == "FAIL" else st.info)(f"**{label}.** {text}")
    if t.empty:
        st.caption("No counted trade yet: no match scheduled after that time has had a gap.")
        return
    s, full = pmus_quick.stats(t), pmus_quick.stats(t, "pnl_full", "full_cost")
    row = st.container(horizontal=True, gap="medium")
    row.metric("Quick-sell P&L", _cents(s["pnl"]), f"ROI {s['roi']:+.1%} ± {s['se']:.1%}, {s['matches']} matches" if s["matches"] > 1 else f"{s['matches']} matches",
               delta_color="off", delta_arrow="off", help="± is one standard error by match")
    n = t["status"].value_counts()
    row.metric("Quick-sell trades", len(t), f"{n.get('sold', 0)} sold, {n.get('held', 0)} held to the result, {n.get('open', 0)} open", delta_color="off", delta_arrow="off")
    row.metric("Money traded", f"${t['cost'].sum():,.2f}", "bought so far", delta_color="off", delta_arrow="off")
    row.metric("Quick-sell without the rebate", _cents(full["pnl"]) if full["matches"] else "–", "same trades, full fees", delta_color="off", delta_arrow="off")
    d = pmus_quick.closed(t).sort_values("exit_ts")
    if len(d):
        d = d.assign(time=pd.to_datetime(d["exit_ts"], unit="s", utc=True), balance=pmus_paper.BANKROLL + d["pnl"].cumsum())
        st.altair_chart(alt.Chart(d).mark_line(interpolate="step-after", strokeWidth=2, color=SERIES).encode(
            x=alt.X("time:T", title="Closed (UTC)", scale=alt.Scale(type="utc")), y=alt.Y("balance:Q", title="Balance ($)", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("time:T", format="%b %d %H:%M", formatType="utc"), "title:N", alt.Tooltip("pnl:Q", format="+.2f"), alt.Tooltip("balance:Q", format=",.2f")]
        ).properties(height=190), width="stretch")
    quick_table(t)


def cut_verdict_line(v: dict) -> tuple[str, str]:
    if v["verdict"] == "PASS":
        return "PASS", f"Passed at look {v['look']}. Real money would still need your decision."
    if v["verdict"] == "FAIL":
        return "FAIL", f"Failed at look {v['look']}."
    nxt = next((n for n in pmus_cut.LOOKS if v["matches"] < n), pmus_cut.LOOKS[-1])
    return "Collecting", (f"Day {v['days']:.1f}, {v['matches']} of {nxt} matches bought. No decision before day {pmus_cut.MIN_DAYS:.0f} "
                          f"(last one at day {pmus_cut.MAX_DAYS:.0f}).")


def cut_view(t: pd.DataFrame, start: float | None) -> None:
    """The cut-losers paper account (pmus_cut.py)."""
    if start is None:
        st.info("Not set up in this database yet: the logger starts it on its next run.")
        return
    st.caption(f"The same pretend buys. {pmus_quick.HOLD_S / 60:.0f} minutes later, a trade that would sell at a loss is sold; one in profit is held to the result. "
               f"Only matches scheduled to start after {pd.to_datetime(start, unit='s', utc=True):%b %d %H:%M} UTC count. Results depend on who wins, so this is "
               "noisy: expect hundreds of matches before it can decide. Rules fixed before any counted trade (`pmus_cut.py`).")
    label, text = cut_verdict_line(pmus_cut.verdict(t, start, time.time()))
    (st.success if label == "PASS" else st.error if label == "FAIL" else st.info)(f"**{label}.** {text}")
    if t.empty:
        st.caption("No counted trade yet: no match scheduled after that time has had a gap.")
    else:
        s, full = pmus_cut.stats(t), pmus_cut.stats(t, "pnl_full", "full_cost")
        n = t["status"].value_counts()
        row = st.container(horizontal=True, gap="medium")
        row.metric("Cut-losers P&L", _cents(s["pnl"]), f"ROI {s['roi']:+.1%} ± {s['se']:.1%}, {s['matches']} matches" if s["matches"] > 1 else f"{s['matches']} matches",
                   delta_color="off", delta_arrow="off", help="± is one standard error by match")
        row.metric("Cut-losers trades", len(t), f"{n.get('sold', 0)} cut, {n.get('held', 0)} held to the result, {n.get('open', 0)} open", delta_color="off", delta_arrow="off")
        row.metric("Cut-losers without the rebate", _cents(full["pnl"]) if full["matches"] else "–", "same trades, full fees", delta_color="off", delta_arrow="off")
        quick_table(t)


def pmus_trader_metrics(o: pd.DataFrame, mode: str, now: float | None = None, since: float = 0.0) -> dict | None:
    """Orders, fills, P&L and room to the stops for one mode of the Polymarket US trader (pmus_orders), counting orders
    sent at or after `since`."""
    g = o[(o["mode"] == mode) & (o["ts"] >= since)] if len(o) else o
    if g is None or g.empty:
        return None
    now = time.time() if now is None else now
    lim = pmus_trader.PmusLimits()
    att, f = g[g["status"] != "blocked"], g[g["status"] == "filled"]
    s = f[f["settled_ts"].notna()]
    by = s.groupby("cid")[["pnl", "cost"]].sum()
    n, cost = len(by), float(by["cost"].sum())
    roi = float(by["pnl"].sum()) / cost if cost else 0.0
    se = float((((by["pnl"] - roi * by["cost"]) ** 2).sum() * n / max(n - 1, 1)) ** 0.5 / cost) if cost and n > 1 else float("nan")
    day0 = pd.Timestamp(now, unit="s", tz="UTC").normalize().timestamp()
    today = float(s.loc[s["settled_ts"] >= day0, "pnl"].sum())
    total = float(s["pnl"].sum())
    return {"orders": len(att), "filled": len(f), "fill_rate": len(f) / len(att) if len(att) else float("nan"),
            "bought": float(f["cost"].sum()), "total": total, "matches": n, "roi": roi, "se": se, "today": today,
            "open": float(f.loc[f["settled_ts"].isna(), "cost"].sum()), "fees": float(f["fee"].sum()),
            "to_daily_stop": lim.max_daily_loss + today,
            "to_stop": lim.max_total_loss + float(s.loc[s["ts"] >= lim.stage_start, "pnl"].sum()) - float(f.loc[f["settled_ts"].isna(), "cost"].sum()),
            "unknown": int(g["status"].isin(["error", "pending"]).sum()), "rejected": int((g["status"] == "rejected").sum()),
            "blocked": g.loc[g["status"] == "blocked", "block_reason"].value_counts().head(5).to_dict(),
            "last": float(att["ts"].max()) if len(att) else None}


HELD_BACK = {"holds_other_side": "already holds the other team", "match cap": "match limit reached", "open cap": "open limit reached",
             "daily loss": "daily loss stop", "total loss room": "no room left before the total-loss stop", "daily order cap": "daily order limit", "stop file": "stop file", "market paused": "market paused",
             "rebate ended": "rebate ended", "no_limit": "no price clears the edge", "size": "under 1 contract", "first gap only": "match already has its one buy", "at 1% target": "match already holds its 1% of equity", "kelly": "already at its Kelly size (or the edge is too small for a contract)"}


def held_back(blocked: dict) -> str:
    return "Held back: " + ", ".join(f"{HELD_BACK.get(k, k)} ({v})" for k, v in blocked.items())


def pmus_orders_table(o: pd.DataFrame, n: int = 50) -> None:
    last = o[o["status"] != "blocked"].sort_values("ts", ascending=False).head(n)
    if last.empty:
        return
    last = last.assign(when=pd.to_datetime(last["ts"], unit="s", utc=True))
    st.dataframe(last[["when", "mode", "game", "slug", "fair", "ask", "limit_cost", "status", "fill_qty", "fill_px", "cost", "pnl"]],
                 hide_index=True, width="stretch", column_config={
        "when": st.column_config.DatetimeColumn("Sent (UTC)", format="MMM D HH:mm:ss"), "mode": "Mode", "game": "Game", "slug": "Market",
        "fair": st.column_config.NumberColumn("Global", format="percent"), "ask": st.column_config.NumberColumn("US ask", format="percent"),
        "limit_cost": st.column_config.NumberColumn("Limit", format="%.2f"), "status": "Status",
        "fill_qty": st.column_config.NumberColumn("Contracts", format="%.2f"), "fill_px": st.column_config.NumberColumn("Price", format="%.2f"),
        "cost": st.column_config.NumberColumn("Cost", format="$%.2f"), "pnl": st.column_config.NumberColumn("P&L", format="$%.2f")})


def pmus_trader_metrics_row(m: dict, live: bool) -> None:
    lim = pmus_trader.PmusLimits()
    row = st.container(horizontal=True, gap="medium")
    roi = f"ROI {m['roi']:+.1%}" + (f" ± {m['se']:.1%}" if m["matches"] > 2 else "") + f" on {m['matches']} matches"
    row.metric("Settled P&L", _cents(m["total"]), roi, delta_color="off", delta_arrow="off", help="± is one standard error by match")
    row.metric("Orders", f"{m['orders']:,}", f"{m['filled']:,} filled ({m['fill_rate']:.0%})", delta_color="off", delta_arrow="off")
    row.metric("Open now", f"${m['open']:,.2f}", f"${m['bought']:,.2f} bought in all", delta_color="off", delta_arrow="off")
    row.metric("Today (UTC)", _cents(m["today"]), f"${max(m['to_daily_stop'], 0):,.2f} before the ${lim.max_daily_loss:.0f} daily stop",
               delta_color="off", delta_arrow="off")
    if live:
        row.metric("Room to the final stop", f"${max(m['to_stop'], 0):,.2f}", f"P&L since {pd.Timestamp(lim.stage_start, unit='s', tz='UTC'):%b %d %H:%M} UTC minus everything open, down to -${lim.max_total_loss:.0f}",
                   delta_color="off", delta_arrow="off",
                   help="New orders need this much room: open positions count as if lost. Settled losses of the full amount stop it for good.")


def pmus_real_money(o: pd.DataFrame) -> None:
    """Top of the tab: the real-money trader (pmus_orders, mode live) against the fixed stop rules."""
    lim = pmus_trader.PmusLimits()
    st.subheader("Real money")
    t0 = lim.stage_start
    m = pmus_trader_metrics(o, "live", since=t0) if len(o) else None
    old = pmus_trader_metrics(o[o["ts"] < t0], "live") if len(o) else None
    if m is None:
        st.info("No real-money orders since the current settings started"
                + (f" ({pd.Timestamp(t0, unit='s', tz='UTC'):%b %d %H:%M} UTC)." if old else ". The trader runs in shadow mode (below, under Tests)."))
        if old is None:
            return
    paused = os.path.exists(lim.stop_file)
    st.caption(("**Paused** (stop file present). " if paused else "") +
               f"An IOC order when Polymarket US is {pmus_score.MIN_EDGE:.0%}+ cheaper than global after the rebated fee: "
               f"{pmus_trader.sizing_label(lim)} (at most ${lim.order_usd:.0f} an order), ${lim.max_match_usd:.0f} a match, "
               f"${lim.max_open_usd:.0f} open, one team per match. "
               f"Real orders stop on {pd.Timestamp(lim.rebate_until, unit='s', tz='UTC'):%b %d %Y} when the fee rebate ends.")
    st.caption(f"**Since {pd.Timestamp(t0, unit='s', tz='UTC'):%b %d %H:%M} UTC** (quarter Kelly until Nov 30 18:45 UTC, then "
               f"{pmus_trader.sizing_label(lim)}; ${lim.max_match_usd:.0f} a match, "
               f"${lim.max_total_loss:.0f} stop counting open positions)."
               + (f" Before that, stage 1 (flat $5 orders, $20 a match, $25 stop): {old['filled']} fills, ${old['bought']:,.2f} bought, "
                  f"settled {_cents(old['total'])} on {old['matches']} matches; not counted below." if old else ""))
    if m is None:
        return
    pmus_trader_metrics_row(m, live=True)
    cmp = pmus_trader.live_vs_shadow(o, t0)
    notes = []
    if cmp:
        notes.append("**Stop rule** (real vs shadow since the first real order): " + cmp.split(": ", 1)[1])
    notes.append(f"Fees paid ${m['fees']:,.2f}; 70% (${0.7 * m['fees']:,.2f}) comes back as Polymarket's weekly rebate and isn't in the P&L.")
    if m["unknown"]:
        notes.append(f"**{m['unknown']} order(s) with no final answer yet** (lost response or still pending): they count at full size "
                     "for 24h; check with `executor.py pmus-reconcile`.")
    if m["rejected"]:
        notes.append(f"{m['rejected']} rejected by the exchange (that market is paused 5 min each time).")
    for n in notes:
        st.caption(n)
    if m["blocked"]:
        st.caption(held_back(m["blocked"]))
    pmus_orders_table(o[(o["mode"] == "live") & (o["ts"] >= t0)], 20)


def pmus_tests_table(d: dict, stat: dict, sig: pd.DataFrame) -> None:
    """One row per Polymarket US test: what it asks, where it stands, its fixed verdict."""
    now = time.time()
    rows = []
    pm = lambda x: (f"{x['roi']:+.1%} ± {x['se']:.1%} on {x['matches']} matches" if x["matches"] > 1 else f"{x['matches']} matches")

    p = pmus_score.pooled(sig, "left60")
    label, text = pmus_verdict_line(pmus_score.verdict(sig, stat["started_ts"], now))
    rows.append(("Price test (the fixed rule)", "Is a gap still there a second later, and worth 1%+ a minute on?",
                 f"{p['mean']:+.1%} ± {p['se']:.1%} left after 60s, {p['matches']} matches" if p["matches"] > 1 else "–", label, text))
    t = d["paper"]
    q = pmus_paper.stats(t)
    label, text = paper_verdict_line(pmus_paper.verdict(t, stat["started_ts"], now))
    rows.append(("Hold to the end (paper, verdict of record)", "Buy every gap, hold to the result. Does it make money?",
                 f"{_cents(q['pnl'])}, ROI {pm(q)}", label, text))
    one = d.get("paper_one_side")
    if one is not None and len(one):
        o1 = pmus_paper.stats(one)
        rows.append(("Hold to the end, one team per match", "The same, but never both teams (what the trader can do).",
                     f"{_cents(o1['pnl'])}, ROI {pm(o1)}", "Info", "Same looks as the paper account; not a verdict."))
    if d["quick_start"] is not None:
        qs = pmus_quick.stats(d["quick"])
        label, text = quick_verdict_line(pmus_quick.verdict(d["quick"], d["quick_start"], now))
        rows.append(("Quick-sell at 3 minutes", "Sell back after 3 minutes instead of holding.", f"{_cents(qs['pnl'])}, ROI {pm(qs)}", label, text))
    if d["cut_start"] is not None:
        cs = pmus_cut.stats(d["cut"])
        label, text = cut_verdict_line(pmus_cut.verdict(d["cut"], d["cut_start"], now))
        rows.append(("Cut losers at 3 minutes", "Sell only the trades losing after 3 minutes.", f"{_cents(cs['pnl'])}, ROI {pm(cs)}", label, text))
    if d.get("pre_start") is not None:
        t = d["pre_paper"]
        q = pmus_pre_paper.stats(t)
        v = pmus_pre_paper.verdict(t, d["pre_start"], now)
        rows_logged, pre_matches, reads = d["pre_sizes"]
        if v["verdict"] == "collecting":
            label, text = "Collecting", (f"{v['matches']} of {v['next_look'] or pmus_pre_paper.LOOKS[-1]} settled matches to the next look, day "
                                         f"{v['days']:.1f} of {pmus_pre_paper.MAX_DAYS:.0f}. Logged {pre_matches} matches before their start, "
                                         f"{reads} book reads.")
        else:
            label, text = v["verdict"], f"Decided at the look at {v['look']} matches. Real money would still need your decision."
        rows.append(("Pre-match gaps (paper)", "The same gaps before the match starts, held to the result. Does it make money?",
                     f"{_cents(q['pnl'])}, ROI {pm(q)}, {len(t)} trades" if len(t) else "no trade yet", label, text))
        tl = d.get("pre_live", pd.DataFrame())
        ql = pmus_pre_paper.stats(tl)
        rows.append(("Pre-match, sized like real money", f"The same trades at 1% of ${pmus_pre_paper.LIVE_BANKROLL:.0f} per match, one team, $5 caps.",
                     (f"{_cents(ql['pnl'])}, ROI {pm(ql)}, max drawdown {pmus_pre_paper.max_drawdown(tl):.0%}" if len(tl) else "no trade yet"),
                     "Info", "What real money would have made; not a verdict."))
    sh = pmus_trader_metrics(d.get("orders", pd.DataFrame()), "shadow") if len(d.get("orders", [])) else None
    if sh is not None:
        rows.append(("Shadow trader", "The real trader's orders, with simulated fills.",
                     f"{_cents(sh['total'])}, ROI {sh['roi']:+.1%}" + (f" ± {sh['se']:.1%}" if sh["matches"] > 2 else "") +
                     f" on {sh['matches']} matches, {sh['fill_rate']:.0%} filled", "Info", "The yardstick for real money's stop rule."))
    st.table(pd.DataFrame(rows, columns=["Test", "Question", "So far", "Verdict", "Next"]).set_index("Test"))
    st.caption("± is one standard error by match. Every rule was fixed before its data; details in the sections below.")


def price_test_view(d: dict, sig: pd.DataFrame) -> None:
    st.caption(f"When Polymarket US is at least {pmus_score.MIN_EDGE:.0%} cheaper than global Polymarket after fees, is the price still there a second "
               "or so later, and what is it worth a minute after that? This test only measures prices. Its rule was fixed before the first "
               "row was logged (`pmus_score.py`).")
    price_test_body(d, sig)


def pmus_view(path: str | None) -> None:
    if path is None:
        st.info("No Polymarket US log here. The server writes `/var/lib/tradingbot/pmus.db` (set `DASHBOARD_PMUS_DB`), or run "
                "`python pmus_logger.py --seconds 3600 --db pmus.db`.")
        return
    d = load_pmus(path, db_mtime(path))
    stat, sig = d["status"], d["signals"]
    if stat is None:
        st.info("The logger hasn't started on this database yet.")
        return
    age = pmus_age(stat)
    if age <= STALE_AFTER_S:
        st.success(f"Logging · checked in {age:.0f}s ago · {int(stat['linked'])} matches linked to Polymarket US, {int(stat['live'])} live now · "
                   f"{int(stat['errors'])} errors and {int(stat['limited'])} rate limits since it started")
    else:
        st.warning(f"The logger last checked in {age / 60:.0f} min ago. It may have stopped: see `deploy/status.sh`.")
    orders = d.get("orders", pd.DataFrame())
    pmus_real_money(orders)
    st.subheader("Tests")
    pmus_tests_table(d, stat, sig)
    with st.expander("Price test details"):
        price_test_view(d, sig)
    with st.expander("Hold-to-the-end paper account ($1,000)"):
        paper_view(d["paper"], stat["started_ts"], d.get("paper_one_side"))
    with st.expander("Quick-sell paper account ($1,000)"):
        quick_view(d["quick"], d["quick_start"])
    with st.expander("Cut-losers paper account ($1,000)"):
        cut_view(d["cut"], d["cut_start"])
    with st.expander("Shadow trader"):
        st.caption("Every order the real trader would send, logged with a simulated fill on the next poll (1-8s later) at the ask then, "
                   "up to the size on offer. It runs with real money on or off, and is what real results are compared with.")
        sh = pmus_trader_metrics(orders, "shadow") if len(orders) else None
        if sh is None:
            st.info("No shadow orders yet.")
        else:
            pmus_trader_metrics_row(sh, live=False)
            if sh["blocked"]:
                st.caption(held_back(sh["blocked"]))
            pmus_orders_table(orders[orders["mode"] == "shadow"])
    live_prices_view(path, d, sig)


def price_test_body(d: dict, sig: pd.DataFrame) -> None:
    stat = d["status"]
    v = pmus_score.verdict(sig, stat["started_ts"], time.time())
    label, text = pmus_verdict_line(v)
    (st.success if label == "PASS" else st.error if label == "FAIL" else st.info)(f"**{label}.** {text}")
    p, r = pmus_score.pooled(sig, "left60"), pmus_score.pooled(sig, "result_ret")
    pm = lambda x: f"± {x['se']:.1%}, {x['buys']} buys on {x['matches']} matches" if x["matches"] > 1 else f"{x['buys']} buys so far"
    row = st.container(horizontal=True, gap="medium")
    row.metric("Gaps seen", len(sig), f"in {sig['cid'].nunique()} match{'es' if sig['cid'].nunique() != 1 else ''}" if len(sig) else "none yet", delta_color="off", delta_arrow="off")
    row.metric("Still there 1s+ later", f"{sig['filled'].mean():.0%}" if len(sig) else "–", "at the same price or better", delta_color="off", delta_arrow="off")
    row.metric("Value left after 60s", f"{p['mean']:+.1%}" if p["matches"] else "–", pm(p) if p["matches"] else "needs a fill", delta_color="off", delta_arrow="off")
    row.metric("Held to the result", f"{r['mean']:+.1%}" if r["matches"] else "–", pm(r) if r["matches"] else "nothing settled", delta_color="off", delta_arrow="off",
               help="Not part of the rule: far too noisy at this sample size.")
    if len(sig):
        a, b = pmus_score.halves(sig)
        rows = [{"after": n, **{k: x[k] for k in ("buys", "matches", "mean", "se", "t")}} for n, c in
                (("10 seconds", "left10"), ("60 seconds (the rule)", "left60"), ("5 minutes", "left300"), ("the result", "result_ret"))
                for x in [pmus_score.pooled(sig, c)] if x["matches"]]
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
                "after": "Value left after", "buys": "Buys", "matches": "Matches", "mean": st.column_config.NumberColumn("Mean", format="percent"),
                "se": st.column_config.NumberColumn("± 1 SE", format="percent"), "t": st.column_config.NumberColumn("t", format="%.2f")})
            st.caption(f"Pooled over $1 buys, errors by match. Halves by match start (60s): {a:+.1%} / {b:+.1%}. A pass needs at least "
                       f"{pmus_score.MIN_LEFT:+.0%}, t ≥ {pmus_score.MIN_T:.0f} and both halves positive.")
        sz = d["sizes"]
        if len(sz):
            st.caption(f"Size on offer in the last day, median: {sz['ask_size'].median():,.0f} contracts at the best ask, {sz['ask_2c'].median():,.0f} within 2c "
                       f"({len(sz)} samples; the book endpoint is cached, so sizes can be up to about half a minute old).")


def live_prices_view(path: str, d: dict, sig: pd.DataFrame) -> None:
    st.subheader("Prices right now")
    rec = d["recent"]
    if rec.empty:
        st.info("No linked match is live on Polymarket US right now.")
    else:
        b = rec.sort_values("ts").groupby("cid").tail(1)
        us_mid = (b["us_bid"] + b["us_ask"]) / 2
        b = b.assign(g=(b["g_bid"] + b["g_ask"]) / 2, us=us_mid.where(b["side0"] == 0, 1 - us_mid), us_spread=b["us_ask"] - b["us_bid"],
                     ago=time.time() - b["ts"], status=b["live"].map({1: "Live", 0: "Not live"}), vs=b["name0"] + " vs " + b["name1"])
        b["gap"] = b["us"] - b["g"]
        st.dataframe(b.sort_values(["status", "game"])[["game", "vs", "status", "g", "us", "gap", "us_spread", "ago"]], hide_index=True,
                     width="stretch", column_config={
            "game": "Game", "vs": st.column_config.TextColumn("Match (chance is the first team's)", width="medium"), "status": "Status",
            "g": st.column_config.NumberColumn("Global", format="percent"), "us": st.column_config.NumberColumn("US", format="percent"),
            "gap": st.column_config.NumberColumn("US − global", format="percent"),
            "us_spread": st.column_config.NumberColumn("US spread", format="percent"), "ago": st.column_config.NumberColumn("Updated", format="%.0f s ago")})

    m = d["matches"]
    if len(m):
        names = m.set_index("cid")
        order = list(dict.fromkeys([*rec["cid"], *(sig.sort_values("ts", ascending=False)["cid"] if len(sig) else [])])) or list(names.index[-5:])
        pick = st.selectbox("Match", order, format_func=lambda c: f"{names.loc[c, 'game']} · {names.loc[c, 'title']}", key="pmus_match")
        q = load_pmus_quotes(path, pick, db_mtime(path))
        if len(q):
            s0 = names.loc[pick, "side0"]
            um = (q["us_bid"] + q["us_ask"]) / 2
            q = q.assign(time=pd.to_datetime(q["ts"], unit="s", utc=True), **{"Global mid": (q["g_bid"] + q["g_ask"]) / 2,
                                                                              "Polymarket US mid": um if s0 == 0 else 1 - um})
            q = q.iloc[:: max(1, len(q) // 1500)]
            long = q.melt(id_vars="time", value_vars=["Global mid", "Polymarket US mid"], var_name="line", value_name="price").dropna()
            st.altair_chart(alt.Chart(long).mark_line(interpolate="step-after", strokeWidth=1.8).encode(
                x=alt.X("time:T", title="UTC, last hour of the match", scale=alt.Scale(type="utc"), axis=alt.Axis(format="%H:%M")),
                y=alt.Y("price:Q", title=f"Chance {names.loc[pick, 'name0']} wins", axis=alt.Axis(format="%"), scale=alt.Scale(zero=False)),
                color=alt.Color("line:N", title=None, legend=alt.Legend(orient="top"),
                                scale=alt.Scale(domain=["Global mid", "Polymarket US mid"], range=[SERIES, KALSHI])),
                tooltip=[alt.Tooltip("time:T", format="%H:%M:%S UTC", formatType="utc"), "line:N", alt.Tooltip("price:Q", format=".1%")]
            ).properties(height=280), width="stretch")

    if sig.empty:
        st.info("No gap of 4% or more yet.")
        return
    with st.expander("Last 50 gaps"):
        g = sig.sort_values("ts", ascending=False).head(50)
        g = g.assign(when=pd.to_datetime(g["ts"], unit="s", utc=True), buy=g["name0"].where(g["side"] == 0, g["name1"]), got=g["filled"] == 1)
        st.dataframe(g[["when", "game", "buy", "fair", "ask", "edge", "got", "left10", "left60", "left300", "result_ret"]], hide_index=True,
                     width="stretch", column_config={
            "when": st.column_config.DatetimeColumn("Seen (UTC)", format="MMM D HH:mm:ss"), "game": "Game", "buy": "Buy",
            "fair": st.column_config.NumberColumn("Global", format="percent"), "ask": st.column_config.NumberColumn("US ask", format="percent"),
            "edge": st.column_config.NumberColumn("Gap after fee", format="percent"), "got": st.column_config.CheckboxColumn("Still there"),
            "left10": st.column_config.NumberColumn("Left 10s", format="percent"), "left60": st.column_config.NumberColumn("Left 60s", format="percent"),
            "left300": st.column_config.NumberColumn("Left 5m", format="percent"), "result_ret": st.column_config.NumberColumn("Result", format="percent")})


# --------------------------------------------------------------------------
# Arbitrage (arb_logger.py): what a Kalshi + Polymarket US arbitrage bot would have made
# --------------------------------------------------------------------------

ARB_FALLBACK_CONTRACTS = 3           # unread episodes: size unknown, as research/kalshi_pmus_arb.py assumed
ARB_CAPS = (25, 100, 500)            # dollars a bot puts into one episode


def arb_db() -> str | None:
    env = os.environ.get("DASHBOARD_ARB_DB")
    if env:
        return env if os.path.exists(env) else None
    found = [p for p in glob.glob("arb*.db") if os.path.exists(p)]
    return max(found, key=db_mtime) if found else None


@st.cache_data(ttl=10, show_spinner=False, max_entries=2)
def load_arb(path: str, mtime: float) -> tuple[pd.DataFrame, dict]:
    """Episodes and status. Since Dec 1 2026 the multi-sport logger writes `arb_eps` (sport `grp`, `phase`, Polymarket US
    event / market ids); `arb_episodes` holds the Nov 30 esports-only rows and is read only when `arb_eps` is absent.
    In two-way sports, Kalshi YES on A and Kalshi NO on B against the same US leg are one opportunity, so episodes are
    deduped on (US event, US market, US leg, time), keeping the most profitable, as `arb_logger.report()` does."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        stat = dict(con.execute("SELECT k, v FROM arb_status").fetchall()) if "arb_status" in tables else {}
        if "arb_eps" in tables:
            ep = pd.read_sql_query("SELECT * FROM arb_eps ORDER BY ts", con)
            if len(ep):
                ep = (ep.assign(_p=ep["profit_best_reb"].fillna(-1e9)).sort_values("_p", ascending=False)
                        .drop_duplicates(["us_event", "us_market", "us_leg", "ts"]).drop(columns="_p").sort_values("ts"))
        elif "arb_episodes" in tables:
            ep = pd.read_sql_query("SELECT * FROM arb_episodes ORDER BY ts", con).assign(grp="esports", phase="in_play")
        else:
            ep = pd.DataFrame()
    except Exception:
        ep, stat = pd.DataFrame(), {}
    finally:
        con.close()
    return ep, stat


def arb_simulate(ep: pd.DataFrame, cap_usd: float, full_fee: bool = False) -> pd.DataFrame:
    """Per episode, what a bot would have locked in (the pair settles at $1 whoever wins; voids and one-legged fills
    are not modelled). A bot acts on the episode's 2nd tick, reads the books, and:
      best: buys the contracts on offer at both venues' best prices, if the pair still pays then;
      walk: walks both books while each contract still pays, up to `cap_usd` of capital;
      unread: when the US book wasn't read, ARB_FALLBACK_CONTRACTS at the quoted margin (size unknown).
    With full_fee the Polymarket US fee isn't rebated (from Jan 1 2027)."""
    if ep.empty:
        return ep.assign(best=[], walk=[], unread=[], capital=[])
    e = ep.copy()
    ok = e["read_status"].eq("ok")
    margin = e["margin_full"] if full_fee else e["margin_reb"]
    if full_fee and "profit_best_full" in e.columns:
        best = e["profit_best_full"].where(ok)
        walk_p, walk_n = e["profit_walk_full"], e["n_walk"]
    elif full_fee:
        # the first (esports-only) logger stored the full-fee profit for the walked book only; scale the best price the same way
        ratio = (e["profit_walk_full"] / e["profit_walk_reb"]).where(e["profit_walk_reb"] > 0)
        best = (e["profit_best_reb"] * ratio).where(ok)
        walk_p, walk_n = e["profit_walk_full"], e["n_walk"]
    else:
        best, walk_p, walk_n = e["profit_best_reb"].where(ok), e["profit_walk_reb"], e["n_walk"]
    # The capital per episode caps both estimates (a pair costs about $1; tennis books can show thousands of contracts at
    # the best price). Walking takes the best-price contracts first, then the deeper ones at their average profit, so it
    # is never below the best-price figure.
    nb = e["n_best"].fillna(0.0)
    best_per = (best / nb).where(nb > 0, 0.0)
    nb_cap = nb.clip(upper=cap_usd)
    deep_n, deep_p = (walk_n - nb).clip(lower=0), (walk_p - best_per * nb)
    deep_per = (deep_p / deep_n).where(deep_n > 0, 0.0)
    n_cap = walk_n.clip(upper=cap_usd).where(ok)
    walk = best_per * nb_cap + deep_per * (n_cap - nb_cap).clip(lower=0)
    best = best_per * nb_cap
    e["best"] = best.where(ok).clip(lower=0).fillna(0.0)
    e["walk"] = walk.where(ok).clip(lower=0).fillna(0.0)
    e["walk"] = e[["walk", "best"]].max(axis=1)
    e["unread"] = (ARB_FALLBACK_CONTRACTS * margin).clip(lower=0).where(~ok, 0.0)
    e["capital"] = n_cap.fillna(0.0)
    return e


def arb_view(path: str | None) -> None:
    st.subheader("Arbitrage bot (simulated, nothing traded)")
    st.caption("Kalshi on one outcome + Polymarket US on its complement (esports, tennis, NBA, college, NHL, NFL, soccer; pre-match "
               "and in-play) when the pair costs under $1 after both venues' taker "
               "fees, so it pays $1 whatever happens. Logged read-only by `arb_logger.py`: each episode is a gap that lasted "
               "two ticks, and the bot is assumed to read both books then and buy what still pays. **Not modelled:** one leg "
               "filling without the other, other bots taking the same prices, and voids (venues settle cancelled matches near "
               "the last price; ~3% of esports matches, up to ~4c a pair). ITF tennis walkovers can lose on both legs (Kalshi pays "
               "both players $0.50, Polymarket US the last price).")
    if path is None:
        st.info("No arbitrage log here. The server writes `/var/lib/tradingbot/arb.db` (set `DASHBOARD_ARB_DB`).")
        return
    ep, stat = load_arb(path, db_mtime(path))
    upd = float(stat.get("updated_ts") or 0)
    age = time.time() - upd if upd else None
    ticks, errors = int(float(stat.get("ticks") or 0)), int(float(stat.get("errors") or 0))
    if age is not None and age <= STALE_AFTER_S and errors > max(ticks, 100):
        st.error(f"The arbitrage logger is up but failing: {errors:,} failed ticks against {ticks:,} good ones. Its numbers below stop "
                 "where the failures began; see `journalctl -u arb-logger` on the server.")
    elif age is not None and age <= STALE_AFTER_S:
        st.success(f"Logging · checked in {age:.0f}s ago · {int(float(stat.get('linked') or 0))} matches linked · "
                   f"{len(ep):,} episodes since it started" + (f" · {errors:,} failed ticks" if errors else ""))
    else:
        st.warning("The arbitrage logger isn't reporting" + (f" (last seen {age / 60:.0f} min ago)." if age else "."))
    if ep.empty:
        st.info("No episodes yet.")
        return
    c1, c2 = st.columns([2, 1])
    cap = c1.select_slider("Capital per episode", options=list(ARB_CAPS), value=100, format_func=lambda v: f"${v}", key="arb_cap")
    full = c2.toggle("Full Polymarket US fee (after Dec 31)", value=False, key="arb_full")
    e = arb_simulate(ep, cap, full)
    e["day"] = pd.to_datetime(e["ts"], unit="s", utc=True).dt.floor("D")
    days = max((e["ts"].max() - e["ts"].min()) / 86400, 1 / 24)
    per_day = (lambda v: f"{_cents(v / days)} a day") if days >= 1 else (lambda v: f"over {24 * days:.1f}h of logging")
    read = e["read_status"].eq("ok")
    row = st.container(horizontal=True, gap="medium")
    row.metric("Conservative (best prices only)", _cents(e["best"].sum()), per_day(e["best"].sum()), delta_color="off", delta_arrow="off",
               help="Only the contracts on offer at both venues' best prices (up to the capital per episode), on episodes whose books were read.")
    row.metric(f"Walking the books (≤ ${cap} an episode)", _cents(e["walk"].sum()), per_day(e["walk"].sum()), delta_color="off", delta_arrow="off")
    row.metric("Unread episodes (3-contract guess)", _cents(e["unread"].sum()), f"{(~read).sum():,} not read", delta_color="off", delta_arrow="off",
               help="The US book is read at most every 6s to stay under its rate limit, so some episodes have no size reading.")
    row.metric("Episodes", f"{len(e):,}", (f"{len(e) / days:,.0f} a day · " if days >= 1 else "") + f"{read.mean():.0%} read", delta_color="off", delta_arrow="off")
    paying = e[read & (e["best"] > 0)]
    st.caption(f"Of the read episodes, {len(paying):,} ({len(paying) / max(read.sum(), 1):.0%}) still paid at the best prices when the "
               f"books were read; median margin {100 * (e['margin_full' if full else 'margin_reb']).median():.2f}c a pair; "
               f"median {e['n_best'].where(read).median():.1f} contracts at the best prices. Capital is tied up until the match settles.")
    cum = e.sort_values("ts").assign(time=lambda d: pd.to_datetime(d["ts"], unit="s", utc=True))
    cum = cum.assign(**{"Conservative": cum["best"].cumsum(), f"Walk ≤ ${cap}": cum["walk"].cumsum()})
    long = cum.melt(id_vars="time", value_vars=["Conservative", f"Walk ≤ ${cap}"], var_name="estimate", value_name="profit")
    st.altair_chart(alt.Chart(long).mark_line(interpolate="step-after", strokeWidth=2).encode(
        x=alt.X("time:T", title="UTC", scale=alt.Scale(type="utc")), y=alt.Y("profit:Q", title="Cumulative simulated profit ($)"),
        color=alt.Color("estimate:N", title=None, legend=alt.Legend(orient="top"), scale=alt.Scale(range=[SERIES, KALSHI])),
        tooltip=[alt.Tooltip("time:T", format="%b %d %H:%M", formatType="utc"), "estimate:N", alt.Tooltip("profit:Q", format="$.2f")]
    ).properties(height=220), width="stretch")
    group = [c for c in ("grp", "phase") if c in e.columns]
    if group:
        by = e.groupby(group).agg(episodes=("id", "size"), read=("read_status", lambda x: (x == "ok").mean()),
                                  margin=("margin_full" if full else "margin_reb", "median"), conservative=("best", "sum"),
                                  walk=("walk", "sum"), unread_guess=("unread", "sum")).reset_index()
        st.markdown("**By sport and phase**")
        st.dataframe(by.sort_values("conservative", ascending=False), hide_index=True, width="stretch", column_config={
            "grp": "Sport", "phase": "Phase", "episodes": "Episodes", "read": st.column_config.NumberColumn("Read", format="percent"),
            "margin": st.column_config.NumberColumn("Median margin / pair", format="$%.4f"),
            "conservative": st.column_config.NumberColumn("Conservative", format="$%.2f"),
            "walk": st.column_config.NumberColumn(f"Walk ≤ ${cap}", format="$%.2f"),
            "unread_guess": st.column_config.NumberColumn("Unread (guess)", format="$%.2f")})
    by_day = e.groupby(["day", *group]).agg(episodes=("id", "size"), read=("read_status", lambda s: (s == "ok").mean()),
                                             conservative=("best", "sum"), walk=("walk", "sum"), unread_guess=("unread", "sum")).reset_index()
    st.dataframe(by_day.sort_values("day", ascending=False), hide_index=True, width="stretch", column_config={
        "day": st.column_config.DateColumn("Day (UTC)"), "grp": "Sport", "phase": "Phase", "episodes": "Episodes", "read": st.column_config.NumberColumn("Read", format="percent"),
        "conservative": st.column_config.NumberColumn("Conservative", format="$%.2f"), "walk": st.column_config.NumberColumn(f"Walk ≤ ${cap}", format="$%.2f"),
        "unread_guess": st.column_config.NumberColumn("Unread (guess)", format="$%.2f")})
    with st.expander("Last 50 episodes"):
        last = e.sort_values("ts", ascending=False).head(50).assign(when=lambda d: pd.to_datetime(d["ts"], unit="s", utc=True),
                                                                     secs=lambda d: d["last_ts"] - d["first_ts"])
        cols = ["when", *group, "title", "secs", "margin_reb", "read_status", "n_best", "best", "n_walk", "walk"]
        st.dataframe(last[[c for c in cols if c in last.columns]], hide_index=True, width="stretch", column_config={
            "when": st.column_config.DatetimeColumn("Seen (UTC)", format="MMM D HH:mm:ss"), "grp": "Sport", "phase": "Phase", "title": "Match",
            "secs": st.column_config.NumberColumn("Lasted", format="%.0f s"), "margin_reb": st.column_config.NumberColumn("Margin / pair", format="$%.4f"),
            "read_status": "Book read", "n_best": st.column_config.NumberColumn("At best", format="%.1f"),
            "best": st.column_config.NumberColumn("Conservative", format="$%.3f"), "n_walk": st.column_config.NumberColumn("Walked", format="%.1f"),
            "walk": st.column_config.NumberColumn("Walk profit", format="$%.3f")})


# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------


# --------------------------------------------------------------------------
# Maker test (mm_logger.py + mm_sim.py): resting bids on Polymarket US, pulled when global moves
# --------------------------------------------------------------------------

def mm_db() -> str | None:
    env = os.environ.get("DASHBOARD_MM_DB")
    if env:
        return env if os.path.exists(env) else None
    found = [p for p in glob.glob("mm*.db") if os.path.exists(p) and not os.path.basename(p).startswith("mmk")]
    return max(found, key=db_mtime) if found else None


def mmk_db() -> str | None:
    env = os.environ.get("DASHBOARD_MMK_DB")
    if env:
        return env if os.path.exists(env) else None
    found = [p for p in glob.glob("mmk*.db") if os.path.exists(p)]
    return max(found, key=db_mtime) if found else None


@st.cache_data(ttl=120, show_spinner=False, max_entries=2)
def load_mmk(path: str, bucket: int) -> dict:
    """Kalshi-anchored maker log health plus stored cells (mk_fills, written hourly by `mmk_sim.py --update`)."""
    out: dict = {"status": None, "start": None, "links": {}, "day": {}, "scored": 0, "cells": {}, "control": {}}
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "mm_status" not in tables or "mk_links" not in tables:
            return out
        row = con.execute("SELECT started_ts, updated_ts, links, errors FROM mm_status WHERE id = 1").fetchone()
        if row:
            out["status"] = dict(zip(("started_ts", "updated_ts", "links", "errors"), row))
        out["start"] = con.execute("SELECT MIN(ts) FROM mm_conn").fetchone()[0]
        since = time.time() - 86400
        out["day"] = {t: rows_since(con, t, since) for t in ("mk_k", "mm_us_trades")}
        out["links"] = dict(con.execute("SELECT grp, COUNT(*) FROM mk_links WHERE seen_ts >= ? GROUP BY grp", (since,)).fetchall())
        out["scored"] = con.execute("SELECT COUNT(*) FROM mk_scored").fetchone()[0] if "mk_scored" in tables else 0
    finally:
        con.close()
    out["cells"] = mmk_sim.stored_cells(path)
    out["control"] = mmk_sim.stored_cells(path, control=True)
    out["two"] = mmk_sim.stored_cells(path, two_sided=True)
    return out


@st.cache_data(ttl=7200, show_spinner=False, max_entries=2)
def mmk_round_trips(path: str, scored_key: tuple) -> dict:
    """Round-trip split of each two-sided cell. mmk_sim.round_trips takes ~14s on the server's data, and its input only
    changes when the hourly scorer adds matches, so it is keyed on what was scored rather than on the clock."""
    return {key: mmk_sim.round_trips(f) for key, f in mmk_sim.stored_cells(path, two_sided=True).items()}


def mmk_scored_key(path: str) -> tuple:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        return tuple(con.execute(f"SELECT MAX(rowid) FROM {t}").fetchone()[0] for t in ("mk_scored", "mk_fills2") if t in tables)
    finally:
        con.close()


def mmk_view(path: str | None) -> None:
    st.subheader("Same test priced off Kalshi (tennis, US sports, soccer; simulated, nothing traded)")
    st.caption("Outside esports Kalshi leads Polymarket US, so here the bid rests K under Kalshi's mid (books read every ~1s in "
               "play, 5s before; only when Kalshi's spread is 4c or less) and moves LAT after each Kalshi change. Same fill engine, "
               "sizes and pass bar as above (`mmk_logger.py` + `mmk_sim.py`, rule fixed Dec 3 2026 before the first row). The verdict "
               "counts every sport except esports; esports is shown as a control, where global, not Kalshi, leads.")
    if path is None:
        st.info("No Kalshi-anchored log here. The server writes `/var/lib/tradingbot/mmk.db` (set `DASHBOARD_MMK_DB`).")
        return
    d = load_mmk(path, time_bucket(60))
    stat = d["status"]
    if stat is None:
        st.info("The Kalshi-anchored logger hasn't written to this database yet.")
        return
    age = time.time() - float(stat["updated_ts"] or 0)
    if age <= STALE_AFTER_S:
        st.success(f"Logging · checked in {age:.0f}s ago · {int(stat['links'] or 0)} US markets linked · last 24h: "
                   f"{d['day'].get('mm_us_trades', 0):,} US trades, {d['day'].get('mk_k', 0):,} Kalshi price changes · "
                   + ", ".join(f"{g} {n}" for g, n in sorted(d["links"].items()))
                   + (f" · {int(stat['errors'])} errors" if stat["errors"] else ""))
    else:
        st.warning(f"The Kalshi-anchored logger isn't reporting (last seen {age / 60:.0f} min ago). See `journalctl -u mmk-logger`.")
    v = mmk_sim.verdict(d["cells"], d["start"] or float(stat["started_ts"]), time.time())
    row = st.container(horizontal=True, gap="medium")
    row.metric("Verdict", {"collecting": "Collecting"}.get(v["verdict"], v["verdict"]),
               f"day {v['days']:.1f} · looks on days {', '.join(str(x) for x in mmk_sim.LOOK_DAYS)}", delta_color="off", delta_arrow="off")
    row.metric(f"Events with fills at {mmk_sim.PRIMARY_LAT}s", f"{v['matches']}",
               f"{mmk_sim.MIN_FIRST_LOOK} needed for the day-{mmk_sim.LOOK_DAYS[0]} look", delta_color="off", delta_arrow="off")
    row.metric("Settled US markets scored", f"{d['scored']}", "hourly", delta_color="off", delta_arrow="off")
    rows = []
    for label, cells in (("Kalshi leads", d["cells"]), ("Esports (control)", d["control"])):
        for (k, lat), f in cells.items():
            s = mm_sim.cell_stats(f)
            r = {"Group": label, "K": f"{k * 100:.0f}c", "LAT (s)": lat, "Events": s["matches"], "Fills": s["fills"],
                 "Bought": None, "Held P&L": None, "Held ROI": None, "± (by event)": None, **{f"Markout {x}s": None for x in mmk_sim.HORIZONS}}
            if s["matches"]:
                h = s["held"]
                r.update({"Bought": h["cost"], "Held P&L": h["pnl"], "Held ROI": h["roi"], "± (by event)": h["se"],
                          **{f"Markout {x}s": s[f"mark{x}"]["roi"] for x in mmk_sim.HORIZONS}})
            rows.append(r)
    pct = st.column_config.NumberColumn(format="percent")
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
        "Bought": st.column_config.NumberColumn(format="dollar"), "Held P&L": st.column_config.NumberColumn(format="dollar"),
        "Held ROI": pct, "± (by event)": pct, **{f"Markout {x}s": pct for x in mmk_sim.HORIZONS}})
    st.caption("Markout = Kalshi's mid that many seconds after the fill minus the price paid, over cost. In-sample until the first look.")
    st.markdown("**Two-sided version (classic market making)**: both teams bid at once all the time (the bid for one team is "
                "the offer on the other), so a fill on each side is a round trip that locks the spread whoever wins. Inventory "
                f"capped at {mmk_sim.MAX_NET} contracts net, no 35% floor. Its own rule (fixed Dec 3 2026 before any result) and verdict.")
    v2 = mmk_sim.verdict(d["two"], d["start"] or float(stat["started_ts"]), time.time())
    rows2 = []
    trips = mmk_round_trips(path, mmk_scored_key(path))
    for (k, lat), f in d["two"].items():
        s = mm_sim.cell_stats(f)
        rt = trips.get((k, lat)) or mmk_sim.round_trips(f)
        r = {"K": f"{k * 100:.0f}c", "LAT (s)": lat, "Events": s["matches"], "Fills": s["fills"], "Matched": None,
             "Held P&L": None, "Held ROI": None, "± (by event)": None, "Round-trip P&L": None, "Leftover P&L": None, "Markout 300s": None}
        if s["matches"]:
            h = s["held"]
            r.update({"Matched": rt["matched_share"], "Held P&L": h["pnl"], "Held ROI": h["roi"], "± (by event)": h["se"],
                      "Round-trip P&L": rt["matched_pnl"], "Leftover P&L": rt["leftover_pnl"], "Markout 300s": s["mark300"]["roi"]})
        rows2.append(r)
    dol = st.column_config.NumberColumn(format="dollar")
    st.dataframe(pd.DataFrame(rows2), hide_index=True, width="stretch", column_config={
        "Matched": pct, "Held P&L": dol, "Held ROI": pct, "± (by event)": pct, "Round-trip P&L": dol, "Leftover P&L": dol,
        "Markout 300s": pct})
    st.caption(f"Two-sided verdict: {v2['verdict'].lower()} (day {v2['days']:.1f}, {v2['matches']} events with fills at "
               f"{mmk_sim.PRIMARY_LAT}s). Matched = share of contracts paired into round trips; Leftover = the inventory held to the result.")


@st.cache_data(ttl=120, show_spinner=False, max_entries=2)
def load_mm(path: str, bucket: int) -> dict:
    """Logger health plus every stored cell (mm_fills, written hourly by `mm_sim.py --update`). Never runs the simulation."""
    out: dict = {"status": None, "start": None, "drops": 0, "day": {}, "delay_g": None, "delay_us": None, "scored": 0, "cells": {}}
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        if "mm_status" not in tables:
            return out
        row = con.execute("SELECT started_ts, updated_ts, links, g_msgs, us_msgs, errors FROM mm_status WHERE id = 1").fetchone()
        if row:
            out["status"] = dict(zip(("started_ts", "updated_ts", "links", "g_msgs", "us_msgs", "errors"), row))
        out["start"] = con.execute("SELECT MIN(ts) FROM mm_conn").fetchone()[0]
        out["drops"] = con.execute("SELECT COUNT(*) FROM mm_conn WHERE up = 0 AND note NOT IN ('links changed', 'stop')").fetchone()[0]
        since = time.time() - 86400
        out["day"] = {t: rows_since(con, t, since) for t in ("mm_g", "mm_us", "mm_us_trades")}
        first = first_rowid_since(con, "mm_us_trades", since)
        out["day"]["markets"] = 0 if first is None else con.execute(
            "SELECT COUNT(DISTINCT slug) FROM mm_us_trades WHERE rowid >= ?", (first,)).fetchone()[0]
        med = lambda xs: sorted(xs)[len(xs) // 2] if xs else None
        out["delay_g"] = med([r[0] for r in con.execute("SELECT ts - ex_ts FROM mm_g_trades WHERE ex_ts IS NOT NULL ORDER BY rowid DESC LIMIT 2000")])
        out["delay_us"] = med([r[0] for r in con.execute("SELECT ts - ex_ts FROM mm_us_trades WHERE ex_ts IS NOT NULL ORDER BY rowid DESC LIMIT 2000")])
    finally:
        con.close()
    out["scored"] = mm_sim.scored_matches(path)
    out["cells"] = mm_sim.stored_cells(path)
    out["pending"] = mm_sim.stored_pending(path)
    return out


def mm_view(path: str | None) -> None:
    st.subheader("Resting orders on Polymarket US (simulated, nothing traded)")
    st.caption("A bid rests on Polymarket US a few cents (K) under global Polymarket's price for each side global rates at 35% or "
               "more, and is moved or pulled LAT seconds after global's price changes. It fills only after the size already "
               "waiting at that price has traded, or when a trade goes through it; 10 contracts a quote, 50 a team, one team per "
               "match, no maker fee, held to the result. Logged read-only to the millisecond by `mm_logger.py`; matches are scored "
               "once settled, hourly, by `mm_sim.py`. The rule was fixed before the first row (Dec 2 2026); the verdict uses LAT 0.25s.")
    if path is None:
        st.info("No maker-test log here. The server writes `/var/lib/tradingbot/mm.db` (set `DASHBOARD_MM_DB`).")
        return
    d = load_mm(path, time_bucket(60))
    stat = d["status"]
    if stat is None:
        st.info("The maker-test logger hasn't written to this database yet.")
        return
    age = time.time() - float(stat["updated_ts"] or 0)
    delay = lambda x: "–" if x is None else f"{x * 1000:.0f} ms"
    if age <= STALE_AFTER_S:
        st.success(f"Logging · checked in {age:.0f}s ago · {int(stat['links'] or 0)} matches linked · last 24h: "
                   f"{d['day'].get('mm_us_trades', 0):,} US trades on {d['day'].get('markets', 0)} markets, "
                   f"{d['day'].get('mm_g', 0):,} global price changes · feed delay global {delay(d['delay_g'])}, US {delay(d['delay_us'])}"
                   + (f" · {d['drops']} dropped connections" if d["drops"] else "") + (f" · {int(stat['errors'])} errors" if stat["errors"] else ""))
    else:
        st.warning(f"The maker-test logger isn't reporting (last seen {age / 60:.0f} min ago). See `journalctl -u mm-logger` on the server.")
    start = d["start"] or float(stat["started_ts"])
    cells = d["cells"]
    v = mm_sim.verdict(cells, start, time.time())
    prim = {k: mm_sim.cell_stats(cells.get((k, mm_sim.PRIMARY_LAT), pd.DataFrame())) for k in mm_sim.K_GRID}
    row = st.container(horizontal=True, gap="medium")
    first = mm_sim.LOOK_DAYS[0]
    row.metric("Verdict", {"collecting": "Collecting"}.get(v["verdict"], v["verdict"]),
               f"day {v['days']:.1f} · looks on days {', '.join(str(x) for x in mm_sim.LOOK_DAYS)}", delta_color="off", delta_arrow="off")
    row.metric(f"Matches with fills at {mm_sim.PRIMARY_LAT}s", f"{v['matches']}",
               f"{mm_sim.MIN_FIRST_LOOK} needed for the day-{first} look", delta_color="off", delta_arrow="off")
    row.metric("Settled matches scored", f"{d['scored']}", "hourly", delta_color="off", delta_arrow="off")
    best = max(prim.items(), key=lambda kv: kv[1]["held"]["pnl"] if kv[1]["matches"] else -1e18)
    if best[1]["matches"]:
        h = best[1]["held"]
        row.metric(f"Best K so far at {mm_sim.PRIMARY_LAT}s (in-sample)", f"{best[0] * 100:.0f}c: {_cents(h['pnl'])}",
                   f"ROI {h['roi']:+.1%} ± {h['se']:.1%} on {h['matches']} matches" if h["matches"] > 2 else f"{h['matches']} matches",
                   delta_color="off", delta_arrow="off")
    st.markdown(f"**Return so far at {mm_sim.PRIMARY_LAT}s, by how far under global the bid sits (K)**: held to the result, "
                f"profit over money spent, ± one standard error by match. In-sample until the verdict's first look.")
    tiles = st.container(horizontal=True, gap="medium")
    for k in mm_sim.K_GRID:
        s = prim[k]
        if s["matches"]:
            h = s["held"]
            tiles.metric(f"K = {k * 100:.0f}c held ROI", f"{h['roi']:+.1%}",
                         f"± {h['se']:.1%} · {_cents(h['pnl'])} on {_cents(h['cost'])} · {h['matches']} matches · "
                         f"300s markout {s['mark300']['roi']:+.1%}", delta_color="off", delta_arrow="off")
        else:
            tiles.metric(f"K = {k * 100:.0f}c held ROI", "—", "no settled fills yet", delta_color="off", delta_arrow="off")
    pend = d.get("pending")
    if pend is not None and len(pend):
        pp = pend[pend["lat"] == mm_sim.PRIMARY_LAT]
        age = (time.time() - float(pend["ts"].max())) / 60
        if pp["fills"].sum():
            st.markdown(f"**Waiting for results at {mm_sim.PRIMARY_LAT}s** (matches still in play or not yet settled; "
                        f"updated {age:.0f} min ago, hourly; not counted anywhere until the match settles)")
            st.dataframe(pd.DataFrame({
                "K": [f"{k * 100:.0f}c" for k in pp["k"]], "Matches": pp["matches"], "Fills": pp["fills"],
                "Contracts": pp["contracts"], "Bought": pp["cost"],
                "Markout 60s so far": [m / c if c else None for m, c in zip(pp["mark60"], pp["mark60_cost"])]}),
                hide_index=True, column_config={"Bought": st.column_config.NumberColumn(format="dollar"),
                                                "Markout 60s so far": st.column_config.NumberColumn(format="percent")})
        else:
            st.caption(f"No simulated fills yet on matches waiting for a result (updated {age:.0f} min ago, hourly).")
    if v.get("k"):
        th, tm = v["test_held"], v["test_mark300"]
        st.caption(f"Picked on the first half: K = {v['k'] * 100:.0f}c (train 300s markout t {v['train_mark300_t']:.2f}). Second half: held "
                   f"{th['roi']:+.1%} (t {th['t']:.2f}), 300s markout {tm['roi']:+.1%} (t {tm['t']:.2f}), ${v['per_day']:.2f}/day. "
                   f"PASS needs held t ≥ {mm_sim.T_HELD}, markout t ≥ {mm_sim.T_MARK} and ≥ ${mm_sim.MIN_PER_DAY:.0f}/day.")
    rows = []
    for (k, lat), f in cells.items():
        s = mm_sim.cell_stats(f)
        r = {"K": f"{k * 100:.0f}c", "LAT (s)": lat, "Matches": s["matches"], "Fills": s["fills"], "Contracts": s.get("contracts", 0),
             "Bought": None, "Held P&L": None, "Held ROI": None, "± (by match)": None, **{f"Markout {x}s": None for x in mm_sim.HORIZONS}}
        if s["matches"]:
            h = s["held"]
            r.update({"Bought": h["cost"], "Held P&L": h["pnl"], "Held ROI": h["roi"], "± (by match)": h["se"],
                      **{f"Markout {x}s": s[f"mark{x}"]["roi"] for x in mm_sim.HORIZONS}})
        rows.append(r)
    t = pd.DataFrame(rows)
    pct = st.column_config.NumberColumn(format="percent")
    st.dataframe(t, hide_index=True, width="stretch", column_config={
        "Bought": st.column_config.NumberColumn(format="dollar"), "Held P&L": st.column_config.NumberColumn(format="dollar"),
        "Held ROI": pct, "± (by match)": pct, **{f"Markout {x}s": pct for x in mm_sim.HORIZONS}})
    st.caption("Markout = global's price that many seconds after the fill minus the price paid, over cost: negative means fills came "
               "just before global moved against the bid (picked off). The 1.5s rows repeat the earlier simulation that failed; the "
               "question is whether the faster rows do better. All numbers are in-sample until the verdict's first look.")
    f = pd.concat([cells.get((k, mm_sim.PRIMARY_LAT), pd.DataFrame()).assign(K=f"{k * 100:.0f}c") for k in mm_sim.K_GRID], ignore_index=True)
    if len(f) and "pnl" in f:
        f = f.sort_values("ts").assign(time=lambda x: pd.to_datetime(x["ts"], unit="s", utc=True))
        f["P&L"] = f.groupby("K")["pnl"].cumsum()
        st.altair_chart(alt.Chart(f).mark_line(interpolate="step-after", strokeWidth=2).encode(
            x=alt.X("time:T", title="Fill time (UTC)", scale=alt.Scale(type="utc")), y=alt.Y("P&L:Q", title=f"Cumulative held P&L at {mm_sim.PRIMARY_LAT}s ($)"),
            color=alt.Color("K:N", title="K", legend=alt.Legend(orient="top")),
            tooltip=[alt.Tooltip("time:T", format="%b %d %H:%M", formatType="utc"), "K:N", alt.Tooltip("P&L:Q", format="$.2f")]
        ).properties(height=220), width="stretch")
    else:
        st.info("No settled match has been scored yet: matches are scored once their result is in, hourly.")


# One line per idea, newest first. "Running" rows get their live state in overview(); the rest are closed findings
# (details in CLAUDE.md).
EXPERIMENTS = [
    ("Polymarket US two-sided market making priced off Kalshi (simulated)", "Running", "mmk2"),
    ("Polymarket US resting orders priced off Kalshi, non-esports (simulated)", "Running", "mmk"),
    ("Polymarket US resting orders, pulled within 0.25s (simulated)", "Running", "mm"),
    ("Polymarket US gap: does the price last?", "Running", "pmus"),
    ("Polymarket US gap: sell after 3 minutes", "Running", "quick"),
    ("Polymarket US gap: cut losers at 3 min, hold winners", "Running", "cut"),
    ("Polymarket US gap: hold to the end", "Running", "paper"),
    ("Polymarket US gap before the match (paper)", "Running", "pre"),
    ("Kalshi lag bot, rule changes A and B", "Running", "Frozen Nov 23: skip sides under 50%, skip gaps over 3%. Verdict at 150 matches, with "
     "`lag_replay.py --forward` on the laptop. A pass is weak evidence."),
    ("Kalshi lag bot, real money", "Running", "real"),
    ("Kalshi liquidity rewards", "Closed", "Rewards about cancel what informed traders take (net +0.1% ± 0.15% a day)."),
    ("Resting orders on Kalshi esports", "Closed", "In-play makers lose 8-13% on live matches."),
    ("Forecast model and other retunes", "Closed", "41 rules and a two-venue model: none passed."),
    ("Wait-and-recheck filter", "Closed", "Passed on history by dollars; didn't replicate on live matches."),
    ("Best-of-1 vs best-of-3", "Closed", "No difference beyond chance."),
    ("Tennis", "Closed", "No lag edge and no favourite edge in 3,399 matches; removed from the dashboard."),
    ("Copying Polymarket traders", "Closed", "Selection is real but doesn't cover costs."),
]


def overview(orders: pd.DataFrame, beat: dict | None, last_quote: float | None, pmus_path: str | None) -> None:
    p = load_pmus(pmus_path, db_mtime(pmus_path)) if pmus_path else None
    stat = p["status"] if p else None
    m = real_money_metrics(orders) if len(orders) else None
    age = beat_age(beat)
    st.subheader("Is everything running?")
    row = st.container(horizontal=True, gap="medium")
    seen = min([x for x in (age, time.time() - last_quote if last_quote else None) if x is not None], default=None)
    row.metric("Kalshi lag bot", "–" if seen is None else "Running" if seen <= STALE_AFTER_S else "Not reporting",
               "never seen here" if seen is None else f"last seen {seen:.0f}s ago" if seen < 600 else f"last seen {seen / 3600:.1f}h ago",
               delta_color="off", delta_arrow="off")
    pa = pmus_age(stat)
    row.metric("Polymarket US logger", "–" if pa is None else "Running" if pa <= STALE_AFTER_S else "Not reporting",
               "not started" if pa is None else f"{int(stat['live'])} live matches, checked in {pa:.0f}s ago" if pa < 600 else f"last seen {pa / 3600:.1f}h ago",
               delta_color="off", delta_arrow="off")
    row.metric("Real-money orders", "–" if m is None else "Paused (stop file)" if m["paused"] else
               "On" if m["last"] and time.time() - m["last"] < 86400 else "No order in 24h",
               "none here" if m is None else f"last order {(time.time() - m['last']) / 60:.0f} min ago", delta_color="off", delta_arrow="off")

    pm = (pmus_trader_metrics(p["orders"], "live", since=pmus_trader.PmusLimits().stage_start)
          if p is not None and len(p.get("orders", [])) else None)
    if pm is not None:
        row.metric("Polymarket US real money", "Paused (stop file)" if os.path.exists(pmus_trader.PmusLimits().stop_file) else
                   "On" if pm["last"] and time.time() - pm["last"] < 86400 else "No order in 24h",
                   f"{_cents(pm['total'])} settled on {pm['matches']} matches since the Kelly restart, ${max(pm['to_stop'], 0):,.2f} room to the stop",
                   delta_color="off", delta_arrow="off")

    st.subheader("Real money")
    if m is None:
        st.info("No real-money orders in this database.")
    else:
        row = st.container(horizontal=True, gap="medium")
        row.metric("Real P&L", _cents(m["total"]), f"ROI {m['roi']:+.1%} ± {m['se']:.1%} on {m['matches']} matches" if m["matches"] > 2 else
                   f"{m['matches']} matches", delta_color="off", delta_arrow="off")
        row.metric("Today (UTC)", _cents(m["today"]), f"${max(m['to_daily_stop'], 0):,.2f} left before the daily stop", delta_color="off", delta_arrow="off")
        row.metric("Open now", f"${m['open']:,.2f}", "not settled yet", delta_color="off", delta_arrow="off")
        row.metric("Left before the final stop", f"${max(m['to_stop'], 0):,.2f}", "stops for good at the starting balance", delta_color="off", delta_arrow="off")
        real_pnl_chart(orders, 200)
        st.caption("± is one standard error by match. A range that includes 0 means the result can't be told from break-even.")

    st.subheader("Experiments")
    rows = []
    for name, state, note in EXPERIMENTS:
        if note == "pmus":
            if stat is None:
                state, note = "Not started", "The logger hasn't written to this database."
            else:
                v = pmus_score.verdict(p["signals"], stat["started_ts"], time.time())
                label, note = pmus_verdict_line(v)
                state = "Running" if label == "Collecting" else label
        elif note == "quick":
            if stat is None or p["quick_start"] is None:
                state, note = "Not started", "The logger hasn't set it up in this database."
            else:
                label, text = quick_verdict_line(pmus_quick.verdict(p["quick"], p["quick_start"], time.time()))
                q = pmus_quick.stats(p["quick"])
                state, note = ("Running" if label == "Collecting" else label), f"{_cents(q['pnl'])} closed on {q['matches']} matches. {text}"
        elif note == "cut":
            if stat is None or p["cut_start"] is None:
                state, note = "Not started", "The logger hasn't set it up in this database."
            else:
                label, text = cut_verdict_line(pmus_cut.verdict(p["cut"], p["cut_start"], time.time()))
                q = pmus_cut.stats(p["cut"])
                state, note = ("Running" if label == "Collecting" else label), f"{_cents(q['pnl'])} closed on {q['matches']} matches. {text}"
        elif note == "paper":
            if stat is None:
                state, note = "Not started", "The logger hasn't written to this database."
            else:
                label, text = paper_verdict_line(pmus_paper.verdict(p["paper"], stat["started_ts"], time.time()))
                q = pmus_paper.stats(p["paper"])
                state, note = ("Running" if label == "Collecting" else label), f"{_cents(q['pnl'])} settled on {q['matches']} matches. {text}"
        elif note == "pre":
            if p is None or p.get("pre_start") is None:
                state, note = "Not started", "No pre-match rows in this database yet."
            else:
                v = pmus_pre_paper.verdict(p["pre_paper"], p["pre_start"], time.time())
                q = pmus_pre_paper.stats(p["pre_paper"])
                state = "Running" if v["verdict"] == "collecting" else v["verdict"]
                note = (f"{_cents(q['pnl'])} settled on {q['matches']} matches. " +
                        (f"{v['matches']} of {v['next_look'] or pmus_pre_paper.LOOKS[-1]} settled matches to the next look, day {v['days']:.1f} of "
                         f"{pmus_pre_paper.MAX_DAYS:.0f}." if v["verdict"] == "collecting" else f"Decided at the look at {v['look']} matches."))
        elif note == "mm":
            mp = mm_db()
            md = load_mm(mp, time_bucket(60)) if mp else None
            if md is None or md["status"] is None:
                state, note = "Not started", "No maker-test log here (`mm.db`)."
            else:
                v = mm_sim.verdict(md["cells"], md["start"] or float(md["status"]["started_ts"]), time.time())
                state = "Running" if v["verdict"] == "collecting" else v["verdict"]
                note = (f"{md['scored']} settled matches scored, {v['matches']} with fills at {mm_sim.PRIMARY_LAT}s. "
                        + (f"Day {v['days']:.1f}; first look on day {mm_sim.LOOK_DAYS[0]} with {mm_sim.MIN_FIRST_LOOK}+ matches, last on day "
                           f"{mm_sim.LOOK_DAYS[-1]}." if v["verdict"] == "collecting" else f"Decided on day {v['look']}."))
        elif note == "mmk2":
            kp = mmk_db()
            kd = load_mmk(kp, time_bucket(60)) if kp else None
            if kd is None or kd["status"] is None:
                state, note = "Not started", "No Kalshi-anchored maker log here (`mmk.db`)."
            else:
                v = mmk_sim.verdict(kd["two"], kd["start"] or float(kd["status"]["started_ts"]), time.time())
                state = "Running" if v["verdict"] == "collecting" else v["verdict"]
                note = (f"{v['matches']} events with fills at {mmk_sim.PRIMARY_LAT}s. "
                        + (f"Day {v['days']:.1f}; first look on day {mmk_sim.LOOK_DAYS[0]} with {mmk_sim.MIN_FIRST_LOOK}+ events."
                           if v["verdict"] == "collecting" else f"Decided on day {v['look']}."))
        elif note == "mmk":
            kp = mmk_db()
            kd = load_mmk(kp, time_bucket(60)) if kp else None
            if kd is None or kd["status"] is None:
                state, note = "Not started", "No Kalshi-anchored maker log here (`mmk.db`)."
            else:
                v = mmk_sim.verdict(kd["cells"], kd["start"] or float(kd["status"]["started_ts"]), time.time())
                state = "Running" if v["verdict"] == "collecting" else v["verdict"]
                note = (f"{kd['scored']} settled US markets scored, {v['matches']} events with fills at {mmk_sim.PRIMARY_LAT}s. "
                        + (f"Day {v['days']:.1f}; first look on day {mmk_sim.LOOK_DAYS[0]} with {mmk_sim.MIN_FIRST_LOOK}+ events, last on day "
                           f"{mmk_sim.LOOK_DAYS[-1]}." if v["verdict"] == "collecting" else f"Decided on day {v['look']}."))
        elif note == "real":
            note = "No orders here." if m is None else f"{_cents(m['total'])} on {m['matches']} matches. Stops for good if it falls back to the starting balance."
            state = "Paused" if m and m["paused"] else state
        rows.append({"Experiment": name, "State": state, "Where it stands": note})
    st.table(pd.DataFrame(rows).set_index("Experiment"))     # a table wraps long notes; a dataframe cuts them off


# --------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------

@contextlib.contextmanager
def timed(name: str):
    """DASHBOARD_PROFILE=1 prints how long each part of a page run took (stderr / the service journal)."""
    if not os.environ.get("DASHBOARD_PROFILE"):
        yield
        return
    t0 = time.perf_counter()
    yield
    print(f"[dashboard] {name}: {time.perf_counter() - t0:.2f}s", file=sys.stderr, flush=True)


def page(path: str, selected: list[str] | None) -> None:
    with timed("page total"):
        _page(path, selected)


def _page(path: str, selected: list[str] | None) -> None:
    with timed("load main db"):
        data = load(path, db_mtime(path))
    trades, runs = data["trades"], data["runs"]
    if selected is not None:
        trades = trades[trades["run_id"].isin(selected)]
        runs = runs[runs["run_id"].isin(selected)]
    with timed("lag_db pick"):
        lag_path = lag_db(path)
    sessions, lag_trades, beat, shadow_orders, orders = pd.DataFrame(), pd.DataFrame(), None, pd.DataFrame(), pd.DataFrame()
    mtime = db_mtime(lag_path) if lag_path else 0.0
    if lag_path is not None:
        with timed("load_lag"):
            sessions, lag_trades, beat, shadow_orders = load_lag(lag_path, mtime)
            orders = load_live(lag_path, mtime)
    home, money, lag_tab, us_tab, arb_tab, mm_tab, archive = st.tabs(["Overview", "Real money", "Lag bot", "Polymarket US", "Arbitrage", "Maker test", "Archive"])
    with home, timed("overview tab"):
        overview(orders, beat, float(sessions["last"].max()) if len(sessions) else None, pmus_db())
    with money, timed("real money tab"):
        live_view(orders)
        shadow_view(shadow_orders)
    with lag_tab, timed("lag tab"):
        if lag_path is None:
            lag_view(pd.DataFrame(), pd.DataFrame(), lambda run, since: pd.DataFrame())
        else:
            if lag_path != path:
                st.caption(f"Reading `{Path(lag_path).name}`, the database with the newest lag-test quotes (the "
                           f"sidebar picks `{Path(path).name}` for the Archive). Refresh the server copy with "
                           "`deploy/pull_db.sh root@HOST`.")

            def quotes(run, since):
                with timed("quote window"):
                    return load_lag_quotes(lag_path, run, since, mtime)
            lag_view(sessions, lag_trades, quotes, path=lag_path,
                     load_marks=lambda tickers: load_lag_marks(lag_path, tuple(tickers), mtime), beat=beat)
    with us_tab, timed("polymarket us tab"):
        pmus_view(pmus_db())
    with arb_tab, timed("arbitrage tab"):
        arb_view(arb_db())
    with mm_tab, timed("maker tab"):
        mm_view(mm_db())
        st.divider()
        mmk_view(mmk_db())
    with archive, timed("archive tab"):
        st.caption(f"The older odds-based tools, on the sidebar's database: `{Path(path).name}` · {trades['run_id'].nunique()} run(s) · "
                   f"{len(trades):,} paper trades. The sidebar's run filter applies here only.")
        perf, trade_tab, compare, feed_tab, cov = st.tabs(["Performance", "Trades", "Kalshi vs books", "Live feed", "Coverage & matcher"])
        with perf:
            performance(trades, runs)
        with trade_tab:
            trades_view(trades, runs)
        with compare:
            compare_view(data["quotes"])
        with feed_tab:
            feed_view(data["feed"], data["scans"], data["results"])
        with cov:
            coverage_view(data["scans"], data["results"])


def main() -> None:
    path, selected, live, every = sidebar()
    st.fragment(run_every=every if live else None)(page)(path, selected)


main()
