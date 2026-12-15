"""Research views for the web dashboard: the Polymarket US in-play paper account in depth, and the experiment registry.

Read-only, like webapi/data.py. Every headline number for the paper account comes from the frozen module itself
(pmus_paper.stats / halves / verdict), so this page can never disagree with the verdict of record. Everything else here
is descriptive: breakdowns and sensitivities are labelled as such, never as tests, and never change the frozen rule.

What the data can and can't say about execution (audited Dec 7 2026):
- A paper "fill" is the next poll (~1.5s later) still showing an ask no worse than the signal's (pmus_score.match_signals).
- Its size is the contracts shown by a separate /book read (pmus_sizes). That endpoint is CDN-cached, so the reading used
  is typically 10-30s old by its own transactTime; ~6% of trades had no reading and used the 3-contract fallback.
- The only observed fills are the real-money trader's IOC orders on the same signals. They are sized at 1% of equity
  (a few contracts), so they show whether the price was there, not whether the paper size was.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

import experiments
import pmus_logger
import pmus_paper
import pmus_score
from webapi.data import Paths, clean, connect, has_table, read

Z95 = 1.96
REAL_MATCH_S = 10.0         # a real order on the same match and team within this many seconds is "the same signal"
PRICE_BINS = [0.0, 0.35, 0.50, 0.65, 0.80, 1.0]
EDGE_BINS = [0.04, 0.05, 0.06, 0.08, 0.12, 0.20, math.inf]


# --------------------------------------------------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------------------------------------------------

def ratio_stats(d: pd.DataFrame, pnl: str = "pnl", cost: str = "cost") -> dict:
    """pmus_paper.stats (the frozen measure: pooled P&L / cost, SE clustered by match) plus what it implies:
    95% interval, design effect against treating every trade as independent, and the effective sample size."""
    s = pmus_paper.stats(d.assign(status="settled"), pnl, cost)
    out = {k: (float(v) if isinstance(v, (float, np.floating)) else v) for k, v in s.items()}
    if s["matches"] > 1 and s["se"] and not math.isnan(s["se"]):
        r = s["roi"]
        iid = math.sqrt(((d[pnl] - r * d[cost]) ** 2).sum()) / d[cost].sum()
        deff = (s["se"] / iid) ** 2 if iid > 0 else math.nan
        out.update(ci_lo=r - Z95 * s["se"], ci_hi=r + Z95 * s["se"], se_iid=iid, design_effect=deff,
                   effective_n=len(d) / deff if deff and deff > 0 else math.nan)
    else:
        out.update(ci_lo=math.nan, ci_hi=math.nan, se_iid=math.nan, design_effect=math.nan, effective_n=math.nan)
    return out


def buckets(d: pd.DataFrame, col: str, bins: list[float], fmt) -> list[dict]:
    """ROI by bucket of `col`, each with its own match-clustered SE. Descriptive: cells chosen by eye would be a test."""
    cut = pd.cut(d[col], bins=bins, right=False)
    rows = []
    for iv, g in d.groupby(cut, observed=True):
        s = ratio_stats(g)
        rows.append({"bucket": fmt(iv.left, iv.right), **{k: s[k] for k in ("matches", "trades", "cost", "pnl", "roi", "se", "t", "ci_lo", "ci_hi")}})
    return rows


def drawdown(pnl: pd.Series) -> tuple[pd.Series, float]:
    """Drawdown of cumulative P&L from its running peak (the peak starts at 0, the account's starting point)."""
    cum = pnl.cumsum()
    dd = cum - cum.cummax().clip(lower=0)
    return dd, float(dd.min()) if len(dd) else 0.0


# --------------------------------------------------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------------------------------------------------

def load_paper(path: str) -> dict:
    con = connect(path)
    try:
        if not has_table(con, "pmus_paper"):
            return {}
        out = {
            "trades": read(con, "SELECT p.*, m.game, m.side0, m.title FROM pmus_paper p JOIN pmus_matches m USING (cid)"),
            # MAIN_GAMES only, as PmusDB.signals() gives the frozen account (the minor games and darts are logged apart)
            "signals": read(con, "SELECT s.cid, s.side, s.ts, s.fair, s.ask, s.edge, s.filled, s.fill_ts, s.fill_ask, s.start_ts "
                                 f"FROM pmus_signals s JOIN pmus_matches m USING (cid) WHERE m.game IN ({', '.join('?' * len(pmus_logger.MAIN_GAMES))})",
                            tuple(pmus_logger.MAIN_GAMES))
            if has_table(con, "pmus_signals") else pd.DataFrame(),
            "sizes": read(con, "SELECT ts, cid, book_ts FROM pmus_sizes") if has_table(con, "pmus_sizes") else pd.DataFrame(),
            "live": read(con, "SELECT cid, us_side, ts, status, qty, fill_qty, fill_px, ask, latency_ms FROM pmus_orders "
                              "WHERE mode = 'live' AND status != 'blocked'") if has_table(con, "pmus_orders") else pd.DataFrame(),
        }
        r = con.execute("SELECT ts FROM pmus_quotes ORDER BY rowid LIMIT 1").fetchone() if has_table(con, "pmus_quotes") else None
        out["start"] = float(r[0]) if r else None          # the account starts with the logger's first row (Nov 25 2026)
        return out
    finally:
        con.close()


def book_age_of_reading(trades: pd.DataFrame, sizes: pd.DataFrame) -> pd.Series:
    """For each trade, how old the order book was (read time minus the book's own transactTime) in the reading the
    account used for its size: the same reading pmus_paper.size_at picks. NaN where no reading was used."""
    if sizes.empty:
        return pd.Series(np.nan, index=trades.index)
    book = pd.to_datetime(sizes["book_ts"], utc=True, errors="coerce", format="ISO8601")
    sizes = sizes.assign(bage=sizes["ts"] - (book - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1))
    usable = pmus_paper.usable_sizes(sizes)
    out = []
    for r in trades.itertuples():
        b = usable.get(r.cid)
        if b is None or pd.isna(r.size_age):
            out.append(np.nan)
            continue
        t = b["ts"].to_numpy(float)
        lo, hi = int(t.searchsorted(r.ts - pmus_paper.SIZE_BEFORE_S)), int(t.searchsorted(r.ts + pmus_paper.SIZE_AFTER_S, side="right"))
        out.append(float(b["bage"].iloc[lo + int(abs(t[lo:hi] - r.ts).argmin())]) if lo < hi else np.nan)
    return pd.Series(out, index=trades.index)


def match_real_orders(trades: pd.DataFrame, live: pd.DataFrame) -> pd.DataFrame:
    """The real-money order sent on the same match and team within REAL_MATCH_S of each paper fill (nearest), if any.
    Both act on the same frozen signal rule, so this is the only observed-fill evidence for the paper trades."""
    cols = ["real_status", "real_qty", "real_fill_qty", "real_fill_px", "real_dt", "real_latency_ms"]
    if live.empty or trades.empty:
        return pd.DataFrame(columns=cols, index=trades.index)
    us_side = np.where(trades["side"] == 0, trades["side0"], 1 - trades["side0"])
    by = {k: g for k, g in live.groupby(["cid", "us_side"])}
    rows = []
    for i, (cid, us, ts) in enumerate(zip(trades["cid"], us_side, trades["ts"])):
        g = by.get((cid, int(us)))
        x = None
        if g is not None:
            dt = (g["ts"] - ts).abs()
            if dt.min() <= REAL_MATCH_S:
                x = g.loc[dt.idxmin()]
        rows.append([None] * len(cols) if x is None else
                    [x["status"], x["qty"], x["fill_qty"], x["fill_px"], x["ts"] - ts, x["latency_ms"]])
    return pd.DataFrame(rows, columns=cols, index=trades.index)


# --------------------------------------------------------------------------------------------------------------------
# The page
# --------------------------------------------------------------------------------------------------------------------

def evidence_call(v: dict, s: dict) -> dict:
    """Plain statement of what the evidence supports. The frozen verdict decides; this only explains where it stands."""
    look_t = pmus_paper.T_EARLY
    if v["verdict"] == "PASS":
        return {"level": "pass", "text": f"PASSED its fixed rule at the {v['look']}-match look. Real money would still need the price rule and the user's decision."}
    if v["verdict"] == "FAIL":
        return {"level": "fail", "text": f"FAILED its fixed rule at the {v['look']}-match look."}
    if not s["matches"]:
        return {"level": "none", "text": "No settled matches yet."}
    lo, hi = s.get("ci_lo"), s.get("ci_hi")
    if lo is not None and not math.isnan(lo) and lo > 0:
        txt = f"Point estimate positive and the 95% interval excludes 0, but t {s['t']:.1f} is below the {look_t:.0f} the rule needs: not yet a pass."
    else:
        txt = (f"Not enough evidence for a positive conclusion: the 95% interval ({lo:+.1%} to {hi:+.1%}) includes 0 "
               f"and t is {s['t']:.2f}, against {look_t:.0f} needed at the next look.")
    return {"level": "insufficient", "text": txt}


def checkpoint(v: dict, t: pd.DataFrame, start: float | None, now: float) -> dict:
    """Next look from the frozen schedule, and a projection (labelled as such) from the recent settling rate."""
    n = v["matches"]
    nxt = next((x for x in pmus_paper.LOOKS if x > n), None)
    deadline = start + pmus_paper.MAX_DAYS * 86400 if start else None
    d = t[t["status"] == "settled"]
    done = d.groupby("cid")["result_ts"].max()
    recent = int((done >= now - 7 * 86400).sum())
    rate = recent / 7 if recent else None
    eta = now + (nxt - n) / rate * 86400 if nxt and rate else None
    s = v["stats"]
    # Rough: SE shrinks like 1/sqrt(matches) if the per-match spread stays the same.
    se_next = s["se"] * math.sqrt(n / nxt) if nxt and s["matches"] and s["se"] and not math.isnan(s["se"]) else None
    return {"looks": list(pmus_paper.LOOKS), "next_look": nxt, "matches_to_go": (nxt - n) if nxt else None,
            "days": v["days"], "max_days": pmus_paper.MAX_DAYS, "deadline_ts": deadline, "settled_per_day_7d": rate, "projected_ts": eta,
            "t_needed": pmus_paper.T_LAST if nxt == pmus_paper.LOOKS[-1] else pmus_paper.T_EARLY,
            "projected_se_at_next": se_next,
            "roi_needed_at_next": (pmus_paper.T_LAST if nxt == pmus_paper.LOOKS[-1] else pmus_paper.T_EARLY) * se_next if se_next else None}


def sensitivity(d: pd.DataFrame) -> list[dict]:
    """The same settled trades re-priced under stricter assumptions. No fill is added or invented; only costs change,
    or trades are dropped where the assumption can't be checked."""
    rows = []

    def add(name, note, x, pnl="pnl", cost="cost"):
        s = ratio_stats(x, pnl, cost)
        rows.append({"name": name, "note": note, **{k: s[k] for k in ("matches", "trades", "cost", "pnl", "roi", "se", "t", "ci_lo", "ci_hi")}})

    add("As recorded", "frozen rule: rebated fee, size from the book reading (or 3 contracts)", d)
    add("Full fee (no rebate)", "0.0695 x p(1-p) instead of 30% of it; the rebate ends Dec 31 2026", d, "pnl_full", "full_cost")
    for c in (1, 2):
        x = d.assign(c2=d["cost"] + c / 100 * d["contracts"])
        add(f"Paid {c}c worse", f"every fill {c}c a contract above the recorded price", x.assign(p2=x["payout"] - x["c2"]), "p2", "c2")
    one = d.assign(c1=d["cost"] / d["contracts"], p1=(d["payout"] - d["cost"]) / d["contracts"])
    add("1 contract a trade", "removes the depth assumption: each trade counts one contract at its recorded price", one, "p1", "c1")
    add("Measured size only", "drops the trades sized by the 3-contract fallback (no book reading)", d[d["size_seen"].notna()])
    if "book_age" in d:
        add("Fresh book only (<= 10s)", "drops trades whose size reading was over 10s old by the book's own timestamp", d[d["book_age"] <= 10])
    if "real_status" in d:
        add("Real order filled too", "only trades where the real-money trader's order on the same signal got a fill",
            d[d["real_status"] == "filled"])
    return rows


def paper_hold(paths: Paths, now: float) -> dict | None:
    if not paths.pmus:
        return None
    raw = load_paper(paths.pmus)
    if not raw:
        return None
    t = raw["trades"]
    reg = {e.id: e for e in experiments.load()}
    e = reg["pmus_paper_hold"]
    got = None
    try:
        got = experiments.fingerprint(e.rule.path, e.rule.scope, e.rule.algo, e.rule.start, e.rule.end)
    except (OSError, ValueError):
        pass
    start = raw["start"]
    v = pmus_paper.verdict(t, start, now) if start is not None else {"verdict": "collecting", "matches": 0, "days": 0, "look": None, "stats": pmus_paper.stats(t)}
    settled = t[t["status"] == "settled"].copy()
    s = ratio_stats(settled)
    a, b = pmus_paper.halves(t)

    # Signal -> paper trade: the paper trade's time is the signal's fill time.
    sig = raw["signals"]
    if len(sig):
        f = sig[sig["filled"] == 1][["cid", "side", "fill_ts", "ts", "ask", "fair", "edge"]].rename(
            columns={"ts": "signal_ts", "ask": "signal_ask", "fill_ts": "ts"})
        t = t.merge(f, on=["cid", "side", "ts"], how="left")
    t["book_age"] = book_age_of_reading(t, raw["sizes"])
    t = t.join(match_real_orders(t, raw["live"]))
    settled = t[t["status"] == "settled"].copy()

    # Cumulative settled P&L in result order, daily, with drawdown
    cs = settled.sort_values(["result_ts", "ts"], kind="stable")
    dd, max_dd = drawdown(cs["pnl"])
    cs = cs.assign(cum=cs["pnl"].cumsum(), dd=dd, day=pd.to_datetime(cs["result_ts"], unit="s", utc=True).dt.strftime("%Y-%m-%d"))
    daily = cs.groupby("day").agg(pnl=("pnl", "sum"), cost=("cost", "sum"), matches=("cid", "nunique"), cum=("cum", "last"), dd=("dd", "min")).reset_index()
    full = settled.sort_values(["result_ts", "ts"], kind="stable")["pnl_full"].cumsum()
    daily["cum_full"] = full.groupby(cs["day"].to_numpy()).last().reindex(daily["day"]).to_numpy()

    # Breakdowns (descriptive)
    settled["week"] = pd.to_datetime(settled["start_ts"], unit="s").dt.to_period("W-SUN").dt.start_time.dt.strftime("%Y-%m-%d")
    by_week = [{"bucket": f"week of {w}", **{k: x[k] for k in ("matches", "trades", "cost", "pnl", "roi", "se", "t", "ci_lo", "ci_hi")}}
               for w, g in settled.groupby("week") for x in [ratio_stats(g)]]
    by_game = [{"bucket": k, **{c: x[c] for c in ("matches", "trades", "cost", "pnl", "roi", "se", "t", "ci_lo", "ci_hi")}}
               for k, g in settled.groupby("game") for x in [ratio_stats(g)]]
    pct = lambda lo, hi: f"{lo * 100:.0f}-{hi * 100:.0f}c" if hi < 1 else f"{lo * 100:.0f}c+"
    epct = lambda lo, hi: f"{lo:.0%}-{hi:.0%}" if math.isfinite(hi) else f"{lo:.0%}+"

    # Execution
    fills = sig[sig["filled"] == 1] if len(sig) else pd.DataFrame()
    real = t[t["real_status"].notna()]
    rf = real[real["real_status"] == "filled"]
    execution = {
        "signals": len(sig), "signals_filled": int(sig["filled"].sum()) if len(sig) else 0,
        "persistence_rate": float(sig["filled"].mean()) if len(sig) else None,
        "fill_delay_s_median": float((fills["fill_ts"] - fills["ts"]).median()) if len(fills) else None,
        "fill_vs_signal_c": {"mean": float(((fills["fill_ask"] - fills["ask"]) * 100).mean()) if len(fills) else None,
                             "better": int((fills["fill_ask"] < fills["ask"] - 1e-9).sum()) if len(fills) else None,
                             "same": int((abs(fills["fill_ask"] - fills["ask"]) <= 1e-9).sum()) if len(fills) else None},
        "account_trades": len(t),
        # persisting signals the account didn't buy: its $50 match cap or cash bound, or the book showed 0 at that price
        "signals_not_taken": int(sig["filled"].sum() - len(t)) if len(sig) else None,
        "size_measured_share": float(t["size_seen"].notna().mean()) if len(t) else None,
        "size_fallback_trades": int(t["size_seen"].isna().sum()),
        "size_cap_binding_share": float((t["size_seen"] >= pmus_paper.MAX_CONTRACTS).mean()) if len(t) else None,
        "contracts_median": float(t["contracts"].median()) if len(t) else None,
        "size_seen_quartiles": [float(x) for x in t["size_seen"].quantile([0.25, 0.5, 0.75])] if t["size_seen"].notna().any() else None,
        "size_reading_gap_s_median": float(t["size_age"].median()) if t["size_age"].notna().any() else None,
        "book_age_s": {"median": float(t["book_age"].median()), "p90": float(t["book_age"].quantile(0.9)),
                       "over_10s_share": float((t["book_age"] > 10).mean() / t["book_age"].notna().mean())} if t["book_age"].notna().any() else None,
        "fees": {"rebated_paid": float(settled["fee"].sum()), "full_would_be": float((settled["full_cost"] - settled["contracts"] * settled["price"]).sum()),
                 "pnl": float(settled["pnl"].sum()), "pnl_full": float(settled["pnl_full"].sum())},
        "real": {
            "paper_trades_with_real_order": len(real), "real_filled": len(rf),
            "real_fill_rate": len(rf) / len(real) if len(real) else None,
            "real_contract_fill_fraction": float(real["real_fill_qty"].fillna(0).sum() / real["real_qty"].sum()) if len(real) and real["real_qty"].sum() > 0 else None,
            "real_qty_mean": float(real["real_qty"].mean()) if len(real) else None,
            "real_filled_qty_mean": float(rf["real_fill_qty"].mean()) if len(rf) else None,
            "paper_contracts_mean_same_trades": float(real["contracts"].mean()) if len(real) else None,
            "real_px_minus_paper_c": float(((rf["real_fill_px"] - rf["price"]) * 100).mean()) if len(rf) else None,
            "real_dt_s_median": float(real["real_dt"].median()) if len(real) else None,
            "window_s": REAL_MATCH_S,
        },
        "sensitivity": sensitivity(settled),
    }

    # Out-of-sample context: the rule was fixed before any data; the history it came from is a different evidence level.
    context = [{"id": i, "title": reg[i].title, "evidence": reg[i].evidence, "status": reg[i].status, "summary": reg[i].summary}
               for i in ("pmus_backtest", "pmus_cut_backtest", "pmus_price_rule", "pmus_trader_real", "pmus_trader_shadow") if i in reg]
    exps = list(reg.values())
    tried = sum(x.variants for x in exps if x.variants)
    open_ = t[t["status"] == "open"]
    return {
        "id": e.id, "title": e.title, "evidence": e.evidence, "status": e.status, "registry_summary": e.summary,
        "rule": {"text": pmus_paper.__doc__.strip(), "path": e.rule.path, "fingerprint": e.rule.value, "since": e.rule.since,
                 "fingerprint_now": got, "verified": got == e.rule.value if got else None, "fixed": e.fixed,
                 "constants": {"bankroll": pmus_paper.BANKROLL, "match_cap": pmus_paper.MATCH_CAP, "max_contracts": pmus_paper.MAX_CONTRACTS,
                               "fallback_contracts": pmus_paper.FALLBACK, "min_edge": pmus_score.MIN_EDGE, "min_side_fair": pmus_score.MIN_FAIR,
                               "max_global_spread": pmus_score.MAX_G_SPREAD, "max_us_spread": pmus_score.MAX_US_SPREAD,
                               "fill_window_s": [pmus_score.ARRIVE_S, pmus_score.ARRIVE_MAX_S], "cooldown_s": pmus_score.COOLDOWN_S,
                               "fee_rebated": pmus_score.FEE, "fee_full": pmus_score.FULL_FEE}},
        "start_ts": start, "verdict": {"state": v["verdict"], "look": v["look"], "matches": v["matches"]},
        "checkpoint": checkpoint(v, t, start, now),
        "evidence_call": evidence_call(v, s),
        "settled": {**s, "positions": int(settled.groupby(["cid", "side"]).ngroups), "half_first": a, "half_second": b,
                    "max_drawdown": max_dd, "peak": float(cs["cum"].max()) if len(cs) else 0.0},
        "open": {"trades": len(open_), "matches": int(open_["cid"].nunique()), "cost": float(open_["cost"].sum())},
        "daily": daily.to_dict("records"),
        "breakdowns": {
            "price": buckets(settled, "price", PRICE_BINS, pct),
            "edge": buckets(settled.dropna(subset=["edge"]), "edge", EDGE_BINS, epct),
            "game": by_game, "week": by_week,
            "edge_unmatched": int(settled["edge"].isna().sum()),
            "cells": len(PRICE_BINS) - 1 + len(EDGE_BINS) - 1 + len(by_game) + len(by_week),
        },
        "execution": execution,
        "context": context,
        "multiple_testing": {"variants_recorded": tried, "experiments": len(exps), "bonferroni_t": experiments.bonferroni_t(tried),
                             "this_experiment_variants": e.variants},
        "unavailable": [
            "Order-book depth at the signal moment: only the separate /book reading, which is CDN-cached (age shown above).",
            "Whether the paper size (median ~7 contracts) would have filled: real orders on the same signals ask ~3 contracts.",
            "Queue position and other takers on the same ask: not observable in these logs.",
            "Fee rebates per trade: rebates arrive weekly for the whole account, not per position.",
        ],
    }


# --------------------------------------------------------------------------------------------------------------------
# Experiment comparison
# --------------------------------------------------------------------------------------------------------------------

def fingerprint_state(e) -> str | None:
    """verified / mismatch / file_missing / None (no fingerprinted rule). research/ isn't deployed to the server, so those
    show file_missing there; tests/test_experiments.py verifies every one on the laptop."""
    if not e.rule:
        return None
    try:
        got = experiments.fingerprint(e.rule.path, e.rule.scope, e.rule.algo, e.rule.start, e.rule.end)
    except OSError:
        return "file_missing"
    except ValueError:
        return "unreadable"
    return "verified" if got == e.rule.value else "mismatch"


WHY = {"pass": "met its fixed pass rule", "fail": "met its fixed fail rule", "not_supported": "the study's answer was no",
       "collecting": "running; no verdict yet", "lead": "promising, never tested on fresh data",
       "pass_not_replicated": "passed on history, failed forward", "retracted": "withdrawn as an artifact",
       "void": "the verdict itself was invalid", "stopped": "stopped by its stops or a decision",
       "descriptive": "a measurement, no trade verdict", "unrecorded": "a verdict was due but isn't written down"}


def experiments_table(paths: Paths, now: float, live_books: dict | None = None) -> dict:
    exps = experiments.load()
    rows = []
    for e in exps:
        rows.append({"id": e.id, "title": e.title, "evidence": e.evidence, "status": e.status, "why": WHY.get(e.status),
                     "summary": e.summary, "markets": e.markets, "fixed": e.fixed, "verdict_date": e.verdict_date,
                     "variants": e.variants, "live": e.live, "fingerprint": e.rule.value if e.rule else None,
                     "fingerprint_since": e.rule.since if e.rule else None, "fingerprint_state": fingerprint_state(e),
                     "changes": len(e.changes), "notes": e.notes or None, "live_sample": (live_books or {}).get(e.id)})
    tried = sum(e.variants for e in exps if e.variants)
    return {"rows": rows, "evidence_levels": list(experiments.EVIDENCE),
            "multiple_testing": {"variants_recorded": tried, "experiments_with_count": sum(1 for e in exps if e.variants),
                                 "experiments": len(exps), "expected_false_positives_5pct": 0.05 * tried,
                                 "bonferroni_t": experiments.bonferroni_t(tried)}}


def live_samples(paths: Paths, now: float) -> dict:
    """Current sample sizes for registry entries whose book the dashboard reads (computed, not from the summary text)."""
    from webapi import data
    d = data.load(paths, now)
    led = data.ledgers(d)
    out = {}
    for key, reg_id in (("pmus_real", "pmus_trader_real"), ("pmus_shadow", "pmus_trader_shadow"),
                        ("pmus_paper_hold", "pmus_paper_hold"), ("pmus_prematch_paper", "pmus_prematch_paper"),
                        ("kalshi_lag_real", "kalshi_lag_real")):
        if key in led:
            m = data.book_metrics(led[key], 0.0, now + 1)
            out[reg_id] = {"matches": m["matches"], "positions": m["positions"], "pnl": m["pnl"], "roi": m["roi"], "roi_se": m["roi_se"],
                           "open_matches": m["open_matches"]}
    return out


def research_experiments(paths: Paths, now: float) -> dict:
    return clean(experiments_table(paths, now, live_samples(paths, now)))


def research_paper_hold(paths: Paths, now: float) -> dict | None:
    return clean(paper_hold(paths, now))


# --------------------------------------------------------------------------------------------------------------------
# Maker tests (mm_sim / mmk_sim): the frozen sims' stored fills, read only; every statistic comes from their own code.
# --------------------------------------------------------------------------------------------------------------------

MAKER_COLS = ["cid", "slug", "grp", "k", "lat", "team", "ts", "price", "contracts", "cost", "pnl", "mark10", "mark60", "mark300",
              "start_ts"]


def _stat(s: dict) -> dict:
    return {k: s.get(k) for k in ("matches", "trades", "cost", "pnl", "roi", "se", "t")}


def fills_sql(table: str, has_slug: bool) -> str:
    """Stored fills summed in SQLite to one row per (match, slug, group, K, LAT, team, which markouts exist), with `n` =
    the fills behind it. Loading every fill took the web service past its 400 MB cap once mk_fills2 reached 333k rows
    (Dec 10 2026). Every statistic the frozen code computes (pmus_paper.stats, mm_sim.cell_stats / verdict) groups by
    match and sums cost and P&L, or drops rows with a missing markout, so it gives the same numbers on these rows; only
    row counts change, and `n` restores them (`_trades`). mm_sim.verdict's $/day spans the first to the last fill time,
    so each group also gets a zero row (n 0, $0, no markouts) at its last fill time; rows carry the first."""
    sg = "slug, grp" if has_slug else "NULL AS slug, NULL AS grp"
    gb = f"cid, {'slug, grp, ' if has_slug else ''}ROUND(k, 4), ROUND(lat, 4), team"
    head = f"SELECT cid, {sg}, ROUND(k, 4) AS k, ROUND(lat, 4) AS lat, team, MIN(start_ts) AS start_ts, "
    return (head + "MIN(ts) AS ts, COUNT(*) AS n, SUM(contracts) AS contracts, SUM(cost) AS cost, SUM(pnl) AS pnl, "
            "SUM(mark10) AS mark10, SUM(mark60) AS mark60, SUM(mark300) AS mark300 "
            f"FROM {table} GROUP BY {gb}, mark10 IS NULL, mark60 IS NULL, mark300 IS NULL "
            "UNION ALL " + head + "MAX(ts) AS ts, 0 AS n, 0 AS contracts, 0.0 AS cost, 0.0 AS pnl, "
            f"NULL AS mark10, NULL AS mark60, NULL AS mark300 FROM {table} GROUP BY {gb}")


def _trades(s: dict, d: pd.DataFrame) -> dict:
    """A stats dict computed on summed rows, with `trades` put back to the number of fills."""
    return {**_stat(s), "trades": int(d["n"].sum()) if "n" in d else s.get("trades")}


def _cells(f: pd.DataFrame, k_grid, lat_grid) -> dict:
    f = f.assign(status="settled")
    return {(k, lat): f[(f["k"].round(4) == k) & (f["lat"].round(4) == lat)].reset_index(drop=True) for k in k_grid for lat in lat_grid}


def _grid(cells: dict) -> list[dict]:
    import mm_sim
    out = []
    for (k, lat), d in cells.items():
        s = mm_sim.cell_stats(d)
        marks = {f"mark{h}": _trades(s[f"mark{h}"], d.dropna(subset=[f"mark{h}"])) if f"mark{h}" in s else None for h in mm_sim.HORIZONS}
        out.append({"k": k, "lat": lat, "matches": s["matches"], "fills": int(d["n"].sum()) if "n" in d else s["fills"],
                    "contracts": s.get("contracts", 0), "held": _trades(s["held"], d), **marks})
    return out


def _decision(cells: dict, start: float, now: float, mod) -> dict:
    """The frozen verdict at `now`, and (before the first look) the same procedure run as if the first look were today:
    a preview, never a verdict. 'If the effect stayed the same' t at the last look scales with sqrt(days)."""
    import mm_sim

    def pack(v: dict) -> dict:
        o = {k: v.get(k) for k in ("verdict", "look", "matches", "days", "k", "train_mark300_t", "per_day", "note")}
        for key in ("test_held", "test_mark300"):      # trades: not shown, and on summed rows not a fill count
            o[key] = {**_stat(v[key]), "trades": None} if key in v else None
        return o
    v = pack(mm_sim.verdict(cells, start, now))
    days = (now - start) / 86400
    first = mod.LOOK_DAYS[0]
    preview = None
    if v["k"] is None and days < first:
        preview = pack(mm_sim.verdict(cells, start, start + first * 86400 + 1))
        preview["days"] = days
    src = preview or v
    proj = None
    if src.get("k") is not None and days > 0:
        f = math.sqrt(mod.LOOK_DAYS[-1] / max(days, 1e-9))
        proj = {"held_t": (src["test_held"] or {}).get("t"), "mark_t": (src["test_mark300"] or {}).get("t")}
        proj = {k: (x * f if x is not None and x == x else None) for k, x in proj.items()}
    nxt = next((L for L in mod.LOOK_DAYS if L > days), None)
    return {"verdict": v, "preview": preview, "at_last_look_if_same": proj, "days": days,
            "next_look_day": nxt, "next_look_ts": start + nxt * 86400 if nxt else None,
            "bars": {"t_held": mod.T_HELD, "t_mark": mod.T_MARK, "min_per_day": mod.MIN_PER_DAY, "looks": list(mod.LOOK_DAYS),
                     "min_first_look": mod.MIN_FIRST_LOOK, "min_train": mod.MIN_TRAIN, "primary_lat": mod.PRIMARY_LAT}}


def round_trips(d: pd.DataFrame) -> dict:
    """mmk_sim.round_trips, vectorised (same arithmetic; tests check they agree): per market min(long, short) contracts
    are matched pairs paying exactly $1, valued at each side's average price."""
    if d.empty:
        return {"contracts": 0, "matched_share": math.nan, "matched_pnl": 0.0, "leftover_pnl": 0.0}
    g = d.groupby(["slug", "team"])[["contracts", "cost"]].sum().unstack("team").fillna(0.0)
    n = {j: g[("contracts", j)] if ("contracts", j) in g else 0.0 * g.iloc[:, 0] for j in (0, 1)}
    c = {j: g[("cost", j)] if ("cost", j) in g else 0.0 * g.iloc[:, 0] for j in (0, 1)}
    pairs = np.minimum(n[0], n[1])
    avg = {j: (c[j] / n[j].where(n[j] > 0)).fillna(0.0) for j in (0, 1)}
    total = float(d["contracts"].sum())
    pnl_m = float((pairs * (1 - avg[0] - avg[1])).sum())
    return {"contracts": total, "matched_share": 2 * float(pairs.sum()) / total if total else math.nan, "matched_pnl": pnl_m,
            "leftover_pnl": float(d["pnl"].sum()) - pnl_m}


def _start(con) -> float | None:
    return con.execute("SELECT MIN(ts) FROM mm_conn").fetchone()[0] if has_table(con, "mm_conn") else None


def maker_global(path: str | None, now: float) -> dict | None:
    import mm_sim
    if not path:
        return None
    con = connect(path)
    try:
        start = _start(con)
        if start is None:
            return None
        f = read(con, fills_sql("mm_fills", has_slug=False)) if has_table(con, "mm_fills") else pd.DataFrame(columns=mm_sim.FILL_COLS)
        scored = con.execute("SELECT COUNT(*) FROM mm_scored").fetchone()[0] if has_table(con, "mm_scored") else 0
        pend = read(con, "SELECT * FROM mm_pending WHERE ROUND(lat, 4) = ?", (mm_sim.PRIMARY_LAT,)) if has_table(con, "mm_pending") else pd.DataFrame()
    finally:
        con.close()
    cells = _cells(f, mm_sim.K_GRID, mm_sim.LAT_GRID)
    pending = [{"k": r.k, "matches": r.matches, "fills": r.fills, "contracts": r.contracts, "cost": r.cost,
                "mark60_roi": (r.mark60 / r.mark60_cost) if r.mark60_cost else None, "ts": r.ts} for r in pend.itertuples()]
    return {"id": "pmus_maker_subsecond", "variant": "one-sided", "anchor": "global Polymarket mid", "unit": "matches",
            "start_ts": start, "scored": scored, "grid": _grid(cells), **_decision(cells, start, now, mm_sim),
            "pending": pending, "lat_grid": list(mm_sim.LAT_GRID), "k_grid": list(mm_sim.K_GRID)}


def maker_kalshi(path: str | None, now: float) -> list[dict]:
    import mmk_sim
    if not path:
        return []
    con = connect(path)
    try:
        start = _start(con)
        if start is None:
            return []
        f1 = read(con, fills_sql("mk_fills", has_slug=True)) if has_table(con, "mk_fills") else pd.DataFrame(columns=MAKER_COLS)
        f2 = read(con, fills_sql("mk_fills2", has_slug=True)) if has_table(con, "mk_fills2") else pd.DataFrame(columns=MAKER_COLS)
        scored = con.execute("SELECT COUNT(*) FROM mk_scored").fetchone()[0] if has_table(con, "mk_scored") else 0
    finally:
        con.close()
    ctl = lambda f: f["grp"].isin(mmk_sim.CONTROL)
    lead1, lead2 = f1[~ctl(f1)], f2[~ctl(f2)]
    c1, c2 = _cells(lead1, mmk_sim.K_GRID, mmk_sim.LAT_GRID), _cells(lead2, mmk_sim.K_GRID, mmk_sim.LAT_GRID)
    prim = f1[f1["lat"].round(4) == mmk_sim.PRIMARY_LAT]
    groups = []
    for g, x in prim.groupby("grp"):
        groups.append({"grp": g, "events": x["cid"].nunique(), "control": g in mmk_sim.CONTROL,
                       "by_k": {f"{k:.2f}": _trades(pmus_paper.stats(y.assign(status="settled")), y) for k, y in x.groupby("k")}})
    rts = []
    for k in mmk_sim.K_GRID:
        rt = round_trips(c2[(k, mmk_sim.PRIMARY_LAT)])
        rts.append({"k": k, **rt})
    common = {"anchor": "Kalshi mid", "unit": "events", "start_ts": start, "scored": scored,
              "lat_grid": list(mmk_sim.LAT_GRID), "k_grid": list(mmk_sim.K_GRID)}
    return [
        {"id": "pmus_maker_kalshi_anchor", "variant": "one-sided", **common, "grid": _grid(c1), **_decision(c1, start, now, mmk_sim),
         "control_grid": _grid(_cells(f1[ctl(f1)], mmk_sim.K_GRID, mmk_sim.LAT_GRID)), "groups": groups},
        {"id": "pmus_maker_kalshi_anchor", "variant": "two-sided", **common, "grid": _grid(c2), **_decision(c2, start, now, mmk_sim),
         "round_trips": rts},
    ]


def research_maker(paths: Paths, now: float) -> dict:
    reg = {e.id: e for e in experiments.load()}
    tests = [t for t in [maker_global(paths.mm, now)] if t] + maker_kalshi(paths.mmk, now)
    for t in tests:
        e = reg.get(t["id"])
        t.update(title=e.title if e else t["id"], status=e.status if e else None, summary=e.summary if e else None,
                 fingerprint=e.rule.value if e and e.rule else None, fingerprint_state=fingerprint_state(e) if e else None)
    return clean({"generated_ts": now, "tests": tests})
