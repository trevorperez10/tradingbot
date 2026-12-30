"""Idea 8: bets that are already won but still trade under $1 until the final whistle. The clean case is "player X to score" after he has scored: no player is ever a 90% chance beforehand.

    arch -x86_64 .venv/bin/python research/soccer_deep/decided.py OUT explore

From every trade of trades.py's sample. A market counts as decided from its first trade at 92c+ in play; trading starts `wait` seconds later (time for a video review)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import trades as T  # noqa: E402


def decided(t, wait=0, level=.92):
    t = t[(t["ts"] >= t["ko"]) & (t["ts"] <= t["close"])].sort_values("ts", kind="stable")
    first = t[t["yes"] >= level].groupby("ticker")["ts"].first()
    t = t.assign(at=t["ticker"].map(first))
    return t[t["ts"] >= t["at"] + wait]


def main(o, part):
    t = T.load(o, part)
    for k in ("GOAL", "FIRSTGOAL", "FTTS", "AST", "SOA"):
        for wait in (60, 300):
            x = decided(t[t["kind"] == k], wait)
            if x.empty:
                continue
            m = x.drop_duplicates("ticker")
            lost = m[m["win"] == 0]
            print(f"{k:10} {wait:3}s after: {len(m):4} markets on {m['match'].nunique():3} matches, {len(lost)} lost {lost['ticker'].tolist()[:4]}")
            fee = .07 * x["yes"] * (1 - x["yes"])
            for n, y, pnl in (("bought by takers (fee paid)", x["buy"], x["win"] - x["yes"] - fee), ("sold into resting bids (no fee)", ~x["buy"], x["win"] - x["yes"])):
                for lo, hi in ((0, .95), (.95, .975), (.975, .985), (.985, 1.0)):
                    z = y & (x["yes"] > lo) & (x["yes"] <= hi)
                    if z.sum():
                        print(f"      {n:32}{lo:.3f}-{hi:.3f}: {x.qty[z].sum():9,.0f} contracts, {x.match[z].nunique():3} matches, ${(x.qty * pnl)[z].sum():+8,.0f} in all, {100 * (x.qty * pnl)[z].sum() / x.qty[z].sum():+.2f}c each")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
