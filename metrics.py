"""Performance metrics over logged paper trades. Pure pandas/numpy, no I/O.

Used by view_logs.py for reports and by paper_trader.py --seeds for the
cross-seed distribution.
"""

from __future__ import annotations

import json
import math
from typing import Sequence

import numpy as np
import pandas as pd

DEFAULT_BANKROLL = 1000.0


def max_drawdown(pnls: Sequence[float], bankroll: float) -> tuple[float, float]:
    """Largest peak-to-trough fall of bankroll + cumulative P&L: (dollars, fraction of peak).

    Pass P&L in fill order. Mock runs settle everything at the end, so this
    is the drawdown of the realized trade sequence, not intraday mark-to-market.
    """
    equity = bankroll + np.concatenate([[0.0], np.cumsum(np.asarray(pnls, dtype=float))])
    peak = np.maximum.accumulate(equity)
    dd = peak - equity
    i = int(np.argmax(dd))
    return float(dd[i]), float(dd[i] / peak[i]) if peak[i] > 0 else 0.0


def summarize(trades: pd.DataFrame, bankroll: float = DEFAULT_BANKROLL) -> dict:
    """Headline stats for one group of trades. Win/P&L stats use settled trades only."""
    settled = trades[trades["status"] == "settled"].sort_values("fill_ts")
    cost = float(trades["total_cost"].sum())
    s_cost = float(settled["total_cost"].sum())
    pnl = float(settled["pnl"].sum())
    exp_pnl = float((settled["edge"] * settled["total_cost"]).sum())
    dd_dollars, dd_pct = max_drawdown(settled["pnl"].tolist(), bankroll)
    n_settled = len(settled)
    return {
        "trades": len(trades),
        "settled": n_settled,
        "contracts": int(trades["contracts"].sum()),
        "win_rate": float(settled["won"].mean()) if n_settled else math.nan,
        # Mean fair prob of the sides we bought: the win rate we *should* see.
        "exp_win_rate": float(settled["fair_prob"].mean()) if n_settled else math.nan,
        "cost": cost,
        "pnl": pnl,
        "exp_pnl": exp_pnl,
        "roi": pnl / s_cost if s_cost else math.nan,
        "exp_roi": exp_pnl / s_cost if s_cost else math.nan,  # cost-weighted edge at fill
        "return": pnl / bankroll,
        "max_dd": dd_dollars,
        "max_dd_pct": dd_pct,
        "avg_latency": float(trades["latency_s"].mean()) if len(trades) else math.nan,
        "avg_fill_price": float((trades["fill_price"] * trades["contracts"]).sum() / trades["contracts"].sum())
        if len(trades) else math.nan,
    }


def per_run(trades: pd.DataFrame, runs: pd.DataFrame) -> pd.DataFrame:
    """One row per run_id: summarize() plus seed and signal fill rate from the runs table."""
    meta = runs.set_index("run_id") if len(runs) else pd.DataFrame()
    rows = []
    for run_id, group in trades.groupby("run_id", sort=False):
        m = meta.loc[run_id] if run_id in meta.index else None
        bankroll = float(m["bankroll"]) if m is not None else DEFAULT_BANKROLL
        row = {"run_id": run_id, "seed": _seed(m), "started": group["signal_ts"].min()}
        row |= summarize(group, bankroll)
        row["fill_rate"] = m["fills"] / m["signals"] if m is not None and m["signals"] else math.nan
        row["lost_after_latency"] = _lost_after_latency(m)
        rows.append(row)
    # Runs that logged no trades still count toward the distribution (a 0% return).
    for run_id in set(meta.index) - set(trades["run_id"]):
        m = meta.loc[run_id]
        rows.append({"run_id": run_id, "seed": _seed(m), "started": m["started_ts"], "trades": 0,
                     "settled": 0, "pnl": 0.0, "return": 0.0, "max_dd_pct": 0.0, "cost": 0.0,
                     "fill_rate": 0.0 if m["signals"] else math.nan,
                     "lost_after_latency": _lost_after_latency(m)})
    df = pd.DataFrame(rows)
    return df.sort_values(["seed", "started"], na_position="last").reset_index(drop=True) if len(df) else df


def distribution(returns: Sequence[float]) -> dict:
    """Cross-run distribution of per-run returns (P&L / bankroll)."""
    r = np.asarray(returns, dtype=float)
    n = len(r)
    std = float(r.std(ddof=1)) if n > 1 else math.nan
    return {
        "runs": n,
        "mean": float(r.mean()) if n else math.nan,
        "std": std,
        "var": std ** 2 if n > 1 else math.nan,
        "min": float(r.min()) if n else math.nan,
        "median": float(np.median(r)) if n else math.nan,
        "max": float(r.max()) if n else math.nan,
        "pct_positive": float((r > 0).mean()) if n else math.nan,
        # Mean / standard error. |t| < ~2 means the mean isn't distinguishable from 0.
        "t_stat": float(r.mean() / (std / math.sqrt(n))) if n > 1 and std > 0 else math.nan,
    }


def _seed(meta_row) -> int | None:
    if meta_row is None or pd.isna(meta_row["seed"]):
        return None
    return int(meta_row["seed"])


def _lost_after_latency(meta_row) -> int | None:
    if meta_row is None:
        return None
    skips = json.loads(meta_row["skips_json"])
    return sum(v for k, v in skips.items() if k.startswith("after_latency"))
