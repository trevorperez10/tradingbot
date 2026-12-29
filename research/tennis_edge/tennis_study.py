"""Tennis on Polymarket US: resting bids for both players, priced off BOTH venues. The one test on the later matches.

    arch -x86_64 .venv/bin/python research/tennis_edge/tennis_study.py OUT

RULE (fixed Dec 28 2026 UTC, before any file in OUT/test was opened by these scripts.)
Design, chosen on tennis matches starting before Dec 9 2026 (944 markets, 402 with a fill) from about 80 designs tried there: in play, while both venues' best prices are
   at most 4c apart, bid for each player 4c under the LOWER of the two mids (Kalshi, Polymarket US) for that player, rounded down to the cent, only while the two mids
   are within 1c of each other and 15-85c; 0.25s to act; a quote stays while within 1c of its target; lean up to 1c away from what is held; 10 contracts a quote, at most 20
   net a match; post-only; no fee; held to Polymarket US's settlement. Simulated fills: engine.c = net.py strict (join behind the size shown; filled only by real trades).
TEST: the 858 markets starting from Dec 9 2026 00:00 UTC, run once. PASS needs all of:
   1. held return > 0 with t >= 2 (errors by match);   2. value 30 minutes after the fill > 0 with t >= 2;
   3. both halves by start time positive;              4. still positive with a 1s delay, and when only trades past our price fill us.
   FAIL if the held return is <= 0 or its 95% upper bound is under +1%. Anything else is INCONCLUSIVE: a lead for a forward recording, never a pass.
Seen before: on the earlier matches this design held +5.3% (t 3.3), 5 min +3.0%, 30 min +6.4%; expect less, it was picked. On ALL dates, why.py showed 3c under Kalshi
   alone holding +0.7% (second half -0.3%), its split by tour, and real trades 4c under Kalshi keeping +1.0c after 5 minutes. So the later matches are not fully unseen.
   Buying the slower venue, favourites, comebacks and momentum were also tried on the earlier matches and dropped; they are not tested here.
A PASS earns a new recording and a forward test, not money.
END RULE
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import maker as Q  # noqa: E402

RULE = dict(anchor="low", k=.04, agree=.01)
CELLS = {"the rule": RULE, "1s delay": RULE | dict(lat=1.0), "only trades past us": RULE | dict(through=1),
         "3c": RULE | dict(k=.03), "5c": RULE | dict(k=.05), "any gap between venues": dict(anchor="low", k=.04), "off Kalshi alone": dict(anchor="K", k=.04), "off Polymarket US alone": dict(anchor="U", k=.04),
         "25 a quote, 50 net": RULE | dict(size=25.0, net=50.0), "prices 60s old (placebo)": RULE | dict(lat=60.0)}
DAYS = 6.5


def verdict(f):
    x, t = f[f.cell == "the rule"], lambda d, c: (lambda z: z[0] / z[1])(Q.roi(d, c))
    r, se = Q.roi(x)
    st = x.groupby("ev").start.first().sort_values(kind="stable")
    halves = [Q.roi(x[x.ev.isin(h.index)])[0] for h in (st.iloc[:len(st) // 2], st.iloc[len(st) // 2:])]
    ok = [r > 0 and r / se >= 2, Q.roi(x, "m1800")[0] > 0 and t(x, "m1800") >= 2, min(halves) > 0, all(Q.roi(f[f.cell == c])[0] > 0 for c in ("1s delay", "only trades past us"))]
    return ("PASS" if all(ok) else "FAIL" if r <= 0 or r + 1.96 * se < .01 else "INCONCLUSIVE"), ok, halves, r, se


def main():
    o = Path(sys.argv[1])
    f = Q.grid(o, "test", CELLS)
    f.to_parquet(o / "test_fills.parquet")
    L = [f"{n:28}{Q.line(f[f.cell == n], DAYS)}" for n in CELLS]
    v, ok, h, r, se = verdict(f)
    x = f[f.cell == "the rule"]
    pl = (x.contracts * (x.payout - x.price)).groupby(x.ev).sum()
    n = x.groupby(["ev", "j"]).contracts.sum().unstack(fill_value=0)
    L += [f"VERDICT {v}: held {100 * r:+.2f}% +/- {100 * se:.2f}, checks 1-4 {ok}, halves {100 * h[0]:+.1f} / {100 * h[1]:+.1f}%, ${pl.sum() / DAYS:+.0f} a day, {2 * n.min(axis=1).sum() / n.sum().sum():.0%} paired"]
    L += [f"  {k:22}{Q.line(y, DAYS)}" for k, y in x.groupby("tour")] + [f"  {k}            {Q.line(y, 1)}" for k, y in x.groupby(pd.to_datetime(x.start, unit="s").dt.date)]
    print("\n".join(L))
    (o / "report.txt").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
