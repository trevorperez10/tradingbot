"""Which sizing rule should the Kalshi esports lag bot use? (Nov 30 2026)

    .venv/bin/python research/kalshi_sizing_study.py lag_trades_server.db [SCRATCH_DIR]

Read-only on the DB (no result fetch). Pass 1 (per session, cached as SCRATCH_DIR/kalshi_signals.pkl) builds the live
bot's signal stream; pass 2 sizes it under each rule. Mirrors research/pmus_sizing_study.py.

RULE, FIXED BEFORE RUNNING (written before any of these numbers were seen):
- Data: every logged session in the DB (the Nov 28 snapshot). Signals = lag_replay.candidates(quotes, BOT): in-play,
  Polymarket spread <= 4c, Polymarket fair >= 0.35, claimed edge (fair / (ask + unrounded fee) - 1) in [1%, 4%].
  Thinned to one signal per market per 10s (the shadow / live executor's per-market cooldown). Execution is
  lag_replay's: the order fills at the first logged quote of that market >= 1s later (and <= 5s, else no fill) if its
  ask is no worse than the signal's, capped by that quote's ask size; contracts we took at an unchanged ask stay gone
  (lag_replay `consume`). Dollars per order come from engine.size_order (signal book first, then re-sized on the fill
  book, capped at the signal-time cost), so fees are engine's ($0.0001 rounding). Held to the Kalshi result; only
  markets with a yes / no result count (voided / unresolved are dropped and counted).
- Questions 1-2 use a 1-contract sample: the first filled signal of each market per minute, bought at the fill ask.
  Returns are pooled (sum P&L / sum cost) with errors clustered by match. Never one vote per match.
- Train = the earliest 60% of matches (with a filled signal) by start; test = the rest. Test is never used to choose.
- Sizing (question 3): every rule is sized in dollars at a reference equity E = $150 (the live bankroll), so the order
  cap ($5), match cap ($20) and liquidity (contracts on offer) are those the live bot faces. Each match's result is a
  return on equity g = P&L / 150; equity compounds over matches in start order (overlap between concurrent matches is
  ignored, as in the Polymarket US study; the live bot sizes off cash net of open positions, so it bets a little less).
- Objective: median log growth per match over a day-block bootstrap (1,000 draws) on train. Constraint: bootstrap
  P(max drawdown > 20% of equity within the train period) <= 10%. The pick is the rule with the highest median train
  log growth meeting the constraint; its test numbers are reported beside every rule's.
- Calibration (rules *_cal) uses only train: lambda = pooled train return of the 1-contract sample / its mean claimed
  edge; the Kelly fair becomes cost x (1 + lambda x claimed edge).
- Recommend a change from the live rule (qk_live) only if the pick differs from it AND its test growth is higher AND
  its test P(DD > 20%) is no worse. Anything else: keep the live rule. Any change is the user's decision.

Candidates (order cap $5, match cap $20 = 13.3% of E, both teams together, unless stated):
  qk_live     quarter Kelly on the claimed edge, whole position per market (top-ups) - the live bot
  qk_cal      quarter Kelly on the calibrated edge, same caps
  hk_cal      half Kelly on the calibrated edge, same caps
  flat_x      x of E per match (x = 0.5%, 1%, 2%), topped up at later signals until reached (partial fills)
  first_x     x of E on the first filled signal of each match only, no top-up (x = 0.5%, 1%, 2%)
"""
from __future__ import annotations

import math
import os
import sqlite3
import sys
from dataclasses import replace

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine  # noqa: E402
from engine import BookLevel, SizingConfig  # noqa: E402
from lag_replay import BOT, candidates  # noqa: E402

E_REF, ORDER_CAP, MATCH_CAP, COOLDOWN_S = 150.0, 5.0, 20.0, 10.0
TRAIN_SHARE, DRAWS, DD_LIMIT, DD_MAX_P = 0.6, 1000, 0.20, 0.10
COLS = "ts, ticker, event_id, fair_prob, poly_spread, kalshi_ask, ask_size, start_ts, in_play"


def cost_pc(a):
    return a + engine.KALSHI_TAKER_FEE_RATE * a * (1 - a)


# ---------------------------------------------------------------- pass 1: the bot's signal stream
def session_signals(con, run_id):
    q = pd.read_sql_query(f"SELECT {COLS} FROM lag_quotes WHERE run_id = ? AND in_play = 1", con, params=[run_id])
    if q.empty:
        return None
    q = q.sort_values("ts", kind="stable")
    c = candidates(q, BOT)
    if c.empty:
        return None
    out = []
    for tk, g in q.groupby("ticker", sort=False):
        s = c[c.ticker == tk]
        if s.empty:
            continue
        ts, ask, size = g.ts.to_numpy(float), g.kalshi_ask.to_numpy(float), g.ask_size.fillna(0).to_numpy(float)
        last = -1e18
        for r in s.itertuples(index=False):
            if r.ts - last < COOLDOWN_S:
                continue
            last = r.ts
            j = int(np.searchsorted(ts, r.ts + BOT.latency_s - 1e-9))
            ok = (j < len(ts) and ts[j] <= r.ts + BOT.max_fill_wait_s and not math.isnan(ask[j])
                  and ask[j] <= r.kalshi_ask + 1e-9 and size[j] > 0)
            out.append((run_id, r.ts, tk, r.event_id, r.start_ts, r.sig_fair, r.kalshi_ask, int(r.ask_size), ok,
                        float(ask[j]) if ok else math.nan, int(size[j]) if ok else 0))
    return pd.DataFrame(out, columns=["run_id", "ts", "ticker", "event_id", "start_ts", "fair", "sig_ask", "sig_size",
                                      "filled", "fill_ask", "fill_size"])


def build_signals(db_path, cache):
    if os.path.exists(cache):
        return pd.read_pickle(cache)
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    runs = [r[0] for r in con.execute("SELECT run_id FROM lag_sessions WHERE quotes > 0 ORDER BY start")]
    parts = []
    for i, run in enumerate(runs):
        s = session_signals(con, run)
        if s is not None:
            parts.append(s)
        print(f"  session {i + 1}/{len(runs)} {run}: {0 if s is None else len(s)} signals", file=sys.stderr)
    sig = pd.concat(parts, ignore_index=True)
    res = dict(con.execute("SELECT ticker, result FROM market_results"))
    sig["result"] = sig.ticker.map(res)
    # a match's start: logged scheduled start, else its first in-play quote among our signals
    first = sig.groupby("event_id").ts.min()
    st = sig.groupby("event_id").start_ts.first().fillna(first)
    sig["st"] = sig.event_id.map(st)
    sig.to_pickle(cache)
    return sig


# ---------------------------------------------------------------- questions 1-2: 1-contract samples
def pooled(df):
    """Pooled ROI (sum pnl / sum cost), match-clustered SE, mean claimed edge."""
    if df.empty:
        return {"buys": 0, "matches": 0, "ROI": math.nan, "se": math.nan, "t": math.nan, "claimed": math.nan}
    c, p = df.cost.sum(), df.pnl.sum()
    roi = p / c
    m = df.assign(r=df.pnl - roi * df.cost).groupby("event_id").r.sum()
    se = math.sqrt((m ** 2).sum()) / c
    return {"buys": len(df), "matches": df.event_id.nunique(), "ROI": roi, "se": se, "t": roi / se if se else math.nan,
            "claimed": (df.edge * df.cost).sum() / c}


def table(df, by, order=None):
    rows = {k: pooled(g) for k, g in df.groupby(by, observed=True)}
    rows["all"] = pooled(df)
    t = pd.DataFrame(rows).T
    for c in ("ROI", "se", "claimed"):
        t[c] = t[c].map(lambda v: f"{v:+.1%}" if c != "se" else f"{v:.1%}")
    t["t"] = t["t"].map(lambda v: f"{v:.2f}")
    return t.to_string()


EDGE_BINS, EDGE_LAB = [0.01, 0.02, 0.03, 0.04 + 1e-9], ["1-2%", "2-3%", "3-4%"]
FAIR_BINS, FAIR_LAB = [0.35, 0.5, 0.65, 0.85, 1.0], ["35-50%", "50-65%", "65-85%", "85%+"]


def bot_sample(sig):
    s = sig[sig.filled & sig.result.isin(["yes", "no"])].copy()
    s["minute"] = (s.ts // 60).astype(int)
    s = s.sort_values("ts").drop_duplicates(["ticker", "minute"])
    s["cost"] = cost_pc(s.fill_ask)
    s["edge"] = s.fair / cost_pc(s.sig_ask) - 1
    s["pnl"] = (s.result == "yes").astype(float) - s.cost
    s["k"] = s.groupby("event_id").cumcount()
    return s


def every_ask_sample(db_path):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    a = pd.read_sql_query("SELECT a.ts, a.ticker, a.event_id, a.fair_prob, a.poly_spread, a.kalshi_ask, r.result "
                          "FROM lag_minute_asks a JOIN market_results r ON r.ticker = a.ticker "
                          "WHERE r.result IN ('yes', 'no')", con)
    a = a[(a.poly_spread <= BOT.max_spread + 1e-9) & (a.fair_prob >= BOT.min_side_fair) & (a.fair_prob <= 0.97)]
    a["cost"] = cost_pc(a.kalshi_ask)
    a["edge"] = a.fair_prob / a.cost - 1
    a["pnl"] = (a.result == "yes").astype(float) - a.cost
    return a


# ---------------------------------------------------------------- question 3: sizing rules
def match_returns(sig, rule, x=None, lam=None):
    """g per match = P&L / E_REF, each order sized with engine.size_order on the signal book then the fill book."""
    out = {}
    for ev, b in sig.groupby("event_id", sort=False):
        pos, taken = {}, {}
        mcost = pnl = 0.0
        done_first = False
        for r in b.itertuples(index=False):
            if not r.filled:
                continue
            sig_cost = r.sig_ask + engine.KALSHI_TAKER_FEE_RATE * r.sig_ask * (1 - r.sig_ask)
            claimed = r.fair / sig_cost - 1
            fair, kelly = r.fair, 0.25
            if rule in ("qk_cal", "hk_cal"):
                fair = min(sig_cost * (1 + lam * claimed), 0.99)
                kelly = 0.5 if rule == "hk_cal" else 0.25
            if rule.startswith(("qk", "hk")):
                room = min(ORDER_CAP, MATCH_CAP - mcost)
                existing = pos.get(r.ticker, 0.0)
            elif rule == "flat":
                room, kelly, existing = min(ORDER_CAP, x * E_REF - mcost), 1e9, 0.0
            elif rule == "first":
                if done_first:
                    break
                room, kelly, existing = x * E_REF, 1e9, 0.0
            if room < 0.01:
                continue
            prev = taken.get(r.ticker)
            used_sig = prev[1] if prev and abs(prev[0] - r.sig_ask) < 1e-9 else 0
            used_fill = prev[1] if prev and abs(prev[0] - r.fill_ask) < 1e-9 else 0
            min_edge = BOT.min_edge if rule.startswith(("qk", "hk")) else 0.0
            cfg = SizingConfig(kelly_multiplier=kelly, max_stake=room, min_edge=min_edge)
            if r.sig_size - used_sig < 1 or r.fill_size - used_fill < 1:
                continue
            o = engine.size_order(fair, [BookLevel(r.sig_ask, int(r.sig_size - used_sig))], E_REF, cfg, existing_cost=existing)
            if not o.should_trade:
                continue
            f = engine.size_order(fair, [BookLevel(r.fill_ask, int(r.fill_size - used_fill))], E_REF,
                                  replace(cfg, max_stake=o.total_cost), existing_cost=existing)
            if not f.should_trade:
                continue
            done_first = True
            taken[r.ticker] = (r.fill_ask, used_fill + f.contracts)
            pos[r.ticker] = pos.get(r.ticker, 0.0) + f.total_cost
            mcost += f.total_cost
            pnl += (f.contracts if r.result == "yes" else 0.0) - f.total_cost
        if mcost > 0:
            out[ev] = (mcost / E_REF, pnl / E_REF)
    return pd.DataFrame.from_dict(out, orient="index", columns=["stake", "g"])


def evaluate(g, starts, rng):
    g = g.join(starts).sort_values("st")
    g["day"] = pd.to_datetime(g.st, unit="s", utc=True).dt.floor("D")
    days = [d.g.to_numpy() for _, d in g.groupby("day")]
    path = np.cumsum(np.log1p(np.clip(g.g.to_numpy(), -0.999, None)))
    dd = 1 - np.exp(path - np.maximum.accumulate(np.concatenate([[0], path]))[1:]).min()
    growth, ddp = [], []
    for _ in range(DRAWS):
        s = np.concatenate([days[i] for i in rng.integers(0, len(days), len(days))])
        p = np.cumsum(np.log1p(np.clip(s, -0.999, None)))
        growth.append(p[-1] / len(s))
        ddp.append(1 - np.exp((p - np.maximum.accumulate(np.concatenate([[0], p]))[1:]).min()))
    st_, gg = g.stake.sum(), g.g.sum()
    roi = gg / st_ if st_ else math.nan
    se = math.sqrt(((g.g - roi * g.stake) ** 2).sum()) / st_ if st_ else math.nan
    return {"matches": len(g), "stake/match": g.stake.mean(), "ROI": roi, "t": roi / se if se else math.nan,
            "growth/match (bp)": 1e4 * np.median(growth), "end multiple": math.exp(path[-1]),
            "max DD": dd, "P(DD>20%)": float(np.mean(np.array(ddp) > DD_LIMIT)), "sd/match": g.g.std()}


def main(db_path, scratch):
    pd.set_option("display.width", 250)
    os.makedirs(scratch, exist_ok=True)
    sig = build_signals(db_path, os.path.join(scratch, "kalshi_signals.pkl"))
    n_unres = sig[~sig.result.isin(["yes", "no"])].event_id.nunique()
    sig = sig[sig.result.isin(["yes", "no"])]
    starts = sig[sig.filled].groupby("event_id").st.first()
    cut = starts.quantile(TRAIN_SHARE)
    train_ids = set(starts[starts <= cut].index)
    print(f"{len(sig):,} signals (10s cooldown) on {sig.event_id.nunique()} settled matches "
          f"({n_unres} matches with an unresolved / void market dropped); filled {sig.filled.mean():.0%}. "
          f"{len(starts)} matches with a fill: train {len(train_ids)} (to {pd.to_datetime(cut, unit='s'):%b %d %H:%M} UTC), "
          f"test {len(starts) - len(train_ids)}.")

    # Q1 calibration
    b = bot_sample(sig)
    b["eb"] = pd.cut(b.edge, EDGE_BINS, labels=EDGE_LAB, right=False)
    b["fb"] = pd.cut(b.fair, FAIR_BINS, labels=FAIR_LAB, right=False)
    a = every_ask_sample(db_path)
    a = a[a.event_id.isin(set(sig.event_id))]   # same matches window
    a["eb"] = pd.cut(a.edge, [-1, 0, 0.01, 0.02, 0.03, 0.04, 0.06, 1],
                     labels=["<0", "0-1%", "1-2%", "2-3%", "3-4%", "4-6%", "6%+"], right=False)
    a["fb"] = pd.cut(a.fair_prob, FAIR_BINS, labels=FAIR_LAB, right=False)
    print("\n== Q1 calibration: bot signals (1 contract, first filled signal per market-minute, fill ask, held)")
    print(table(b, "eb"))
    print(f"corr(claimed edge, return per $) = {np.corrcoef(b.edge, b.pnl / b.cost)[0, 1]:+.3f}")
    print("\nby Polymarket fair")
    print(table(b, "fb"))
    print("\n== Q1 calibration: every in-play ask (lag_minute_asks; spread <= 4c, fair >= 35%), at the logged ask")
    print(table(a, "eb"))
    ab = a[(a.edge >= 0.01) & (a.edge <= 0.04)]
    print(f"corr in the 1-4% band = {np.corrcoef(ab.edge, ab.pnl / ab.cost)[0, 1]:+.3f}")
    print("\nevery ask in the 1-4% band, by Polymarket fair")
    print(table(ab, "fb"))

    # Q2 first vs later
    b["order"] = np.select([b.k == 0, b.k < 5], ["first", "2nd-5th"], "6th+")
    print("\n== Q2 first signal of the match vs later (bot 1-contract sample)")
    print(table(b, "order"))
    for half, ids in (("train", train_ids), ("test", set(starts.index) - train_ids)):
        print(f"  {half}:")
        print(table(b[b.event_id.isin(ids)], "order"))

    # Q3 sizing
    tr = b[b.event_id.isin(train_ids)]
    lam = float((tr.pnl.sum() / tr.cost.sum()) / ((tr.edge * tr.cost).sum() / tr.cost.sum()))
    print(f"\n== Q3 sizing. calibration lambda (train) = {lam:.3f}")
    rules = [("qk_live", None), ("qk_cal", None), ("hk_cal", None)] + \
            [("flat", x) for x in (0.005, 0.01, 0.02)] + [("first", x) for x in (0.005, 0.01, 0.02)]
    rows = {}
    srt = sig.sort_values("ts", kind="stable")
    for half, ids in (("train", train_ids), ("test", set(starts.index) - train_ids)):
        d = srt[srt.event_id.isin(ids)]
        rng = np.random.default_rng(0)
        for rule, x in rules:
            name = rule + (f"_{x:.1%}" if x else "")
            g = match_returns(d, rule, x, lam if lam > 0 else 0.0)
            rows[(name, half)] = evaluate(g, starts.rename("st"), rng) if len(g) else {}
    t = pd.DataFrame(rows).T
    tr_t = t.xs("train", level=1)
    ok = tr_t[tr_t["P(DD>20%)"] <= DD_MAX_P]
    pick = ok["growth/match (bp)"].astype(float).idxmax() if len(ok) else None
    fmt = {"stake/match": "{:.2%}", "ROI": "{:+.1%}", "t": "{:.2f}", "growth/match (bp)": "{:.2f}",
           "end multiple": "{:.3f}", "max DD": "{:.1%}", "P(DD>20%)": "{:.0%}", "sd/match": "{:.2%}", "matches": "{:.0f}"}
    for half in ("train", "test"):
        print(f"\n-- {half}")
        h = t.xs(half, level=1).copy()
        for c, f in fmt.items():
            h[c] = h[c].map(lambda v: f.format(v))
        print(h.to_string())
    print(f"\nCHOSEN on train (highest median log growth with P(DD>20%) <= {DD_MAX_P:.0%}): {pick}")
    if pick:
        r, L = t.loc[(pick, "test")], t.loc[("qk_live", "test")]
        print(f"its test: growth {r['growth/match (bp)']:.2f} bp/match, ROI {r['ROI']:+.1%} (t {r['t']:.2f}), "
              f"max DD {r['max DD']:.1%}, P(DD>20%) {r['P(DD>20%)']:.0%}")
        change = (pick != "qk_live" and r["growth/match (bp)"] > L["growth/match (bp)"]
                  and r["P(DD>20%)"] <= L["P(DD>20%)"])
        print("RECOMMENDATION (fixed rule): " + (f"switch to {pick} (user's decision)" if change else
                                                "keep the live rule (qk_live)"))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else
         "/private/tmp/claude-501/-Users-nancyperez-tradingbot/90d02454-6c83-4e24-ac76-162b436c9be9/scratchpad")
