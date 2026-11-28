"""A second $1,000 paper account for the Polymarket US gap: buy the same gaps, sell on Polymarket US 3 minutes later.
Pure pandas / numpy, no I/O, no orders.

Rules FIXED Nov 25 2026, before any counted trade. The 3 minutes was picked after seeing 41 fills on 9 matches that day
(+4.0% after both fees), so those matches don't count: only matches whose scheduled start is at or after the moment this
account was set up (`quick_start` in the logger's database), and which hadn't been logged before it (start times get
rescheduled; added the same evening, with 0 trades counted). `preview()` shows the rest, outside every decision.

Buy: exactly as in pmus_paper (filled gaps, contracts on offer, at most 25, 3 if unknown, 0 if the book says the price was
gone, $50 open a match, cash).
Sell: everything at Polymarket US's best bid for that side at the first poll at least 181s after the buy (180s plus 1s for the order).
No bid, or the match not live, at that poll: the next poll that has one, up to 240s after the buy; none by then, or the
match ended first: hold to the result. Sale price: the bid; if the newest usable book reading (same window as a buy) shows fewer contracts bid than we
hold, the rest sells 2c lower; with no usable reading, everything sells 1c lower (at least 1c).
Fees: 0.0695 x p x (1-p) x 30% on the buy AND on the sale. The unrebated fees are tracked beside it.
Measure: P&L / cost, pooled over dollars, errors clustered by match. Trades held to the result count too.

Decision, at 100 and 200 matches bought (in order of their first buy), at least 3 days after the start (or 14 days after it for the last look).
A look counts every trade bought by its moment and is read 6 hours later, so trades held to a result have settled:
PASS  ROI >= +1%, both halves of the matches positive, and t >= 3.0 at look 1 or t >= 2.5 at the last look
FAIL  the 95% upper bound is below +1% at any look, or the last look doesn't pass
A PASS here is evidence of a sellable price, the strongest of the three tests, but real money still needs the user's
explicit decision, and it can't see our own effect on prices or other bots.
"""

from __future__ import annotations

import heapq
import math

import numpy as np
import pandas as pd

import pmus_paper
import pmus_score

HOLD_S, ORDER_S, GIVE_UP_S = 180.0, 1.0, 240.0
SETTLE_S = 6 * 3600.0                 # a look is read this long after its moment
THIN, BLIND = 0.02, 0.01              # sale price penalty: contracts beyond the bid's size / no size reading
LOOKS, MIN_DAYS, MAX_DAYS, MIN_ROI, T_EARLY, T_LAST = (100, 200), 3.0, 14.0, 0.01, 3.0, 2.5
EXIT_COLS = ["cid", "side", "fill_ts", "sell_ts", "bid"]
TRADE_COLS = ["cid", "side", "ts", "price", "contracts", "cost", "full_cost", "size_seen", "status", "exit_ts", "bid", "bid_seen", "payout", "payout_full",
              "pnl", "pnl_full", "start_ts"]


def exits(q: pd.DataFrame, side0: int, signals: pd.DataFrame) -> pd.DataFrame:
    """For each filled attempt of one match: when it sells and at what bid. A missing row = too early to say; NaN bid = no
    bid in the window, so it's held to the result."""
    q = q.sort_values("ts", kind="stable")
    ts, live = q["ts"].to_numpy(float), q["live"].to_numpy() == 1
    ub, ua = q["us_bid"].to_numpy(float), q["us_ask"].to_numpy(float)
    out = []
    for s in signals[signals["filled"] == 1].itertuples():
        t = float(s.fill_ts)
        us_side = side0 if s.side == 0 else 1 - side0
        bid = ub if us_side == 0 else 1 - ua
        k, hi = int(np.searchsorted(ts, t + HOLD_S + ORDER_S)), int(np.searchsorted(ts, t + GIVE_UP_S, side="right"))
        hit = next((i for i in range(k, hi) if live[i] and not math.isnan(bid[i]) and bid[i] >= 0.01), None)
        if hit is not None:
            out.append((int(s.side), t, float(ts[hit]), float(bid[hit])))
        elif len(ts) and ts[-1] > t + GIVE_UP_S:
            out.append((int(s.side), t, t + GIVE_UP_S, math.nan))
    return pd.DataFrame(out, columns=EXIT_COLS[1:])


def _sale(n: int, bid: float, seen: float | None, fee: float) -> float:
    """Dollars received for n contracts."""
    at = lambda p, k: k * (max(p, 0.01) - fee * max(p, 0.01) * (1 - max(p, 0.01)))
    if seen is None:
        return at(bid - BLIND, n)
    first = min(n, int(seen))
    return at(bid, first) + at(bid - THIN, n - first)


def counts(signals: pd.DataFrame, start: float, first_seen: dict[str, float] | None = None) -> pd.Series:
    """Which signals belong to a match that counts: scheduled at or after `start` and first logged at or after it."""
    ok = signals["start_ts"] >= start
    return ok if first_seen is None else ok & (signals["cid"].map(first_seen).fillna(-math.inf) >= start)


def ledger(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame, exits_: pd.DataFrame, start: float,
           bankroll: float = pmus_paper.BANKROLL, first_seen: dict[str, float] | None = None) -> pd.DataFrame:
    """The account's trades in time order, on the matches that count."""
    return _trades(signals[counts(signals, start, first_seen)], sizes, matches, exits_, bankroll)


def preview(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame, exits_: pd.DataFrame, start: float,
            first_seen: dict[str, float] | None = None) -> pd.DataFrame:
    """The same rules on the matches that don't count, as a separate $1,000 account. For looking only."""
    return _trades(signals[~counts(signals, start, first_seen)], sizes, matches, exits_, pmus_paper.BANKROLL)


def _trades(signals: pd.DataFrame, sizes: pd.DataFrame, matches: pd.DataFrame, exits_: pd.DataFrame, bankroll: float,
            cut_only: bool = False) -> pd.DataFrame:
    """`cut_only` (pmus_cut.py): sell at the exit only if the bid then, after the fee, is below what we paid a contract;
    otherwise hold to the result."""
    info = matches.drop_duplicates("cid").set_index("cid")
    fills = signals[signals["filled"] == 1].sort_values("fill_ts", kind="stable")
    ex = {(r.cid, int(r.side), round(r.fill_ts, 3)): (r.sell_ts, r.bid) for r in exits_.itertuples()}
    by = pmus_paper.usable_sizes(sizes)
    cash, open_cost, waiting, seq, out = bankroll, {}, [], 0, []
    for f in fills.to_dict("records"):
        t, cid, side = f["fill_ts"], f["cid"], int(f["side"])
        if cid not in info.index:
            continue
        while waiting and waiting[0][0] <= t:
            _, _, c, back, cost = heapq.heappop(waiting)
            cash += back
            open_cost[c] = open_cost.get(c, 0.0) - cost
        m, price = info.loc[cid], f["fill_ask"]
        seen, _ = pmus_paper.size_at(by.get(cid), side, int(m["side0"]), price, t)
        want = pmus_paper.FALLBACK if seen is None else min(int(seen), pmus_paper.MAX_CONTRACTS)
        each = float(pmus_score.cost_of(price))
        n = min(want, int(max(cash, 0.0) / each + 1e-9), int(max(pmus_paper.MATCH_CAP - open_cost.get(cid, 0.0), 0.0) / each + 1e-9))
        if n < 1:
            continue
        cost, full = n * each, n * float(pmus_score.cost_of(price, pmus_score.FULL_FEE))
        row = {"cid": cid, "side": side, "ts": t, "price": price, "contracts": n, "cost": cost, "full_cost": full, "size_seen": seen, "status": "open",
               "exit_ts": None, "bid": None, "bid_seen": None, "payout": None, "payout_full": None, "start_ts": f["start_ts"]}
        e = ex.get((cid, side, round(t, 3)))
        if cut_only and e is not None and not math.isnan(e[1]) and e[1] - pmus_score.FEE * e[1] * (1 - e[1]) >= each:
            e = None                                                   # in profit at the exit: hold it to the result
        if e is not None and not math.isnan(e[1]):
            bs, _ = pmus_paper.size_at(by.get(cid), 1 - side, int(m["side0"]), 1 - e[1], e[0])   # selling this side = the bid = the other side's ask
            row.update(status="sold", exit_ts=e[0], bid=e[1], bid_seen=bs, payout=_sale(n, e[1], bs, pmus_score.FEE), payout_full=_sale(n, e[1], bs, pmus_score.FULL_FEE))
        elif not pd.isna(m["result"]) and not pd.isna(m["result_ts"]):   # no bid in the window, or the match ended first
            pay = n * (0.5 if int(m["result"]) == -1 else float(int(m["result"]) == side))
            row.update(status="held", exit_ts=max(float(m["result_ts"]), t), payout=pay, payout_full=pay)
        row["pnl"] = None if row["payout"] is None else row["payout"] - cost
        row["pnl_full"] = None if row["payout"] is None else row["payout_full"] - full
        cash -= cost
        open_cost[cid] = open_cost.get(cid, 0.0) + cost
        if row["payout"] is not None:
            seq += 1
            heapq.heappush(waiting, (row["exit_ts"], seq, cid, row["payout"], cost))
        out.append(row)
    df = pd.DataFrame(out, columns=TRADE_COLS)
    for c in TRADE_COLS:
        if c not in ("cid", "status"):
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return df


def closed(t: pd.DataFrame) -> pd.DataFrame:
    return t[t["status"].isin(["sold", "held"])]


def stats(t: pd.DataFrame, pnl: str = "pnl", cost: str = "cost") -> dict:
    return pmus_paper.stats(closed(t).assign(status="settled"), pnl, cost)


def halves(t: pd.DataFrame) -> tuple[float, float]:
    return pmus_paper.halves(closed(t).assign(status="settled"))


def verdict(t: pd.DataFrame, start: float, now: float) -> dict:
    """The fixed decision. A look uses the first N matches bought, and only trades bought by the look's moment."""
    d = closed(t)
    first = t.groupby("cid")["ts"].min().sort_values()     # by when they were bought: failed sales close later and lose more
    base = {"matches": len(first), "days": (now - start) / 86400, "look": None, "stats": stats(t)}
    end = start + MAX_DAYS * 86400
    looks = []
    for n in LOOKS:
        if len(first) >= n:
            at = max(float(first.iloc[n - 1]), start + MIN_DAYS * 86400)
            if at <= end and now >= at + SETTLE_S:
                looks.append((n, at, n == LOOKS[-1]))
    if now >= end + SETTLE_S and not any(last for _, _, last in looks):
        looks.append((None, end, True))
    for n, at, last in looks:
        ids = set(first.index[:n]) if n else set(first[first <= at].index)
        x = d[d["cid"].isin(ids) & (d["ts"] <= at)]
        s = stats(x)
        a, b = halves(x)
        if s["roi"] >= MIN_ROI and a > 0 and b > 0 and s["t"] >= (T_LAST if last else T_EARLY):
            return {**base, "look": n or "last", "verdict": "PASS", "stats": s}
        if last or s["roi"] + 1.96 * s["se"] < MIN_ROI:
            return {**base, "look": n or "last", "verdict": "FAIL", "stats": s}
    return {**base, "verdict": "collecting"}
