"""Is a Polymarket US price gap still there a second or two later, and worth anything? Pure pandas, no I/O.

Rules FIXED Nov 25 2026, before the logger wrote its first row. Don't change them after looking at data.

Signal (the backtest's headline rule): the match is live on Polymarket US; the global Polymarket mid (spread <= 4c,
5-95%) rates a side >= 35%, and buying that side on Polymarket US (spread <= 6c, ask 5-95c) at the price just polled would
have an edge of at least 4% after the API fee (0.0695 x 30%, the 70% rebate through Dec 31 2026).
Attempt: at most one per side per 5 minutes. It fills only if the first poll at least 1s later (and within 8s) still shows
an ask no worse; we pay that ask. At most 20 fills a side. $1 a buy.
Measure: value left 60s after the fill = global mid for that side then (or the result, if the match is over) / cost - 1.
A one-sided global book (a nearly decided match) is valued with the missing bid as 0 and the missing ask as 1, so
decided matches aren't dropped.
Pooled over buys, standard errors clustered by match. Never one vote per match (it is biased upward, see CLAUDE.md).

Decision, two looks only:
  look 1: when at least 5 days have passed AND 100 matches have a fill (data cut at that moment)
  look 2: 14 days after the start (data cut there), if look 1 didn't decide
PASS  mean value left >= +1.0%, t >= 3 (against 0), and positive in both halves by match start
FAIL  look 1: the 95% upper bound is under +1.0%; look 2: anything that isn't a PASS
A PASS only earns a paper test on match results. It is not evidence of profit by itself: on Kalshi a filter passed this
kind of price measure (+0.7c, t 4.8) and then showed nothing in match results.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

FEE, FULL_FEE = 0.0695 * 0.30, 0.0695
MIN_EDGE, MIN_FAIR, MAX_G_SPREAD, MAX_US_SPREAD = 0.04, 0.35, 0.04, 0.06
ARRIVE_S, ARRIVE_MAX_S, COOLDOWN_S, MAX_FILLS = 1.0, 8.0, 300.0, 20
HORIZONS = (10, 60, 300)
MIN_DAYS, MIN_MATCHES, MAX_DAYS, MIN_LEFT, MIN_T = 5.0, 100, 14.0, 0.01, 3.0
SIGNAL_COLS = ["cid", "side", "ts", "fair", "ask", "cost", "edge", "filled", "fill_ts", "fill_ask", "fill_cost",
               "left10", "left60", "left300", "result_ret", "start_ts"]


def cost_of(ask, fee: float = FEE):
    return ask + fee * ask * (1 - ask)


def match_signals(q: pd.DataFrame, side0: int, result: int | None, start_ts: float, fee: float = FEE) -> pd.DataFrame:
    """Every attempt on one match. `q`: its polls (ts, live, us_bid, us_ask for the US long side, g_bid, g_ask for global
    outcome 0). `side0`: which US side (0 = long) is global outcome 0. `result`: 0 / 1 = winning global outcome, -1 void."""
    q = q.sort_values("ts", kind="stable")
    ts, live = q["ts"].to_numpy(float), q["live"].to_numpy() == 1
    ub, ua, gb, ga = (q[c].to_numpy(float) for c in ("us_bid", "us_ask", "g_bid", "g_ask"))
    mid0 = (gb + ga) / 2
    with np.errstate(invalid="ignore"):
        val0 = np.where(np.isnan(gb) & np.isnan(ga), np.nan, (np.nan_to_num(gb, nan=0.0) + np.where(np.isnan(ga), 1.0, ga)) / 2)
    good_g = (ga - gb <= MAX_G_SPREAD + 1e-9) & (mid0 >= 0.05) & (mid0 <= 0.95)
    out = []
    for j in (0, 1):
        fair, val = (mid0, val0) if j == 0 else (1 - mid0, 1 - val0)
        us_side = side0 if j == 0 else 1 - side0
        ask = ua if us_side == 0 else 1 - ub
        with np.errstate(invalid="ignore"):
            c = cost_of(ask, fee)
            ok = live & good_g & (fair >= MIN_FAIR) & (ask >= 0.05) & (ask <= 0.95) & (ua - ub <= MAX_US_SPREAD + 1e-9) & (fair / c - 1 >= MIN_EDGE)
        last, n = -math.inf, 0
        for i in np.flatnonzero(ok):
            if ts[i] - last < COOLDOWN_S or n >= MAX_FILLS:
                continue
            last = ts[i]
            k = int(np.searchsorted(ts, ts[i] + ARRIVE_S))
            hit = k < len(ts) and ts[k] <= ts[i] + ARRIVE_MAX_S and bool(live[k]) and not math.isnan(ask[k]) and 0.01 <= ask[k] <= ask[i] + 1e-9
            row = {"side": j, "ts": ts[i], "fair": fair[i], "ask": ask[i], "cost": c[i], "edge": fair[i] / c[i] - 1,
                   "filled": int(hit), "fill_ts": ts[k] if hit else np.nan, "fill_ask": ask[k] if hit else np.nan, "start_ts": start_ts}
            fc = cost_of(ask[k], fee) if hit else np.nan
            row["fill_cost"] = fc
            won = None if result not in (0, 1) else float(result == j)
            if hit:
                n += 1
                for h in HORIZONS:
                    m = int(np.searchsorted(ts, ts[k] + h))
                    while m < len(ts) and np.isnan(val[m]) and ts[m] <= ts[k] + h + 30:
                        m += 1
                    if m < len(ts) and ts[m] <= ts[k] + h + 30 and not np.isnan(val[m]):
                        v = val[m]
                    else:
                        v = won if won is not None and ts[-1] < ts[k] + h + 30 else np.nan   # the match ended first
                    row[f"left{h}"] = v / fc - 1 if v is not None else np.nan
                row["result_ret"] = won / fc - 1 if won is not None else np.nan
            out.append(row)
    return pd.DataFrame(out).reindex(columns=[c for c in SIGNAL_COLS if c != "cid"])


def pooled(s: pd.DataFrame, col: str) -> dict:
    """Mean of `col` over buys with match-clustered standard error."""
    x = s[s["filled"] == 1].dropna(subset=[col])
    if x.empty:
        return {"matches": 0, "buys": 0, "mean": math.nan, "se": math.nan, "t": math.nan}
    g = x.groupby("cid")[col].agg(["sum", "size"])
    m = g["sum"].sum() / g["size"].sum()
    se = math.sqrt(((g["sum"] - m * g["size"]) ** 2).sum()) / g["size"].sum() if len(g) > 1 else math.nan
    return {"matches": len(g), "buys": len(x), "mean": m, "se": se, "t": m / se if se else math.nan}


def halves(s: pd.DataFrame, col: str = "left60") -> tuple[float, float]:
    x = s[s["filled"] == 1].dropna(subset=[col])
    if x.empty:
        return math.nan, math.nan
    med = x.groupby("cid")["start_ts"].first().median()
    return float(x.loc[x["start_ts"] < med, col].mean()), float(x.loc[x["start_ts"] >= med, col].mean())


def look1_time(s: pd.DataFrame, start: float) -> float | None:
    """When 5 days have passed and the 100th match got its first fill."""
    first = s[s["filled"] == 1].groupby("cid")["fill_ts"].min().sort_values()
    return None if len(first) < MIN_MATCHES else max(start + MIN_DAYS * 86400, float(first.iloc[MIN_MATCHES - 1]))


def _passes(s: pd.DataFrame) -> tuple[bool, dict]:
    p = pooled(s, "left60")
    a, b = halves(s)
    return bool(p["mean"] >= MIN_LEFT and p["t"] >= MIN_T and a > 0 and b > 0), p


def verdict(signals: pd.DataFrame, start: float, now: float) -> dict:
    """The fixed decision (module docstring). Fills younger than 5.5 minutes have no 60s / 300s value yet and wait."""
    fills = signals[signals["filled"] == 1]
    base = {"days": (now - start) / 86400, "matches": int(fills["cid"].nunique()), "look": None, "stats": pooled(signals, "left60")}
    t1 = look1_time(signals, start)
    if t1 is not None and now >= t1 + 330:
        ok, p = _passes(signals[signals["ts"] <= t1])
        if ok or p["mean"] + 1.96 * p["se"] < MIN_LEFT:
            return {**base, "look": 1, "verdict": "PASS" if ok else "FAIL", "stats": p}
    t2 = start + MAX_DAYS * 86400
    if now >= t2 + 330:
        ok, p = _passes(signals[signals["ts"] <= t2])
        return {**base, "look": 2, "verdict": "PASS" if ok else "FAIL", "stats": p}
    return {**base, "verdict": "collecting"}
