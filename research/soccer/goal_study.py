"""Soccer on Polymarket US: resting bids only in the quiet minute after a goal. The one test on the later matches.

    arch -x86_64 .venv/bin/python research/soccer/goal_study.py OUT

RULE (fixed Dec 29 2026 UTC, before any resting-bid design timed by goals was run on a match kicking off from Dec 9 2026.)
Why it might work: a resting bid in soccer loses when a goal runs it over. Right after a goal play stops for about a minute, so another can't happen, while people rush to trade.
Goal = any of the match's three Kalshi mids (team, draw, team) moves 6c+ within 10 seconds, 90+ seconds after the last such move (goals.goals; it also catches penalties and
   red cards). Window = 5 to 60 seconds after that move was seen. In the window, on each of the three Polymarket US yes-no markets, bid for both sides:
   D1: 4c under the average of Kalshi's and Polymarket US's mids;   D2: 2c under the lower of the two mids for that side.
   Both venues' spreads <= 4c, price 15-85c, 0.25s to act, a quote stays while within 1c of its target, lean 1c, 10 contracts a quote, 20 net a market, post-only, no fee,
   held to the result. Simulated fills: tennis_edge/engine.c, strict.
Chosen on matches before Dec 9 (184 with a goal) from 90 designs: D1 +3.8% / +9.3% / +10.1% / +18.8% after 5 s / 5 min / 30 min / at the result (42 matches), D2 +1.6 / +4.2 / +3.5 / +8.8% (57).
   Expect much less. The pooled soccer results of all Dec 3-15 matches had been seen (3c under Kalshi: -0.7%), and real trades by half of the match; none of these designs.
TEST: matches kicking off from Dec 9 2026 00:00 UTC, once. A design PASSES with all of: 5-minute value > 0 with a Holm-adjusted one-sided p < 0.05 over the two, errors by match;
   30-minute value and result > 0; both halves by kick-off > 0 at 5 minutes; > 0 at 5 minutes with a 1-second delay and when only trades past our price fill us;
   and better at 5 minutes than its placebo (the same windows moved 5 minutes later). Under 25 matches with a fill = no verdict. Anything else is a FAIL.
A PASS earns a recording of new soccer matches and a forward test, never money. Dollars a day are reported.
END RULE
"""
import sys
from math import erfc, sqrt
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import goals as G  # noqa: E402
from quotes import DAYS, Q  # noqa: E402

W = dict(goal=1, window=(5, 60))
MAIN = {"D1": dict(anchor="avg", k=.04) | W, "D2": dict(anchor="low", k=.02) | W}
SIDE = {"1s delay": dict(lat=1.0), "only trades past us": dict(through=1), "placebo, 5 min later": dict(window=(305, 360))}
CELLS = MAIN | {f"{n}, {s}": c | v for n, c in MAIN.items() for s, v in SIDE.items()}


def verdict(f):
    """fills -> design: (Holm p, status, checks)."""
    r = {n: Q.roi(f[f.cell == n], "m300") for n in MAIN}
    p = {n: .5 * erfc(a / s / sqrt(2)) for n, (a, s) in r.items()}
    out, run = {}, 0.0
    for i, n in enumerate(sorted(p, key=p.get)):
        run = max(run, min(1.0, p[n] * (len(p) - i)))
        x = f[f.cell == n]
        v = lambda c, col="m300": Q.roi(f[f.cell == c], col)[0]
        st = x.groupby("ev").start.first().sort_values(kind="stable")
        half = [Q.roi(x[x.ev.isin(h.index)], "m300")[0] for h in (st.iloc[:len(st) // 2], st.iloc[len(st) // 2:])]
        ok = {"5 min p": run < .05 and r[n][0] > 0, "30 min": v(n, "m1800") > 0, "result": v(n, "payout") > 0, "halves": min(half) > 0, "1s delay": v(f"{n}, 1s delay") > 0,
              "past us": v(f"{n}, only trades past us") > 0, "beats placebo": r[n][0] > np.nan_to_num(v(f"{n}, placebo, 5 min later"))}
        out[n] = (run, "NO VERDICT" if len(st) < 25 else "PASS" if all(ok.values()) else "FAIL", ok, half)
    return out


def main():
    o = Path(sys.argv[1])
    p, f = G.run(o, "test", CELLS)
    f.to_parquet(o / "test_fills.parquet")
    L = [f"{p.groupby('ev').t.nunique().sum()} goals on {p.ev.nunique()} matches"] + [f"{n:28}{Q.line(f[f.cell == n], DAYS['test'])}" for n in CELLS]
    for n, (h, s, ok, half) in verdict(f).items():
        x = f[f.cell == n]
        L.append(f"{n}: {s}  Holm p {h:.3f}, halves {100 * half[0]:+.1f} / {100 * half[1]:+.1f}%, ${(x.contracts * (x.payout - x.price)).sum() / DAYS['test']:+.0f} a day, checks {ok}")
    print("\n".join(L))
    (o / "report.txt").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    main()
