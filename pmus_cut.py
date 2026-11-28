"""A third $1,000 paper account for the Polymarket US gap: cut losers at 3 minutes, hold winners to the result. Pure
pandas, no I/O, no orders.

Rules FIXED Nov 26 2026, before any counted trade. The rule was picked after comparing six sell-or-hold policies on 30
finished matches (in-sample: hold everything +12.9% +/- 8.0, sell losers at 3 min and hold the rest +8.7% +/- 4.1), so only
matches scheduled to start at or after `cut_start` in the logger's database, and first logged after it, count. Choosing
when to sell can't create an edge on fair prices; this tests whether holding has one (the side bought won 59% against
55% priced on those fills) with about half the swings of holding everything.

Buy: exactly as pmus_paper / pmus_quick (filled gaps, contracts on offer, at most 25, 3 if unknown, $50 open a match).
At the quick-sell exit (first poll 181-240s after the buy): if the bid then, after the rebated fee, is below the cost of
one contract, sell everything there with pmus_quick's prices (1c worse with no size reading, 2c worse beyond the bid's
size). Otherwise, or if there's no bid, hold to the result. Fees: rebated, unrebated tracked.
Measure: P&L / cost, pooled over dollars, errors clustered by match.

Decision, at 150 and 300 matches bought (in order of their first buy), at least 7 days after the start, or 30 days after
it for the last look; a look counts what was bought by its moment and is read 6 hours later so held trades have settled:
PASS  ROI > 0, both halves of the matches positive, t >= 3.0 at look 1 or t >= 2.5 at the last look
FAIL  the 95% upper bound is below 0 at any look, or the last look doesn't pass
About 300 matches are needed to see a 5% edge at t 2.5 with these swings. Real money would still need the user's decision.
"""

from __future__ import annotations

import pandas as pd

import pmus_paper
import pmus_quick

LOOKS, MIN_DAYS, MAX_DAYS, MIN_ROI, T_EARLY, T_LAST = (150, 300), 7.0, 30.0, 0.0, 3.0, 2.5
TRADE_COLS = pmus_quick.TRADE_COLS


def ledger(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame, exits_: pd.DataFrame, start: float,
           first_seen: dict[str, float] | None = None) -> pd.DataFrame:
    keep = pmus_quick.counts(signals, start, first_seen)
    return pmus_quick._trades(signals[keep], sizes, matches, exits_, pmus_paper.BANKROLL, cut_only=True)


def preview(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame, exits_: pd.DataFrame, start: float,
            first_seen: dict[str, float] | None = None) -> pd.DataFrame:
    """The same rules on the matches that don't count. For looking only."""
    keep = pmus_quick.counts(signals, start, first_seen)
    return pmus_quick._trades(signals[~keep], sizes, matches, exits_, pmus_paper.BANKROLL, cut_only=True)


stats, halves, closed = pmus_quick.stats, pmus_quick.halves, pmus_quick.closed


def verdict(t: pd.DataFrame, start: float, now: float) -> dict:
    """The fixed decision, the same procedure as pmus_quick.verdict with this account's looks and thresholds."""
    d = closed(t)
    first = t.groupby("cid")["ts"].min().sort_values()
    base = {"matches": len(first), "days": (now - start) / 86400, "look": None, "stats": stats(t)}
    end = start + MAX_DAYS * 86400
    looks = []
    for n in LOOKS:
        if len(first) >= n:
            at = max(float(first.iloc[n - 1]), start + MIN_DAYS * 86400)
            if at <= end and now >= at + pmus_quick.SETTLE_S:
                looks.append((n, at, n == LOOKS[-1]))
    if now >= end + pmus_quick.SETTLE_S and not any(last for _, _, last in looks):
        looks.append((None, end, True))
    for n, at, last in looks:
        ids = set(first.index[:n]) if n else set(first[first <= at].index)
        x = d[d["cid"].isin(ids) & (d["ts"] <= at)]
        s = stats(x)
        a, b = halves(x)
        if s["roi"] > MIN_ROI and a > 0 and b > 0 and s["t"] >= (T_LAST if last else T_EARLY):
            return {**base, "look": n or "last", "verdict": "PASS", "stats": s}
        if last or s["roi"] + 1.96 * s["se"] < MIN_ROI:
            return {**base, "look": n or "last", "verdict": "FAIL", "stats": s}
    return {**base, "verdict": "collecting"}
