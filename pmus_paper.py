"""A $1,000 paper account for the Polymarket US gap, built from the logger's own records. Pure pandas, no I/O, no orders.

Rules FIXED Nov 25 2026, before any of its trades had settled. It runs beside the price rule in pmus_score.py (frozen,
unchanged) so its results are ready when that one decides.

Trade: every filled attempt in pmus_signals (a gap of 4%+ after the rebated fee that was still there 1s+ later), in time
order, at the price then.
Size: contracts shown at that price, from the newest book reading of that match no more than 60s older or 15s newer than
the fill (the book endpoint is cached, so a reading whose own timestamp is over 60s older than the read is ignored); no
more than 25. No usable reading: 3 contracts (about the lower quartile seen). At a price we'd have to pay above the book's
best: 0, no trade.
Limits: cash, and $50 open cost per match (both teams). Held to the result; a void pays 50c a contract. Cash comes back when
the result is known.
Cost: price + 0.0695 x p x (1-p) x 30% (the 70% rebate, through Dec 31 2026). The unrebated fee is tracked beside it.
Measure: P&L / cost, pooled over dollars, errors clustered by match.

Decision, at 300, 600 and 1,000 settled matches (or 60 days after the start, whichever comes first for the last look):
PASS  ROI > 0 with t >= 3.0 at looks 1-2, t >= 2.5 at the last look, and both halves of the matches positive
FAIL  the 95% upper bound is below 0 at any look, or the last look doesn't pass
Real money would need this PASS, a PASS in pmus_score.py, and the user's explicit decision.
About 1,200 matches are needed to see a 4% edge at t 2.5, so a verdict on a small edge takes weeks.

A second account, `one_side=True` (table pmus_paper_one_side), runs the same rules and looks but skips buying the team
we don't hold while we hold the other (Polymarket US allows one side per market). Added Nov 27 2026 after some trades had
settled, so the frozen account above stays the verdict of record; this one shows what the tradable version would do.
"""

from __future__ import annotations

import math

import pandas as pd

import pmus_score

BANKROLL, MATCH_CAP, MAX_CONTRACTS, FALLBACK = 1000.0, 50.0, 25, 3
SIZE_BEFORE_S, SIZE_AFTER_S, MAX_BOOK_AGE_S = 60.0, 15.0, 60.0
LOOKS, MAX_DAYS, T_EARLY, T_LAST = (300, 600, 1000), 60.0, 3.0, 2.5
TRADE_COLS = ["cid", "side", "ts", "price", "contracts", "cost", "fee", "full_cost", "size_seen", "size_age", "status", "result_ts", "payout", "pnl", "pnl_full", "start_ts"]


def usable_sizes(sizes: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """Book readings per match, without those whose book was already over MAX_BOOK_AGE_S old when read."""
    if sizes.empty:
        return {}
    book = pd.to_datetime(sizes["book_ts"], utc=True, errors="coerce", format="ISO8601")
    age = sizes["ts"] - (book - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    x = sizes[age.isna() | (age <= MAX_BOOK_AGE_S)].sort_values("ts", kind="stable")
    return {c: g.reset_index(drop=True) for c, g in x.groupby("cid")}


def size_at(book: pd.DataFrame | None, side: int, side0: int, price: float, ts: float) -> tuple[float | None, float | None]:
    """(contracts offered at `price` or better to buy global outcome `side`, seconds between reading and fill). `book`: one
    match's usable readings in time order. None if none is close enough."""
    if book is None or book.empty:
        return None, None
    t = book["ts"].to_numpy(float)
    lo, hi = int(t.searchsorted(ts - SIZE_BEFORE_S)), int(t.searchsorted(ts + SIZE_AFTER_S, side="right"))
    if lo >= hi:
        return None, None
    r = book.iloc[lo + int(abs(t[lo:hi] - ts).argmin())]
    us_side = side0 if side == 0 else 1 - side0
    best, n = (r["ask"], r["ask_size"]) if us_side == 0 else (1 - r["bid"], r["bid_size"])
    if pd.isna(best) or pd.isna(n):
        return None, None
    return (float(n) if best <= price + 1e-9 else 0.0), float(abs(r["ts"] - ts))


def ledger(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame, bankroll: float = BANKROLL,
           one_side: bool = False, fee_for=None) -> pd.DataFrame:
    """The account's trades in time order. `matches`: cid, side0, result, result_ts.

    one_side=True (added Nov 27 2026, beside the frozen account, which keeps one_side=False): Polymarket US holds one side
    of a market at a time (buying the other team nets the position down), so a fill on the team we don't hold is skipped
    while we still hold the other one, as pmus_trader.py does. Everything else is the same.

    fee_for (added Dec 1 2026 for pmus_pre_paper.py; None keeps this account's frozen rebated fee): fill time -> fee rate."""
    fills = signals[signals["filled"] == 1].sort_values("fill_ts", kind="stable")
    info = matches.drop_duplicates("cid").set_index("cid")
    by = usable_sizes(sizes)
    cash, open_cost, waiting, out, held = bankroll, {}, [], [], {}
    for f in fills.to_dict("records"):
        t, cid = f["fill_ts"], f["cid"]
        if cid not in info.index:
            continue
        for w in [w for w in waiting if w[0] <= t]:     # results known by now hand their cash back
            waiting.remove(w)
            cash += w[2]
            open_cost[w[1]] = open_cost.get(w[1], 0.0) - w[3]
            held.pop(w[1], None)                         # settled: nothing held in that match any more
        if one_side and held.get(cid, int(f["side"])) != int(f["side"]):
            continue
        m, price = info.loc[cid], f["fill_ask"]
        seen, age = size_at(by.get(cid), int(f["side"]), int(m["side0"]), price, t)
        want = FALLBACK if seen is None else min(int(seen), MAX_CONTRACTS)
        each = float(pmus_score.cost_of(price) if fee_for is None else pmus_score.cost_of(price, fee_for(t)))
        n = min(want, int(max(cash, 0.0) / each + 1e-9), int(max(MATCH_CAP - open_cost.get(cid, 0.0), 0.0) / each + 1e-9))
        if n < 1:
            continue
        cost, full = n * each, n * float(pmus_score.cost_of(price, pmus_score.FULL_FEE))
        res, rts = m["result"], m["result_ts"]
        payout = None if pd.isna(res) or pd.isna(rts) else n * (0.5 if int(res) == -1 else float(int(res) == int(f["side"])))
        cash -= cost
        open_cost[cid] = open_cost.get(cid, 0.0) + cost
        held[cid] = int(f["side"])
        if payout is not None:
            waiting.append((max(float(rts), t), cid, payout, cost))
        out.append({"cid": cid, "side": int(f["side"]), "ts": t, "price": price, "contracts": n, "cost": cost, "fee": cost - n * price, "full_cost": full,
                    "size_seen": seen, "size_age": age, "status": "open" if payout is None else "settled", "result_ts": rts if payout is not None else None,
                    "payout": payout, "pnl": None if payout is None else payout - cost, "pnl_full": None if payout is None else payout - full, "start_ts": f["start_ts"]})
    df = pd.DataFrame(out, columns=TRADE_COLS)
    for c in TRADE_COLS:
        if c not in ("cid", "status"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def stats(trades: pd.DataFrame, pnl: str = "pnl", cost: str = "cost") -> dict:
    """Pooled return over dollars on settled trades, match-clustered."""
    d = trades[trades["status"] == "settled"]
    g = d.groupby("cid")[[cost, pnl]].sum()
    if not len(g):
        return {"matches": 0, "trades": 0, "cost": 0.0, "pnl": 0.0, "roi": math.nan, "se": math.nan, "t": math.nan}
    r = g[pnl].sum() / g[cost].sum()
    se = math.sqrt(((g[pnl] - r * g[cost]) ** 2).sum()) / g[cost].sum() if len(g) > 1 else math.nan
    return {"matches": len(g), "trades": len(d), "cost": float(g[cost].sum()), "pnl": float(g[pnl].sum()), "roi": float(r), "se": se, "t": r / se if se else math.nan}


def halves(trades: pd.DataFrame) -> tuple[float, float]:
    d = trades[trades["status"] == "settled"]
    if d.empty:
        return math.nan, math.nan
    med = d.groupby("cid")["start_ts"].first().median()
    roi = lambda x: float(x["pnl"].sum() / x["cost"].sum()) if len(x) else math.nan
    return roi(d[d["start_ts"] < med]), roi(d[d["start_ts"] >= med])


def verdict(trades: pd.DataFrame, start: float, now: float) -> dict:
    """The fixed decision. Each look uses only the first N matches to settle."""
    d = trades[trades["status"] == "settled"]
    done = d.groupby("cid")["result_ts"].max().sort_values()
    base = {"matches": len(done), "days": (now - start) / 86400, "look": None, "stats": stats(trades)}
    expired = now >= start + MAX_DAYS * 86400
    looks = [(n, n == LOOKS[-1]) for n in LOOKS if len(done) >= n]
    if expired and len(done) < LOOKS[-1]:
        looks.append((None, True))
    for n, last in looks:
        if n is None:
            ids = set(done[done <= start + MAX_DAYS * 86400].index)
        else:
            ids = set(done.index[:n])
        x = d[d["cid"].isin(ids)]
        s = stats(x)
        a, b = halves(x)
        if s["roi"] > 0 and s["t"] >= (T_LAST if last else T_EARLY) and a > 0 and b > 0:
            return {**base, "look": n or "last", "verdict": "PASS", "stats": s}
        if last or s["roi"] + 1.96 * s["se"] < 0:
            return {**base, "look": n or "last", "verdict": "FAIL", "stats": s}
    return {**base, "verdict": "collecting"}
