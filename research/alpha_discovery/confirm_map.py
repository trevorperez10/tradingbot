"""Does the map of who overpays hold on later events? One look.

    arch -x86_64 .venv/bin/python research/alpha_discovery/confirm_map.py [dev]

RULE (fixed Dec 29 2026, after demand.py on DEV and before any premium was computed on HOLD.)
HOLD as in confirm.py. Premium = what a retail opening taker paid minus the leader's mid (global for esports, Kalshi for other sports; leader spread at most 4c), cents, at most
100 contracts a print, errors by event. Four statements, each needs its own bar; p-values Holm-adjusted over the four, one-sided, 0.05.
 M1 Esports after the start: premium at 17-23 UTC minus premium at 5-11 UTC > 0.
 M2 Esports after the start: Valorant's premium minus the other games' > 0.
 M3 College basketball (men and women) before the start: premium minus the NFL's before the start > 0.
 M4 College basketball before the start: what resting orders keep against ALL takers (US mid 5 minutes later, at most 10 contracts a print) > 0, with the Kalshi mid 5 minutes
    later also > 0.
A pass means the pattern persists. It is not a profit test: whether our own quote would have been the one filled is not measured here.
END RULE
"""
import sys
from math import erfc, sqrt
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import cl, kept, load  # noqa: E402

part = "dev" if "dev" in sys.argv else "hold"


def prem(d):
    r = d[(d["tc"] == "open") & d["fair"].notna() & (d["la"] - d["lb"] <= 0.04)].copy()
    r["p"], r["q"] = 100 * (r["fair"] - r["px"]), r["qty"].clip(upper=100)       # paid - taker's fair = (1 - px) - (1 - fair)
    r["hr"] = (r["t"] // 3600) % 24
    return r


def diff(a, b):
    x, y = cl(a["q"] * a["p"], a["q"], a["ev"]), cl(b["q"] * b["p"], b["q"], b["ev"])
    return x, y, (x[0] - y[0]) / np.hypot(x[1], y[1])


def say(n, x, y, t, what):
    print(f"{n} {what}: {x[0]:+.2f} ({x[2]} events) vs {y[0]:+.2f} ({y[2]}); difference {x[0] - y[0]:+.2f} (t {t:+.1f})")


e, s = load("esports", part), load("sports", part)
r = prem(e)
r = r[r["t"] >= r["start_ts"]]
x, y, t1 = diff(r[r["hr"] >= 17], r[r["hr"].between(5, 11)])
say("M1", x, y, t1, "17-23 UTC vs 5-11 UTC")
val = r["grp"].astype(str).str.contains("val", case=False)
x, y, t2 = diff(r[val], r[~val])
say("M2", x, y, t2, "Valorant vs others")
q = prem(s)
q = q[q["t"] < q["start_ts"]]
cb = q["grp"].isin(["ncaamb", "ncaawb"])
x, y, t3 = diff(q[cb], q[q["grp"] == "nfl"])
say("M3", x, y, t3, "college basketball vs NFL, before the start")
m = s[s["grp"].isin(["ncaamb", "ncaawb"]) & (s["t"] < s["start_ts"])]
a, l, z = kept(m, "u300", 10), kept(m, "l300", 10), kept(m, "payout", 10)
t4 = a[0] / a[1]
print(f"M4 kept by resting orders before college basketball: US mid {a[0]:+.2f} (t {t4:+.1f}, {a[2]} events), Kalshi mid {l[0]:+.2f} (t {l[0] / l[1]:+.1f}), result {z[0]:+.2f} (t {z[0] / z[1]:+.1f})")
ps = [erfc(t / sqrt(2)) / 2 for t in (t1, t2, t3, t4)]
o, run = np.argsort(ps), 0.0
adj = [0.0] * 4
for i, k in enumerate(o):
    run = max(run, min(1.0, ps[k] * (4 - i)))
    adj[k] = run
for k, p in enumerate(adj):
    print(f"M{k + 1} Holm p {p:.4f}", "SUPPORTED" if p < .05 and (k != 3 or l[0] > 0) else "NOT SUPPORTED")
