"""Replay lagtrader.py's logged quotes under different rules, and pick a variant without fooling ourselves.

Every tick `lagtrader.py` logs both venues for every linked side (`lag_quotes`), traded or not. So a variant (edge
band, Polymarket spread filter, fair-value definition, sizing, entry rule, exit) can be re-run on the same quotes
offline instead of running another live bot that would see exactly the same prices.

Execution mirrors the live bot: a signal fills at the first logged quote of that market at least `latency_s` later,
at that quote's ask if it is no worse than the signal's, for no more than the ask size there and the dollars committed
at signal time. Fees are Kalshi taker fees rounded per order. Each session (run id) is its own paper account.

The grid is small and fixed in advance (DEFAULT_GRID), and selection is honest: variants are ranked on matches before
`--split` (train) and the pick is then scored on matches after it (test), next to the live bot's own rules.
Matches are the sample size; trades on one match are one correlated bet.

    python lag_replay.py                         # default grid, split at the median match
    python lag_replay.py --split 2026-11-16      # train before, test from this date (UTC)
    python lag_replay.py --grid extended         # + fair = last trade, + pre-match (more variants, more luck)
"""

from __future__ import annotations

import argparse
import heapq
import itertools
import logging
import math
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from typing import Sequence

import numpy as np
import pandas as pd

import engine
from database import TradeDB
from engine import BookLevel, SizingConfig
from view_logs import fmt, md_table

log = logging.getLogger(__name__)
TRADE_COLS = ["variant", "run_id", "event_id", "ticker", "signal_ts", "fill_ts", "fair", "price", "contracts", "fee",
              "cost", "edge", "exit", "exit_ts", "payout", "pnl"]


@dataclass(frozen=True)
class Variant:
    name: str = "bot"
    min_edge: float = 0.01
    max_edge: float | None = 0.04
    max_spread: float = 0.04         # Polymarket bid-ask on this side; wider books aren't a usable fair value
    fair: str = "mid"                # "mid" (Polymarket book mid) | "last" (last trade on this side's token)
    phase: str = "in-play"           # "in-play" | "pre-match" | "all"
    sizing: str = "kelly"            # "kelly" (fraction of cash) | "flat" ($flat_usd per entry)
    kelly: float = 0.25
    flat_usd: float = 10.0
    entry: str = "topup"             # "topup": Kelly sizes the whole position, re-entries top it up (the live bot)
                                     # "once": at most one entry per side per match
    exit: str = "hold"               # "hold" to the result | "converge": sell once the Kalshi bid reaches the
                                     # Polymarket price seen at entry, else hold
    max_match_usd: float | None = None
    min_side_fair: float = 0.0       # skip sides Polymarket rates below this (underdogs): bought at a "discount",
                                     # they won far less often than Polymarket said (Nov 12 2026 analysis)
    hold_s: float = 0.0              # > 0: only signal if Polymarket's fair stayed within `hold_tol` for the last
    hold_tol: float = 0.01           # hold_s seconds, so a gap opened by a fresh Polymarket jump doesn't trade
    latency_s: float = 1.0
    max_fill_wait_s: float = 5.0     # the fill quote must come this soon after the signal: a longer gap means the
                                     # logger wasn't running (laptop asleep, restart) and the book is unknown
    bankroll: float = 1000.0
    max_stake: float = 50.0
    max_ticker_usd: float = 50.0
    min_fair: float = 0.03
    depth: str = "top"               # "top": only the best ask's size | "2c": plus the contracts within 2c of it,
                                     # priced at ask + 2c (the worst price in that band; conservative)
    consume: bool = False            # True: contracts we took at an ask stay gone for later fills while that ask
                                     # is unchanged. Paper fills don't touch the real book, so without this a large
                                     # bankroll would refill from the same contracts every tick (capacity studies)


BOT = Variant(min_side_fair=0.35)                 # the live bot's rules (lagtrader.py defaults) from Nov 12 2026
BOT_BEFORE_NOV12 = Variant(name="bot before Nov 12")   # the rules until then: underdogs included


def default_grid() -> list[Variant]:
    """3 edge bands × 2 spread filters × 2 sizing/entry rules × 2 exits = 24 variants."""
    out = []
    for (lo, hi), spread, (sizing, entry), exit_ in itertools.product(
            [(0.01, 0.04), (0.02, 0.04), (0.01, 0.06)], [0.02, 0.04],
            [("kelly", "topup"), ("flat", "once")], ["hold", "converge"]):
        name = f"{lo:.0%}-{hi:.0%} sp≤{spread * 100:.0f}c {sizing}/{entry} {exit_}"
        out.append(Variant(name=name, min_edge=lo, max_edge=hi, max_spread=spread, sizing=sizing, entry=entry, exit=exit_))
    return out


def extended_grid() -> list[Variant]:
    """Default grid × fair (mid, last) × phase (in-play, pre-match): 96 variants. Needs the newer log columns."""
    return [replace(v, name=f"{v.name} {fair} {phase}", fair=fair, phase=phase)
            for v in default_grid() for fair in ("mid", "last") for phase in ("in-play", "pre-match")]


# Hypotheses picked on Nov 11 2026 from the first 47 settled matches (scratch analysis):
#   (a) gaps of 3%+ lost (fills -24%, every ask -46%, t -1.85) while 1-3% made money;
#   (b) one Dota 2 upset took $51 of Kalshi top-ups on one side and lost it all (the whole day's loss);
#   (c) before a fill, Polymarket had just jumped 2.5-4.3c our way, then gave 1-8c back: the bot was buying
#       Polymarket overshoots, not Kalshi lag.
# They were chosen by looking at that data, so they only count on matches after FOLLOWUP_FROM.
FOLLOWUP_FROM = "2026-11-11"


def followup_grid() -> list[Variant]:
    """Edge band (1-4%, 1-3%) × per-match cap (none, $25) × hold rule (off, Polymarket steady 30s) = 8 variants.
    Sizing and exit stay the live bot's (quarter Kelly with top-ups, hold to result), so each rule is isolated."""
    out = []
    for (lo, hi), cap, hold in itertools.product([(0.01, 0.04), (0.01, 0.03)], [None, 25.0], [0.0, 30.0]):
        name = (f"{lo:.0%}-{hi:.0%}" + (f" cap${cap:.0f}" if cap else "") + (f" hold{hold:.0f}s" if hold else ""))
        out.append(Variant(name=name, min_edge=lo, max_edge=hi, max_match_usd=cap, hold_s=hold))
    return out


# Forward test FROZEN Nov 23 2026, before any of its data existed. Both candidates came from looking at the fills of
# Nov 12-22 (paper, real money and every ask all lost on these trades), so only matches starting from FORWARD_FROM
# count. Do not change the candidates, the date, the match count or the pass rule after looking at results:
#   A: skip sides Polymarket rates under 50% (live: 35%): paper -10.5% (t -1.7), real -16.8% (t -1.4),
#      every ask -14.3% (t -1.4) on the 35-50% sides;
#   B: skip gaps over 3% (live: 4%): paper -5.5%, real -14.4%, every ask -3.4% on the 3-4% gaps.
# Verdict once the live rules' replay has FORWARD_MIN_MATCHES settled test matches. A candidate PASSES only if all
# three hold on those matches: (1) the every-ask buys it would remove lose money, (2) the replay trades of the
# live rules it would remove lose money, (3) its own full replay makes more than the live rules' replay.
# Otherwise it FAILS. A+B is reported for information only and can't pass.
FORWARD_FROM = "2026-11-23"
FORWARD_MIN_MATCHES = 150
FWD_A = replace(BOT, name="A: skip sides under 50%", min_side_fair=0.50)
FWD_B = replace(BOT, name="B: skip gaps over 3%", max_edge=0.03)
FWD_AB = replace(BOT, name="A+B (info only)", min_side_fair=0.50, max_edge=0.03)
FORWARD_CANDIDATES = (FWD_A, FWD_B)


# --------------------------------------------------------------------------
# Simulation
# --------------------------------------------------------------------------

def _fair(q: pd.DataFrame, v: Variant) -> pd.Series:
    if v.fair == "mid":
        return q["fair_prob"]
    if v.fair == "last":
        return q["poly_last"] if "poly_last" in q else pd.Series(np.nan, index=q.index)
    raise ValueError(f"unknown fair {v.fair!r}")


def candidates(q: pd.DataFrame, v: Variant) -> pd.DataFrame:
    """Quotes where variant `v` would signal, before sizing and position rules."""
    fair = _fair(q, v)
    ask = q["kalshi_ask"]
    cost = ask + engine.KALSHI_TAKER_FEE_RATE * ask * (1 - ask)
    edge = fair / cost - 1
    ok = ask.notna() & fair.between(v.min_fair, 1 - v.min_fair) & (q["ask_size"].fillna(0) > 0)
    ok &= fair >= v.min_side_fair - 1e-12
    ok &= q["poly_spread"].notna() & (q["poly_spread"] <= v.max_spread + 1e-9)
    ok &= edge >= v.min_edge - 1e-12
    if v.max_edge is not None:
        ok &= edge <= v.max_edge + 1e-12
    if v.phase == "in-play":
        ok &= q["in_play"] == 1
    elif v.phase == "pre-match":
        ok &= q["in_play"] == 0
    return q[ok].assign(sig_fair=fair[ok])


class _Book:
    """One market's logged quotes, for fills after latency, converge exits and the hold rule."""

    def __init__(self, g: pd.DataFrame, fair: pd.Series | None = None):
        self.ts = g["ts"].to_numpy(float)
        self.fair = (fair if fair is not None else g["fair_prob"]).to_numpy(float)
        self.ask = g["kalshi_ask"].to_numpy(float)
        self.size = g["ask_size"].fillna(0).to_numpy(float)
        s2 = g["ask_size_2c"] if "ask_size_2c" in g else pd.Series(np.nan, index=g.index)
        self.size2c = s2.fillna(g["ask_size"]).fillna(0).to_numpy(float)
        self.bid = g["kalshi_bid"].to_numpy(float)
        self.last_ts = float(self.ts[-1])

    def at_or_after(self, t: float) -> int | None:
        j = int(np.searchsorted(self.ts, t - 1e-9))
        return j if j < len(self.ts) else None

    def held(self, t: float, hold_s: float, tol: float, max_gap: float) -> bool:
        """Did the fair stay within `tol` over [t - hold_s, t]? The log must cover the window with no gap over
        `max_gap` (a market that just appeared, or a logging gap, doesn't count as holding)."""
        start = t - hold_s
        k = int(np.searchsorted(self.ts, start, side="right")) - 1   # the quote in force when the window opens
        i = int(np.searchsorted(self.ts, t, side="right")) - 1
        if k < 0 or i < k or start - self.ts[k] > max_gap:
            return False
        if i > k and np.diff(self.ts[k:i + 1]).max() > max_gap:
            return False
        window = self.fair[k:i + 1]
        return not np.isnan(window).any() and window.max() - window.min() <= tol + 1e-12

    def first_bid_at_least(self, after: int, target: float) -> int | None:
        hits = np.flatnonzero(self.bid[after + 1:] >= target - 1e-9)
        return after + 1 + int(hits[0]) if len(hits) else None


def _sizing(v: Variant, room: float) -> SizingConfig:
    if v.sizing == "kelly":
        return SizingConfig(kelly_multiplier=v.kelly, max_stake=room, min_edge=v.min_edge)
    if v.sizing == "flat":   # Kelly effectively off; the stake cap is the unit
        return SizingConfig(kelly_multiplier=1e9, max_stake=min(room, v.flat_usd), min_edge=v.min_edge)
    raise ValueError(f"unknown sizing {v.sizing!r}")


def _levels(v: Variant, ask: float, size: float, size2c: float, taken: float = 0.0) -> list[BookLevel]:
    """The asks a fill may take: the best level, plus (depth "2c") the rest of the 2c band at ask + 2c, less
    `taken` contracts already used at this ask (cheapest first)."""
    top = max(size - taken, 0.0)
    extra = max(size2c - size, 0.0) if v.depth == "2c" else 0.0
    extra = max(extra - max(taken - size, 0.0), 0.0)
    out = [BookLevel(ask, int(top))] if top >= 1 else []
    if extra >= 1:
        out.append(BookLevel(round(min(ask + 0.02, 0.99), 2), int(extra)))
    return out


def simulate_run(q: pd.DataFrame, results: dict[str, str | None], v: Variant) -> list[dict]:
    """One session's quotes under variant `v`. Returns one dict per entry (TRADE_COLS)."""
    q = q.sort_values("ts", kind="stable")
    books = {t: _Book(g, _fair(g, v)) for t, g in q.groupby("ticker", sort=False)}
    cash = v.bankroll
    pos_cost: dict[str, float] = defaultdict(float)
    match_cost: dict[str, float] = defaultdict(float)
    entered: set[str] = set()
    pending: list[tuple[float, int, str, str, float, float]] = []   # (ts, seq, ticker, event, cost, cash back)
    seq = itertools.count()
    taken: dict[str, tuple[float, float]] = {}                      # ticker -> (ask we took at, contracts taken)
    out = []
    for r in candidates(q, v).itertuples(index=False):
        while pending and pending[0][0] <= r.ts:          # positions closed by now hand their cash back
            _, _, tk, ev, c, back = heapq.heappop(pending)
            cash += back
            pos_cost[tk] -= c
            match_cost[ev] -= c
        if v.entry == "once" and r.ticker in entered:
            continue
        if v.hold_s > 0 and not books[r.ticker].held(r.ts, v.hold_s, v.hold_tol, v.max_fill_wait_s):
            continue
        room = min(v.max_stake, v.max_ticker_usd - pos_cost[r.ticker])
        if v.max_match_usd is not None:
            room = min(room, v.max_match_usd - match_cost[r.event_id])
        if room < 0.01 or cash < 0.01:
            continue
        existing = pos_cost[r.ticker] if v.entry == "topup" else 0.0
        cfg = _sizing(v, room)
        book = books[r.ticker]
        if v.depth == "top" and not v.consume:
            sig_levels = [BookLevel(r.kalshi_ask, int(r.ask_size))]
        else:
            i = book.at_or_after(r.ts)
            prev = taken.get(r.ticker)
            used = prev[1] if v.consume and prev and abs(prev[0] - r.kalshi_ask) < 1e-9 else 0.0
            sig_levels = _levels(v, r.kalshi_ask, r.ask_size, book.size2c[i], used)
            if not sig_levels:
                continue
        order = engine.size_order(r.sig_fair, sig_levels, cash, cfg, existing_cost=existing)
        if not order.should_trade:
            continue
        j = book.at_or_after(r.ts + v.latency_s)
        if j is None or book.ts[j] > r.ts + v.max_fill_wait_s:
            continue   # no quote soon enough after the signal: a logging gap, not a fill
        if math.isnan(book.ask[j]) or book.ask[j] > r.kalshi_ask + 1e-9 or book.size[j] <= 0:
            continue   # gone after latency
        ask_j = float(book.ask[j])
        if v.depth == "top" and not v.consume:
            fill_levels = [BookLevel(ask_j, int(book.size[j]))]
        else:
            prev = taken.get(r.ticker)
            used = prev[1] if v.consume and prev and abs(prev[0] - ask_j) < 1e-9 else 0.0
            fill_levels = [l for l in _levels(v, ask_j, book.size[j], book.size2c[j], used)
                           if l.price <= max(p for p, _ in order.fills) + 1e-9]
            if not fill_levels:
                continue
        fill = engine.size_order(r.sig_fair, fill_levels, cash,
                                 replace(cfg, max_stake=order.total_cost), existing_cost=existing)
        if not fill.should_trade:
            continue
        if v.consume:
            prev = taken.get(r.ticker)
            base = prev[1] if prev and abs(prev[0] - ask_j) < 1e-9 else 0.0
            taken[r.ticker] = (ask_j, base + fill.contracts)
        cash -= fill.total_cost
        pos_cost[r.ticker] += fill.total_cost
        match_cost[r.event_id] += fill.total_cost
        entered.add(r.ticker)

        exit_kind, exit_ts, payout = "open", math.nan, math.nan
        k = book.first_bid_at_least(j, r.sig_fair) if v.exit == "converge" else None
        if k is not None:
            bid = float(book.bid[k])
            exit_kind, exit_ts = "sold", float(book.ts[k])
            payout = fill.contracts * bid - engine.kalshi_taker_fee(bid, fill.contracts)
        elif results.get(r.ticker) in ("yes", "no"):
            exit_kind, exit_ts = "settled", book.last_ts
            payout = float(fill.contracts) if results[r.ticker] == "yes" else 0.0
        if exit_kind != "open":
            heapq.heappush(pending, (exit_ts, next(seq), r.ticker, r.event_id, fill.total_cost, payout))
        out.append({"variant": v.name, "run_id": r.run_id, "event_id": r.event_id, "ticker": r.ticker,
                    "signal_ts": r.ts, "fill_ts": float(book.ts[j]), "fair": r.sig_fair, "price": fill.avg_price,
                    "contracts": fill.contracts, "fee": fill.fee, "cost": fill.total_cost, "edge": fill.edge,
                    "exit": exit_kind, "exit_ts": exit_ts, "payout": payout,
                    "pnl": payout - fill.total_cost if exit_kind != "open" else math.nan})
    return out


def simulate(quotes: pd.DataFrame, results: dict[str, str | None], v: Variant) -> pd.DataFrame:
    rows = [t for _, g in quotes.groupby("run_id", sort=False) for t in simulate_run(g, results, v)]
    return pd.DataFrame(rows, columns=TRADE_COLS)


# --------------------------------------------------------------------------
# Scoring and selection
# --------------------------------------------------------------------------

def score(trades: pd.DataFrame) -> dict:
    """Closed trades only. t-stat is on per-match P&L: one match is one bet, however many fills it had."""
    done = trades[trades["exit"] != "open"]
    per_match = done.groupby("event_id")["pnl"].sum()
    n = len(per_match)
    cost = done["cost"].sum()
    sd = per_match.std(ddof=1) if n > 1 else math.nan
    return {"entries": len(done), "open": int((trades["exit"] == "open").sum()), "matches": n, "cost": cost,
            "pnl": done["pnl"].sum(), "roi": done["pnl"].sum() / cost if cost > 0 else math.nan,
            "exp_edge": (done["edge"] * done["cost"]).sum() / cost if cost > 0 else math.nan,
            "t": per_match.mean() / (sd / math.sqrt(n)) if n > 1 and sd > 0 else math.nan,
            "sold": float((done["exit"] == "sold").mean()) if len(done) else math.nan}


def match_starts(quotes: pd.DataFrame) -> pd.Series:
    """Each match's start: Polymarket's scheduled start when logged, else its first in-play quote, else first quote."""
    first = quotes.groupby("event_id")["ts"].min()
    start = quotes.groupby("event_id")["start_ts"].first() if "start_ts" in quotes else pd.Series(dtype=float)
    first_live = quotes[quotes["in_play"] == 1].groupby("event_id")["ts"].min()
    return start.reindex(first.index).fillna(first_live.reindex(first.index)).fillna(first)


def run_grid(quotes: pd.DataFrame, results: dict[str, str | None], grid: Sequence[Variant],
             split_ts: float | None = None, min_train_matches: int = 10) -> dict:
    """Simulate every variant, score train (matches starting before split_ts) and test (after) separately.

    The pick is the variant with the best train t-stat among those with min_train_matches. Ranking on t rather
    than ROI keeps a variant with three lucky fills from winning.
    """
    starts = match_starts(quotes)
    split_ts = float(starts.median()) if split_ts is None else split_ts
    train_ids = set(starts[starts < split_ts].index)
    rows, trades = [], {}
    for v in grid:
        t = simulate(quotes, results, v)
        trades[v.name] = t
        tr, te = t[t["event_id"].isin(train_ids)], t[~t["event_id"].isin(train_ids)]
        rows.append({"variant": v.name, **{f"train_{k}": x for k, x in score(tr).items()},
                     **{f"test_{k}": x for k, x in score(te).items()}, **{f"all_{k}": x for k, x in score(t).items()}})
    table = pd.DataFrame(rows)
    eligible = table[table["train_matches"] >= min_train_matches]
    pick = eligible.sort_values("train_t", ascending=False).iloc[0]["variant"] if len(eligible) else None
    table["test_rank"] = table["test_roi"].rank(ascending=False, method="min")
    return {"table": table, "pick": pick, "split_ts": split_ts, "train_matches": len(train_ids),
            "test_matches": len(starts) - len(train_ids), "trades": trades}


def report(res: dict, grid: Sequence[Variant], top: int = 10) -> str:
    t = res["table"]
    split = datetime.fromtimestamp(res["split_ts"], timezone.utc)
    lines = [f"## Lag replay: {len(grid)} variants",
             f"Train: matches starting before {split:%Y-%m-%d %H:%M} UTC ({res['train_matches']}), "
             f"test: from then on ({res['test_matches']}). Closed trades only; t is on per-match P&L.", ""]

    def row(r, side):
        return [r["variant"], str(int(r[f"{side}_matches"])), str(int(r[f"{side}_entries"])), fmt(r[f"{side}_cost"], "usd"),
                fmt(r[f"{side}_pnl"], "pnl"), fmt(r[f"{side}_roi"], "pct"), fmt(r[f"{side}_exp_edge"], "pct"),
                fmt(r[f"{side}_t"], "num")]
    head = ["variant", "matches", "entries", "cost", "P&L", "ROI", "exp edge", "t"]
    lines.append(f"### Train, top {top} by t")
    lines.append(md_table(head, [row(r, "train") for r in t.sort_values("train_t", ascending=False).head(top).to_dict("records")]))
    bot = t[t["variant"] == BOT.name]
    pick = res["pick"]
    lines.append("")
    if pick is None:
        lines.append("No variant has enough train matches to pick one yet. Keep logging.")
    else:
        p = t[t["variant"] == pick].iloc[0]
        lines.append(f"**Pick (best train t): `{pick}`** → test ROI {fmt(p['test_roi'], 'pct')} on {int(p['test_matches'])} "
                     f"matches, t {fmt(p['test_t'], 'num')}, rank {int(p['test_rank']) if pd.notna(p['test_rank']) else '-'}"
                     f" of {t['test_roi'].notna().sum()} on test ROI.")
    if len(bot):
        b = bot.iloc[0]
        lines.append(f"Live bot's rules: test ROI {fmt(b['test_roi'], 'pct')} on {int(b['test_matches'])} matches, "
                     f"t {fmt(b['test_t'], 'num')}; all data {fmt(b['all_roi'], 'pct')} on {int(b['all_matches'])}.")
    pos_train = (t["train_roi"] > 0).sum()
    pos_test = (t["test_roi"] > 0).sum()
    lines.append(f"Variants positive: {pos_train} of {len(t)} in train, {pos_test} of {len(t)} in test. "
                 "If the pick doesn't hold up in test, the train winner was luck.")
    lines.append("")
    lines.append("### Test, every variant")
    lines.append(md_table(head, [row(r, "test") for r in t.sort_values("test_roi", ascending=False).to_dict("records")]))
    return "\n".join(lines)


def _per_match(df: pd.DataFrame, cost: str = "cost", pnl: str = "pnl") -> dict:
    m = df.groupby("event_id")[pnl].sum()
    n, c = len(m), df[cost].sum()
    sd = m.std(ddof=1) if n > 1 else math.nan
    return {"matches": n, "cost": c, "pnl": df[pnl].sum(), "roi": df[pnl].sum() / c if c > 0 else math.nan,
            "t": m.mean() / (sd / math.sqrt(n)) if n > 1 and sd > 0 else math.nan}


def _removed(v: Variant, fair: pd.Series, edge: pd.Series) -> pd.Series:
    """Rows the live rules (BOT) take that candidate `v` would skip."""
    out = fair < v.min_side_fair - 1e-12
    if v.max_edge is not None:
        out |= edge > v.max_edge + 1e-12
    return out


def forward_test(quotes: pd.DataFrame, asks: pd.DataFrame, results: dict[str, str | None],
                 from_ts: float | None = None, min_matches: int = FORWARD_MIN_MATCHES) -> dict:
    """The frozen Nov 23 forward test (see FORWARD_FROM). `asks` is TradeDB.lag_minute_asks_df(): one in-play ask
    per market per minute. Only matches starting at or after `from_ts` count."""
    from_ts = datetime.fromisoformat(FORWARD_FROM).replace(tzinfo=timezone.utc).timestamp() if from_ts is None else from_ts
    starts = match_starts(quotes)
    test_ids = set(starts[starts >= from_ts].index)
    q = quotes[quotes["event_id"].isin(test_ids)]
    bot = simulate(q, results, BOT)
    bot_done = bot[bot["exit"] != "open"]
    bot_s = score(bot)

    a = asks[asks["event_id"].isin(test_ids) & asks["result"].isin(["yes", "no"])].copy()
    a["cost"] = a["kalshi_ask"] + engine.KALSHI_TAKER_FEE_RATE * a["kalshi_ask"] * (1 - a["kalshi_ask"])
    a["pnl"] = (a["result"] == "yes").astype(float) - a["cost"]
    a = a[(a["edge"] >= BOT.min_edge - 1e-12) & (a["edge"] <= BOT.max_edge + 1e-12)
          & (a["fair_prob"] >= BOT.min_side_fair - 1e-12) & (a["poly_spread"] <= BOT.max_spread + 1e-9)]

    rows = []
    for v in (*FORWARD_CANDIDATES, FWD_AB):
        cand = simulate(q, results, v)
        cs = score(cand)
        bm = bot_done.groupby("event_id")["pnl"].sum()
        cm = cand[cand["exit"] != "open"].groupby("event_id")["pnl"].sum()
        diff = cm.reindex(bm.index.union(cm.index), fill_value=0) - bm.reindex(bm.index.union(cm.index), fill_value=0)
        sd = diff.std(ddof=1) if len(diff) > 1 else math.nan
        rem_ask = _per_match(a[_removed(v, a["fair_prob"], a["edge"])])
        rem_rep = _per_match(bot_done[_removed(v, bot_done["fair"], bot_done["edge"])])
        checks = [rem_ask["pnl"] < 0, rem_rep["pnl"] < 0, cs["pnl"] > bot_s["pnl"]]
        if v is FWD_AB:
            verdict = "info only"
        elif bot_s["matches"] < min_matches:
            verdict = f"keep collecting ({bot_s['matches']} of {min_matches} matches)"
        else:
            verdict = "PASS" if all(checks) else "FAIL"
        rows.append({"candidate": v.name, "verdict": verdict, "checks": checks,
                     "removed_asks": rem_ask, "removed_replay": rem_rep, "replay": cs,
                     "vs_bot_pnl": cs["pnl"] - bot_s["pnl"],
                     "vs_bot_t": diff.mean() / (sd / math.sqrt(len(diff))) if len(diff) > 1 and sd > 0 else math.nan})
    return {"from_ts": from_ts, "test_matches": len(test_ids), "bot": bot_s, "asks": _per_match(a),
            "rows": rows, "min_matches": min_matches}


def forward_report(res: dict) -> str:
    start = datetime.fromtimestamp(res["from_ts"], timezone.utc)
    b, a = res["bot"], res["asks"]
    lines = [f"## Forward test (frozen Nov 23 2026): matches starting from {start:%Y-%m-%d %H:%M} UTC",
             f"{res['test_matches']} matches logged; the live rules' replay has {b['matches']} settled "
             f"(verdict at {res['min_matches']}).",
             f"Live rules, replay: {fmt(b['pnl'], 'pnl')} on {fmt(b['cost'], 'usd')}, ROI {fmt(b['roi'], 'pct')}, "
             f"t {fmt(b['t'], 'num')}. Every ask under the live rules: ROI {fmt(a['roi'], 'pct')} on "
             f"{a['matches']} matches, t {fmt(a['t'], 'num')}.", ""]
    head = ["candidate", "removed asks: matches / ROI / t", "removed replay trades: matches / P&L / t",
            "replay P&L vs live rules (t)", "checks 1/2/3", "verdict"]
    body = []
    for r in res["rows"]:
        ra, rr = r["removed_asks"], r["removed_replay"]
        body.append([r["candidate"], f"{ra['matches']} / {fmt(ra['roi'], 'pct')} / {fmt(ra['t'], 'num')}",
                     f"{rr['matches']} / {fmt(rr['pnl'], 'pnl')} / {fmt(rr['t'], 'num')}",
                     f"{fmt(r['vs_bot_pnl'], 'pnl')} ({fmt(r['vs_bot_t'], 'num')})",
                     "/".join("yes" if c else "no" for c in r["checks"]), f"**{r['verdict']}**"])
    lines.append(md_table(head, body))
    lines += ["", "Checks: (1) the every-ask buys it removes lose money, (2) the live rules' replay trades it removes "
              "lose money, (3) its replay beats the live rules'. PASS needs all three once the match count is reached. "
              "The rule is fixed in lag_replay.py (FORWARD_FROM): don't change it after looking."]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="lag_trades.db")
    p.add_argument("--grid", choices=["default", "extended", "followup"], default="default",
                   help="followup: the Nov 11 hypotheses; it splits at FOLLOWUP_FROM unless --split is given")
    p.add_argument("--split", help="UTC date or datetime: train on matches before, test on matches from then on "
                                   "(default: the median match)")
    p.add_argument("--min-train-matches", type=int, default=10)
    p.add_argument("--run", action="append", help="only these session run ids (repeatable)")
    p.add_argument("--no-fetch", action="store_true", help="use cached Kalshi results only")
    p.add_argument("--top", type=int, default=10)
    p.add_argument("--save", help="write every simulated trade to this CSV")
    p.add_argument("--forward", action="store_true",
                   help=f"the frozen forward test: candidates A and B on matches starting from {FORWARD_FROM} only")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    from kalshi_client import KalshiRestClient
    from lagtrader import fetch_results
    db = TradeDB(args.db)
    if args.forward:
        from_ts = datetime.fromisoformat(FORWARD_FROM).replace(tzinfo=timezone.utc).timestamp()
        quotes = db.lag_quotes_df(since_ts=from_ts - 3 * 3600)   # pre-match rows of the first matches
        asks = db.lag_minute_asks_df(since_ts=from_ts - 3 * 3600)
        if quotes.empty:
            print(f"No quotes since {FORWARD_FROM} in {args.db}. Pull a fresh copy: deploy/pull_db.sh root@HOST")
            return 1
        tickers = sorted(set(quotes["ticker"]) | set(asks["ticker"]))
        results = db.results() if args.no_fetch else fetch_results(db, KalshiRestClient(), tickers)
        asks["result"] = asks["ticker"].map(results)
        print(forward_report(forward_test(quotes, asks, results, from_ts)))
        return 0
    quotes = db.lag_quotes_df()
    if args.run:
        quotes = quotes[quotes["run_id"].isin(args.run)]
    if quotes.empty:
        print(f"No logged quotes in {args.db}. Run `python lagtrader.py` first.")
        return 1
    tickers = list(quotes["ticker"].unique())
    results = db.results() if args.no_fetch else fetch_results(db, KalshiRestClient(), tickers)
    resolved = sum(results.get(t) in ("yes", "no") for t in tickers)
    print(f"{len(quotes):,} quotes, {quotes['event_id'].nunique()} matches, {resolved} of {len(tickers)} markets resolved.")
    grid = [BOT, BOT_BEFORE_NOV12, *{"default": default_grid, "extended": extended_grid, "followup": followup_grid}[args.grid]()]
    split = None
    if args.grid == "followup" and not args.split:
        args.split = FOLLOWUP_FROM   # the hypotheses came from data before this; only later matches test them
    if args.split:
        split = datetime.fromisoformat(args.split).replace(tzinfo=timezone.utc).timestamp()
    res = run_grid(quotes, results, grid, split, args.min_train_matches)
    print(report(res, grid, args.top))
    if args.save:
        pd.concat(res["trades"].values()).to_csv(args.save, index=False)
        print(f"\nwrote {args.save}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
