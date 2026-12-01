"""Maker version of the Polymarket US esports gap: rest bids below the global fair instead of taking the US ask.
Research only: reads a copy of pmus.db, no orders, no network. Rules FIXED Nov 30 2026 before the first run.

    .venv/bin/python research/pmus_maker_sim.py PMUS_DB

Data: pmus_quotes (one row per 1.5s poll: US long best bid / ask, global outcome-0 bid / ask), pmus_matches (side0,
start, result). MAIN_GAMES only, polls flagged live (in-play, as the taker trader), settled matches (result 0 / 1; voids
dropped). No US trade prints exist, so fills are inferred from the best ask.

Fees (docs.polymarket.us/fees, read Nov 30 2026): makers pay no fee; maker rebates (theta -0.0035 to -0.0104) start only
at $10M+ maker volume, so 0 at our size. The Liquidity Incentive Program pays resting size by score, pool not published:
not modelled (upside only). Post-only exists (`participateDontInitiate`). Taker comparison: API fee 0.0695 x p(1-p) with
the 70% rebate (net 0.02085), the frozen pmus_score rule.

Quote: for each team j at poll i, fair_j = global mid for j (global spread <= 4c, mid 5-95%), bid q = fair_j - k rounded
DOWN to the cent, posted only if it would rest (q < the US ask for j at poll i; post-only) and q >= 2c, and fair_j >= the
variant's floor. Bidding the second team = resting an ask on the long book at 1 - q (same cash and payout).
Cancel latency one poll: the quote built from poll i stays live until poll i+1 is seen (no gap over 8s allowed).
Fill (conservative, last in queue, never on touch): the US ask for j at poll i+1 is <= q (a seller offering at our price
or below means every bid at q, ours included, was taken). Fill price q. Sensitivity F2 (not used to pick): ask <= q - 1c.
Size: 10 contracts a fill (median shown at the US best ask). Held to the result.
Grid (10 variants): k in 1, 2, 3, 4, 6c x side floor 0.35 / 0.05.
Measures, pooled over dollars, errors clustered by match (never one vote per match):
  fill rate (fills / quoted polls), markout at fill / 10s / 60s / 300s = global value for j then (one-sided book: missing
  bid 0, missing ask 1; result if the match ended) minus q, per dollar; held-to-result ROI; ROI on the first $20 of each
  match in time order (the main measure); fills and dollars a day (capacity).
Split: train = matches starting before the median start of the settled matches, test = the rest.
Pick: the highest train t (first-$20 ROI) among variants with 30+ train matches with a fill. Report its test.
Verdict "worth building" only if the pick's test first-$20 ROI > 0 with t >= 2 AND its test 60s markout > 0. Anything else:
"not supported". Taker comparison on the same matches: pmus_score.match_signals (frozen rule), 10 contracts a fill, the
same first-$20 cap, plus how many maker fills sit within 10s of a taker fill on the same team (overlap).
Caveat fixed in advance: a seller hitting our bid with a market order without the ask ever showing at q is invisible
here (missed fills); fills inferred from the ask are moments a taker could also buy at that ask.
"""
from __future__ import annotations

import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pmus_score  # noqa: E402
from pmus_logger import MAIN_GAMES  # noqa: E402

OFFSETS, FLOORS, N, CAP, MAX_GAP, HORIZONS = (1, 2, 3, 4, 6), (0.35, 0.05), 10, 20.0, 8.0, (10, 60, 300)


def load(path):
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    m = pd.read_sql_query("SELECT cid, game, side0, start_ts, result FROM pmus_matches", con)
    m = m[m.game.isin(MAIN_GAMES) & m.result.isin([0, 1])]
    q = pd.read_sql_query("SELECT cid, ts, live, us_bid, us_ask, g_bid, g_ask FROM pmus_quotes", con)
    con.close()
    q = q[q.cid.isin(set(m.cid))].sort_values(["cid", "ts"], kind="stable")
    return m.set_index("cid"), q


def value_at(ts, val, t, won):
    i = int(np.searchsorted(ts, t))
    while i < len(ts) and np.isnan(val[i]) and ts[i] <= t + 30:
        i += 1
    if i < len(ts) and ts[i] <= t + 30 and not np.isnan(val[i]):
        return val[i]
    return won if ts[-1] < t + 30 else np.nan


def maker_fills(cid, g, info, strict=False):
    ts, live = g.ts.to_numpy(float), g.live.to_numpy() == 1
    ub, ua, gb, ga = (g[c].to_numpy(float) for c in ("us_bid", "us_ask", "g_bid", "g_ask"))
    mid0 = (gb + ga) / 2
    with np.errstate(invalid="ignore"):
        val0 = np.where(np.isnan(gb) & np.isnan(ga), np.nan, (np.nan_to_num(gb, nan=0.0) + np.where(np.isnan(ga), 1.0, ga)) / 2)
        good = (ga - gb <= 0.04 + 1e-9) & (mid0 >= 0.05) & (mid0 <= 0.95)
    nxt_ok = np.zeros(len(ts), bool)
    nxt_ok[:-1] = (np.diff(ts) <= MAX_GAP) & live[1:]
    out, quoted = [], {}
    for j in (0, 1):
        fair, val = (mid0, val0) if j == 0 else (1 - mid0, 1 - val0)
        us = info.side0 if j == 0 else 1 - info.side0
        ask = ua if us == 0 else 1 - ub
        won = float(info.result == j)
        nxt_ask = np.append(ask[1:], np.nan)
        for k in OFFSETS:
            q = np.floor((fair - k / 100) * 100 + 1e-6) / 100
            with np.errstate(invalid="ignore"):
                base = live & good & nxt_ok & (q >= 0.02) & (q < ask - 1e-9)
                hit = nxt_ask <= q - (0.01 if strict else 0.0) + 1e-9
            for fl in FLOORS:
                ok = base & (fair >= fl)
                quoted[(k, fl, j)] = int(ok.sum())
                for i in np.flatnonzero(ok & hit):
                    t = ts[i + 1]
                    r = dict(cid=cid, k=k, floor=fl, side=j, ts=t, q=q[i], fair=fair[i], gap=fair[i] - q[i], won=won,
                             v0=val[i + 1] if not np.isnan(val[i + 1]) else np.nan)
                    for h in HORIZONS:
                        r[f"v{h}"] = value_at(ts, val, t + h, won)
                    out.append(r)
    return out, quoted


def st(x, pnl="pnl", cost="cost", cap=None):
    if cap:
        x = x.sort_values("ts", kind="stable")
        b = x.groupby("cid")[cost].cumsum() - x[cost]
        f = np.clip((cap - b) / x[cost], 0, 1)
        x = x.assign(**{cost: x[cost] * f, pnl: x[pnl] * f})
    g = x.dropna(subset=[pnl]).groupby("cid")[[cost, pnl]].sum()
    g = g[g[cost] > 0]
    if len(g) < 2:
        return dict(matches=len(g), roi=np.nan, se=np.nan, t=np.nan, usd=g[cost].sum() if len(g) else 0.0)
    r = g[pnl].sum() / g[cost].sum()
    se = math.sqrt(((g[pnl] - r * g[cost]) ** 2).sum()) / g[cost].sum()
    return dict(matches=len(g), roi=r, se=se, t=r / se if se else np.nan, usd=g[cost].sum())


def summarize(f, days, quoted):
    f = f.assign(cost=N * f.q, pnl=N * (f.won - f.q))
    row = dict(fills=len(f), fill_rate=len(f) / max(quoted, 1), per_day=len(f) / days, usd_day=f.cost.sum() / days,
               avg_q=f.q.mean(), avg_gap_c=100 * f.gap.mean())
    for h in ("0",) + tuple(str(h) for h in HORIZONS):
        s = st(f.assign(mk=N * (f[f"v{h}"] - f.q)), pnl="mk")
        row[f"mk{h}"] = s["roi"]
    a, c = st(f), st(f, cap=CAP)
    row.update(matches=c["matches"], roi=a["roi"], roi_se=a["se"], cap_roi=c["roi"], cap_se=c["se"], cap_t=c["t"], cap_usd=c["usd"])
    return row


def taker(m, q):
    out = []
    for cid, g in q.groupby("cid", sort=False):
        i = m.loc[cid]
        s = pmus_score.match_signals(g, int(i.side0), int(i.result), float(i.start_ts))
        if len(s):
            s = s[s.filled == 1].assign(cid=cid)
            out.append(s)
    s = pd.concat(out, ignore_index=True)
    return s.assign(ts=s.fill_ts, cost=N * s.fill_cost, pnl=N * ((s.result_ret + 1) * s.fill_cost - s.fill_cost))


def fmt(df):
    d = df.copy()
    for c in d.columns:
        if c in ("fill_rate",) or c.startswith("mk") or c.endswith("roi") or c.endswith("_se"):
            d[c] = (100 * d[c]).map(lambda v: f"{v:+.1f}%" if pd.notna(v) else "")
    return d.round(2).to_string(index=False)


def main(path):
    pd.set_option("display.width", 250)
    m, q = load(path)
    cut = m.start_ts.median()
    train_ids = set(m.index[m.start_ts < cut])
    rows, qd, sq = [], {}, {}
    for cid, g in q.groupby("cid", sort=False):
        for strict in (False, True):
            r, qq = maker_fills(cid, g, m.loc[cid], strict)
            rows += [dict(x, strict=strict) for x in r]
            if not strict:
                for key, n in qq.items():
                    part = "train" if cid in train_ids else "test"
                    qd[(part,) + key[:2]] = qd.get((part,) + key[:2], 0) + n
    f = pd.DataFrame(rows)
    f["part"] = np.where(f.cid.isin(train_ids), "train", "test")
    live = q[q.live == 1]
    span = live.assign(part=np.where(live.cid.isin(train_ids), "train", "test")).groupby("part").ts.agg(["min", "max"])
    days = {p: (span.loc[p, "max"] - span.loc[p, "min"]) / 86400 for p in span.index}
    print(f"{len(m)} settled matches ({m.game.value_counts().to_dict()}), {len(q):,} polls; split at "
          f"{pd.Timestamp(cut, unit='s'):%Y-%m-%d %H:%M} UTC; days train {days['train']:.1f} test {days['test']:.1f}\n")

    tab = []
    for part in ("train", "test"):
        for k in OFFSETS:
            for fl in FLOORS:
                x = f[(f.part == part) & (f.k == k) & (f.floor == fl) & ~f.strict]
                if len(x):
                    tab.append(dict(part=part, k=k, floor=fl, **summarize(x, days[part], qd.get((part, k, fl), 0))))
    tab = pd.DataFrame(tab)
    print("== Maker variants (fill = US ask at the next poll <= our bid; 10 contracts; mk = markout vs global value per $)")
    print(fmt(tab[["part", "k", "floor", "fills", "fill_rate", "per_day", "usd_day", "avg_q", "avg_gap_c", "mk0", "mk10", "mk60",
                   "mk300", "matches", "roi", "roi_se", "cap_roi", "cap_se", "cap_t"]]))

    tr = tab[(tab.part == "train") & (tab.matches >= 30)]
    pick = tr.sort_values("cap_t", ascending=False).iloc[0]
    te = tab[(tab.part == "test") & (tab.k == pick.k) & (tab.floor == pick.floor)].iloc[0]
    print(f"\n== Pick on train: k {pick.k}c, floor {pick.floor}: train first-$20 ROI {100*pick.cap_roi:+.1f}% (t {pick.cap_t:.2f})")
    print(f"   test: first-$20 ROI {100*te.cap_roi:+.1f}% +/- {100*te.cap_se:.1f} (t {te.cap_t:.2f}, {te.matches} matches), "
          f"60s markout {100*te.mk60:+.1f}%, all-fills ROI {100*te.roi:+.1f}% +/- {100*te.roi_se:.1f}, "
          f"{te.per_day:.0f} fills / ${te.usd_day:.0f} a day")
    ok = te.cap_roi > 0 and te.cap_t >= 2 and te.mk60 > 0
    print(f"   VERDICT: {'worth building' if ok else 'not supported'}")

    print("\n== Sensitivity F2 (ask <= bid - 1c), not used to pick")
    s2 = []
    for part in ("train", "test"):
        for k in OFFSETS:
            x = f[(f.part == part) & (f.k == k) & (f.floor == pick.floor) & f.strict]
            if len(x):
                s2.append(dict(part=part, k=k, **summarize(x, days[part], qd.get((part, k, pick.floor), 0))))
    print(fmt(pd.DataFrame(s2)[["part", "k", "fills", "fill_rate", "per_day", "mk0", "mk60", "mk300", "matches", "roi", "roi_se", "cap_roi", "cap_t"]]))

    tk = taker(m, q)
    tk["part"] = np.where(tk.cid.isin(train_ids), "train", "test")
    print("\n== Taker gap rule (frozen pmus_score, rebated fee), same matches, 10 contracts, held")
    tt = []
    for part in ("train", "test"):
        x = tk[tk.part == part]
        a, c = st(x), st(x, cap=CAP)
        y = x.assign(mk=N * ((x.left60 + 1) * x.fill_cost - x.fill_cost))
        tt.append(dict(part=part, fills=len(x), per_day=len(x) / days[part], mk60=st(y, pnl="mk")["roi"], matches=c["matches"],
                       roi=a["roi"], roi_se=a["se"], cap_roi=c["roi"], cap_se=c["se"], cap_t=c["t"]))
    print(fmt(pd.DataFrame(tt)))

    x = f[(f.k == pick.k) & (f.floor == pick.floor) & ~f.strict]
    near = 0
    tg = {key: g.ts.to_numpy() for key, g in tk.groupby(["cid", "side"])}
    for r in x.itertuples():
        t = tg.get((r.cid, r.side))
        if t is not None and np.any(np.abs(t - r.ts) <= 10):
            near += 1
    print(f"\nOverlap: {near} of {len(x)} picked maker fills ({100*near/max(len(x),1):.0f}%) are within 10s of a taker fill on the same team")
    both = f[(f.k == pick.k) & (f.floor == pick.floor) & ~f.strict].assign(cost=lambda d: N * d.q, pnl=lambda d: N * (d.won - d.q))
    hs = both.assign(h=np.where(both.gap >= 0.04 * both.q / 0.96, "gap>=4%", "gap<4%"))
    for h, g in hs.groupby("h"):
        s = st(g)
        print(f"  picked fills with {h} of the bid: {len(g)} fills, ROI {100*s['roi']:+.1f}% +/- {100*s['se']:.1f} ({s['matches']} matches)")
    return f, tab, tk


if __name__ == "__main__":
    main(sys.argv[1])
