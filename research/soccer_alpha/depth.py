"""How many contracts already wait at the ask where rule A would offer? Kalshi order books recorded about once a second, kick-offs Dec 3 - 8 (part of EXPLORE). Descriptive.

    arch -x86_64 .venv/bin/python -W ignore research/soccer_alpha/depth.py /var/tmp/soccer/dev"""
import pickle
import sys
from pathlib import Path

import numpy as np


def stretches(k, start, hours=2.2, low=.05, high=.15, wide=.02):
    """[(seconds, size at the ask, spread, bid size)] of every in-play quote that meets rule A. k = [ts, bid, bid size, ask, ask size]"""
    t, b, bs, a, az = k.T
    dt = np.minimum(np.diff(t, append=t[-1]), 60)
    m = (b + a) / 2
    on = (t > start) & (t < start + hours * 3600) & (m >= low - 1e-6) & (m <= high + 1e-6) & (a - b >= wide - 1e-6) & (dt > 0)
    return np.c_[dt, az, a - b, bs][on]


if __name__ == "__main__":
    rows, n, ev = [], 0, set()
    for f in sorted(Path(sys.argv[1]).glob("*.pkl")):
        d = pickle.loads(f.read_bytes())                                    # our own files (research/soccer/quotes.py)
        if d["draw"] or len(d["k0"]) < 50:
            continue
        n += 1
        x = stretches(d["k0"], d["start"])
        if len(x):
            rows.append(x), ev.add(d["ev"])
    x = np.concatenate(rows)
    o = np.argsort(x[:, 1])
    c = np.cumsum(x[o, 0]) / x[:, 0].sum()
    q = [x[o, 1][np.searchsorted(c, p)] for p in (.1, .25, .5, .75, .9)]
    print(f"{n} team markets, {len(rows)} of them in rule A's range at some point, {len(ev)} matches; {x[:, 0].sum() / 3600:.1f} hours in all, {x[:, 0].sum() / 60 / len(ev):.0f} minutes a match")
    print("contracts waiting at the ask, by time: 10% / 25% / half / 75% / 90% at or below", " / ".join(f"{v:,.0f}" for v in q))
    print(f"a quote like this lasts a median {np.median(x[:, 0]):.0f} s; average spread {100 * np.average(x[:, 2], weights=x[:, 0]):.1f}c")
