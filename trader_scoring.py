"""Score Polymarket traders on whether *copying* them works. Pure pandas/numpy, no I/O.

The question isn't "did this wallet make money" but "would a follower who sees
each buy `delay_s` late, pays a worse price, pays Kalshi fees and holds to
resolution have made money, across many separate matches?" Steps:

1. **Price tape.** Every fill on a market gives an observed price for outcome 0
   (p, or 1 - p for an outcome-1 fill).
2. **Copy price.** For each leader BUY, take the first fill at or after
   ts + delay_s (within max_wait_s), add `slippage`, and round up to the cent.
   Fills with no later fill in that window are dropped as unpriceable.
   Leader buys outside [min_price, max_price] are skipped: buying at 0.99 after
   the result is known is not a strategy anyone can copy.
3. **Return.** Hold to resolution: payoff / (copy price + Kalshi fee per contract) - 1.
   Leader exits are ignored. This is the strategy the follower actually runs,
   so scalpers whose edge comes from selling score poorly, which is what we want.
4. **Per match.** Within a (wallet, match), weight returns by the leader's
   dollars. Across matches every match weighs the same, because fills on one
   match are correlated (one bet, not many).
5. **Holdout.** Matches are split by start time: the earliest (1 - test_frac)
   is train, the rest test. Filters run on train only; test shows whether the
   edge persisted. With thousands of wallets screened, some top the train
   table by luck alone.

CLV (closing line value): for pre-match buys, the last observed price before
start minus the copy price. Positive CLV means the market moved toward the
leader after we would have copied, which is less noisy than win/loss.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd

from engine import KALSHI_TAKER_FEE_RATE


@dataclass(frozen=True)
class ScoreConfig:
    delay_s: float = 60.0           # how late the follower sees each buy
    max_wait_s: float = 900.0       # no fill this long after ts + delay -> unpriceable
    slippage: float = 0.01          # dollars over the observed fill price (half-spread cushion)
    fee_rate: float = KALSHI_TAKER_FEE_RATE  # follower executes on Kalshi as a taker
    min_price: float = 0.05         # leader buy prices outside [min, max] are not copied
    max_price: float = 0.95
    test_frac: float = 0.3          # latest share of matches held out
    shrink_k: float = 30.0          # edge shrinkage: mean * n / (n + k)
    drop_top: int = 3               # "excluding the best N matches" robustness check
    # Qualification (train split)
    min_matches: int = 20
    min_t_stat: float = 1.5
    max_top_share: float = 0.35     # largest single match's share of gross match profits
    max_both_sides: float = 0.25    # share of matches where the wallet bought both teams
    min_test_matches: int = 5


TRADE_COLS = ["wallet", "condition_id", "outcome_index", "side", "price", "size", "ts"]
MATCH_COLS = ["condition_id", "start_ts", "winner"]


def price_tape(trades: pd.DataFrame) -> pd.DataFrame:
    """Observed outcome-0 price over time, one row per fill: condition_id, ts, p0."""
    t = trades[["condition_id", "ts", "outcome_index", "price"]]
    p0 = np.where(t["outcome_index"].to_numpy() == 0, t["price"].to_numpy(), 1.0 - t["price"].to_numpy())
    return (pd.DataFrame({"condition_id": t["condition_id"].to_numpy(), "ts": t["ts"].to_numpy(dtype="int64"),
                          "p0": p0})
            .sort_values("ts", kind="stable").reset_index(drop=True))


def copy_entries(trades: pd.DataFrame, matches: pd.DataFrame, cfg: ScoreConfig = ScoreConfig(),
                 wallets: list[str] | None = None) -> pd.DataFrame:
    """One row per copyable leader BUY on a resolved match, priced at the follower's delay.

    `wallets` limits which buys are copied. The price tape always uses every fill.

    Columns added: start_ts, winner, won, in_play, dollars, copy_price, cost, copy_ret,
    leader_ret, close_price, clv. Unpriceable buys are dropped.
    """
    resolved = matches.loc[matches["winner"].notna(), MATCH_COLS]
    keep = (trades["side"] == "BUY") & trades["price"].between(cfg.min_price, cfg.max_price)
    if wallets is not None:
        keep &= trades["wallet"].isin(wallets)
    buys = trades.loc[keep, TRADE_COLS]
    e = buys.merge(resolved, on="condition_id", how="inner")
    if e.empty:
        return e.assign(**{c: pd.Series(dtype=float) for c in
                           ("won", "in_play", "dollars", "copy_price", "cost", "copy_ret", "leader_ret",
                            "close_price", "clv")})
    tape = price_tape(trades[trades["condition_id"].isin(resolved["condition_id"])])
    e = e.assign(copy_ts=(e["ts"] + cfg.delay_s).astype("int64")).sort_values("copy_ts", kind="stable")
    e = pd.merge_asof(e, tape.rename(columns={"ts": "obs_ts"}), left_on="copy_ts", right_on="obs_ts",
                      by="condition_id", direction="forward", tolerance=int(cfg.max_wait_s))
    e = e[e["p0"].notna()].copy()
    is0 = e["outcome_index"] == 0
    observed = np.where(is0, e["p0"], 1.0 - e["p0"])
    e["copy_price"] = np.clip(np.ceil(np.round((observed + cfg.slippage) * 100.0, 6)) / 100.0, 0.01, 0.99)
    e["cost"] = e["copy_price"] + cfg.fee_rate * e["copy_price"] * (1.0 - e["copy_price"])
    e["won"] = (e["outcome_index"] == e["winner"].astype(int)).astype(int)
    e["copy_ret"] = e["won"] / e["cost"] - 1.0
    e["leader_ret"] = e["won"] / e["price"] - 1.0
    e["dollars"] = e["price"] * e["size"]
    e["in_play"] = e["start_ts"].notna() & (e["ts"] >= e["start_ts"])

    # Closing price: last fill before the scheduled start (pre-match buys only).
    pre = e[~e["in_play"] & e["start_ts"].notna()].copy()
    e["close_price"] = np.nan
    if not pre.empty:
        pre = pre.assign(row=pre.index, start_key=pre["start_ts"].astype("int64") - 1)  # merge_asof drops the index
        pre = pd.merge_asof(pre.sort_values("start_key"), tape.rename(columns={"ts": "close_ts", "p0": "close_p0"}),
                            left_on="start_key", right_on="close_ts", by="condition_id", direction="backward")
        close = np.where(pre["outcome_index"] == 0, pre["close_p0"], 1.0 - pre["close_p0"])
        e.loc[pre["row"].to_numpy(), "close_price"] = close
    e["clv"] = e["close_price"] - e["copy_price"]
    return e.drop(columns=["copy_ts", "obs_ts", "p0"]).reset_index(drop=True)


def match_results(entries: pd.DataFrame) -> pd.DataFrame:
    """One row per (wallet, match): leader-dollar-weighted copy and leader returns."""
    if entries.empty:
        return pd.DataFrame(columns=["wallet", "condition_id", "start_ts", "entries", "dollars", "copy_ret",
                                     "leader_ret", "clv", "in_play_share", "both_sides"])
    e = entries.assign(w_copy=entries["copy_ret"] * entries["dollars"],
                       w_lead=entries["leader_ret"] * entries["dollars"],
                       clv_w=entries["clv"] * entries["dollars"],
                       clv_d=entries["dollars"].where(entries["clv"].notna(), 0.0),
                       ip_d=entries["dollars"].where(entries["in_play"], 0.0))
    g = e.groupby(["wallet", "condition_id"], sort=False)
    out = g.agg(start_ts=("start_ts", "first"), entries=("ts", "size"), dollars=("dollars", "sum"),
                w_copy=("w_copy", "sum"), w_lead=("w_lead", "sum"), clv_w=("clv_w", "sum"),
                clv_d=("clv_d", "sum"), ip_d=("ip_d", "sum"),
                sides=("outcome_index", "nunique"), first_ts=("ts", "min")).reset_index()
    out["copy_ret"] = out["w_copy"] / out["dollars"]
    out["leader_ret"] = out["w_lead"] / out["dollars"]
    out["clv"] = (out["clv_w"] / out["clv_d"]).where(out["clv_d"] > 0)
    out["in_play_share"] = out["ip_d"] / out["dollars"]
    out["both_sides"] = out["sides"] > 1
    out["start_ts"] = out["start_ts"].fillna(out["first_ts"])
    return out.drop(columns=["w_copy", "w_lead", "clv_w", "clv_d", "ip_d", "sides", "first_ts"])


def _stats(per_match: pd.DataFrame, cfg: ScoreConfig) -> dict:
    r = per_match["copy_ret"].to_numpy(dtype=float)
    n = len(r)
    std = float(r.std(ddof=1)) if n > 1 else math.nan
    gains = np.clip(r, 0.0, None)
    trimmed = np.sort(r)[:-cfg.drop_top] if n > cfg.drop_top else np.array([])
    clv = per_match["clv"].dropna()
    return {
        "matches": n,
        "mean_ret": float(r.mean()) if n else math.nan,
        "std": std,
        "t_stat": float(r.mean() / (std / math.sqrt(n))) if n > 1 and std > 0 else math.nan,
        "hit_rate": float((r > 0).mean()) if n else math.nan,
        "ret_ex_top": float(trimmed.mean()) if len(trimmed) else math.nan,
        "top_share": float(gains.max() / gains.sum()) if gains.sum() > 0 else math.nan,
        "leader_ret": float(per_match["leader_ret"].mean()) if n else math.nan,
        "clv": float(clv.mean()) if len(clv) else math.nan,
        "clv_pos": float((clv > 0).mean()) if len(clv) else math.nan,
    }


def score_traders(per_match: pd.DataFrame, cfg: ScoreConfig = ScoreConfig()) -> pd.DataFrame:
    """One row per wallet with min_matches+ matches: train / test / all stats, flags, and `copy_edge`.

    Wallets with fewer matches can't qualify and are left out, which keeps this fast.

    `copy_edge` is the shrunk all-sample mean copy return, set only when the
    wallet passes every train filter *and* the test mean is positive on enough
    matches. Other wallets keep NaN so they are never followed.
    """
    cols = ["wallet", "qualified", "copy_edge", "reasons"]
    if per_match.empty:
        return pd.DataFrame(columns=cols)
    cutoff = float(per_match["start_ts"].quantile(1.0 - cfg.test_frac)) if cfg.test_frac > 0 else math.inf
    counts = per_match["wallet"].value_counts()
    eligible = per_match[per_match["wallet"].isin(counts.index[counts >= cfg.min_matches])]
    rows = []
    for wallet, g in eligible.groupby("wallet", sort=False):
        train, test = g[g["start_ts"] <= cutoff], g[g["start_ts"] > cutoff]
        row = {"wallet": wallet}
        row |= {f"all_{k}": v for k, v in _stats(g, cfg).items()}
        row |= {f"train_{k}": v for k, v in _stats(train, cfg).items()}
        row |= {f"test_{k}": v for k, v in _stats(test, cfg).items()}
        row |= {
            "entries": int(g["entries"].sum()),
            "entries_per_match": float(g["entries"].mean()),
            "dollars": float(g["dollars"].sum()),
            "median_match_dollars": float(g["dollars"].median()),
            "in_play_share": float((g["in_play_share"] * g["dollars"]).sum() / g["dollars"].sum()),
            "both_sides": float(g["both_sides"].mean()),
            "delay_decay": row["all_leader_ret"] - row["all_mean_ret"],  # edge lost to the delay
        }
        reasons = _failures(row, cfg)
        row["qualified"] = not reasons
        row["reasons"] = ",".join(reasons)
        n = row["all_matches"]
        row["copy_edge"] = row["all_mean_ret"] * n / (n + cfg.shrink_k) if not reasons else math.nan
        rows.append(row)
    if not rows:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(rows)
    first = cols + [c for c in df.columns if c not in cols]
    return df[first].sort_values(["qualified", "copy_edge", "train_t_stat"], ascending=False,
                                 na_position="last").reset_index(drop=True)


def _failures(row: dict, cfg: ScoreConfig) -> list[str]:
    """Reason codes a wallet fails qualification for. Empty means qualified."""
    out = []
    if row["train_matches"] < cfg.min_matches:
        out.append("few_matches")
    if not row["train_t_stat"] >= cfg.min_t_stat:  # NaN fails
        out.append("low_t")
    if not row["train_ret_ex_top"] > 0:
        out.append("needs_top_matches")
    if not row["train_top_share"] <= cfg.max_top_share:
        out.append("concentrated")
    if row["both_sides"] > cfg.max_both_sides:
        out.append("both_sides")
    if row["test_matches"] < cfg.min_test_matches:
        out.append("few_test_matches")
    elif not row["test_mean_ret"] > 0:
        out.append("failed_test")
    return out


def decay_curve(trades: pd.DataFrame, matches: pd.DataFrame, wallets: list[str],
                delays: list[float], cfg: ScoreConfig = ScoreConfig()) -> pd.DataFrame:
    """Mean per-match copy return of each wallet at each delay. Rows: wallet, columns: delay seconds."""
    out = {}
    for d in delays:
        pm = match_results(copy_entries(trades, matches, ScoreConfig(**(asdict(cfg) | {"delay_s": d})), wallets))
        out[int(d)] = pm.groupby("wallet")["copy_ret"].mean()
    return pd.DataFrame(out).reindex(wallets)


def train_selected(per_match: pd.DataFrame, cfg: ScoreConfig = ScoreConfig()) -> list[str]:
    """Wallets passing every train filter on `per_match` alone (no holdout test)."""
    counts = per_match["wallet"].value_counts()
    eligible = per_match[per_match["wallet"].isin(counts.index[counts >= cfg.min_matches])]
    out = []
    for wallet, g in eligible.groupby("wallet", sort=False):
        s = _stats(g, cfg)
        if (s["t_stat"] >= cfg.min_t_stat and s["ret_ex_top"] > 0 and s["top_share"] <= cfg.max_top_share
                and g["both_sides"].mean() <= cfg.max_both_sides):
            out.append(wallet)
    return out


def walk_forward(per_match: pd.DataFrame, cfg: ScoreConfig = ScoreConfig(), folds: int = 3) -> pd.DataFrame:
    """Select on everything before each period, score on that period. One row per fold.

    Matches are cut by start time into folds + 1 equal-count periods. Fold k selects
    wallets with train_selected() on periods 0..k (expanding window) and scores their
    wallet-matches in period k + 1, the trades a follower would actually have copied
    next. Returns are averaged per match first, then the t-stat runs across matches,
    because selected wallets on one match are one correlated bet.
    """
    starts = per_match.groupby("condition_id")["start_ts"].first().sort_values()
    edges = [starts.iloc[int(len(starts) * i / (folds + 1))] for i in range(folds + 1)] + [math.inf]
    rows = []
    for k in range(folds):
        train = per_match[per_match["start_ts"] < edges[k + 1]]
        test = per_match[(per_match["start_ts"] >= edges[k + 1]) & (per_match["start_ts"] < edges[k + 2])]
        picked = train_selected(train, cfg)
        sel = test[test["wallet"].isin(picked)]
        by_match = sel.groupby("condition_id")["copy_ret"].mean()
        n = len(by_match)
        std = float(by_match.std(ddof=1)) if n > 1 else math.nan
        rows.append({
            "fold": k + 1, "test_from": edges[k + 1], "selected": len(picked),
            "active_in_test": sel["wallet"].nunique(), "wallet_matches": len(sel), "matches": n,
            "selected_ret": float(by_match.mean()) if n else math.nan,
            "t_stat": float(by_match.mean() / (std / math.sqrt(n))) if n > 1 and std > 0 else math.nan,
            "selected_hit": float((sel["copy_ret"] > 0).mean()) if len(sel) else math.nan,
            "field_ret": float(test.groupby("condition_id")["copy_ret"].mean().mean()) if len(test) else math.nan,
        })
    return pd.DataFrame(rows)
