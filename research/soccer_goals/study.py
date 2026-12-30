"""One rule and three accuracy checks on matches nobody had looked at.

    arch -x86_64 .venv/bin/python -W ignore research/soccer_goals/study.py explore | held

RULE (fixed Dec 30 2026, 11:27 PST, with the HELD prices still downloading and none of them read. Chosen on EXPLORE, 7,391 goals: +6.2c held, t 3.4, and +2.1c sold after 5 minutes, t 1.9, on 359 matches; it is the best of 2,450 resting cells, where about three with
t >= 3 are expected by chance, so it is more likely luck than not):
- Matches: 1,500 random ones of the 10,824 usable matches with kick-off Jan 1 - Sep 30 2026 (fetch.py, seed 7), with their three winner markets, five busiest totals, both-teams-score and every handicap ("wins by 2+") market that traded. A match counts if
  its download succeeded; the test is run once all have been tried.
  (Enlarged Dec 30 2026, 12:26 PST: only 827 of the 1,500 had handicap markets and 76 had a fill, under the 100 needed. Those 76 matches' profit was not shown or computed for anyone. Added, for the trade only: the next matches of the same random order that have a
  handicap market, up to 2,500 with one in all; their winner, five busiest totals and handicap markets. The test is run once more, when all of those have been tried. The accuracy checks stay as read on the first 1,500.)
- Trade: a goal is seen when the totals prices add up to 0.5+ goals more than within the last 3 minutes. At the close of that minute, on every handicap market whose price has risen 3c+ against 4 minutes earlier (either side of the market), with a spread of 2c+,
  bid 5c below that side's best price. The bid stands for the next minute only. Filled if somebody traded past it or the other side's best price reached it. One contract a fill, the series' maker fee, held to the result.
- Main measure: cents a contract at the result, errors by match. PASS: t >= 2.0, above 0 in both halves by kick-off, above 0 without the five best matches, and sold at the real quote 5 minutes after the fill minute (taker fee paid) also above 0.
  At least 100 matches with a fill, otherwise no verdict. Anything else is a FAIL. No other depth, minute or market is tested.
- Accuracy checks (not trades, no pass or fail): the result minus the price 3 minutes after a goal for (1) the scoring team, the draw and the other team over all goals; (2) the draw after an equaliser (EXPLORE +3.8c, t 2.4);
  (3) the other team over all goals with a 3c+ move (EXPLORE 1.7c too dear, t 2.9).
END RULE
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import accuracy as C  # noqa: E402
import rest as R  # noqa: E402

DEPTH, ROSE, BAR, LEAST = -5, .03, 2.0, 100


def orders(d):
    d = d.copy()
    for h in range(1, 32):
        d[f"m{h}_"] = np.where((d[f"a{h}"] - d[f"b{h}"]) <= .1501, (d[f"a{h}"] + d[f"b{h}"]) / 2, np.nan)
    z = R.fills(d[d["kind"] == "SPREAD"], 0, DEPTH)
    return z[z["jump"] >= ROSE]


def verdict(z, mid):
    if z["m"].nunique() < LEAST:
        return f"no verdict: {z['m'].nunique()} matches with a fill", {}
    (h, t), (s, ts), (v, tv) = (R.stat(z, c) for c in ("hold", "sold", "v5"))
    a, b = R.stat(z[z["ko"] <= mid], "hold")[0], R.stat(z[z["ko"] > mid], "hold")[0]
    rest = 100 * z.groupby("m")["hold"].sum().sort_values()[:-5].sum()
    n = dict(held=h, t=t, sold=s, t_sold=ts, mid5=v, t_mid5=tv, first_half=a, second_half=b, without_best5=rest / len(z), fills=len(z), matches=z["m"].nunique())
    return "PASS" if t >= BAR and min(a, b) > 0 and rest > 0 and s > 0 else "FAIL", n


def main(part):
    d = C.load(C.OUT / part)
    s, n = verdict(orders(d), d.drop_duplicates("match")["ko"].median())
    print(f"{part}: {d.m.nunique():,} matches with a goal, {d.drop_duplicates(['match', 'minute']).shape[0]:,} goals\n\nhandicap bid 5c under the best price, the minute after a goal: {s}")
    print("  " + ", ".join(f"{k} {v:+.2f}" if isinstance(v, float) else f"{k} {v}" for k, v in n.items()))
    f = lambda y, m: "{:+.2f}c (t {:+.1f})".format(100 * (q := C.mean(y.to_numpy(), m.to_numpy()))[0], q[0] / q[1])
    if (C.OUT / part / "first.txt").exists():                                    # the accuracy checks were read on the first 1,500 matches
        d = d[d["match"].isin((C.OUT / part / "first.txt").read_text().split())]
    w = d[(d["kind"] == "GAME") & d["m3"].between(.03, .97) & d["pre"].notna()]
    print("\naccuracy, result minus the price 3 minutes after the goal")
    for r in ("scorer wins", "draw", "other wins"):
        x, e, j = w[w["role"] == r], w[(w["role"] == r) & (w["state"] == "equaliser")], w[(w["role"] == r) & ((w["m3"] - w["pre"]).abs() >= .03)]
        print(f"  {r:12} all {f(x.pay - x.m3, x.m)}, after an equaliser {f(e.pay - e.m3, e.m)}, moved 3c+ {f(j.pay - j.m3, j.m)}  {len(x):,} goals")


if __name__ == "__main__":
    main(sys.argv[1])
