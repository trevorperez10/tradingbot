"""Capital, exposure and request rate the frozen rule needs, on the test matches (strict fills, quotes kept while within 1c or not).

    arch -x86_64 .venv/bin/python research/triangulation/limits.py OUT ESPORTS_DIR"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net as N  # noqa: E402
import study as S  # noqa: E402


def work(m):
    out = []
    for band in (0.0, 0.01):
        st = {"times": []}
        f = N.simulate(m, **(S.BASE | dict(strict=True, band=band)), stats=st)
        out.append((band, m.cid, m.start_ts, m.g[0]["ts"].iloc[0], m.g[0]["ts"].iloc[-1], f, st["times"]))
    return out


def main():
    with ProcessPoolExecutor(8) as ex:
        r = [x for y in ex.map(work, N.load(Path(sys.argv[2]), "test", exchange_time=True), chunksize=2) for x in y]
    for band in (0.0, 0.01):
        x = [z for z in r if z[0] == band]
        t = np.sort(np.concatenate([np.array(z[6]) for z in x]))
        n1 = pd.Series(np.floor(t)).value_counts()
        waits = []
        for rate in (15, 20):                                                    # one line for everything, at most `rate` requests a second
            k = np.arange(len(t)) / rate
            waits.append(np.maximum.accumulate(t - k) + k - t)
        print("  wait for a free slot at 15 / 20 a second: " + " / ".join(f"none {np.mean(w < .05):.0%}, over 1s {np.mean(w > 1):.1%}, over 5s {np.mean(w > 5):.1%}" for w in waits))
        ev = sorted([(z[3], 1) for z in x] + [(z[4], -1) for z in x])
        live = np.cumsum([e[1] for e in ev])
        # money tied up: unhedged contracts at cost plus both resting bids (10 contracts, about $10 a match) while the match is live
        cash = []
        for z in x:
            held, cost = [0.0, 0.0], [0.0, 0.0]
            for f in z[5]:
                j = f["team"]
                held[j] += f["contracts"]; cost[j] += f["contracts"] * f["price"]
                cash.append((f["ts"], z[1], sum(cost) - min(held)))              # a pair is worth exactly $1 and is released by netting
            cash.append((z[4], z[1], 0.0))
        c = pd.DataFrame(cash, columns=["ts", "cid", "v"]).sort_values("ts")
        c["d"] = c["v"] - c.groupby("cid")["v"].shift().fillna(0)
        tot = c["d"].cumsum()
        print(f"quotes kept within {100 * band:.0f}c: {len(t):,} requests; per second when active: p99 {n1.quantile(.99):.0f}, max {n1.max()}; seconds over 20: {(n1 > 20).mean():.3%} | live matches at once: max {live.max()} | "
              f"net money in positions: p95 ${tot.quantile(.95):.0f}, max ${tot.max():.0f}; + about $10 of resting bids a live match")


if __name__ == "__main__":
    main()
