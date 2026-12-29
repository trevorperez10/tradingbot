"""Does pausing for 2 seconds after a jump improve the esports hedged quotes on matches that had not been played when the rule was fixed?

    python research/pmus_reversal_fetch.py root@HOST DIR 2026-12-29 2100-01-01
    arch -x86_64 .venv/bin/python research/tennis_edge/pause_forward.py DIR

RULE (fixed Dec 28 2026 ~17:35 UTC, before any match it counts had started.)
Matches: every settled CS2 / Dota 2 / LoL / Valorant match in the sub-second log starting from 2026-12-29 00:00 UTC.
Base = the 3c two-sided esports rule priced off global Polymarket (0.25s, band 1c, lean 1c, 10 a quote, 20 net, 15-85c), strict simulated fills, no request limit.
PAUSE = the same, with both bids pulled for 2 seconds after either venue's mid moves 2c+ within a second (filter C of timing_study.py, unchanged).
Measure: PAUSE's return minus the base's on the same matches, errors by match, valuing fills at global's price 5 minutes later (main), 30 minutes later, and at the result.
Look: once, at the first 300 matches where the base has a fill, or at the matches started by 2027-01-31 if that comes first (then at least 150, else no verdict).
PASS needs all of: 5-minute difference with t >= 2; 30-minute difference > 0; held-to-result difference > 0. Anything else is a FAIL. Before the look only the number
   of matches is printed. Dollars a day, requests, each game, both halves and a 1-second delay are reported at the look and decide nothing.
Why 5 minutes: over 713 earlier matches the gain was +1.3 points at 5 minutes (t 4.9; +1.3 before Dec 13, +1.2 after), +0.9 at 30 minutes (t 2.2) and +0.7 at the result
   (t 1.7). At 300 matches only the first can be told from luck; the other two are checks that it doesn't reverse. The filter was chosen among about 24 on those matches.
A PASS is about simulated fills and changes nothing by itself: the frozen strategy, its forward test and the shadow bot stay as they are. Using the pause is the user's decision.
END RULE
"""
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import esports as E  # noqa: E402
import maker as Q  # noqa: E402

FROM, LAST = 1798502400.0, 1801440000.0                             # 2026-12-29, end of 2027-01-31 (UTC)
LOOK, LEAST = 300, 150
BASE, PAUSE = "the rule", "pause"
CELLS = {BASE: {}, PAUSE: dict(pause=[("us", 2), ("g", 2)])}
SLOW = {BASE: dict(lat=1.0), PAUSE: dict(pause=[("us", 2), ("g", 2)], lat=1.0)}


def counted(f):
    """The first LOOK matches, by start, where the base has a fill."""
    b = f[f.cell == BASE]
    st = b.groupby("ev").start.first().sort_values(kind="stable")
    return st[(st >= FROM) & (st < LAST)].iloc[:LOOK]


def verdict(f, now):
    """Fills of both cells -> (status, checks, the matches counted)."""
    st = counted(f) if len(f) else pd.Series(dtype=float)
    if len(st) < LOOK and now < LAST + 86400:
        return f"collecting: {len(st)} of {LOOK} matches", {}, st
    if len(st) < LEAST:
        return f"no verdict: only {len(st)} matches", {}, st
    x = f[f.ev.isin(st.index)]
    checks = {}
    for nm, col, bar in (("5 min", "m300", 2), ("30 min", "m1800", None), ("result", "payout", None)):
        d, se = E.versus(x, PAUSE, col)
        checks[f"{nm} {100 * d:+.2f} points (t {d / se:+.1f})"] = d > 0 and (bar is None or d / se >= bar)
    return "PASS" if all(checks.values()) else "FAIL", checks, st


def details(f, slow, st):
    days = max((st.iloc[-1] - FROM) / 86400, 1)
    x = f[f.ev.isin(st.index)]
    E.table(x, days)
    for n in CELLS:
        y = x[x.cell == n]
        print(f"{n:10} ${(y.contracts * (y.payout - y.price)).sum() / days:+.0f} a day, {y.groupby('ev').sent.first().mean():.0f} requests a match")
    h = len(st) // 2
    parts = [("first half", x[x.ev.isin(st.index[:h])]), ("second half", x[x.ev.isin(st.index[h:])]), *x.groupby("tour"), ("1s delay", slow[slow.ev.isin(st.index)])]
    for n, y in parts:
        if set(y.cell) == set(CELLS):
            d, se = E.versus(y, PAUSE, "m300")
            print(f"  {n:12} 5-min difference {100 * d:+.2f} ({d / se:+.1f}), {y.ev.nunique()} matches")


def main():
    d = Path(sys.argv[1])
    E.build(d, [d])
    f = E.run(d, "test", CELLS)
    s, checks, st = verdict(f, time.time())
    print(s)
    for k, v in checks.items():
        print("  ", k, "yes" if v else "NO")
    if checks:
        details(f, E.run(d, "test", SLOW), st)


if __name__ == "__main__":
    main()
