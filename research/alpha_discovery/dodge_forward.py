"""Do hedged esports quotes earn more when they stand aside for connected traders, on matches that had not been played when the rule was fixed?

    python research/pmus_reversal_fetch.py root@HOST DIR 2026-12-31 2100-01-01
    arch -x86_64 .venv/bin/python research/alpha_discovery/dodge_forward.py labels root@HOST DIR
    arch -x86_64 .venv/bin/python research/alpha_discovery/dodge_forward.py DIR

RULE (fixed Dec 29 2026, before any match it counts had started.)
Matches: every settled CS2 / Dota 2 / LoL / Valorant match in the sub-second log starting from 2026-12-31 00:00 UTC.
Base = the 3c two-sided esports rule, exactly as in pause_forward.py. DODGE = the same, each bid pulled while the model in dodge_model.json (fitted on matches before Dec 15, cut-off = its median
score there) says a connected trader is likely to be the next to hit it. PLACEBO = pulled for the same share of the time by the same scores moved half the match along. All in dodge.py, unchanged.
Look: once, at the first 300 matches where the base has a fill, or at the matches started by 2027-01-31 if that comes first (then at least 150, else no verdict). Not before the looks of
   triangulation/forward.py and pause_forward.py, which use many of the same matches. Before the look only the number of matches is printed.
PASS needs all of, errors by match on the same matches:
 1 DODGE minus base, fills valued at global's price 5 minutes later, as a share of money staked: t >= 2.
 2 The same difference 30 minutes later > 0, and at the result > 0.
 3 DODGE minus PLACEBO at 5 minutes: t >= 2.
 4 DODGE's 5-minute dollars at least 80% of the base's.
Anything else is a FAIL. No verdict if fewer than 90% of those matches' trades carry a usable label field (the exchange may drop it). The 1-second delay, each game, both halves, the share of
   connected fills and requests a match are reported at the look and decide nothing.
Seen before fixing it: Dec 2-14 (fitted on) +1.9 / +2.2 / +2.3 points at 5 minutes / 30 minutes / the result, dollars 80% of the base's; Dec 15-26 (252 matches, not fitted, but the idea came from
   their fills) +2.5 (t 4.1) / +3.2 (t 3.0) / +3.1 (t 3.1), dollars about equal, placebo +0.2 (t 0.5); there the first half gained nothing at 5 minutes and the second +4.4.
A PASS is about simulated fills and changes nothing by itself: the frozen strategy, its forward tests and the shadow bot stay as they are. Using the filter is the user's decision.
END RULE
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dodge as D  # noqa: E402

FROM, LAST = 1798675200.0, 1801440000.0                             # 2026-12-31, end of 2027-01-31 (UTC)
LOOK, LEAST, KEEP, LABELLED = 300, 150, 0.8, 0.9


def counted(f):
    """The first LOOK matches, by start, where the base has a fill."""
    st = f[f.cell == D.BASE].groupby("ev").start.first().sort_values(kind="stable")
    return st[(st >= FROM) & (st < LAST)].iloc[:LOOK]


def versus(f, a, b, col):
    """Return of cell a minus cell b on the same matches, and its joint error by match."""
    x, y = f[f.cell == a], f[f.cell == b]
    ra, rb = D.Q.roi(x, col)[0], D.Q.roi(y, col)[0]
    e = lambda z, r: (z.contracts * (z[col] - z.price * (1 + r))).groupby(z.ev).sum() / (z.contracts * z.price).sum()
    return ra - rb, float(np.sqrt((e(x, ra).sub(e(y, rb), fill_value=0) ** 2).sum()))


def verdict(f, now, labelled=1.0):
    """Fills of the three cells -> (status, checks, the matches counted)."""
    st = counted(f) if len(f) else pd.Series(dtype=float)
    if len(st) < LOOK and now < LAST + 86400:
        return f"collecting: {len(st)} of {LOOK} matches", {}, st
    if len(st) < LEAST:
        return f"no verdict: only {len(st)} matches", {}, st
    if labelled < LABELLED:
        return f"no verdict: only {labelled:.0%} of trades carry the label field", {}, st
    x = f[f.ev.isin(st.index)]
    if set(x.cell) != {D.BASE, D.DODGE, D.PLACEBO}:
        return "FAIL", {"the filter never traded": False}, st
    checks = {}
    for nm, other, col, bar in (("5 min, vs the rule", D.BASE, "m300", 2), ("30 min, vs the rule", D.BASE, "m1800", None), ("result, vs the rule", D.BASE, "payout", None), ("5 min, vs the placebo", D.PLACEBO, "m300", 2)):
        d, se = versus(x, D.DODGE, other, col)
        checks[f"{nm} {100 * d:+.2f} points (t {d / se:+.1f})"] = bool(d > 0 and (bar is None or d / se >= bar))
    usd = {c: (y.contracts * (y.m300 - y.price)).sum() for c, y in x.groupby("cell")}
    checks[f"5-min dollars {usd[D.DODGE]:.0f} against {usd[D.BASE]:.0f}"] = bool(usd[D.DODGE] >= KEEP * usd[D.BASE])
    return "PASS" if all(checks.values()) else "FAIL", checks, st


def fetch_labels(host, d):
    """The trader label of every trade of the fetched matches (read-only on the server)."""
    day = time.strftime("%Y-%m-%d", time.gmtime(float(pd.read_csv(d / "links.csv.gz").pipe(lambda x: x[x["slug"].notna()])["start_ts"].astype(float).min())))
    sql = f""".headers on
.mode csv
SELECT t.ts, t.ex_ts, t.slug, t.price, t.qty, t.taker_intent FROM mm_links k CROSS JOIN mm_us_trades t ON t.slug = k.slug WHERE k.start_ts >= strftime('%s', '{day}');
.print #done
"""
    with open(d / "labels.csv.gz", "wb") as f:
        subprocess.run(["ssh", host, "set -o pipefail; nice -n 15 sqlite3 'file:/var/lib/tradingbot/mm.db?mode=ro' | nice -n 15 gzip -1"], input=sql.encode(), stdout=f, check=True)
    import gzip
    with gzip.open(d / "labels.csv.gz", "rt") as f:
        n, last = 0, ""
        for last in f:
            n += 1
    if last.strip() != "#done":
        raise SystemExit("labels: truncated")
    print("labels", n - 2, "rows")


def main():
    if sys.argv[1] == "labels":
        return fetch_labels(sys.argv[2], Path(sys.argv[3]))
    d = Path(sys.argv[1])
    D.E.build(d, [d])
    T, S, model = D.labels(d / "labels.csv.gz"), D.slugs(d), json.loads(D.MODEL.read_text())
    fs = sorted((d / "es").glob("*.pkl"))
    f = D.run(fs, T, S, model)
    st = counted(f) if len(f) else pd.Series(dtype=float)
    z = [T[S[e]]["taker_intent"].notna().mean() for e in st.index]
    s, checks, st = verdict(f, time.time(), float(np.mean(z)) if z else 1.0)
    print(s)
    for k, v in checks.items():
        print("  ", k, "yes" if v else "NO")
    if checks:
        days = max((st.iloc[-1] - st.iloc[0]) / 86400, 1)
        x, slow = f[f.ev.isin(st.index)], D.run(fs, T, S, model, lat=1.0)
        h = len(st) // 2
        for n, y in [("all", x), ("first half", x[x.ev.isin(st.index[:h])]), ("second half", x[x.ev.isin(st.index[h:])]), *x.groupby("tour"), ("1s delay", slow[slow.ev.isin(st.index)])]:
            print(n)
            D.report(y, days)


if __name__ == "__main__":
    main()
