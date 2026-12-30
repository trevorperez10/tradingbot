"""Get in line early: rest bids behind the best price hours before a game and never move them. Simulated on recorded five-level Polymarket US books; makers pay no fee.

    arch -x86_64 .venv/bin/python research/alpha_discovery/early.py            # DEV
    arch -x86_64 .venv/bin/python research/alpha_discovery/early.py hold       # the one check below

RULE (fixed Dec 29 2026, before this simulator was run on any game.)
Data: every settled market of the 8 sports in mmk.db (NBA, NHL, NFL, college football, men's and women's college basketball, soccer, tennis). DEV = events starting before Dec 9 2026 UTC,
HOLD = Dec 9-15. The best-price fills of the same pre-game hours were already summarised for both parts, so a pass must repeat on newly recorded games before it means more.
Orders: H hours before the listed start, one 20-contract bid on each team, D cents under that team's best bid at that moment. Live 0.25s later, never moved or refilled, pulled 60s before
the start. No order if the market isn't open, a side has no bid or ask, the bid would be outside 5-95c, or no book was recorded within 10 minutes after the moment.
Queue: behind everything shown at the price when it lands. The number ahead falls with trades there and can never exceed what the book shows there. A price below the five levels shown counts
as an endless queue until it comes into view. Filled after the queue, or in full when a trade or the other side's price goes through it.
Six variants: D = 1, 2, 3 cents x H = 6, 2 hours. All are reported.
Value: cents a contract against the US mid 60 seconds before the start (main) and against the result; errors by event.
Pick on DEV the variant with the highest t on the main value, among those with fills on at least 100 events. If the pick is not above zero on DEV: FAIL, and HOLD is not read.
PASS on HOLD needs all of: main value at least +0.3c with t >= 3; result value not below 0; main value still above 0 without the sport that gained most dollars.
END RULE
"""
from __future__ import annotations

import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import A, cl  # noqa: E402
from panel import CUT, DB  # noqa: E402

SIZE, LAT, STOP, FIND = 20.0, 0.25, 60.0, 600.0
VAR = [(d, h) for h in (6, 2) for d in (1, 2, 3)]


def levels(s, _memo={}):
    v = _memo.get(s)
    if v is None:
        z = s.strip("[]").replace(" ", "") if isinstance(s, str) else ""
        v = tuple((round(float(a), 4), float(b)) for a, b in (x.split(",")[:2] for x in z.split("],["))) if z else ()
        if len(_memo) > 200_000:
            _memo.clear()
        _memo[s] = v
    return v


def shown(lv, p):
    """Contracts shown at price p of a bid ladder (best first): inf if p is below everything shown on a full ladder, 0 if nothing is there."""
    for q, n in lv:
        if abs(q - p) < 1e-9:
            return n
    return np.inf if len(lv) >= 5 and p < lv[-1][0] - 1e-9 else 0.0


def rest(my, bt, sz, ask, tt, tp, tq, t0, end, size=SIZE):
    """One bid at `my`, live from t0 to end. bt, sz, ask: book times, size shown at `my`, that side's ask. tt, tp, tq: trades hitting this side's bids. -> [(t, contracts, run over)]"""
    i = np.searchsorted(bt, t0, side="right") - 1
    if i < 0 or ask[i] <= my + 1e-9:
        return []
    ahead, left, out = sz[i], size, []
    cross = np.flatnonzero((bt > t0) & (bt <= end) & (ask <= my + 1e-9))
    tc = bt[cross[0]] if len(cross) else np.inf
    i += 1
    for k in range(np.searchsorted(tt, t0, side="left"), len(tt)):
        t = tt[k]
        if t > end or t > tc:
            break
        if tp[k] > my + 1e-9:
            continue
        while i < len(bt) and bt[i] < t:                                      # a book stamped with the trade itself already lacks the traded size
            ahead = min(ahead, sz[i])
            i += 1
        if tp[k] < my - 1e-9:
            out.append((t, left, 1))
            return out
        got = tq[k] - ahead
        ahead = max(0.0, -got)
        if got > 1e-9:
            got = min(got, left)
            out.append((t, got, 0))
            left -= got
            if left <= 1e-9:
                return out
    if tc < np.inf:
        out.append((tc, left, 1))
    return out


def one(r):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    a, end = r["start_ts"] - 6 * 3600, r["start_ts"] - STOP
    bk = con.execute("SELECT COALESCE(ex_ts, ts), state, bids, asks FROM mm_us WHERE slug = ? AND ts BETWEEN ? AND ? ORDER BY ts", (r["slug"], a - 5, end + 5)).fetchall()
    tr = con.execute("SELECT COALESCE(ex_ts, ts), price, qty, taker_side FROM mm_us_trades WHERE slug = ? AND ts BETWEEN ? AND ? ORDER BY 1", (r["slug"], a - 5, end + 5)).fetchall()
    con.close()
    if len(bk) < 2:
        return []
    bt = np.maximum.accumulate(np.array([x[0] for x in bk], float))
    lad = ([levels(x[2]) for x in bk], [tuple((round(1 - p, 4), q) for p, q in levels(x[3])) for x in bk])      # bids on the long team; bids on the short team
    best = [np.array([v[0][0] if v else np.nan for v in side]) for side in lad]
    ask = [np.round(1 - best[1], 4), np.round(1 - best[0], 4)]
    askx = [np.where(np.isnan(x), np.inf, x) for x in ask]
    tt = np.array([x[0] for x in tr], float)
    buy = np.array([x[3] == "ORDER_SIDE_BUY" for x in tr], bool)
    px, q = np.array([x[1] for x in tr], float), np.array([x[2] for x in tr], float)
    n = np.searchsorted(bt, end, side="right") - 1
    ok = np.flatnonzero(~np.isnan(best[0][:n + 1]) & ~np.isnan(best[1][:n + 1]))
    if not len(ok):
        return []
    mid = (best[0][ok[-1]] + 1 - best[1][ok[-1]]) / 2                         # the last two-sided book before the start
    pay, out = r["settlement"], []
    for d, h in VAR:
        w = r["start_ts"] - h * 3600
        i = np.searchsorted(bt, w, side="right") - 1
        if i < 0:
            i = 0
            if bt[0] > w + FIND:
                continue
        t0 = max(w, bt[i]) + LAT
        if bk[i][1] != "MARKET_STATE_OPEN" or np.isnan(best[0][i]) or np.isnan(best[1][i]):
            continue
        for s in (0, 1):
            my = round(best[s][i] - d / 100, 4)
            if not .05 - 1e-9 <= my <= .95 + 1e-9:
                continue
            m = buy if s == 1 else ~buy
            f = rest(my, bt, np.array([shown(v, my) for v in lad[s]]), askx[s], tt[m], np.round(1 - px[m], 4) if s else np.round(px[m], 4), q[m], t0, end)
            out += [(d, h, r["slug"], r["us_event"], r["grp"], r["start_ts"], s, my, t, c, run, mid if s == 0 else 1 - mid, pay if s == 0 else 1 - pay) for t, c, run in f] or \
                   [(d, h, r["slug"], r["us_event"], r["grp"], r["start_ts"], s, my, np.nan, 0.0, 0, np.nan, np.nan)]
    return out


def run(part):
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    L = pd.read_sql_query("SELECT l.*, r.settlement FROM mk_links l JOIN mk_results r USING (slug) WHERE l.grp != 'esports'", con)
    con.close()
    L = L[(L["start_ts"] < CUT["sports"]) == (part == "dev")]
    with ProcessPoolExecutor(8) as ex:
        r = [y for x in ex.map(one, L.to_dict("records"), chunksize=8) for y in x]
    return pd.DataFrame(r, columns="d h slug ev grp start_ts side p t n run mstart pay".split())


def value(x, col):
    return cl(100 * x["n"] * (x[col] - x["p"]), x["n"], x["ev"])


def table(f, by):
    o = []
    for k, a in f.groupby(by):
        x = a[a["n"] > 0]
        if x.empty:
            continue
        q = x.pivot_table(index="slug", columns="side", values="n", aggfunc="sum").reindex(columns=[0, 1]).fillna(0)
        s, z = value(x, "mstart"), value(x, "pay")
        o.append(dict(zip(by, k), orders=len(a.drop_duplicates(["slug", "side"])), events=s[2], contracts=x["n"].sum(), filled=x["n"].sum() / (SIZE * len(a.drop_duplicates(["slug", "side"]))), run_over=x.loc[x["run"] == 1, "n"].sum() / x["n"].sum(),
                      paired=2 * q.min(axis=1).sum() / x["n"].sum(), at_start=s[0], t=s[0] / s[1], result=z[0], t_res=z[0] / z[1]))
    return pd.DataFrame(o)


def pick(f):
    t = table(f, ["d", "h"])
    t = t[t["events"] >= 100]
    return None if t.empty else t.loc[t["t"].idxmax()]


def verdict(x):
    s, z = value(x, "mstart"), value(x, "pay")
    g = (x["n"] * (x["mstart"] - x["p"])).groupby(x["grp"]).sum()
    w = value(x[x["grp"] != g.idxmax()], "mstart")
    c = {f"before the start {s[0]:+.2f}c (t {s[0] / s[1]:.1f})": s[0] >= .3 and s[0] / s[1] >= 3, f"at the result {z[0]:+.2f}c": z[0] >= 0, f"without {g.idxmax()} {w[0]:+.2f}c": w[0] > 0}
    return ("PASS" if all(c.values()) else "FAIL"), c


if __name__ == "__main__":
    pd.set_option("display.width", 220)
    part, fm = "hold" if "hold" in sys.argv else "dev", (lambda v: f"{v:,.2f}")
    if part == "hold":
        b = pick(pd.read_parquet(A / "early_dev.parquet"))
        if b is None or b["at_start"] <= 0:
            sys.exit("the DEV pick is not above zero: FAIL, HOLD stays unread")
    f = run(part)
    f.to_parquet(A / f"early_{part}.parquet")
    print(part, "cents a contract\n" + table(f, ["h", "d"]).to_string(index=False, float_format=fm))
    print("\nby sport, all six variants pooled\n" + table(f.assign(x=1), ["x", "grp"]).drop(columns="x").to_string(index=False, float_format=fm))
    if part == "dev":
        b = pick(f)
        print("\npick:", None if b is None else dict(d=int(b["d"]), h=int(b["h"]), at_start=round(b["at_start"], 2), t=round(b["t"], 2)), "->", "FAIL, HOLD stays unread" if b is None or b["at_start"] <= 0 else "HOLD may be read once")
    else:
        print("\n", *verdict(f[(f["d"] == b["d"]) & (f["h"] == b["h"]) & (f["n"] > 0)]))
