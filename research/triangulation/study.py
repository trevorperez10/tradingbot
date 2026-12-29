"""Hedged quoting: does supplying quotes on BOTH teams around global Polymarket's price, with a small net position, make money on Polymarket US
esports?

    arch -x86_64 .venv/bin/python research/triangulation/study.py OUT ESPORTS_DIR     # the test, once

RULE (fixed Dec 26 2026, before any match starting from Dec 13 2026 was simulated with two-sided quotes.)
Where it comes from: matches starting Dec 7-12 (186), explore.py -> makers.py -> state.py -> net.py. About 50 settings were looked at there
(depth 2-12c, net cap 10-50, lean 0-2c, delay, a quote-keeping band); 3-5c was positive throughout. The middle of that region was taken, not
its best cell.
Strategy: for each team, a post-only bid of 10 contracts on Polymarket US at floor_cent(global mid - 3c - lean), where lean = 1c x
   (contracts held of this team net of the other) / 20, never negative. Re-placed or pulled 0.25s after each change in global's best prices. Quoted
   only while global's spread <= 4c, its mid is 15-85c, both feeds are up and the market is open. Net position <= 20 contracts a match. No
   exits: opposite fills net off, the rest is held to the result. Makers pay no fee.
Fills: net.py (mm_sim.py's queue model: behind all size shown at our price, cancellations ahead ignored).
Test: every settled match starting Dec 13 - 26 2026 in the sub-second log.
PASS needs all of: held-to-result return > 0 with t >= 3 (errors by match); return at global's price 30 minutes later > 0 with t >= 3; both
   halves of the matches positive (held); positive without the 5 best matches; t by calendar day >= 2; $10+ a day; and each stress still
   positive (held): 1s delay, only trades THROUGH our price fill, depth 2c, depth 4c, net cap 10, net cap 50.
Known before the test, so it isn't fully independent: on the same dates, mm_forward.py's ONE-sided 3c quotes had a positive 5-minute value
   (+2.3%, t 3.7), 30-minute +3.6% (t 2.2) and a held result of -1.0% +/- 5.0. Two-sided quotes with a net cap were never run there.
A PASS earns a forward test on matches that haven't been played yet, not real money.
END RULE
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net as N  # noqa: E402
from explore import cl  # noqa: E402

BASE = dict(k=0.03, lat=0.25, max_net=20, skew=0.01)
RUNS = {"the rule": {}, "1s delay": dict(lat=1.0), "only trades through": dict(through=True), "depth 2c": dict(k=0.02), "depth 4c": dict(k=0.04),
        "net cap 10": dict(max_net=10), "net cap 50": dict(max_net=50)}
MORE = {"2s delay": dict(lat=2.0), "1s delay + only through": dict(lat=1.0, through=True), "keep quotes within 1c": dict(band=0.01), "no lean": dict(skew=0.0), "35-65c only": dict(min_fair=0.35)}
LINES: list[str] = []


def say(s=""):
    print(s, flush=True)
    LINES.append(s)


def work(m):
    teams, out = [N.Fast(m, 0), N.Fast(m, 1)], []
    for name, kw in (RUNS | MORE).items():
        st = {}
        f = N.value(m, N.simulate(m, **(BASE | kw), teams=teams, stats=st))
        out += [dict(r, run=name) for r in f] + [dict(cid=m.cid, start_ts=m.start_ts, run=name, contracts=0, sent=st["sent"])]
    return out


def q(f, col, by="cid"):
    c = f["contracts"] * f["price"]
    return cl(f["contracts"] * f[col] - c, c, f[by])


def pct(z):
    return f"{100 * z['r']:+.2f}% +/- {100 * z['se']:.2f} (t {z['t']:+.2f})"


def pairs(f):
    """Share of contracts that ended up hedged (each pair pays exactly $1), their profit, and the leftover's."""
    n, hedged, pnl = 0, 0, 0.0
    for _, x in f.groupby("cid"):
        a = {j: (y["contracts"].sum(), (y["contracts"] * y["price"]).sum()) for j, y in x.groupby("team")}
        n += sum(v[0] for v in a.values())
        if len(a) == 2:
            m = min(a[0][0], a[1][0])
            hedged += 2 * m
            pnl += m * (1 - a[0][1] / a[0][0] - a[1][1] / a[1][0])
    tot = (f["contracts"] * (f["payout"] - f["price"])).sum()
    return hedged / n, pnl, tot - pnl


def main():
    out = Path(sys.argv[1])
    p = out / "test_fills.parquet"
    if not p.exists():
        ms = N.load(Path(sys.argv[2]), "test")
        with ProcessPoolExecutor(8) as ex:
            pd.DataFrame([r for x in ex.map(work, ms, chunksize=2) for r in x]).to_parquet(p)
    d = pd.read_parquet(p)
    days = (d["start_ts"].max() - d["start_ts"].min()) / 86400
    say(f"TEST: {d['cid'].nunique()} matches over {days:.1f} days\n{'':26}{'held to the result':34}{'30 min later':34}{'5 min later':34}matches  contracts   $ a day (held)")
    R = {}
    for name in RUNS | MORE:
        x = d[d["run"] == name]
        f = x[x["contracts"] > 0]
        R[name] = f
        if name == "2s delay":
            say("  not part of the bar:")
        usd = (f["contracts"] * (f["payout"] - f["price"])).sum()
        say(f"  {name:24}{pct(q(f, 'payout')):34}{pct(q(f, 'm1800')):34}{pct(q(f, 'm300')):34}{f['cid'].nunique():4}  {f['contracts'].sum():9,.0f}   {usd / days:+.1f}")
    f = R["the rule"].copy()
    h, m = q(f, "payout"), q(f, "m1800")
    st = f.groupby("cid")["start_ts"].first()
    half = [q(f[f["cid"].isin(st[k].index)], "payout") for k in (st < st.median(), st >= st.median())]
    f["pnl"] = f["contracts"] * (f["payout"] - f["price"])
    f["day"] = (f["start_ts"] // 86400).astype(int)
    by = f.groupby("cid")["pnl"].sum().sort_values(ascending=False)
    day = q(f, "payout", "day")
    stress = {k: q(R[k], "payout")["r"] for k in RUNS}
    checks = {"held t >= 3": h["r"] > 0 and h["t"] >= 3, "30 min t >= 3": m["r"] > 0 and m["t"] >= 3, "both halves": min(z["r"] for z in half) > 0, "without best 5": by.iloc[5:].sum() > 0,
              "t by day >= 2": day["t"] >= 2, "$10 a day": f["pnl"].sum() / days >= 10, "every stress positive": min(stress.values()) > 0}
    say(f"\nhalves {pct(half[0])} / {pct(half[1])}; without best 5 matches ${by.iloc[5:].sum():+.0f} of ${by.sum():+.0f}; by day t {day['t']:+.2f} ({day['m']} days, {(f.groupby('day')['pnl'].sum() > 0).mean():.0%} up)")
    say("  ".join(f"{k}: {'yes' if v else 'NO'}" for k, v in checks.items()))
    say(f"VERDICT: {'PASS' if all(checks.values()) else 'FAIL'}")
    s, a, b = pairs(f)
    o = f.sort_values("ts")
    c = o["pnl"].cumsum()
    say(f"\nhedged pairs: {s:.0%} of contracts, ${a:+.0f}; unhedged leftovers ${b:+.0f}")
    say(f"matches up {(by > 0).mean():.0%}, average winner ${by[by > 0].mean():+.2f}, loser ${by[by <= 0].mean():+.2f}, worst ${by.min():+.2f}; largest drawdown ${(c.cummax().clip(lower=0) - c).max():.0f}")
    x = d[(d["run"] == "the rule") & d["sent"].notna()]
    say(f"orders placed, moved or pulled: {x['sent'].mean():,.0f} a match; median fill {f['contracts'].median():.0f} contracts; average price {100 * (f['contracts'] * f['price']).sum() / f['contracts'].sum():.0f}c")
    (out / "report_study.txt").write_text("\n".join(LINES) + "\n")


if __name__ == "__main__":
    main()
