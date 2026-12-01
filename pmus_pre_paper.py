"""Pre-match paper account for the Polymarket US gap. Pure pandas, no I/O, no orders.

Rules FIXED Dec 1 2026, before any of its signals were computed or any pre-match result was looked at (the logger had
written pre-match rows for about an hour; only a few raw price rows were seen, to check the sides). Don't change them
after looking. History (research/pmus_prematch.py) passed at +9.1% (t 6.7), but half of that came from gaps over 50% on
thin early US quotes; the live US spread limit below keeps most of those out, so expect less.

Data: `pmus_pre_quotes` (both venues' best prices every ~15s for a linked esports match that hasn't started: not live on
US, before the global start) and `pmus_pre_sizes` (a US book read when a gap appears). MAIN_GAMES only (cs2, dota2, lol,
valorant), like every other Polymarket US verdict.

Signal: the frozen in-play rule's thresholds (pmus_score): the global mid (spread <= 4c, 5-95%) rates a side >= 35%,
buying it on US (spread <= 6c, ask 5-95c) has an edge >= 4% after the fee. At most one attempt per side per 5 min, 20
fills a side.
Fill: the next pre-match row of that match, 5-40s later (rows come every ~15s), if its ask is no worse; we pay that ask.
Fee: the API taker fee 0.0695 x p x (1-p), with the 70% rebate for fills before 2027-01-01 00:00 UTC and none after.
Size, limits, settlement: as the in-play paper account (pmus_paper.py): contracts shown at that price from a book read
within 60s before / 15s after the fill (max 25; none usable: 3; price gone: 0), $1,000, $50 open cost per match, held to
the result, a void pays 50c. Measure: P&L / cost pooled over dollars, errors clustered by match.

Decision, at 150, 300 and 500 settled matches (or 45 days after the first pre-match row, whichever comes first for the
last look):
PASS  ROI > 0 with t >= 3.0 at looks 1-2, t >= 2.5 at the last look, and both halves of the matches (by start) positive
FAIL  the 95% upper bound is below 0 at any look, or the last look doesn't pass
A PASS would earn a shadow / real-money discussion with the user, nothing automatic.

Live-sized copy (`ledger_live`, table pmus_pre_live; added Dec 1 2026 at the user's request, before any pre-match trade
settled; informational, never the verdict): the same signals and fills, sized like pmus_trader.py's live rule. $200
starting equity (about the live account), 1% of equity (starting equity + settled P&L) per match, topped up on later gaps
until held, whole contracts at the un-rebated fee, $5 an order and $5 a match, one team per match, no more than the size on
offer. Shows what real money would have made and how much it swings.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

import pmus_paper
import pmus_score

MIN_EDGE, MIN_FAIR, MAX_G_SPREAD, MAX_US_SPREAD = pmus_score.MIN_EDGE, pmus_score.MIN_FAIR, pmus_score.MAX_G_SPREAD, pmus_score.MAX_US_SPREAD
ARRIVE_S, ARRIVE_MAX_S, COOLDOWN_S, MAX_FILLS = 5.0, 40.0, 300.0, 20
REBATE_UNTIL = 1798761600.0                       # 2027-01-01 00:00 UTC
LOOKS, MAX_DAYS, T_EARLY, T_LAST = (150, 300, 500), 45.0, 3.0, 2.5
SIGNAL_COLS = ["cid", "side", "ts", "fair", "ask", "edge", "filled", "fill_ts", "fill_ask", "start_ts"]


def fee_at(ts: float) -> float:
    return pmus_score.FEE if ts < REBATE_UNTIL else pmus_score.FULL_FEE


def pre_signals(q: pd.DataFrame, side0: int, start_ts: float) -> pd.DataFrame:
    """Every attempt on one match. `q`: its pre-match rows (ts, us_bid, us_ask for the US long side, g_bid, g_ask)."""
    q = q.sort_values("ts", kind="stable")
    ts = q["ts"].to_numpy(float)
    ub, ua, gb, ga = (q[c].to_numpy(float) for c in ("us_bid", "us_ask", "g_bid", "g_ask"))
    mid0 = (gb + ga) / 2
    with np.errstate(invalid="ignore"):
        good_g = (ga - gb <= MAX_G_SPREAD + 1e-9) & (mid0 >= 0.05) & (mid0 <= 0.95)
    out = []
    for j in (0, 1):
        fair = mid0 if j == 0 else 1 - mid0
        us_side = side0 if j == 0 else 1 - side0
        ask = ua if us_side == 0 else 1 - ub
        fees = np.array([fee_at(t) for t in ts])
        with np.errstate(invalid="ignore"):
            c = ask + fees * ask * (1 - ask)
            ok = good_g & (fair >= MIN_FAIR) & (ask >= 0.05) & (ask <= 0.95) & (ua - ub <= MAX_US_SPREAD + 1e-9) & (fair / c - 1 >= MIN_EDGE)
        last, n = -math.inf, 0
        for i in np.flatnonzero(ok):
            if ts[i] - last < COOLDOWN_S or n >= MAX_FILLS:
                continue
            last = ts[i]
            k = int(np.searchsorted(ts, ts[i] + ARRIVE_S))
            hit = k < len(ts) and ts[k] <= ts[i] + ARRIVE_MAX_S and not math.isnan(ask[k]) and 0.01 <= ask[k] <= ask[i] + 1e-9
            n += int(hit)
            out.append({"side": j, "ts": ts[i], "fair": fair[i], "ask": ask[i], "edge": fair[i] / c[i] - 1, "filled": int(hit),
                        "fill_ts": ts[k] if hit else np.nan, "fill_ask": ask[k] if hit else np.nan, "start_ts": start_ts})
    return pd.DataFrame(out).reindex(columns=[c for c in SIGNAL_COLS if c != "cid"])


def ledger(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame) -> pd.DataFrame:
    """The account's trades: the in-play paper account's sizing, limits and settlement, with the fee by fill time."""
    return pmus_paper.ledger(signals, sizes, matches, fee_for=fee_at)


stats, halves = pmus_paper.stats, pmus_paper.halves

LIVE_BANKROLL, LIVE_FRAC, LIVE_ORDER_USD, LIVE_MATCH_USD = 200.0, 0.01, 5.0, 5.0


def ledger_live(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame) -> pd.DataFrame:
    """The same fills, sized like the live trader (module docstring). Columns as pmus_paper.TRADE_COLS."""
    fills = signals[signals["filled"] == 1].sort_values("fill_ts", kind="stable")
    info = matches.drop_duplicates("cid").set_index("cid")
    by = pmus_paper.usable_sizes(sizes)
    pnl, held, side_of, waiting, out = 0.0, {}, {}, [], []
    for f in fills.to_dict("records"):
        t, cid, side = f["fill_ts"], f["cid"], int(f["side"])
        if cid not in info.index:
            continue
        for w in [w for w in waiting if w[0] <= t]:
            waiting.remove(w)
            pnl += w[2]
            held.pop(w[1], None)
            side_of.pop(w[1], None)
        if side_of.get(cid, side) != side:
            continue
        m, price = info.loc[cid], f["fill_ask"]
        seen, age = pmus_paper.size_at(by.get(cid), side, int(m["side0"]), price, t)
        offer = pmus_paper.FALLBACK if seen is None else seen
        usd = min(LIVE_ORDER_USD, LIVE_MATCH_USD - held.get(cid, 0.0), LIVE_FRAC * (LIVE_BANKROLL + pnl) - held.get(cid, 0.0))
        n = int(min(max(usd, 0.0) // float(pmus_score.cost_of(price, pmus_score.FULL_FEE)), offer))
        if n < 1:
            continue
        cost, full = n * float(pmus_score.cost_of(price, fee_at(t))), n * float(pmus_score.cost_of(price, pmus_score.FULL_FEE))
        res, rts = m["result"], m["result_ts"]
        payout = None if pd.isna(res) or pd.isna(rts) else n * (0.5 if int(res) == -1 else float(int(res) == side))
        held[cid] = held.get(cid, 0.0) + cost
        side_of[cid] = side
        if payout is not None:
            waiting.append((max(float(rts), t), cid, payout - cost))
        out.append({"cid": cid, "side": side, "ts": t, "price": price, "contracts": n, "cost": cost, "fee": cost - n * price, "full_cost": full,
                    "size_seen": seen, "size_age": age, "status": "open" if payout is None else "settled", "result_ts": rts if payout is not None else None,
                    "payout": payout, "pnl": None if payout is None else payout - cost, "pnl_full": None if payout is None else payout - full, "start_ts": f["start_ts"]})
    df = pd.DataFrame(out, columns=pmus_paper.TRADE_COLS)
    for c in pmus_paper.TRADE_COLS:
        if c not in ("cid", "status"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def max_drawdown(trades: pd.DataFrame, bankroll: float = LIVE_BANKROLL) -> float:
    """Largest fall in settled equity, as a share of the peak, in result order."""
    d = trades[trades["status"] == "settled"].sort_values("result_ts", kind="stable")
    if d.empty:
        return 0.0
    eq = bankroll + d["pnl"].cumsum()
    peak = eq.cummax().clip(lower=bankroll)
    return float(((peak - eq) / peak).max())


def verdict(trades: pd.DataFrame, start: float, now: float) -> dict:
    """The fixed decision. Each look uses only the first N matches to settle."""
    d = trades[trades["status"] == "settled"]
    done = d.groupby("cid")["result_ts"].max().sort_values()
    base = {"matches": len(done), "days": (now - start) / 86400, "look": None, "stats": stats(trades), "next_look": next((n for n in LOOKS if len(done) < n), None)}
    expired = now >= start + MAX_DAYS * 86400
    looks = [(n, n == LOOKS[-1]) for n in LOOKS if len(done) >= n]
    if expired and len(done) < LOOKS[-1]:
        looks.append((None, True))
    for n, last in looks:
        ids = set(done[done <= start + MAX_DAYS * 86400].index) if n is None else set(done.index[:n])
        x = d[d["cid"].isin(ids)]
        s = stats(x)
        a, b = halves(x)
        if s["roi"] > 0 and s["t"] >= (T_LAST if last else T_EARLY) and a > 0 and b > 0:
            return {**base, "look": n or "last", "verdict": "PASS", "stats": s}
        if last or s["roi"] + 1.96 * s["se"] < 0:
            return {**base, "look": n or "last", "verdict": "FAIL", "stats": s}
    return {**base, "verdict": "collecting"}
