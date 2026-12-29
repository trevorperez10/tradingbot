"""Descriptive follow-ups to why.py, written after its verdicts: nothing here is a test or a reason to change a setting.

    arch -x86_64 .venv/bin/python research/mechanism/extras.py OUT
"""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import why as W  # noqa: E402

o = Path(sys.argv[1])
g, p, f = (pd.read_parquet(o / f"{n}.parquet") for n in ("panel_global_lead", "panel_kalshi_lead", "fills"))
g = g.assign(grp="esports*")                                          # * = against global; everything else against Kalshi


def rest(x, k):
    """Had we rested k under the leader: every trade that reached that price, valued at OUR price (whole cent), not at the trade's."""
    y = W.deep(x, k, 1.0)
    return y.assign(px=np.floor((y["lead"] - k) * 100 + 1e-6) / 100)


print("1. Is the 5-minute value still there at the result? (3-15c trades)")
for n, x in [("esports*", W.deep(g))] + list(W.deep(p).groupby("grp")):
    d = W.cl(100 * x["n"] * (x["payout"] - x["m300"]), x["n"], x["ev"])
    dates = f"before Dec 13 {W.cents(W.kept(x[x.start_ts < 1797120000], 'payout'))}, from Dec 13 {W.cents(W.kept(x[x.start_ts >= 1797120000], 'payout'))}" if n == "esports*" else ""
    print(f"  {n:9} result minus 5-min value {W.cents(d)}  mean discount {np.average(100 * (x.lead - x.px), weights=x.n):.1f}c  {dates}")
print("\n2. Value kept 5 min / 30 min later if we had rested k cents under the leader (real trades that reached us, no queue)")
for n, x in [("esports*", g)] + list(p.groupby("grp")):
    print(f"  {n:9}" + "".join(f"  {int(100 * k)}c {W.kept(y)['r']:+.2f} (t {W.kept(y)['t']:+.1f}) / {W.kept(y, 'm1800')['r']:+.2f} (t {W.kept(y, 'm1800')['t']:+.1f})" for k in (.02, .03, .04, .06, .08) for y in [rest(x, k)]))
print("\n3. The simulated rule: price below the leader at the fill, and what happened next (cents)")
t = f[f.run == "the rule"]
for n, x in t.groupby("grp"):
    print(f"  {n:9} {x.contracts.sum() / 12.2:7,.0f} contracts a day   5 min {100 * np.average(x.m300 - x.price, weights=x.contracts):+.2f}  30 min {100 * np.average(x.m1800 - x.price, weights=x.contracts):+.2f}  result {100 * np.average(x.payout - x.price, weights=x.contracts):+.2f}")
con = sqlite3.connect(f"file:{W.DB}?mode=ro", uri=True)
tour = dict(con.execute("SELECT slug, k_long FROM mk_links WHERE grp = 'tennis'"))
print("\n4. Tennis, the simulated rule, split")
x = t[t.grp == "tennis"].assign(tour=lambda d: d.slug.map(tour).str.split("-").str[0])
for n, y in [("before the listed start", x[x.ts < x.start_ts]), ("after it", x[x.ts >= x.start_ts])] + list(x.groupby("tour")):
    print(f"  {n:26}{y.ev.nunique():5} matches  held {W.pct(W.roi(y)):34} 30 min {W.pct(W.roi(y, 'm1800'))}")
a = {n: W.roi(t[t.grp == n]) for n in ("tennis", "esports")}
for n, z in a.items():
    print(f"  days needed for t 3 if {n}'s true return is what was measured: {12.2 * (3 / z['t']) ** 2:.0f}")
v = p.groupby(["grp"]).agg(q=("qty", "sum"), ev=("ev", "nunique"))
print("\n5. Takers' order size (contracts, median / mean) and how often the US trade is 1c+ worse than the leader for the taker")
for n, x in [("esports*", g)] + list(p.groupby("grp")):
    x = x[x.spread <= .0401]
    print(f"  {n:9} {x['order'].median():6.0f} / {x['order'].mean():6.0f}   taker pays 1c+ over the leader on {x.loc[x.lead - x.px >= .0099, 'qty'].sum() / x.qty.sum():.0%} of contracts; mean {np.average(100 * (x.lead - x.px), weights=x.qty):+.2f}c")
print("\n6. Does value at 5 min last to the result?")
x = W.deep(g)
c = x.assign(n=x.n * np.minimum(1, 500 / x.ev.map(x.groupby("ev").n.sum())))
print(f"  real trades, at most 500 contracts a match: 5 min {W.cents(W.kept(c))}, result {W.cents(W.kept(c, 'payout'))}, difference {W.cents(W.cl(100 * c.n * (c.payout - c.m300), c.n, c.ev))}")
for n in ("first", "test"):
    y = pd.read_parquet(f"/var/tmp/tri/budget_{n}.parquet").query("run == '15 a second, 3c, within 1c'")
    print(f"  the strategy's simulated fills ({n}): result minus 5-min value {W.pct(W.cl(y.contracts * (y.payout - y.m300), y.contracts * y.price, y.cid))}")
