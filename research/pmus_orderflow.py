"""Who trades on Polymarket US when its price is behind global? Order-flow study, descriptive, read-only.

    python research/pmus_orderflow.py MM_DB PMUS_DB        # snapshots of the server's mm.db and pmus.db (live tables)

Questions and measures FIXED Dec 6 2026 before this script ran on any data. Descriptive: no pass rule, no trading
decision follows from it automatically (any change to the live trader is the user's call).

Data: mm.db's sub-second log (receive time on the server for global best prices, the US top-5 book and every US trade
with its taker side), esports matches linked in mm_links, only while both feeds were connected (mm_conn). Live intervals
(first to last `live = 1` poll), results and our own live orders from pmus.db. All times are receive times.

Units:
- Taker order = US trades with the same slug, exchange time and taker side (one aggressor execution, possibly sweeping
  levels). Taker BUY on the long book buys the long team at price p; taker SELL buys the short team at 1 - p (whether
  the intent says buy short or sell long: the economic exposure is the same). Its team j, contracts, VWAP price.
- Fair = that team's global mid at the trade (its own token, spread <= 4c, mid 5-95%, last change at or before).
  Edge = fair / cost_of(VWAP) - 1 with the rebated fee (pmus_score.cost_of). Bands: GAP (edge >= 4% and fair >= 35%:
  the frozen trader rule's price condition), SMALL (0 to 4%, or >= 4% on a side under 35%), PAID UP (edge < 0), NO FAIR.
- Gap episode = an interval in which the frozen gap condition holds for a team (research/pmus_latency.View.gap: match
  live, feeds up, fair >= 35%, US spread <= 6c, ask 5-95c, edge >= 4%). Start, end, and what changed at the start
  (global update vs US book update) and at the end.

Q1  Reaction time. For GAP taker orders inside an episode (start <= trade ts <= end + 0.5s, for the book message that
    the trade removed arriving first), time since the episode start. Share of GAP orders and contracts in bins
    < 0.1 / 0.1-0.25 / 0.25-0.5 / 0.5-1 / 1-2 / 2-5 / 5-15 / > 15s. "Bots" = under 0.5s (no human reacts that fast
    to a change on another venue), "slow" = over 5s. GAP orders outside any logged episode are counted separately.
Q2  How gaps end. Each episode's end is classified: TAKEN (a taker buy of that team in [end - 0.5s, end + 0.5s]),
    US REQUOTE (the US book changed without such a trade), GLOBAL (global moved), OTHER (match left live, feed
    dropped). Shares by count, and for episodes lasting >= 1.5s (ones a 1.5s poll could see), and the share of
    episodes that got any taker buy of that team before ending. Plus what started them (global vs US).
Q3  Who is informed. Per band: taker orders, contracts, $ (contracts x VWAP), median contracts, intent mix, and
    markouts: team's global mid at t + 1 / 10 / 60 / 300s (last valid within 30s, else the result if the match ended)
    minus VWAP, in cents a contract, contract-weighted, SEs clustered by match; held ROI with the rebated fee on
    settled matches (pooled $, clustered). GAP orders also by reaction bin (fast vs slow takers). The maker on the
    other side of each trade earns minus the taker's markout (no maker fee).
Q4  Crowding. Our own live fills (pmus_orders, mode live, fill_qty > 0) are matched to US trades on that slug and team
    within [order ts, ts + 3s] at our fill price; their share of GAP contracts over the span both logs cover. For each
    of our live orders that falls in or within 10s after an episode of its team: whether someone else took that team
    at a GAP price between the episode start and our order, and our order's reaction time vs the takers'.

Caveats written before running: no account ids, so "bot vs human" is inferred from reaction time only; receive times
carry each feed's ~45ms delay; the book keeps 5 levels; a taker could be reacting to something other than global (e.g.
the stream); episode starts are only as fine as the two feeds' updates.
"""

from __future__ import annotations

import argparse
import bisect
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mm_sim  # noqa: E402
import pmus_score as S  # noqa: E402
from pmus_latency import View, clustered, live_intervals, ratio  # noqa: E402

BINS = (0, 0.1, 0.25, 0.5, 1, 2, 5, 15, math.inf)
HORIZONS = (1, 10, 60, 300)
END_SLACK, OURS_WINDOW, LATE_S = 0.5, 3.0, 10.0
EPS = 1e-9


def taker_orders(m: mm_sim.Match, trades: pd.DataFrame) -> pd.DataFrame:
    """One row per aggressor execution: ts, team, contracts, vwap, intent."""
    if trades.empty:
        return pd.DataFrame()
    t = trades.copy()
    t["key"] = t["ex_ts"].fillna(t["ts"]).round(6).astype(str) + t["taker_side"].fillna("")
    long_team = 0 if m.side0 == 0 else 1
    rows = []
    for _, g in t.groupby("key", sort=False):
        side = g["taker_side"].iloc[0]
        if side not in ("ORDER_SIDE_BUY", "ORDER_SIDE_SELL"):
            continue
        buy_long = side == "ORDER_SIDE_BUY"
        px = g["price"] if buy_long else 1 - g["price"]
        q = g["qty"].fillna(0)
        if q.sum() <= 0:
            continue
        rows.append({"ts": g["ts"].min(), "team": long_team if buy_long else 1 - long_team, "n": float(q.sum()),
                     "vwap": float((px * q).sum() / q.sum()), "worst": float(px.max()),
                     "intent": str(g["taker_intent"].iloc[0]).replace("ORDER_INTENT_", ""), "ids": list(g["id"])})
    return pd.DataFrame(rows)


def episodes(v: View) -> list[dict]:
    """Gap episodes of one team with what started and ended each one."""
    g_set, u_set = set(v.t.g_ts), set(v.t.us_ts)
    times = sorted(g_set | u_set | {v.live[0], v.live[1]})
    times = [t for t in times if v.live[0] <= t <= v.live[1]]
    out, cur = [], None
    for t in times:
        on = v.gap(t) is not None
        if on and cur is None:
            cur = {"start": t, "trig": "global" if t in g_set else "us" if t in u_set else "other"}
        elif not on and cur is not None:
            live_end = t >= v.live[1] or not mm_sim.is_up(v.m.up, t)
            cur.update(end=t, by=("other" if live_end else "global" if (t in g_set and t not in u_set) else "us"))
            out.append(cur)
            cur = None
    if cur is not None:
        cur.update(end=v.live[1], by="other")
        out.append(cur)
    return out


def value_later(v: View, t: float, payout: float | None, last_ts: float) -> float | None:
    x = v.value_at(t)
    if x is None and payout is not None and last_ts < t:
        return payout
    return x


def load_trades(mm_db: str, slug: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{mm_db}?mode=ro", uri=True)
    try:
        return pd.read_sql_query("SELECT id, ts, ex_ts, price, qty, taker_side, taker_intent FROM mm_us_trades WHERE slug = ? "
                                 "ORDER BY ts", con, params=(slug,))
    finally:
        con.close()


def our_orders(pmus_db: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True)
    try:
        return pd.read_sql_query("SELECT ts, cid, slug, side, qty, fill_qty, fill_px, status FROM pmus_orders WHERE mode = 'live' "
                                 "AND status IN ('filled', 'unfilled', 'pending', 'error', 'rejected', 'cancelled', 'accepted')", con)
    finally:
        con.close()


def rbin(x: float) -> str:
    for a, b in zip(BINS, BINS[1:]):
        if a <= x < b:
            return f"{a:g}-{b:g}s" if b != math.inf else f">{a:g}s"
    return "?"


def run(mm_db: str, pmus_db: str) -> str:
    live = live_intervals(pmus_db)
    con = sqlite3.connect(f"file:{mm_db}?mode=ro", uri=True)
    cids = [c for (c,) in con.execute("SELECT cid FROM mm_links") if c in live]
    con.close()
    ours = our_orders(pmus_db)
    T, E, O = [], [], []
    for cid in cids:
        ms = mm_sim.load(mm_db, pmus_db, settled_only=False, cids={cid})
        if not ms:
            continue
        m = ms[0]
        slug = sqlite3.connect(f"file:{mm_db}?mode=ro", uri=True).execute("SELECT slug FROM mm_links WHERE cid = ?", (cid,)).fetchone()[0]
        trades = load_trades(mm_db, slug)
        orders = taker_orders(m, trades)
        views = [View(m, j, live[cid]) for j in (0, 1)]
        eps = {j: episodes(views[j]) for j in (0, 1)}
        last_ts = max([x for v in views for x in (v.t.g_ts[-1:] + v.t.us_ts[-1:])] or [0])
        mine = ours[ours["cid"] == cid]
        mine_ids: set[str] = set()
        for r in mine[mine["fill_qty"].fillna(0) > 0].itertuples():
            px = r.fill_px
            if not orders.empty and px is not None:
                cand = orders[(orders["team"] == r.side) & (orders["ts"] >= r.ts) & (orders["ts"] <= r.ts + OURS_WINDOW)]
                if len(cand):
                    cand = cand.iloc[(cand["vwap"] - px).abs().argsort()[:1]]
                    mine_ids.update(cand["ids"].iloc[0])
        for j in (0, 1):
            for e in eps[j]:
                E.append(dict(e, cid=cid, team=j, dur=e["end"] - e["start"]))
        if not orders.empty:
            for r in orders.itertuples():
                v = views[r.team]
                if not (live[cid][0] <= r.ts <= live[cid][1]) or not mm_sim.is_up(m.up, r.ts):
                    continue
                fair = v.t.fair(r.ts)
                pay = None if m.result is None else (0.5 if m.result == -1 else float(m.result == r.team))
                row = {"cid": cid, "team": r.team, "ts": r.ts, "n": r.n, "vwap": r.vwap, "intent": r.intent, "fair": fair,
                       "ours": bool(set(r.ids) & mine_ids), "settled": pay is not None}
                if fair is None:
                    row["band"] = "no fair"
                else:
                    edge = fair / S.cost_of(r.vwap) - 1
                    row["edge"] = edge
                    row["band"] = ("GAP" if edge >= S.MIN_EDGE and fair >= S.MIN_FAIR else "SMALL" if edge >= 0 else "PAID UP")
                for h in HORIZONS:
                    x = value_later(v, r.ts + h, pay, last_ts)
                    row[f"m{h}"] = math.nan if x is None else (x - r.vwap) * 100
                row["held"] = math.nan if pay is None else pay / S.cost_of(r.vwap) - 1
                ep = [e for e in eps[r.team] if e["start"] <= r.ts <= e["end"] + END_SLACK]
                row["react"] = r.ts - ep[-1]["start"] if ep else math.nan
                T.append(row)
        # our orders vs the episodes
        for r in mine.itertuples():
            ep = [e for e in eps.get(int(r.side), []) if e["start"] <= r.ts <= e["end"] + LATE_S]
            if not ep:
                continue
            e = ep[-1]
            taken = [t for t in T if t["cid"] == cid and t["team"] == r.side and t.get("band") == "GAP" and not t["ours"]
                     and e["start"] <= t["ts"] < r.ts]
            O.append({"cid": cid, "react": r.ts - e["start"], "beaten": bool(taken),
                      "first_other": (min(t["ts"] for t in taken) - e["start"]) if taken else math.nan,
                      "filled": (r.fill_qty or 0) > 0, "fill_frac": (r.fill_qty or 0) / r.qty if r.qty else math.nan})
    return report(pd.DataFrame(T), pd.DataFrame(E), pd.DataFrame(O))


def report(T: pd.DataFrame, E: pd.DataFrame, O: pd.DataFrame) -> str:
    out = []
    if T.empty:
        return "no taker orders"
    span = (T["ts"].max() - T["ts"].min()) / 86400
    out.append(f"{len(T):,} US taker orders in play on {T['cid'].nunique()} matches over {span:.2f} days; "
               f"{len(E):,} gap episodes on {E['cid'].nunique() if len(E) else 0} matches")
    T["usd"] = T["n"] * T["vwap"]
    g = T["cid"].to_numpy()

    out.append("\nQ3  taker flow by band (markouts: global mid later minus price paid, cents a contract; maker earns the negative)")
    out.append(f"{'band':8} {'orders':>7} {'contr':>9} {'$':>9} {'med n':>6} {'buy-intent':>10} "
               + " ".join(f"{'+' + str(h) + 's':>12}" for h in HORIZONS) + f" {'held ROI':>16}")
    for band in ("GAP", "SMALL", "PAID UP", "no fair"):
        d = T[T["band"] == band]
        if d.empty:
            continue
        gd = d["cid"].to_numpy()
        buy = d["intent"].str.startswith("BUY").mean()
        cells = []
        for h in HORIZONS:
            mm, se, _ = ratio((d[f"m{h}"] * d["n"]).to_numpy(float), d["n"].to_numpy(float), gd)
            cells.append(f"{mm:+5.2f}±{se:4.2f}")
        s = d[d["settled"]]
        hr = ratio((s["held"] * s["usd"]).to_numpy(float), s["usd"].to_numpy(float), s["cid"].to_numpy())
        out.append(f"{band:8} {len(d):7,} {d['n'].sum():9,.0f} {d['usd'].sum():9,.0f} {d['n'].median():6.1f} {buy:10.0%} "
                   + " ".join(f"{c:>12}" for c in cells) + f" {hr[0]:+7.1%} ± {hr[1]:.1%}")

    G = T[T["band"] == "GAP"].copy()
    inep = G[G["react"].notna()].copy()
    out.append(f"\nQ1  reaction time of GAP taker orders (time since the gap appeared in our log); "
               f"{len(inep):,} of {len(G):,} GAP orders fall in a logged episode")
    if len(inep):
        inep["bin"] = inep["react"].map(rbin)
        order = [rbin((a + min(b, a + 1)) / 2) for a, b in zip(BINS, BINS[1:])]
        out.append(f"{'bin':>9} {'orders':>7} {'share':>6} {'contracts':>10} {'share':>6} {'+60s c/ct':>12} {'held ROI':>16}")
        for b in order:
            d = inep[inep["bin"] == b]
            if d.empty:
                continue
            gd = d["cid"].to_numpy()
            m60 = ratio((d["m60"] * d["n"]).to_numpy(float), d["n"].to_numpy(float), gd)
            s = d[d["settled"]]
            hr = ratio((s["held"] * s["usd"]).to_numpy(float), s["usd"].to_numpy(float), s["cid"].to_numpy())
            out.append(f"{b:>9} {len(d):7,} {len(d) / len(inep):6.0%} {d['n'].sum():10,.0f} {d['n'].sum() / inep['n'].sum():6.0%} "
                       f"{m60[0]:+6.2f}±{m60[1]:4.2f} {hr[0]:+7.1%} ± {hr[1]:.1%}")
        out.append(f"under 0.5s: {np.mean(inep['react'] < 0.5):.0%} of orders, "
                   f"{inep.loc[inep['react'] < 0.5, 'n'].sum() / inep['n'].sum():.0%} of contracts; over 5s: "
                   f"{np.mean(inep['react'] > 5):.0%} / {inep.loc[inep['react'] > 5, 'n'].sum() / inep['n'].sum():.0%}; "
                   f"median {inep['react'].median():.2f}s")

    if len(E):
        out.append("\nQ2  how gap episodes start and end")
        E["taken"] = False
        Tb = T[T["intent"].notna()]
        buys = {(c, j): np.sort(d["ts"].to_numpy()) for (c, j), d in Tb.groupby(["cid", "team"])}
        ends, any_buy = [], []
        for r in E.itertuples():
            ts = buys.get((r.cid, r.team), np.array([]))
            near = ((ts >= r.end - END_SLACK) & (ts <= r.end + END_SLACK)).any()
            inside = ((ts >= r.start) & (ts <= r.end + END_SLACK)).any()
            ends.append("TAKEN" if near and r.by != "other" else {"us": "US REQUOTE", "global": "GLOBAL", "other": "OTHER"}[r.by])
            any_buy.append(inside)
        E["end_kind"], E["any_buy"] = ends, any_buy
        for label, d in (("all", E), (">= 1.5s", E[E["dur"] >= 1.5])):
            if d.empty:
                continue
            vc = d["end_kind"].value_counts(normalize=True)
            st = d["trig"].value_counts(normalize=True)
            out.append(f"{label:>8}: {len(d):,} episodes, median {d['dur'].median():.2f}s | started by global {st.get('global', 0):.0%}, "
                       f"US {st.get('us', 0):.0%} | ended TAKEN {vc.get('TAKEN', 0):.0%}, US REQUOTE {vc.get('US REQUOTE', 0):.0%}, "
                       f"GLOBAL {vc.get('GLOBAL', 0):.0%}, OTHER {vc.get('OTHER', 0):.0%} | any taker buy inside {d['any_buy'].mean():.0%}")

    out.append("\nQ4  crowding")
    span_g = G[(G["ts"] >= T["ts"].min())]
    out.append(f"our live fills are {span_g['ours'].mean():.1%} of GAP taker orders and "
               f"{span_g.loc[span_g['ours'], 'n'].sum() / max(span_g['n'].sum(), EPS):.1%} of GAP contracts "
               f"({int(span_g['ours'].sum())} orders)")
    if len(O):
        out.append(f"our live orders inside / just after a gap episode: {len(O)}; reaction median {O['react'].median():.2f}s; "
                   f"someone else took that team at a GAP price first in {O['beaten'].mean():.0%} "
                   f"(their first take a median {O['first_other'].median():.2f}s after the gap appeared); "
                   f"filled {O['filled'].mean():.0%}, mean fill {O['fill_frac'].mean():.0%}; "
                   f"filled when beaten {O.loc[O['beaten'], 'filled'].mean():.0%} vs not {O.loc[~O['beaten'], 'filled'].mean():.0%}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mm_db")
    ap.add_argument("pmus_db")
    a = ap.parse_args(argv)
    print(run(a.mm_db, a.pmus_db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
