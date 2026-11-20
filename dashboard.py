"""Streamlit command center for the paper-trading bot.

    streamlit run dashboard.py
    DASHBOARD_DB=seeds_50.db streamlit run dashboard.py
    DASHBOARD_TENNIS_DB=/var/lib/tradingbot/lag_tennis.db ...   # the Tennis tab's DB (default: ./lag_tennis*.db)

Reads SQLite directly (paper_trades / runs / match_scans / match_results), so it
shows whatever paper_trader.py, coverage.py or the buttons here have written.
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
from database import TradeDB
from games import KALSHI_SERIES_GAMES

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


# What the Lag test tab reads from lag_quotes. The replay-only columns (Polymarket bid/ask/last, depth) stay on disk.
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


def lag_db(selected: str) -> str | None:
    """The DB the Lag test tab reads: the selected one if it has lag quotes, else whichever DB here has the newest
    quote (a fresh `deploy/pull_db.sh` copy of the server's beats an old local session)."""
    newest: dict[str, float] = {}
    for path in dict.fromkeys([selected, *sorted(glob.glob("*.db"))]):
        if selected in newest:
            break
        if not os.path.exists(path) or "tennis" in Path(path).name:   # tennis has its own tab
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
    dbs = sorted({*glob.glob("*.db"), os.environ.get("DASHBOARD_DB", "paper_trades.db")})
    default = os.environ.get("DASHBOARD_DB", "paper_trades.db")
    path = st.sidebar.selectbox("Database", dbs, index=dbs.index(default))
    data = load(path, db_mtime(path))

    runs = data["runs"]
    run_ids = list(dict.fromkeys([*runs["run_id"], *data["trades"]["run_id"]]))
    labels = {r: f"seed {int(s)} · {r}" if pd.notna(s) else r
              for r, s in zip(runs["run_id"], runs["seed"])} if len(runs) else {}
    scope = st.sidebar.radio("Runs", ["All", "Latest", "Pick"], horizontal=True)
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
    st.caption("Expected is the edge each fill had when taken. Marked uses real P&L for settled fills and the latest "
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


def live_view(orders: pd.DataFrame) -> None:
    """Real-money orders (executor.LiveExecutor): what was sent to Kalshi production, what filled, what it made."""
    if orders.empty:
        return
    st.subheader("Real money (tiny live stage)")
    st.caption("Orders sent to Kalshi with real money, the same decisions as shadow mode, within hard limits: $5.25 an "
               "order, $20 a match, $100 open, $20 daily loss, and a $50 total-loss stop. Halt at once with "
               "`touch /var/lib/tradingbot/LIVE_STOP` on the server.")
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
    row.metric("Settled P&L", _cents(done["pnl"].sum()) if len(done) else "–",
               f"ROI {done['pnl'].sum() / done['cost'].sum():+.1%} on {done['event_id'].nunique()} matches"
               if len(done) else "nothing settled yet", delta_color="off", delta_arrow="off")
    recent = orders.sort_values("created_ts", ascending=False).head(50).assign(
        time=lambda d: pd.to_datetime(d["created_ts"], unit="s", utc=True))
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
# Tennis (lagtrader.py --sport tennis --favourites): two paper strategies plus the every-ask tests
# --------------------------------------------------------------------------

TENNIS_SINCE = pd.Timestamp("2026-11-14 22:21:00", tz="UTC").timestamp()   # tennis service went live
TENNIS_DECIDE = {"matches": 150, "days": 14, "t": 2.5}                      # pre-registered in CLAUDE.md
FAV_MIN_ASK, FAV_MAX_ASK = lagtrader.FavConfig.min_ask, lagtrader.FavConfig.max_ask
TENNIS_MIN_FAIR = 0.65                                                      # the tennis lag bot's --min-side-fair
STRATEGY_NAMES = {"polymarket": "Polymarket gap (1-4%, fav 65%+)", "kalshi_fav": "Kalshi favourites (flat $5)"}
TOUR_NAMES = {"KXATPMATCH": "ATP", "KXWTAMATCH": "WTA", "KXATPCHALLENGERMATCH": "ATP Challenger",
              "KXWTACHALLENGERMATCH": "WTA Challenger"}


def tennis_db() -> str | None:
    env = os.environ.get("DASHBOARD_TENNIS_DB")
    if env:
        return env if os.path.exists(env) else None
    found = [p for p in glob.glob("lag_tennis*.db") if os.path.exists(p)]
    return max(found, key=db_mtime) if found else None


@st.cache_data(ttl=5, show_spinner=False, max_entries=2)
def load_tennis_asks(path: str) -> pd.DataFrame:
    """The every-ask sample (a trigger-kept table, cheap to read). Refreshed once a minute, not on every flush."""
    with TradeDB(path) as db:
        return db.lag_minute_asks_df()


load_tennis_asks = st.cache_data(ttl=60, show_spinner=False, max_entries=2)(load_tennis_asks)


def load_tennis(path: str, mtime: float) -> dict:
    """Everything the Tennis tab shows. All small: fills, sessions, one in-play ask per market per minute, and the
    latest session's last 2 minutes of quotes for the board."""
    with TradeDB(path) as db:
        sessions = db.lag_sessions_df()
        feed = db.feed_status_df()
        beat = feed[feed["source"] == "lagtrader"]
        board = pd.DataFrame()
        if len(sessions):
            last = sessions.iloc[-1]
            board = db.lag_quotes_df(last["run_id"], since_ts=last["last"] - LIVE_WINDOW_S, columns=LAG_VIEW_COLS)
        return {"sessions": sessions, "trades": db.trades_df(),
                "beat": beat.iloc[0].to_dict() if len(beat) else None, "board": board}


def tour_of(ticker: str) -> str:
    return TOUR_NAMES.get(str(ticker).split("-", 1)[0], "Other")


def _t_by_match(pnl: pd.Series) -> float:
    return pnl.mean() / (pnl.std() / len(pnl) ** 0.5) if len(pnl) > 2 and pnl.std() > 0 else float("nan")


def paper_summary(t: pd.DataFrame, name: str) -> dict:
    done = t[t["status"] == "settled"]
    pm = done.groupby("event_id")["pnl"].sum()
    cost = done["total_cost"].sum()
    return {"strategy": name, "kind": "Paper fills", "fills": len(t), "matches": t["event_id"].nunique(),
            "settled matches": len(pm), "cost": t["total_cost"].sum(), "pnl": done["pnl"].sum(),
            "roi": done["pnl"].sum() / cost if cost else float("nan"),
            "expected": (done["edge"] * done["total_cost"]).sum() / cost if cost else float("nan"),
            "t": _t_by_match(pm), "open": t.loc[t["status"] != "settled", "total_cost"].sum()}


def ask_returns(a: pd.DataFrame) -> pd.DataFrame:
    """Every-ask sample, resolved markets only, as a 1-contract buy held to the result after Kalshi's fee."""
    a = a[a["result"].isin(["yes", "no"])]
    cost = a["kalshi_ask"] + engine.KALSHI_TAKER_FEE_RATE * a["kalshi_ask"] * (1 - a["kalshi_ask"])
    return a.assign(ret=(a["result"] == "yes") / cost - 1)


def every_ask_summary(a: pd.DataFrame, name: str) -> dict:
    pm = a.groupby("event_id")["ret"].mean()
    return {"strategy": name, "kind": "Every ask (1 a minute)", "fills": len(a), "matches": a["event_id"].nunique(),
            "settled matches": len(pm), "cost": float("nan"), "pnl": float("nan"),
            "roi": a["ret"].mean() if len(a) else float("nan"), "expected": float("nan"), "t": _t_by_match(pm),
            "open": float("nan")}


def kalshi_fav(a: pd.DataFrame) -> pd.Series:
    return a["kalshi_ask"].between(FAV_MIN_ASK - 1e-9, FAV_MAX_ASK + 1e-9)


def lag_rule(a: pd.DataFrame) -> pd.Series:
    spread_ok = a["poly_spread"].notna() & (a["poly_spread"] <= BOT_MAX_SPREAD + 1e-9)
    return a["edge"].between(0.01 - 1e-9, 0.04 + 1e-9) & (a["fair_prob"] >= TENNIS_MIN_FAIR - 1e-9) & spread_ok


def tennis_view(path: str | None) -> None:
    if path is None:
        st.info("No tennis database here. The server writes `/var/lib/tradingbot/lag_tennis.db` (set "
                "`DASHBOARD_TENNIS_DB`), or run `python lagtrader.py --sport tennis --db lag_tennis.db --favourites`.")
        return
    d = load_tennis(path, db_mtime(path))
    sessions, trades, beat, board = d["sessions"], d["trades"], d["beat"], d["board"]
    asks = load_tennis_asks(path)
    if sessions.empty:
        st.info(f"`{Path(path).name}` has no tennis quotes yet.")
        return
    last = sessions["last"].max()
    age, hb = time.time() - last, beat_age(beat)
    if age <= STALE_AFTER_S:
        st.success(f"Tennis bot running · last quote {age:.0f}s ago · {len(sessions)} session(s) since "
                   f"{pd.to_datetime(sessions['start'].min(), unit='s', utc=True):%b %d %H:%M} UTC")
    elif hb is not None and hb <= STALE_AFTER_S:
        st.info(f"Tennis bot running (checked in {hb:.0f}s ago), no match linked right now. "
                f"Last quote {age / 60:.0f} min ago.")
    else:
        st.warning(f"Tennis bot isn't writing: last quote {age / 60:.0f} min ago. See `deploy/status.sh`.")

    tours = sorted(set(TOUR_NAMES.values()))
    shown = st.multiselect("Tours", tours, default=tours, key="tennis_tours")
    if len(trades):
        trades = trades[trades["ticker"].map(tour_of).isin(shown)]
    asks = asks[asks["ticker"].map(tour_of).isin(shown)] if len(asks) else asks
    r = ask_returns(asks) if len(asks) else asks.assign(ret=[])

    st.subheader("Strategies")
    rows = [paper_summary(trades[trades["sharp_source"] == src] if len(trades) else trades, name)
            for src, name in STRATEGY_NAMES.items()]
    rows += [every_ask_summary(r[kalshi_fav(r)], f"Kalshi ask {FAV_MIN_ASK:.0%}-{FAV_MAX_ASK:.0%} (any gap)"),
             every_ask_summary(r[r["fair_prob"] >= TENNIS_MIN_FAIR - 1e-9], "Polymarket 65%+ (any gap)"),
             every_ask_summary(r[lag_rule(r)], "Polymarket gap rule"),
             every_ask_summary(r, "Every in-play ask (baseline)")]
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", column_config={
        "strategy": "Strategy", "kind": "Measured on",
        "fills": st.column_config.NumberColumn("Fills / asks", format="%d"),
        "matches": st.column_config.NumberColumn("Matches", format="%d"),
        "settled matches": st.column_config.NumberColumn("Settled matches", format="%d"),
        "cost": st.column_config.NumberColumn("Spent", format="dollar"),
        "pnl": st.column_config.NumberColumn("Settled P&L", format="dollar"),
        "roi": st.column_config.NumberColumn("Return", format="percent",
                                             help="Paper: settled P&L / settled cost. Every ask: mean 1-contract return"),
        "expected": st.column_config.NumberColumn("Expected", format="percent",
                                                  help="Edge at fill. For the favourites trader it is the assumed 4.5%"),
        "t": st.column_config.NumberColumn("t (by match)", format="%.2f"),
        "open": st.column_config.NumberColumn("Open", format="dollar")})
    fav_r = r[kalshi_fav(r)]
    days = (time.time() - TENNIS_SINCE) / 86400
    st.caption(
        f"**Decision rule, fixed before the data (CLAUDE.md):** after at least {TENNIS_DECIDE['days']} days and "
        f"{TENNIS_DECIDE['matches']} settled matches, Kalshi favourites pass only if both the paper fills and every "
        f"ask in {FAV_MIN_ASK:.0%}-{FAV_MAX_ASK:.0%} are positive with t ≥ {TENNIS_DECIDE['t']} by match, in both "
        f"halves. Now: day {days:.1f} of {TENNIS_DECIDE['days']}, {fav_r['event_id'].nunique()} settled matches in the "
        "every-ask sample. Count matches, not fills: one match is one bet. Results are cached hourly by the server's "
        "settle job (markets quiet for 30 min).")

    st.subheader("Kalshi favourites by gap to Polymarket")
    st.caption("Every in-play ask priced 65-95c on Kalshi, grouped by how it compares with the Polymarket mid (edge "
               "after Kalshi's fee if Polymarket is right). The backtest found +4-5% in every band, including when "
               "Kalshi was dearer: if that holds, these rows are all positive.")
    if fav_r.empty:
        st.info("No resolved favourite asks yet: markets settle after the match, and results are fetched hourly.")
    else:
        bands = pd.cut(fav_r["edge"], [-1, -0.04, -0.02, 0, 0.02, 0.04, 10], right=False)
        g = [{"gap band": str(b), "asks": len(x), "matches": x["event_id"].nunique(), "return": x["ret"].mean(),
              "t": _t_by_match(x.groupby("event_id")["ret"].mean())} for b, x in fav_r.groupby(bands, observed=True)]
        st.dataframe(pd.DataFrame(g), hide_index=True, width="stretch", column_config={
            "gap band": "Edge vs Polymarket", "asks": "Asks", "matches": "Matches",
            "return": st.column_config.NumberColumn("Return", format="percent"),
            "t": st.column_config.NumberColumn("t (by match)", format="%.2f")})

    st.subheader("Live board")
    b = board[(board["in_play"] == 1) & board["ticker"].map(tour_of).isin(shown)] if len(board) else board
    if b.empty:
        st.info("No in-play tennis match quoted in the last 2 minutes.")
    else:
        b = b.sort_values("ts").groupby("ticker").tail(1)
        b = b.assign(tour=b["ticker"].map(tour_of),
                     fav=[("Buys (every 5 min)" if FAV_MIN_ASK - 1e-9 <= a <= FAV_MAX_ASK + 1e-9 else "—")
                          if pd.notna(a) else "No ask" for a in b["kalshi_ask"]],
                     lag=["Would buy" if ok else "—" for ok in lag_rule(b)])
        st.dataframe(b.sort_values(["tour", "match_title", "side"])[
            ["tour", "match_title", "side", "kalshi_ask", "kalshi_bid", "fair_prob", "edge", "poly_spread", "fav", "lag"]],
            hide_index=True, width="stretch", column_config={
                "tour": "Tour", "match_title": "Match", "side": "Player",
                "kalshi_ask": st.column_config.NumberColumn("Kalshi ask", format="percent"),
                "kalshi_bid": st.column_config.NumberColumn("Kalshi bid", format="percent"),
                "fair_prob": st.column_config.NumberColumn("Polymarket", format="percent"),
                "edge": st.column_config.NumberColumn("Edge vs Polymarket", format="percent"),
                "poly_spread": st.column_config.NumberColumn("Poly spread", format="percent"),
                "fav": "Kalshi favourites", "lag": "Polymarket gap"})

    st.subheader("Recent paper fills")
    if trades.empty:
        st.info("No tennis paper fills yet.")
    else:
        f = trades.sort_values("fill_ts", ascending=False).head(100)
        f = f.assign(strategy=f["sharp_source"].map(STRATEGY_NAMES).fillna(f["sharp_source"]),
                     tour=f["ticker"].map(tour_of), when=pd.to_datetime(f["fill_ts"], utc=True, format="ISO8601"),
                     result=f["won"].map({1: "Won", 0: "Lost"}).fillna("Void").where(f["status"] == "settled", "Open"))
        st.dataframe(f[["when", "strategy", "tour", "outcome_name", "fill_price", "fair_prob", "contracts", "total_cost",
                        "result", "pnl"]], hide_index=True, width="stretch", column_config={
            "when": st.column_config.DatetimeColumn("Filled (UTC)", format="MMM D HH:mm"),
            "strategy": "Strategy", "tour": "Tour", "outcome_name": "Player",
            "fill_price": st.column_config.NumberColumn("Price", format="%.2f"),
            "fair_prob": st.column_config.NumberColumn("Fair used", format="percent"),
            "contracts": st.column_config.NumberColumn("Contracts", format="%d"),
            "total_cost": st.column_config.NumberColumn("Cost", format="dollar"),
            "result": "Result", "pnl": st.column_config.NumberColumn("P&L", format="dollar")})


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
    st.caption(f"`{Path(path).name}` · {trades['run_id'].nunique()} run(s) · {len(trades):,} trades")
    lag_tab, tennis_tab, compare, perf, trade_tab, feed_tab, cov = st.tabs(
        ["Lag test", "Tennis", "Kalshi vs books", "Performance", "Trades", "Live feed", "Coverage & matcher"])
    with tennis_tab, timed("tennis tab"):
        tennis_view(tennis_db())
    with lag_tab, timed("lag tab"):
        with timed("lag_db pick"):
            lag_path = lag_db(path)
        if lag_path is None:
            lag_view(pd.DataFrame(), pd.DataFrame(), lambda run, since: pd.DataFrame())
        else:
            if lag_path != path:
                st.caption(f"Reading `{Path(lag_path).name}`, the database with the newest lag-test quotes (the "
                           f"sidebar picks `{Path(path).name}` for the other tabs). Refresh the server copy with "
                           "`deploy/pull_db.sh root@HOST`.")
            mtime = db_mtime(lag_path)
            with timed("load_lag"):
                sessions, lag_trades, beat, shadow_orders = load_lag(lag_path, mtime)

            def quotes(run, since):
                with timed("quote window"):
                    return load_lag_quotes(lag_path, run, since, mtime)
            lag_view(sessions, lag_trades, quotes, path=lag_path,
                     load_marks=lambda tickers: load_lag_marks(lag_path, tuple(tickers), mtime), beat=beat)
            live_view(load_live(lag_path, mtime))
            shadow_view(shadow_orders)
    with timed("other tabs"):
        with compare:
            compare_view(data["quotes"])
        with perf:
            performance(trades, runs)
        with trade_tab:
            trades_view(trades, runs)
        with feed_tab:
            feed_view(data["feed"], data["scans"], data["results"])
        with cov:
            coverage_view(data["scans"], data["results"])


def main() -> None:
    path, selected, live, every = sidebar()
    st.fragment(run_every=every if live else None)(page)(path, selected)


main()
