"""Do three "when to stand aside" filters improve the esports hedged quotes? One run on the newer matches.

    arch -x86_64 .venv/bin/python research/tennis_edge/timing_study.py OUT

RULE (fixed Dec 28 2026 UTC, before any filter was run on a match starting from Dec 13 2026.)
Base = the 3c two-sided esports rule priced off global Polymarket (0.25s, band 1c, lean 1c, 10 a quote, 20 net, 15-85c), strict simulated fills, no request limit. Filters,
   chosen among about 24 variants on 421 matches starting before Dec 13 2026, each added alone:
   A. pull both bids while the five best levels of the Polymarket US book hold under 50% of their 2-minute median size;
   B. bid only while global's and Polymarket US's mids are within 2c of each other (and the US spread is at most 4c);
   C. pull both bids for 2 seconds after either venue's mid moves 2c+ within a second.
TEST: matches starting from Dec 13 2026 00:00 UTC. For each filter, its return minus the base's on the same matches, errors by match. A filter PASSES if the 30-minute
   difference is > 0 with a Holm-adjusted one-sided p < 0.05 over the three, and the held-to-result difference is > 0. Dollars a day are reported, not tested.
Seen before: the base's own results on these matches (+2.5% held). No filter was. On the older matches the 30-minute gains were A +1.4, B +2.2, C +0.6 points.
A PASS changes nothing by itself: the frozen strategy and its forward test stay as they are, and a filter would need its own forward test.
END RULE
"""
import sys
from math import erfc, sqrt
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import esports as E  # noqa: E402

F = {"the rule": {}, "A book under 50%": dict(deep=.5), "B venues within 2c": dict(agree=.02), "C pause 2s after a jump": dict(pause=E.BOTH)}
DAYS = 13.5


def verdicts(d):
    """d: filter -> ((30-min difference, se), (result difference, se)). Holm over the filters."""
    p = {n: .5 * erfc(a / s / sqrt(2)) for n, ((a, s), _) in d.items()}
    out, run = {}, 0.0
    for i, n in enumerate(sorted(p, key=p.get)):
        run = max(run, min(1.0, p[n] * (len(p) - i)))
        out[n] = (run, "PASS" if run < .05 and d[n][0][0] > 0 and d[n][1][0] > 0 else "FAIL")
    return out


if __name__ == "__main__":
    o = Path(sys.argv[1])
    f = E.run(o, "test", F)
    f.to_parquet(o / "timing_test.parquet")
    E.table(f, DAYS)
    d = {n: (E.versus(f, n, "m1800"), E.versus(f, n)) for n in F if n != "the rule"}
    for n, (p, v) in verdicts(d).items():
        print(f"{n}: Holm p {p:.3f} {v}")
    for n in F:
        x = f[f.cell == n]
        five = E.versus(f, n, "m300") if n != "the rule" else (0, 1)
        print(f"{n:26} ${(x.contracts * (x.payout - x.price)).sum() / DAYS:+.0f} a day, {x.groupby('ev').sent.first().mean():.0f} requests a match, 5-min difference {100 * five[0]:+.2f} ({five[0] / five[1]:+.1f})")
