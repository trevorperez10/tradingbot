"""Slow tennis signals that need no speed: overreaction / momentum / favourites. Two samples: DEV (Dec 3-8, both venues) and NOV (Nov 14-25, Kalshi quotes, 594 matches).

    arch -x86_64 .venv/bin/python research/tennis_edge/slow.py OUT nov|show
"""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

o = Path(sys.argv[1])
if sys.argv[2] == "nov":
    con = sqlite3.connect(f"file:{o}/nov/lag_tennis.db?mode=ro", uri=True)
    q = pd.read_sql_query("SELECT ts, ticker, event_id, outcome_index j, in_play, kalshi_bid b, kalshi_ask a, start_ts, fair_prob f, poly_spread ps FROM lag_quotes WHERE outcome_index = 0", con)
    r = dict(con.execute("SELECT ticker, result FROM market_results").fetchall())
    q["pay"] = q.ticker.map(r).map(lambda s: 1.0 if s == "yes" else 0.0 if s == "no" else float(s.split(":")[1]) if isinstance(s, str) and s.startswith("scalar:") else np.nan)
    q["g"] = q.ts // 20
    q = q.sort_values("ts").groupby(["ticker", "g"], sort=False).first().reset_index()
    q.to_parquet(o / "nov.parquet")
    print(len(q), q.ticker.nunique(), "markets;", q.groupby("ticker").pay.first().isna().sum(), "without a result")
    sys.exit()


def rows(d):
    """d: ev, t, live, k (mid), sp, pay for one player, ~20s grid. Adds the pre-match price and past moves; both players' sides."""
    out = []
    for ev, x in d.sort_values("t").groupby("ev", sort=False):
        t, k, live = x.t.to_numpy(), x.k.to_numpy(), x.live.to_numpy()
        pre = k[~live]
        base = pre[-1] if len(pre) else np.nan
        past = lambda h: np.where(t - h >= t[0], k[np.maximum(np.searchsorted(t, t - h, side="right") - 1, 0)], np.nan)
        fut = lambda h: np.where(t + h <= t[-1] + 20, k[np.maximum(np.searchsorted(t, t + h, side="right") - 1, 0)], x.pay.iloc[0])
        y = pd.DataFrame(dict(ev=ev, t=t, live=live, k=k, sp=x.sp.to_numpy(), pay=x.pay.to_numpy(), base=base, r300=k - past(300), r1800=k - past(1800), m300=fut(300), m1800=fut(1800)))
        out.append(y[y.live])
    y = pd.concat(out)
    z = y.assign(k=1 - y.k, pay=1 - y.pay, base=1 - y.base, r300=-y.r300, r1800=-y.r1800, m300=1 - y.m300, m1800=1 - y.m1800)
    return pd.concat([y, z])


def one_a_minute(x):
    return x[(x.sp > 0) & (x.sp <= .04) & x.k.between(.05, .95) & x.pay.notna()].assign(m=lambda d: d.t // 60).groupby(["ev", "m", x.columns[0]] if False else ["ev", "m"]).head(6)


def cell(x, col, cost):
    """Cents a contract after buying at mid + half the spread + the 0.07 fee, by match."""
    e = 100 * (x[col] - x.k - (x.sp / 2 + .07 * x.k * (1 - x.k)) * cost)
    s = e.groupby(x.ev).sum() - e.mean() * x.groupby("ev").size()
    se = np.sqrt((s ** 2).sum()) / len(x)
    return f"{e.mean():+5.2f} ({e.mean() / se:+.1f})"


p = pd.read_parquet(o / "panel_dev.parquet")
p = p[p.groupby("ev").cumcount() % 4 == 0]
D = dict(DEV=rows(pd.DataFrame(dict(ev=p.ev, t=p.t, live=p.live, k=p.k, sp=p.ask - p.bid, pay=p.pay))))
n = pd.read_parquet(o / "nov.parquet")
n = n[n.b.notna() & n.a.notna() & n.pay.notna()]
D["NOV"] = rows(pd.DataFrame(dict(ev=n.ticker, t=n.ts, live=n.in_play == 1, k=(n.a + n.b) / 2, sp=n.a - n.b, pay=n.pay)))
C = {"all": lambda x: x.k > 0}
for lo, hi in ((.05, .2), (.2, .35), (.35, .5), (.5, .65), (.65, .8), (.8, .95)):
    C[f"price {lo:.2f}-{hi:.2f}"] = lambda x, lo=lo, hi=hi: x.k.between(lo, hi)
for lo, hi in ((-1, -.4), (-.4, -.2), (-.2, -.08), (.08, .2), (.2, .4), (.4, 1)):
    C[f"vs pre-match {lo:+.2f} to {hi:+.2f}"] = lambda x, lo=lo, hi=hi: (x.k - x.base).between(lo, hi)
C["pre-match 65c+ favourite, now under 50c"] = lambda x: (x.base >= .65) & (x.k < .5)
C["pre-match 65c+ favourite, now 80c+"] = lambda x: (x.base >= .65) & (x.k >= .8)
C["pre-match <=35c underdog, now 50c+"] = lambda x: (x.base <= .35) & (x.k >= .5)
for h in (300, 1800):
    for lo, hi in ((-1, -.2), (-.2, -.1), (-.1, -.04), (.04, .1), (.1, .2), (.2, 1)):
        C[f"moved {lo:+.2f} to {hi:+.2f} in {h // 60} min"] = lambda x, lo=lo, hi=hi, h=h: x[f"r{h}"].between(lo, hi)
print(f"{'cents a contract (t by match)':42}" + "".join(f"{s} {c:<24}" for s in D for c in ("matches", "5 min, no cost", "30 min, no cost", "result, no cost", "result, after cost")))
D = {s: one_a_minute(x) for s, x in D.items()}
for name, f in C.items():
    line = f"{name:42}"
    for s, x in D.items():
        y = x[f(x)]
        line += f"{y.ev.nunique():5}  " + "  ".join(cell(y, c, k) for c, k in (("m300", 0), ("m1800", 0), ("pay", 0), ("pay", 1))) + "   | "
    print(line)
