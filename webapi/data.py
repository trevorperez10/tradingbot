"""Overview data for the web dashboard, from the databases the bots already write. Read-only.

Every number carries the evidence level it comes from (EVIDENCE), and nothing here adds results across levels: real money,
shadow, paper and simulated fills are separate books, and backtests are reported only as the registry records them
(they have no daily series, so none is drawn). A number that can't be computed is None, never a placeholder.

Books (one per strategy and evidence level), all normalised to one ledger shape (`LEDGER_COLS`):
  pmus_real            Polymarket US trader, real orders (pmus_orders, mode live, filled), commission actually charged
  pmus_shadow          the same trader in shadow mode (simulated IOC fills on the live book)
  pmus_paper_hold      the frozen in-play paper account (pmus_paper), rebated fee
  pmus_prematch_paper  the frozen pre-match paper account (pmus_pre_paper)
  kalshi_lag_real      the retired Kalshi lag bot's real orders, from the tax ledger (one row per market position)
"""

from __future__ import annotations

import math
import os
import shutil
import sqlite3
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

import experiments
import pmus_paper
import pmus_pre_paper
import pmus_score
import pmus_trader

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ("real", "shadow", "paper", "simulated_fill", "price_log", "historical_backtest")
LEDGER_COLS = ["cid", "pos", "ts", "settled_ts", "cost", "fee", "pnl", "contracts", "payout", "fair", "edge", "slip_c", "title", "game"]
RANGES = {"today": None, "7d": 7, "30d": 30, "90d": 90, "all": None}
STALE_S = 120.0
MM_GAMES = ("cs2", "dota2", "lol", "valorant")     # the games the maker log follows


@dataclass(frozen=True)
class Paths:
    pmus: str | None
    mm: str | None
    mmk: str | None
    kalshi_ledger: str | None                # kalshi_attribution.py's attribution_positions.csv
    pmus_cash: str | None = None             # pmus_tax_ledger.py's cash-YEAR.csv (fee rebates received)
    hedged: str | None = None                # mm_live.py --hedged (shadow: sends no orders)
    depth: str | None = None                 # depth_logger.py (global order book depth)

    @classmethod
    def from_env(cls) -> "Paths":
        def pick(env: str, *defaults: str) -> str | None:
            for p in ([os.environ[env]] if os.environ.get(env) else []) + list(defaults):
                if p and Path(p).exists():
                    return p
            return None
        return cls(pick("TB_PMUS_DB", "/var/lib/tradingbot/pmus.db", str(ROOT / "pmus.db")),
                   pick("TB_MM_DB", "/var/lib/tradingbot/mm.db", str(ROOT / "mm.db")),
                   pick("TB_MMK_DB", "/var/lib/tradingbot/mmk.db", str(ROOT / "mmk.db")),
                   pick("TB_KALSHI_ATTRIBUTION", "/var/lib/tradingbot/tax-attribution/attribution_positions.csv",
                        str(ROOT / "tax" / "attribution" / "attribution_positions.csv")),
                   pick("TB_PMUS_CASH", "/var/lib/tradingbot/tax-pmus/cash-2026.csv", str(ROOT / "tax" / "polymarket-us" / "cash-2026.csv")),
                   pick("TB_HEDGED_DB", "/var/lib/tradingbot/mm_hedged.db", str(ROOT / "mm_hedged.db")),
                   pick("TB_DEPTH_DB", "/var/lib/tradingbot/depth.db", str(ROOT / "depth.db")))


def connect(path: str) -> sqlite3.Connection:
    """Read-only: the file is opened with mode=ro and the connection refuses writes."""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    con.execute("PRAGMA query_only = ON")
    return con


def read(con: sqlite3.Connection, sql: str, params: tuple = ()) -> pd.DataFrame:
    return pd.read_sql_query(sql, con, params=params)


def has_table(con: sqlite3.Connection, name: str) -> bool:
    return con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def clean(x):
    """JSON-safe: NaN / inf become None, numpy scalars become Python numbers."""
    if isinstance(x, dict):
        return {k: clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [clean(v) for v in x]
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        x = float(x)
        return None if math.isnan(x) or math.isinf(x) else x
    if isinstance(x, np.bool_):
        return bool(x)
    return x


# --------------------------------------------------------------------------------------------------------------------
# Books -> ledgers
# --------------------------------------------------------------------------------------------------------------------

def pos_key(cid: pd.Series, side: pd.Series) -> pd.Series:
    """Position = match + team. A missing team stays its own key ("?"), never dropped from a groupby."""
    return cid.astype(str) + ":" + side.map(lambda v: "?" if pd.isna(v) else str(int(v)))


def orders_ledger(o: pd.DataFrame, mode: str) -> pd.DataFrame:
    f = o[(o["mode"] == mode) & (o["status"] == "filled")].copy()
    if f.empty:
        return pd.DataFrame(columns=LEDGER_COLS)
    f["contracts"] = f["fill_qty"]
    f["pos"] = pos_key(f["cid"], f["us_side"])
    f["slip_c"] = (f["fill_px"] - f["ask"]) * 100           # cents a contract above the ask seen at the signal (both for the team bought)
    f["pnl"] = np.where(f["settled_ts"].notna(), f["pnl"], np.nan)
    return f.reindex(columns=LEDGER_COLS)


def paper_ledger(p: pd.DataFrame) -> pd.DataFrame:
    if p.empty:
        return pd.DataFrame(columns=LEDGER_COLS)
    p = p.copy()
    settled = p["status"] == "settled"
    p["pos"] = pos_key(p["cid"], p["side"])          # the paper accounts buy both teams of a match
    p["settled_ts"] = np.where(settled, p["result_ts"], np.nan)
    p["pnl"] = np.where(settled, p["pnl"], np.nan)
    p["fair"] = np.nan
    p["edge"] = np.nan
    p["slip_c"] = np.nan
    return p.reindex(columns=LEDGER_COLS)


def kalshi_attribution(path: str | None) -> tuple[pd.DataFrame, dict | None]:
    """The retired Kalshi lag bot's real positions: kalshi_attribution.py's positions whose every fill matched one of the
    bot's own order ids (class "bot"). Mixed and unknown positions are never counted as the bot's; their counts are
    returned so the page can say what was left out."""
    if not path:
        return pd.DataFrame(columns=LEDGER_COLS), None
    a = pd.read_csv(path)
    counts = {"positions": a["class"].value_counts().to_dict(), "file": os.path.basename(path)}
    k = a[a["class"] == "bot"].copy()
    if k.empty:
        return pd.DataFrame(columns=LEDGER_COLS), counts
    ts = lambda c: pd.to_datetime(k[c], utc=True, format="ISO8601", errors="coerce").map(lambda t: t.timestamp() if pd.notna(t) else np.nan)
    k["ts"], k["settled_ts"] = ts("opened_utc"), ts("closed_utc")
    k["cid"], k["pos"], k["cost"], k["pnl"] = k["event_ticker"], k["ticker"], k["cost_basis"], k["gain_loss"]
    k["pnl"] = np.where(k["settled_ts"].notna(), k["pnl"], np.nan)
    k["title"], k["game"] = k["event_ticker"], k["ticker"].str.extract(r"^KX([A-Z0-9]+?)GAME", expand=False).str.lower()
    for c in ("fair", "edge", "slip_c"):
        k[c] = np.nan
    return k.reindex(columns=LEDGER_COLS), counts


def rebates(path: str | None) -> dict | None:
    """Polymarket US taker-fee rebates actually received (pmus_tax_ledger.py's cash CSV). Shown beside the real-money book,
    never added into its P&L: rebates are account-wide and arrive weekly."""
    if not path:
        return None
    c = pd.read_csv(path)
    r = c[c["type"].astype(str).str.contains("rebate", case=False)]
    return {"total": float(r["amount"].sum()), "count": len(r), "last": None if r.empty else str(r["date_utc"].max()),
            "file": os.path.basename(path)}


BOOKS = {
    "pmus_real": {"label": "Polymarket US · real money (stage 2)", "evidence": "real", "registry": "pmus_trader_real",
                  "fee_basis": "commission actually charged; the weekly 70% rebate is not counted"},
    "pmus_shadow": {"label": "Polymarket US · shadow", "evidence": "shadow", "registry": "pmus_trader_shadow",
                    "fee_basis": "full API taker fee (0.0695), as real orders are charged"},
    "pmus_paper_hold": {"label": "Polymarket US in-play · paper", "evidence": "paper", "registry": "pmus_paper_hold",
                        "fee_basis": "rebated fee (the frozen rule's); not comparable to real money without the rebate"},
    "pmus_prematch_paper": {"label": "Polymarket US pre-match · paper", "evidence": "paper", "registry": "pmus_prematch_paper",
                            "fee_basis": "rebated fee before 2027-01-01, full after (the frozen rule's)"},
    "kalshi_lag_real": {"label": "Kalshi esports lag · real money (retired)", "evidence": "real", "registry": "kalshi_lag_real",
                        "fee_basis": "Kalshi fees from its own fill records"},
}


# --------------------------------------------------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------------------------------------------------

def window(key: str, now: float) -> tuple[float, float, str]:
    """(start, end, label) of a range key, in UTC days."""
    day0 = pd.Timestamp(now, unit="s", tz="UTC").normalize().timestamp()
    if key == "today":
        return day0, now, "Today (UTC)"
    if key == "all":
        return 0.0, now, "All time"
    n = RANGES.get(key)
    if n is None:
        raise ValueError(f"unknown range {key!r}")
    return day0 - (n - 1) * 86400, now, f"Last {n} days"


def clustered_roi(pnl: pd.Series, cost: pd.Series) -> tuple[float, float]:
    """Pooled pnl / cost and its standard error clustered by match (one row per match)."""
    c = float(cost.sum())
    if c <= 0:
        return math.nan, math.nan
    r = float(pnl.sum()) / c
    n = len(pnl)
    se = math.sqrt(((pnl - r * cost) ** 2).sum() * n / max(n - 1, 1)) / c if n > 1 else math.nan
    return r, se


def outcome(payout: float, contracts: float) -> str:
    if not contracts or contracts <= 0 or pd.isna(payout):
        return "unknown"
    x = payout / contracts
    return "won" if x >= 0.99 else "lost" if x <= 0.01 else "void"


def book_metrics(led: pd.DataFrame, start: float, end: float) -> dict:
    """Settled results in [start, end) by settlement time, entry quality of positions opened in it, and what is open now."""
    s = led[led["settled_ts"].notna() & (led["settled_ts"] >= start) & (led["settled_ts"] < end)]
    by = s.groupby("cid").agg(pnl=("pnl", "sum"), cost=("cost", "sum"))          # one row per match: ROI and its clustered error
    roi, se = clustered_roi(by["pnl"], by["cost"]) if len(by) else (math.nan, math.nan)
    # Wins and losses per position (match + team): a match where both teams were bought is one win and one loss, not a "void".
    pos = s.groupby("pos").agg(payout=("payout", "sum"), contracts=("contracts", "sum"))
    res = [outcome(p, c) for p, c in zip(pos["payout"], pos["contracts"])]
    wins, losses = res.count("won"), res.count("lost")
    # Priced chance, same unit as the win rate: each decided position's contract-weighted fair, averaged over positions.
    fp = s.dropna(subset=["fair"]).assign(fc=lambda x: x["fair"] * x["contracts"]).groupby("pos")[["fc", "contracts"]].sum()
    fp = fp[fp["contracts"] > 0]
    decided = [p for p, r in zip(pos.index, res) if r in ("won", "lost")]
    fp = fp.loc[fp.index.intersection(decided)]
    exp_win = float((fp["fc"] / fp["contracts"]).mean()) if len(fp) == len(decided) and len(fp) else math.nan
    entered = led[(led["ts"] >= start) & (led["ts"] < end)]
    e = entered.dropna(subset=["edge"])
    sl = entered.dropna(subset=["slip_c"])
    open_ = led[led["settled_ts"].isna()]
    return {
        "pnl": float(s["pnl"].sum()), "cost": float(by["cost"].sum()), "roi": roi, "roi_se": se, "matches": len(by), "trades": len(s),
        "positions": len(pos), "wins": wins, "losses": losses, "voids": res.count("void"),
        "fees": float(s["fee"].sum()) if "fee" in s and s["fee"].notna().any() else math.nan,
        "win_rate": wins / (wins + losses) if wins + losses else math.nan,
        "expected_win_rate": exp_win,
        "avg_edge": float((e["edge"] * e["cost"]).sum() / e["cost"].sum()) if len(e) and e["cost"].sum() > 0 else math.nan,
        "avg_slippage_c": float((sl["slip_c"] * sl["contracts"]).sum() / sl["contracts"].sum()) if len(sl) and sl["contracts"].sum() > 0 else math.nan,
        "entered": len(entered),
        "open_matches": int(open_["cid"].nunique()), "open_cost": float(open_["cost"].sum()),
    }


def daily_series(led: pd.DataFrame, start: float, end: float) -> list[dict]:
    """Settled P&L per UTC day in the window, with running totals from the window's start (0 on its first day)."""
    s = led[led["settled_ts"].notna() & (led["settled_ts"] >= start) & (led["settled_ts"] < end)].copy()
    if s.empty:
        return []
    s["day"] = pd.to_datetime(s["settled_ts"], unit="s", utc=True).dt.strftime("%Y-%m-%d")
    m = s.groupby(["day", "pos"]).agg(payout=("payout", "sum"), contracts=("contracts", "sum")).reset_index()
    m["res"] = [outcome(p, c) for p, c in zip(m["payout"], m["contracts"])]
    wl = m.assign(won=m["res"] == "won", lost=m["res"] == "lost").groupby("day")[["won", "lost"]].sum()
    d = s.groupby("day").agg(pnl=("pnl", "sum"), cost=("cost", "sum"), matches=("cid", "nunique")).join(wl).reset_index()
    d["cum_pnl"], d["cum_cost"], d["cum_matches"] = d["pnl"].cumsum(), d["cost"].cumsum(), d["matches"].cumsum()
    d["cum_roi"] = d["cum_pnl"] / d["cum_cost"].where(d["cum_cost"] > 0)
    w, l = d["won"].cumsum(), d["lost"].cumsum()
    d["cum_win_rate"] = w / (w + l).where(w + l > 0)
    return d.to_dict("records")


def max_drawdown(led: pd.DataFrame, since: float) -> tuple[float, float]:
    """(max drawdown, peak) of cumulative settled P&L in settlement order, for positions settled since `since`."""
    s = led[led["settled_ts"].notna() & (led["settled_ts"] >= since)].sort_values("settled_ts")
    if s.empty:
        return 0.0, 0.0
    cum = s["pnl"].cumsum()
    peak = cum.cummax().clip(lower=0)
    return float((cum - peak).min()), float(peak.max())


# --------------------------------------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------------------------------------

def load(paths: Paths, now: float | None = None) -> dict:
    """Everything the overview needs, read once (small tables only: no quote scans beyond the last minute)."""
    now = time.time() if now is None else now
    out: dict = {"now": now, "paths": paths}
    if paths.pmus:
        con = connect(paths.pmus)
        try:
            out["orders"] = (read(con, "SELECT o.*, m.title FROM pmus_orders o LEFT JOIN pmus_matches m USING (cid)")
                             if has_table(con, "pmus_orders") else pd.DataFrame())
            paper_sql = "SELECT p.*, m.game, m.title FROM {} p JOIN pmus_matches m USING (cid)"
            out["paper"] = read(con, paper_sql.format("pmus_paper")) if has_table(con, "pmus_paper") else pd.DataFrame()
            out["pre_paper"] = read(con, paper_sql.format("pmus_pre_paper")) if has_table(con, "pmus_pre_paper") else pd.DataFrame()
            out["pre_signals"] = read(con, "SELECT edge, filled FROM pmus_pre_signals") if has_table(con, "pmus_pre_signals") else pd.DataFrame()
            r = con.execute("SELECT ts FROM pmus_pre_quotes ORDER BY rowid LIMIT 1").fetchone() if has_table(con, "pmus_pre_quotes") else None
            out["pre_start"] = r[0] if r else None
            # Last row written to the logger's main table: the data itself, not just the heartbeat (rowid order, one index lookup).
            r = con.execute("SELECT ts FROM pmus_quotes ORDER BY rowid DESC LIMIT 1").fetchone() if has_table(con, "pmus_quotes") else None
            out["pmus_last_quote"] = r[0] if r else None
            st = read(con, "SELECT * FROM pmus_status") if has_table(con, "pmus_status") else pd.DataFrame()
            out["pmus_status"] = st.iloc[0].to_dict() if len(st) else None
            out["quotes"] = pd.DataFrame() if not has_table(con, "pmus_quotes") else read(con, "SELECT q.*, m.title, m.name0, m.name1, m.game, m.side0, m.start_ts FROM pmus_quotes q JOIN pmus_matches m USING (cid) "
                                      "WHERE q.ts >= ? AND q.live = 1", (now - 30,))
        finally:
            con.close()
    for key, path, scored in (("mm", paths.mm, "mm_scored"), ("mmk", paths.mmk, "mk_scored")):
        if not path:
            continue
        con = connect(path)
        try:
            st = read(con, "SELECT * FROM mm_status") if has_table(con, "mm_status") else pd.DataFrame()
            out[f"{key}_status"] = st.iloc[0].to_dict() if len(st) else None
            if has_table(con, "mm_conn"):     # latest up/down per feed (the maker sims only quote while both are up)
                c = read(con, "SELECT feed, up, ts, note FROM mm_conn WHERE rowid IN (SELECT MAX(rowid) FROM mm_conn GROUP BY feed)")
                out[f"{key}_conn"] = c.to_dict("records")
            out[f"{key}_scored"] = con.execute(f"SELECT COUNT(*) FROM {scored}").fetchone()[0] if has_table(con, scored) else None
        finally:
            con.close()
    if paths.depth:
        con = connect(paths.depth)
        try:
            st = read(con, "SELECT * FROM gd_status WHERE id = 1")
            out["depth_status"] = st.iloc[0].to_dict() if len(st) else None
        finally:
            con.close()
    if paths.hedged:
        from webapi import hedged
        out["hedged"] = hedged.load(paths.hedged)
    out["kalshi"], out["kalshi_attr"] = kalshi_attribution(paths.kalshi_ledger)
    out["rebates"] = rebates(paths.pmus_cash)
    out["registry"] = {e.id: e for e in experiments.load()}
    return out


def ledgers(d: dict) -> dict[str, pd.DataFrame]:
    o = d.get("orders", pd.DataFrame())
    led = {}
    if len(o):
        # Real money counts the current stage only, as the trader's report and its total-loss stop do (PmusLimits.stage_start).
        # Earlier stages are reported separately (earlier_stages), never folded into these figures.
        led["pmus_real"] = orders_ledger(o[o["ts"] >= pmus_trader.PmusLimits().stage_start], "live")
        led["pmus_shadow"] = orders_ledger(o, "shadow")
    if len(d.get("paper", [])):
        led["pmus_paper_hold"] = paper_ledger(d["paper"])
    if len(d.get("pre_paper", [])):
        led["pmus_prematch_paper"] = paper_ledger(d["pre_paper"])
    if len(d.get("kalshi", [])):
        led["kalshi_lag_real"] = d["kalshi"]
    return led


# --------------------------------------------------------------------------------------------------------------------
# Sections
# --------------------------------------------------------------------------------------------------------------------

def earlier_stages(d: dict) -> dict | None:
    """Real-money orders sent before the current stage (stage 1: Nov 28 2026 19:25-21:55 UTC, flat $5 orders, $20 a match)."""
    o = d.get("orders", pd.DataFrame())
    if o.empty:
        return None
    t0 = pmus_trader.PmusLimits().stage_start
    f = orders_ledger(o[o["ts"] < t0], "live")
    if f.empty:
        return None
    s = f[f["settled_ts"].notna()]
    return {"label": "Stage 1", "first_ts": float(f["ts"].min()), "until_ts": t0, "pnl": float(s["pnl"].sum()), "cost": float(s["cost"].sum()),
            "matches": int(s["cid"].nunique()), "open_cost": float(f.loc[f["settled_ts"].isna(), "cost"].sum())}


def kpis(led: dict, start: float, end: float) -> dict:
    span = end - start
    out = {}
    for key in ("pmus_real", "pmus_shadow", "pmus_paper_hold", "pmus_prematch_paper"):
        if key not in led:
            continue
        m = book_metrics(led[key], start, end)
        # The same stretch of UTC days shifted back by whole days ("Today" vs yesterday up to the same time of day).
        shift = math.ceil(span / 86400) * 86400
        prior = book_metrics(led[key], start - shift, end - shift) if start > 0 else None
        m["prior_pnl"] = prior["pnl"] if prior and prior["matches"] else None
        m["prior_window"] = [start - shift, end - shift] if start > 0 else None
        m["spark"] = [r["cum_pnl"] for r in daily_series(led[key], start, end)]
        out[key] = {**BOOKS[key], "key": key, **m}
    return out


def performance(led: dict, start: float, end: float) -> list[dict]:
    return [{"key": k, **BOOKS[k], "points": daily_series(led[k], start, end)} for k in BOOKS if k in led]


ROW_ORDER = ["pmus_trader_real", "pmus_trader_shadow", "pmus_paper_hold", "pmus_prematch_paper", "hedged_quotes_shadow", "pmus_maker_subsecond",
             "pmus_maker_kalshi_anchor", "pmus_price_rule", "kalshi_lag_real", "kalshi_lag_shadow", "kalshi_lag_paper"]


def strategies(d: dict, led: dict, start: float, end: float) -> list[dict]:
    reg = d["registry"]
    book_of = {v["registry"]: k for k, v in BOOKS.items()}
    rows = []
    for rid in ROW_ORDER:
        e = reg.get(rid)
        if e is None:
            continue
        bk = book_of.get(rid)
        row = {"id": rid, "title": e.title, "evidence": e.evidence, "status": e.status, "running": bool(e.live),
               "summary": e.summary, "book": bk if bk in led else None}
        if bk and bk in led:
            m = book_metrics(led[bk], start, end)
            row.update(pnl=m["pnl"], roi=m["roi"], roi_se=m["roi_se"], matches=m["matches"], trades=m["trades"], win_rate=m["win_rate"])
        elif rid == "hedged_quotes_shadow" and d.get("hedged"):
            f = d["hedged"]["fills"]
            m = book_metrics(f, start, end)
            if m["matches"]:                                          # no win rate: it buys both teams of a match
                row.update(book="hedged_shadow", pnl=m["pnl"], roi=m["roi"], roi_se=m["roi_se"], matches=m["matches"], trades=m["trades"], win_rate=math.nan)
            else:
                row["progress"] = f"{f['cid'].nunique()} matches with a fill, none settled in this range"
        elif rid == "pmus_maker_subsecond" and d.get("mm_scored") is not None:
            row["progress"] = f"{d['mm_scored']} settled matches scored"
        elif rid == "pmus_maker_kalshi_anchor" and d.get("mmk_scored") is not None:
            row["progress"] = f"{d['mmk_scored']} settled US markets scored"
        elif rid == "kalshi_lag_real":
            row["progress"] = ("no positions attributed to the bot" if d["paths"].kalshi_ledger else "attribution file not found")
        if rid == "kalshi_lag_real" and d.get("kalshi_attr"):
            row["attribution"] = d["kalshi_attr"]
        rows.append(row)
    return rows


def backtests(d: dict) -> list[dict]:
    """The registry's historical backtests that ended in a pass or a lead: summaries only, never a daily series."""
    return [{"id": e.id, "title": e.title, "status": e.status, "summary": e.summary, "date": e.verdict_date or e.fixed}
            for e in d["registry"].values() if e.evidence == "historical_backtest" and e.status in ("pass", "lead", "pass_not_replicated")]


def execution(d: dict, start: float, end: float) -> dict:
    o = d.get("orders", pd.DataFrame())
    out = {}
    if o.empty:
        return out
    for mode, key in (("live", "pmus_real"), ("shadow", "pmus_shadow")):
        g = o[(o["mode"] == mode) & (o["ts"] >= start) & (o["ts"] < end)]
        if mode == "live":
            g = g[g["ts"] >= pmus_trader.PmusLimits().stage_start]
        sent = g[g["status"] != "blocked"]            # every order that went out (or was meant to): the trader's own denominator
        att = sent
        f = sent[sent["status"] == "filled"]
        known = sent[sent["status"].isin(["filled", "unfilled"])]                  # outcome known: fill size can be measured
        frac = (known["fill_qty"].fillna(0) / known["qty"]).where(known["qty"] > 0)
        lat = f["latency_ms"].dropna() if mode == "live" else pd.Series(dtype=float)
        day = pd.to_datetime(att["ts"], unit="s", utc=True).dt.strftime("%Y-%m-%d")
        kday = pd.to_datetime(known["ts"], unit="s", utc=True).dt.strftime("%Y-%m-%d")
        ff = known.assign(day=kday, fq=known["fill_qty"].fillna(0)).groupby("day")[["fq", "qty"]].sum()
        daily = (att.assign(day=day, filled=(att["status"] == "filled").astype(float))
                 .groupby("day").agg(fill_rate=("filled", "mean"), orders=("filled", "size"))
                 .join((ff["fq"] / ff["qty"].where(ff["qty"] > 0)).rename("fill_frac")).reset_index())
        slip = f.dropna(subset=["fill_px", "ask"])
        out[key] = {
            **{k: BOOKS[key][k] for k in ("label", "evidence")},
            # fill rate: orders with any fill / orders sent (error and pending included, as pmus_trader.roi_by_match counts them).
            # fill fraction: contracts filled / contracts asked for, over orders whose outcome is known (contract-weighted).
            "orders": len(att), "filled": len(f), "fill_rate": len(f) / len(att) if len(att) else math.nan,
            "fill_fraction": float(known["fill_qty"].fillna(0).sum() / known["qty"].sum()) if known["qty"].sum() > 0 else math.nan,
            "fill_fraction_order_mean": float(frac.mean()) if len(frac.dropna()) else math.nan,
            "by_status": sent["status"].value_counts().to_dict(),
            "latency_ms_median": float(lat.median()) if len(lat) else math.nan,
            "latency_ms_p90": float(lat.quantile(0.9)) if len(lat) else math.nan,
            "avg_slippage_c": float(((slip["fill_px"] - slip["ask"]) * 100 * slip["fill_qty"]).sum() / slip["fill_qty"].sum()) if slip["fill_qty"].sum() > 0 else math.nan,
            "errors": int(sent["status"].isin(["error", "rejected"]).sum()),
            "held_back": g.loc[g["status"] == "blocked", "block_reason"].value_counts().head(6).to_dict(),
            "daily": daily.to_dict("records"),
        }
    return out


def prematch(d: dict, led: dict, start: float, end: float) -> dict | None:
    if "pmus_prematch_paper" not in led:
        return None
    m = book_metrics(led["pmus_prematch_paper"], start, end)
    out = {**BOOKS["pmus_prematch_paper"], **m, "verdict": None}
    pp = d.get("pre_paper", pd.DataFrame())
    if d.get("pre_start") and len(pp):
        v = pmus_pre_paper.verdict(pp, d["pre_start"], d["now"])
        out["verdict"] = {"state": v["verdict"], "matches": v["matches"], "next_look": v["next_look"], "looks": list(pmus_pre_paper.LOOKS),
                          "days": v["days"], "max_days": pmus_pre_paper.MAX_DAYS, "look": v["look"]}
    sig = d.get("pre_signals", pd.DataFrame())
    if len(sig):
        bins = np.arange(0.0, 0.205, 0.01)
        e = sig["edge"].clip(upper=0.2 - 1e-9)
        h_all, _ = np.histogram(e, bins=bins)
        h_fill, _ = np.histogram(e[sig["filled"] == 1], bins=bins)
        out["edges"] = [{"lo": float(a), "hi": float(b), "signals": int(x), "filled": int(y)} for a, b, x, y in zip(bins[:-1], bins[1:], h_all, h_fill)]
    out["filters"] = {"min_edge": pmus_pre_paper.MIN_EDGE, "min_side_fair": pmus_pre_paper.MIN_FAIR, "max_global_spread": pmus_pre_paper.MAX_G_SPREAD,
                      "max_us_spread": pmus_pre_paper.MAX_US_SPREAD, "cooldown_s": pmus_pre_paper.COOLDOWN_S, "max_fills_per_side": pmus_pre_paper.MAX_FILLS,
                      "fill_window_s": [pmus_pre_paper.ARRIVE_S, pmus_pre_paper.ARRIVE_MAX_S], "match_cap_usd": pmus_paper.MATCH_CAP}
    return out


def markets(d: dict) -> list[dict]:
    """Matches live on Polymarket US now: global vs US prices for the first team (global outcome 0), from the last 30s."""
    q = d.get("quotes", pd.DataFrame())
    if q.empty:
        return []
    last = q.sort_values("ts").groupby("cid").tail(1)
    rows = []
    for r in last.itertuples():
        long0 = int(r.side0) == 0                    # US long side is global outcome 0
        bid0 = r.us_bid if long0 else (1 - r.us_ask if pd.notna(r.us_ask) else np.nan)
        ask0 = r.us_ask if long0 else (1 - r.us_bid if pd.notna(r.us_bid) else np.nan)
        gmid = (r.g_bid + r.g_ask) / 2 if pd.notna(r.g_bid) and pd.notna(r.g_ask) else np.nan
        edge0 = gmid / pmus_score.cost_of(ask0) - 1 if pd.notna(gmid) and pd.notna(ask0) else np.nan
        edge1 = (1 - gmid) / pmus_score.cost_of(1 - bid0) - 1 if pd.notna(gmid) and pd.notna(bid0) else np.nan
        rows.append({"cid": r.cid, "title": r.title, "team0": r.name0, "team1": r.name1, "game": r.game, "age_s": d["now"] - r.ts,
                     "global_bid": r.g_bid, "global_ask": r.g_ask, "global_mid": gmid, "us_bid": bid0, "us_ask": ask0,
                     "us_spread_c": (ask0 - bid0) * 100 if pd.notna(ask0) and pd.notna(bid0) else np.nan,
                     "best_edge": np.nanmax([edge0, edge1]) if not (pd.isna(edge0) and pd.isna(edge1)) else np.nan,
                     "best_side": None if pd.isna(edge0) and pd.isna(edge1) else (r.name0 if (edge0 if pd.notna(edge0) else -9) >= (edge1 if pd.notna(edge1) else -9) else r.name1)})
    return sorted(rows, key=lambda x: -(x["best_edge"] if x["best_edge"] is not None and not pd.isna(x["best_edge"]) else -9))


def activity(d: dict, limit: int = 60) -> list[dict]:
    """Recent events from the trader's own log: orders, settlements, errors and stop-limit trips. Real and shadow tagged."""
    o = d.get("orders", pd.DataFrame())
    ev = []
    if len(o):
        recent = o[o["ts"] >= d["now"] - 3 * 86400]
        for r in recent[recent["status"] != "blocked"].itertuples():
            ev.append({"ts": r.ts, "kind": "order", "mode": r.mode, "level": "error" if r.status in ("error", "rejected") else "info",
                       "source": "Executor" if r.mode == "live" else "Shadow", "title": r.title,
                       "message": (f"{r.status}: {r.fill_qty or 0:g} of {r.qty:g} at {r.fill_px:.2f} (ask {r.ask:.2f}, global {r.fair:.3f}, edge {r.edge:+.1%})"
                                   if r.status == "filled" and pd.notna(r.fill_px) else f"{r.status}: {r.qty:g} at limit {r.limit_cost:.2f} (ask {r.ask:.2f}, edge {r.edge:+.1%})")})
        s = o[(o["settled_ts"] >= d["now"] - 3 * 86400) & (o["status"] == "filled")]
        for (mode, cid), g in s.groupby(["mode", "cid"]):
            ev.append({"ts": float(g["settled_ts"].max()), "kind": "settlement", "mode": mode, "level": "info",
                       "source": "Settlement", "title": g["title"].iloc[0], "message": f"settled {g['pnl'].sum():+.2f} on {g['cost'].sum():.2f}"})
        b = recent[(recent["status"] == "blocked") & recent["block_reason"].isin(["daily loss", "total loss room", "stop file", "rebate ended", "open cap"])]
        b = b.assign(day=pd.to_datetime(b["ts"], unit="s", utc=True).dt.date)
        for _, g in b.groupby(["mode", "day", "block_reason"]):
            r = g.iloc[0]
            ev.append({"ts": r.ts, "kind": "risk", "mode": r["mode"], "level": "warn", "source": "Risk limits", "title": None,
                       "message": f"{r['block_reason']} reached: {len(g)} signals held back that day"})
    for key, name in (("pmus_status", "Polymarket US logger"), ("mm_status", "Maker log (global)"), ("mmk_status", "Maker log (Kalshi)")):
        st = d.get(key)
        if st and d["now"] - st["updated_ts"] > STALE_S:
            ev.append({"ts": st["updated_ts"], "kind": "feed", "mode": None, "level": "warn", "source": name, "title": None,
                       "message": f"no heartbeat for {(d['now'] - st['updated_ts']) / 60:.0f} min"})
    return sorted(ev, key=lambda e: -e["ts"])[:limit]


def risk(d: dict, led: dict) -> dict | None:
    if "pmus_real" not in led:
        return None
    lim = pmus_trader.PmusLimits()
    o = d["orders"]
    live = led["pmus_real"]
    now = d["now"]
    day0 = pd.Timestamp(now, unit="s", tz="UTC").normalize().timestamp()
    s = live[live["settled_ts"].notna()]
    today = float(s.loc[s["settled_ts"] >= day0, "pnl"].sum())
    stage = float(s.loc[s["ts"] >= lim.stage_start, "pnl"].sum())
    open_cost = float(live.loc[live["settled_ts"].isna(), "cost"].sum())
    # Orders of unknown outcome (error / pending) sent in the last 24h count at full size, as PmusOrders.open_cost does.
    u = o[(o["mode"] == "live") & o["status"].isin(["error", "pending"]) & (o["ts"] > now - 86400) & (o["ts"] >= lim.stage_start)]
    unknown_cost = float(sum((q or 0) * ((lc or 0) + pmus_trader.fee(lc or 0)) for q, lc in zip(u["qty"], u["limit_cost"])))
    sent_today = int(((o["mode"] == "live") & (o["ts"] >= day0) & (o["status"] != "blocked")).sum())
    dd, peak = max_drawdown(live[live["ts"] >= lim.stage_start], lim.stage_start)
    last = o.loc[(o["mode"] == "live") & (o["status"] != "blocked"), "ts"].max()
    return {
        "evidence": "real", "stage_start": lim.stage_start,
        "daily_pnl": today, "daily_limit": lim.max_daily_loss, "daily_room": lim.max_daily_loss + today,
        "stage_pnl": stage, "total_limit": lim.max_total_loss, "total_room": lim.max_total_loss + stage - open_cost - unknown_cost,
        "open_cost": open_cost, "unknown_cost": unknown_cost, "unknown_orders": len(u), "open_limit": lim.max_open_usd, "orders_today": sent_today, "orders_limit": lim.max_orders_per_day,
        "order_usd": lim.order_usd, "match_usd": lim.max_match_usd, "sizing": lim.sizing, "first_frac": lim.first_frac,
        "drawdown": dd, "peak": peak, "stop_file": os.path.exists(lim.stop_file), "rebate_until": lim.rebate_until,
        "last_order_ts": None if pd.isna(last) else float(last),
    }


SERVICES = ("pmus-logger", "mm-logger", "lagtrader-dashboard", "tradingbot-web")
# Timer-driven jobs: (unit, label, longest healthy gap between runs in seconds)
JOBS = (("mm-sim", "Maker sim scoring (hourly)", 2 * 3600),
        ("pmus-tax-ledger", "Polymarket US tax ledger (daily)", 26 * 3600))
# Free space on the databases' disk. A full disk stopped the trader and every logger for 6 hours on Dec 15 2026; the logs
# grow ~0.5 GB a day, so 6 GB is about 12 days' notice.
DISK_WARN_GB, DISK_LOW_GB = 6.0, 2.0
REAL_MONEY_ENV = "/etc/tradingbot/pmus.env"
SYSTEMD_PROPS = "ActiveState,SubState,Result,ExecMainStatus,ExecMainStartTimestamp,ExecMainExitTimestamp,ActiveEnterTimestamp"


def systemd(units: list[str]) -> dict[str, dict] | None:
    """`systemctl show` for each unit, or None where systemd can't be asked (laptop, container). Read-only."""
    try:
        r = subprocess.run(["systemctl", "show", "-p", SYSTEMD_PROPS, *[u + ".service" for u in units]],
                           capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    blocks = [b for b in r.stdout.strip().split("\n\n")]
    if r.returncode != 0 or len(blocks) != len(units):
        return None
    out = {}
    for u, b in zip(units, blocks):
        kv = dict(line.split("=", 1) for line in b.splitlines() if "=" in line)
        out[u] = kv
    return out


def systemd_ts(v: str | None) -> float | None:
    """'Mon 2026-12-07 06:40:01 UTC' -> epoch seconds; '' or 'n/a' -> None."""
    if not v or v in ("n/a", "0"):
        return None
    t = pd.to_datetime(" ".join(v.split()[1:3]) if len(v.split()) >= 3 else v, utc=True, errors="coerce")
    return None if pd.isna(t) else float(t.timestamp())


def component(group: str, name: str, status: str, last_ts: float | None, now: float, detail: str | None = None,
              errors: int | None = None, last_error: str | None = None, required: bool = True) -> dict:
    """One health row. status: ok | stale | down | idle | info | unknown. `unknown` means the dashboard couldn't find out,
    which never counts as healthy; `None` numbers mean unavailable, never 0."""
    return {"group": group, "name": name, "status": status, "last_ts": last_ts, "age_s": None if last_ts is None else now - last_ts,
            "detail": detail, "errors": errors, "last_error": last_error, "required": required}


def disk_component(path: str, now: float, usage: Callable = shutil.disk_usage) -> dict:
    name = "Disk space"
    try:
        u = usage(os.path.dirname(os.path.abspath(path)))
    except OSError:
        return component("data", name, "unknown", None, now, "can't read the disk's free space")
    free = u.free / 1e9
    status = "ok" if free >= DISK_WARN_GB else ("stale" if free >= DISK_LOW_GB else "down")
    c = component("data", name, status, now, now, f"{free:.1f} GB free of {u.total / 1e9:.0f} GB")
    return c | {"problem": None if status == "ok" else f"Disk space low: {free:.1f} GB free"}


def missed_match(d: dict) -> bool:
    """Is a match in play that the maker log should be following? (Its games, up to 4 hours after the scheduled start; 10 minutes to pick a match up.)"""
    q = d.get("quotes")
    if q is None or q.empty:
        return False
    age = d["now"] - q["start_ts"]
    return bool((q["game"].isin(MM_GAMES) & (age > 600) & (age < 4 * 3600 - 600)).any())


def health(d: dict, units: dict[str, dict] | None = None, probe: bool = True) -> dict:
    """Trading-system health, separate from the API's own (`/api/health` only says this process answers).
    Overall: "healthy" only if every required component is ok (or idle); any stale / down -> "degraded"; otherwise, if
    any required component is unknown -> "unknown"."""
    now = d["now"]
    comps = []
    # Feeds: each logger's heartbeat row, its error count since its own start, and its note (the last message it wrote).
    for key, name, detail in (("pmus_status", "Polymarket US logger + trader", lambda s: f"{int(s['linked'])} linked, {int(s['live'])} live"),
                              ("mm_status", "Maker log (global anchor)", lambda s: f"{int(s['links'])} matches"),
                              ("mmk_status", "Maker log (Kalshi anchor)", lambda s: f"{int(s['links'])} markets")):
        path = {"pmus_status": d["paths"].pmus, "mm_status": d["paths"].mm, "mmk_status": d["paths"].mmk}[key]
        st = d.get(key)
        if not path:
            continue
        if st is None:
            comps.append(component("feed", name, "unknown", None, now, "no heartbeat row in the database"))
            continue
        ts = float(st["updated_ts"])
        comps.append(component("feed", name, "ok" if now - ts <= STALE_S else "stale", ts, now, detail(st),
                               errors=None if st.get("errors") is None else int(st["errors"]), last_error=(st.get("note") or None),
                               ) | {"since_ts": st.get("started_ts")})
    if d["paths"].hedged:
        name, st = "Hedged quoting shadow", (d.get("hedged") or {}).get("status")
        if st is None:
            comps.append(component("feed", name, "unknown", None, now, "no heartbeat row in the database"))
        else:
            ts, halt = float(st["updated_ts"]), st.get("halted")
            c = component("feed", name, "stale" if halt or now - ts > STALE_S else "ok", ts, now, f"{int(st['links'] or 0)} matches, no orders sent", last_error=halt)
            comps.append(c | {"since_ts": st.get("started_ts"), "problem": f"{name} halted: {halt}" if halt else None})
    if d["paths"].depth:
        name, st = "Global depth log", d.get("depth_status")
        if st is None:
            comps.append(component("feed", name, "unknown", None, now, "no heartbeat row in the database"))
        else:
            ts, note = float(st["updated_ts"]), st.get("note") or None
            c = component("feed", name, "stale" if note or now - ts > STALE_S else "ok", ts, now, f"{int(st['matches'])} matches", errors=int(st["errors"]), last_error=note)
            comps.append(c | {"since_ts": st.get("started_ts"), "problem": f"{name} {note}" if note else None})
    # Data: the newest row actually written, not just the heartbeat.
    if d["paths"].pmus:
        st, q = d.get("pmus_status"), d.get("pmus_last_quote")
        live = int(st["live"]) if st and st.get("live") is not None else None
        if q is None:
            comps.append(component("data", "Polymarket US quotes", "idle" if live == 0 else "unknown", None, now, "no quote rows yet"))
        else:
            fresh = now - q <= STALE_S
            comps.append(component("data", "Polymarket US quotes", "ok" if fresh else ("idle" if live == 0 else "stale"), float(q), now,
                                   "no live match right now" if live == 0 and not fresh else None))
    for key, label in (("mm_conn", "Maker log"), ("mmk_conn", "Kalshi-anchored log")):
        st = d.get(key.replace("conn", "status"))
        no_match = st is not None and now - float(st["updated_ts"]) <= STALE_S and int(st["links"] or 0) == 0    # running, with nothing to subscribe to
        if no_match and key == "mm_conn" and missed_match(d):
            no_match = False
        for c in d.get(key) or []:
            if no_match and not c["up"]:
                comps.append(component("data", f"{label}: {c['feed']} socket", "idle", float(c["ts"]), now, "closed: no match to follow right now"))
                continue
            comps.append(component("data", f"{label}: {c['feed']} socket", "ok" if c["up"] else "down", float(c["ts"]), now, c.get("note") or None))
    if probe and d["paths"].pmus:
        comps.append(disk_component(d["paths"].pmus, now))
    # Strategies: last order / trade per book (informational: no orders is normal when there are no gaps).
    o = d.get("orders", pd.DataFrame())
    for mode, name in (("live", "Real-money trader: last order sent"), ("shadow", "Shadow trader: last order")):
        t = o.loc[(o["mode"] == mode) & (o["status"] != "blocked"), "ts"].max() if len(o) else np.nan
        comps.append(component("strategy", name, "info", None if pd.isna(t) else float(t), now, required=False))
    for key, name in (("paper", "In-play paper account: last trade"), ("pre_paper", "Pre-match paper account: last trade")):
        p = d.get(key)
        t = p["ts"].max() if p is not None and len(p) else np.nan
        comps.append(component("strategy", name, "info", None if pd.isna(t) else float(t), now, required=False))
    lim = pmus_trader.PmusLimits()
    if probe:
        env = os.path.exists(REAL_MONEY_ENV) if os.path.isdir(os.path.dirname(REAL_MONEY_ENV)) else None
        stop = os.path.exists(lim.stop_file) if os.path.isdir(os.path.dirname(lim.stop_file)) else None
    else:
        env = stop = None
    comps.append(component("strategy", "Polymarket US real money", "info" if env is not None else "unknown", None, now,
                           {True: "on (key installed)", False: "off (shadow only)", None: "can't tell from here"}[env], required=False))
    comps.append(component("strategy", "Stop file", "info" if stop is not None else "unknown", None, now,
                           {True: "present: real orders halted", False: "absent", None: "can't tell from here"}[stop], required=False))
    # Services and timers (systemd). Journal lines aren't readable by the dashboard's user, so no last error from there.
    services = SERVICES + (("mm-hedged",) if d["paths"].hedged else ()) + (("depth-logger",) if d["paths"].depth else ())
    if probe and units is None:
        units = systemd(list(services) + [j[0] for j in JOBS])
    for u in services:
        kv = (units or {}).get(u)
        if kv is None:
            comps.append(component("service", u, "unknown", None, now, "systemd not reachable from the dashboard"))
            continue
        active = kv.get("ActiveState")
        comps.append(component("service", u, "ok" if active == "active" else "down", systemd_ts(kv.get("ActiveEnterTimestamp")), now,
                               f"{active} ({kv.get('SubState')})", last_error=None if kv.get("Result") in (None, "success") else kv.get("Result")))
    for u, label, gap in JOBS:
        kv = (units or {}).get(u)
        if kv is None:
            comps.append(component("job", label, "unknown", None, now, "systemd not reachable from the dashboard"))
            continue
        if kv.get("ActiveState") in ("activating", "active"):      # a oneshot job running now: its exit time is cleared
            t0 = systemd_ts(kv.get("ExecMainStartTimestamp"))
            comps.append(component("job", label, "ok" if t0 is not None and now - t0 <= gap else "stale", t0, now, "running now"))
            continue
        t = systemd_ts(kv.get("ExecMainExitTimestamp"))
        ok_run = kv.get("Result") == "success" and kv.get("ExecMainStatus") in ("0", None)
        status = "down" if not ok_run else ("ok" if t is not None and now - t <= gap else ("unknown" if t is None else "stale"))
        comps.append(component("job", label, status, t, now, f"last result {kv.get('Result')}, exit {kv.get('ExecMainStatus')}",
                               last_error=None if ok_run else f"{kv.get('Result')} (exit {kv.get('ExecMainStatus')})"))
    req = [c for c in comps if c["required"]]
    if any(c["status"] in ("stale", "down") for c in req):
        overall = "degraded"
    elif any(c["status"] == "unknown" for c in req):
        overall = "unknown"
    else:
        overall = "healthy" if req else "unknown"
    problems = [c.get("problem") or f"{c['name']}: {c['status']}" for c in req if c["status"] not in ("ok", "idle")]
    return {"status": overall, "problems": problems, "components": comps, "checked_ts": now,
            "journal": "not readable by the dashboard's user: last errors come from each logger's own status note"}


def overview(paths: Paths, range_key: str = "30d", now: float | None = None, probe: bool = True) -> dict:
    d = load(paths, now)
    start, end, label = window(range_key, d["now"])
    led = ledgers(d)
    reg_live = [e for e in d["registry"].values() if e.live]
    return clean({
        "generated_ts": d["now"], "range": {"key": range_key, "start": start, "end": end, "label": label},
        "kpis": kpis(led, start, end),
        "real_earlier_stages": earlier_stages(d),
        "active": {"running": len(reg_live), "by_evidence": pd.Series([e.live for e in reg_live]).value_counts().to_dict() if reg_live else {}},
        "performance": performance(led, start, end),
        "backtests": backtests(d),
        "strategies": strategies(d, led, start, end),
        "execution": execution(d, start, end),
        "prematch": prematch(d, led, start, end),
        "markets": markets(d),
        "activity": activity(d),
        "risk": risk(d, led),
        "health": health(d, probe=probe),
        "rebates": d.get("rebates"),
    })
