"""Summarize paper trades from SQLite as markdown tables.

    python view_logs.py                     # every run in paper_trades.db
    python view_logs.py --last 5            # five most recent runs
    python view_logs.py --run 2784f73c      # specific run(s); repeatable
"""

from __future__ import annotations

import argparse
import math
from typing import Sequence

import pandas as pd

import metrics
from database import TradeDB


def fmt(value, kind: str = "") -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "-"
    if kind == "pct":
        return f"{value:+.1%}"
    if kind == "rate":
        return f"{value:.1%}"
    if kind == "usd":
        return f"${value:,.2f}"
    if kind == "pnl":
        return f"{'-' if value < 0 else '+'}${abs(value):,.2f}"
    if kind == "sec":
        return f"{value:.2f}s"
    if kind == "num":
        return f"{value:.3f}"
    return str(value)


def md_table(headers: Sequence[str], rows: Sequence[Sequence[str]], align: str | None = None) -> str:
    """Markdown table padded to column width, so it reads well raw in a terminal too."""
    align = align or "l" + "r" * (len(headers) - 1)
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]

    def line(cells):
        return "| " + " | ".join(c.ljust(w) if a == "l" else c.rjust(w)
                                 for c, w, a in zip(cells, widths, align)) + " |"

    sep = "|" + "|".join(("-" * (w + 1) + ":") if a == "r" else ("-" * (w + 2)) for w, a in zip(widths, align)) + "|"
    return "\n".join([line(headers), sep, *(line(r) for r in rows)])


def select_runs(trades: pd.DataFrame, runs: pd.DataFrame, run_ids: list[str] | None, last: int | None):
    if run_ids:
        keep = set(run_ids)
    elif last:
        order = (pd.concat([runs[["run_id", "started_ts"]].rename(columns={"started_ts": "ts"}),
                            trades.groupby("run_id", as_index=False)["signal_ts"].min()
                            .rename(columns={"signal_ts": "ts"})])
                 .groupby("run_id")["ts"].min().sort_values())
        keep = set(order.index[-last:])
    else:
        return trades, runs
    return trades[trades["run_id"].isin(keep)], runs[runs["run_id"].isin(keep)]


def report(trades: pd.DataFrame, runs: pd.DataFrame) -> str:
    if trades.empty and runs.empty:
        return "No paper trades logged yet. Run `python paper_trader.py` first."

    by_run = metrics.per_run(trades, runs)
    bankroll = float(runs["bankroll"].iloc[0]) if len(runs) else metrics.DEFAULT_BANKROLL
    total = metrics.summarize(trades, bankroll) if len(trades) else None
    out = []

    if total:
        out += ["## Overall", "", md_table(["metric", "value"], [
            ["runs", str(len(by_run))],
            ["trades (settled)", f"{total['trades']} ({total['settled']})"],
            ["contracts", str(total["contracts"])],
            ["win rate / expected", f"{fmt(total['win_rate'], 'rate')} / {fmt(total['exp_win_rate'], 'rate')}"],
            ["total cost", fmt(total["cost"], "usd")],
            ["realized P&L", fmt(total["pnl"], "pnl")],
            ["expected P&L (edge x cost)", fmt(total["exp_pnl"], "pnl")],
            ["realized ROI / expected edge", f"{fmt(total['roi'], 'pct')} / {fmt(total['exp_roi'], 'pct')}"],
            ["avg fill price", fmt(total["avg_fill_price"], "num")],
            ["avg latency", fmt(total["avg_latency"], "sec")],
        ], align="lr"), ""]

    out += ["## By run", "", md_table(
        ["seed", "run", "trades", "win%", "exp win%", "cost", "P&L", "ROI", "exp edge", "return",
         "max DD", "fill rate", "lost@lat", "latency"],
        [[fmt(_int_or_none(r.get("seed"))), r["run_id"], str(r["trades"]), fmt(r.get("win_rate"), "rate"),
          fmt(r.get("exp_win_rate"), "rate"), fmt(r.get("cost"), "usd"), fmt(r.get("pnl"), "pnl"),
          fmt(r.get("roi"), "pct"), fmt(r.get("exp_roi"), "pct"), fmt(r.get("return"), "pct"),
          fmt(r.get("max_dd_pct"), "rate"), fmt(r.get("fill_rate"), "rate"),
          fmt(_int_or_none(r.get("lost_after_latency"))), fmt(r.get("avg_latency"), "sec")]
         for r in by_run.to_dict("records")],
        align="llrrrrrrrrrrrr",
    ), ""]

    if len(by_run) > 1:
        out += [distribution_table(by_run), ""]

    if len(trades):
        out += ["## By sport", "", md_table(
            ["sport", "trades", "win%", "exp win%", "cost", "P&L", "ROI", "exp edge"],
            [[sport, str(s["trades"]), fmt(s["win_rate"], "rate"), fmt(s["exp_win_rate"], "rate"),
              fmt(s["cost"], "usd"), fmt(s["pnl"], "pnl"), fmt(s["roi"], "pct"), fmt(s["exp_roi"], "pct")]
             for sport, s in ((sp, metrics.summarize(g, bankroll)) for sp, g in trades.groupby("sport"))],
        ), ""]
    if len(trades) and "sharp_source" in trades:
        by_source = trades.groupby(trades["sharp_source"].fillna("unknown"))
        out += ["## By price source", "", md_table(
            ["source", "trades", "win%", "exp win%", "cost", "P&L", "ROI", "exp edge"],
            [[source, str(s["trades"]), fmt(s["win_rate"], "rate"), fmt(s["exp_win_rate"], "rate"),
              fmt(s["cost"], "usd"), fmt(s["pnl"], "pnl"), fmt(s["roi"], "pct"), fmt(s["exp_roi"], "pct")]
             for source, s in ((n, metrics.summarize(g, bankroll)) for n, g in by_source)],
        ), ""]
    return "\n".join(out).rstrip()


def distribution_table(by_run: pd.DataFrame) -> str:
    d = metrics.distribution(by_run["return"].fillna(0.0))
    dd = by_run["max_dd_pct"].fillna(0.0)
    return "\n".join(["## Return distribution across runs (P&L / bankroll)", "", md_table(["metric", "value"], [
        ["runs", str(d["runs"])],
        ["mean return", fmt(d["mean"], "pct")],
        ["std dev / variance", f"{fmt(d['std'], 'rate')} / {d['var']:.5f}" if d["runs"] > 1 else "-"],
        ["min / median / max", f"{fmt(d['min'], 'pct')} / {fmt(d['median'], 'pct')} / {fmt(d['max'], 'pct')}"],
        ["% runs profitable", fmt(d["pct_positive"], "rate")],
        ["t-stat of mean", fmt(d["t_stat"], "num")],
        ["max drawdown: worst / mean", f"{fmt(dd.max(), 'rate')} / {fmt(dd.mean(), 'rate')}"],
    ], align="lr")])


def _int_or_none(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else int(v)


def main(argv: list[str] | None = None) -> str:
    p = argparse.ArgumentParser(description="Summarize paper trades.")
    p.add_argument("--db", default="paper_trades.db")
    p.add_argument("--run", action="append", dest="runs", metavar="RUN_ID", help="limit to run id (repeatable)")
    p.add_argument("--last", type=int, help="only the N most recent runs")
    args = p.parse_args(argv)
    with TradeDB(args.db) as db:
        trades, runs = select_runs(db.trades_df(), db.runs_df(), args.runs, args.last)
    text = report(trades, runs)
    print(text)
    return text


if __name__ == "__main__":
    main()
