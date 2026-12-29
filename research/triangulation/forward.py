"""Hedged quoting, forward: matches that had not been played when the rule was fixed.

    python research/pmus_reversal_fetch.py root@HOST DIR 2026-12-28 2100-01-01
    arch -x86_64 .venv/bin/python research/triangulation/forward.py DIR

RULE (fixed Dec 27 2026 ~02:05 UTC, before any match it counts had started.)
Matches: every settled CS2 / Dota 2 / LoL / Valorant match in the sub-second log starting from 2026-12-28 00:00 UTC.
Strategy: budget.py's "15 a second, 3c, within 1c": bids of 10 contracts on both teams at floor_cent(global mid - 3c - lean), lean 1c x net held / 20,
   left alone while within 1c of the target, 15 requests a second shared by all matches, landing 0.25s after they are sent, at most 20 net a match,
   global mid 15-85c with a spread <= 4c, held to the result. Strict fills, trades at the exchange's time.
Look: once, at the first 300 matches with a fill, or at the matches started by 2027-01-31 if that comes first (then at least 150, else no verdict).
PASS needs all of: held return > 0 with t >= 2.5 (errors by match); value at global's price 30 minutes later > 0 with t >= 2; both halves positive
   (held); $10+ a day. Anything else is a FAIL. Before the look only the number of matches is printed.
A PASS is about simulated fills. It can't show whether real resting orders get these fills; only a small real-money pilot can, and that is the
   user's decision.
END RULE
"""

from __future__ import annotations

import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import budget as B  # noqa: E402
import net as N  # noqa: E402
import study as S  # noqa: E402

FROM, LAST = 1798416000.0, 1801440000.0                             # 2026-12-28, end of 2027-01-31 (UTC)
LOOK, LEAST = 300, 150
CELL = B.CELLS["15 a second, 3c, within 1c"]


def verdict(f: pd.DataFrame, now: float) -> tuple[str, dict]:
    """Fills (cid, start_ts, team, price, contracts, payout, m1800) -> (status, checks)."""
    st = f.groupby("cid")["start_ts"].first().sort_values(kind="stable") if len(f) else pd.Series(dtype=float)
    st = st[(st >= FROM) & (st < LAST)].iloc[:LOOK]
    if len(st) < LOOK and now < LAST + 86400:
        return f"collecting: {len(st)} of {LOOK} matches", {}
    if len(st) < LEAST:
        return f"no verdict: only {len(st)} matches", {}
    x = f[f["cid"].isin(st.index)]
    h, m = S.q(x, "payout"), S.q(x, "m1800")
    half = [S.q(x[x["cid"].isin(z.index)], "payout")["r"] for z in (st.iloc[:len(st) // 2], st.iloc[len(st) // 2:])]
    day = (x["contracts"] * (x["payout"] - x["price"])).sum() / max((st.iloc[-1] - FROM) / 86400, 1)
    checks = {f"held {S.pct(h)}": h["r"] > 0 and h["t"] >= 2.5, f"30 min {S.pct(m)}": m["r"] > 0 and m["t"] >= 2, f"halves {100 * half[0]:+.1f}% / {100 * half[1]:+.1f}%": min(half) > 0, f"${day:+.1f} a day": day >= 10}
    return "PASS" if all(checks.values()) else "FAIL", checks


def work(ms):
    return B.simulate_day(ms, **CELL)[0]


def main():
    by = {}
    for m in N.load(Path(sys.argv[1]), "all", exchange_time=True):
        if m.start_ts >= FROM:
            by.setdefault(int((m.start_ts - 6 * 3600) // 86400), []).append(m)
    with ProcessPoolExecutor(8) as ex:
        f = pd.DataFrame([r for x in ex.map(work, by.values()) for r in x])
    s, checks = verdict(f, time.time())
    print(s)
    for k, v in checks.items():
        print("  ", k, "yes" if v else "NO")


if __name__ == "__main__":
    main()
