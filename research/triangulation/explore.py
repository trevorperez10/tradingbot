"""Discovery tables for study.py: matches starting BEFORE Dec 13 2026 only. Later matches are dropped on load.

    arch -x86_64 .venv/bin/python research/triangulation/explore.py OUT"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

SPLIT = datetime(2026, 12, 13, tzinfo=timezone.utc).timestamp()


def cl(p, c, g):
    """Pooled return with match-clustered error."""
    p, c = np.asarray(p, float), np.asarray(c, float)
    if not len(p):
        return dict(r=np.nan, se=np.nan, t=np.nan, m=0, n=0)
    r = p.sum() / c.sum()
    e = pd.Series(p - r * c).groupby(np.asarray(g)).sum()
    se = np.sqrt((e ** 2).sum()) / c.sum() if len(e) > 1 else np.nan
    return dict(r=r, se=se, t=r / se if se else np.nan, m=len(e), n=len(p))


def ret(d, col, qty=None):
    d = d[d["px"].notna() & d[col].notna()]
    q = 1.0 if qty is None else d[qty]
    c = q * (d["px"] + d["fee"])
    return cl(q * d[col] - c, c, d["cid"])


def line(q):
    return f"{100 * q['r']:+6.2f} +/-{100 * q['se']:5.2f} (t{q['t']:+5.1f}, {q['m']:4} m, {q['n']:5})"


def main():
    d = pd.read_parquet(Path(sys.argv[1]) / "attempts.parquet")
    d = d[d["start_ts"] < SPLIT]
    print("DISCOVERY", d["cid"].nunique(), "matches; return on cost, 1 contract an attempt, full fee")
    for (phase, venue), x in d.groupby(["phase", "venue"]):
        print(f"\n{phase} / buy on {'Polymarket US' if venue == 'U' else 'Kalshi'}{'':12}{'30 min later':38}{'held to the result':38}")
        for ref in ("both", "global", "peer"):
            y = x[x["ref"] == ref]
            for lo, hi in ((.02, .04), (.04, .06), (.06, .10), (.10, .2), (.2, 9), (.04, 9)):
                z = y[(y["edge"] >= lo) & (y["edge"] < hi)]
                print(f"  {ref:7} edge {100 * lo:3.0f}-{100 * min(hi, .99):3.0f}%  filled {z['px'].notna().mean():4.0%}  {line(ret(z, 'm1800'))}   {line(ret(z, 'payout'))}")


if __name__ == "__main__":
    main()
