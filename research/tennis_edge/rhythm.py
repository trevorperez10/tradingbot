"""When do tennis prices jump? Hazard of a 2c+ move in the next 5s by time since the last one, and by what the book shows. Descriptive, OUT PART."""
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

np.seterr(divide="ignore", invalid="ignore")
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from look import at  # noqa: E402

BIN = [0, 2, 5, 10, 15, 20, 25, 30, 40, 50, 60, 80, 100, 130, 200, 400, 1e9]


def rows(f):
    d = pickle.loads(Path(f).read_bytes())
    u = d["us"]
    ts, b, a = u[:, 0], u[:, 2], u[:, 12]
    mid, depth = (np.nan_to_num(b) + np.nan_to_num(a, nan=1)) / 2, np.nansum(u[:, 7:12], 1) + np.nansum(u[:, 17:22], 1)
    j = np.flatnonzero(np.abs(mid - at(ts, mid, ts - 1.0)) >= .02 - 1e-9)
    if len(j) < 20 or ts[-1] - d["start"] < 600:
        return None
    jt = ts[j]
    jt = jt[np.r_[True, np.diff(jt) > 3]]                          # one event per burst
    t = np.arange(max(d["start"], jt[0] + 1), jt[-1], 1.0)
    i, m = np.searchsorted(jt, t, side="right") - 1, at(ts, mid, t)
    nxt = jt[np.minimum(i + 1, len(jt) - 1)] - t
    dep, ref = at(ts, depth, t), pd.Series(at(ts, depth, t)).rolling(120, min_periods=30).median().to_numpy()
    tr = d["tr"]
    c = np.r_[0, np.cumsum(tr[:, 2])]
    vol = c[np.searchsorted(tr[:, 0], t, side="right")] - c[np.searchsorted(tr[:, 0], t - 5, side="right")]
    n = lambda w: np.searchsorted(ts, t, side="right") - np.searchsorted(ts, t - w, side="right")
    return pd.DataFrame(dict(ev=d["ev"], since=t - jt[i], hit=nxt <= 5, hit1=nxt <= 1, mid=m, spread=at(ts, a - b, t), dep=dep / ref, vol=vol, upd=n(3) / 3, base=n(60) / 60))[(m > .15) & (m < .85)]


if __name__ == "__main__":
    o, part = Path(sys.argv[1]), sys.argv[2]
    with ProcessPoolExecutor(8) as ex:
        d = pd.concat([x for x in ex.map(rows, sorted((o / part).glob("*.pkl")), chunksize=4) if x is not None])
    d.to_parquet(o / f"rhythm_{part}.parquet")
    print(f"{d.ev.nunique()} matches, {len(d):,} seconds in play; a 2c+ jump starts in the next 5s: {d.hit.mean():.1%}")
    s = lambda k, q: d.groupby(pd.cut(k, q, right=False), observed=True).agg(share=("hit", lambda x: len(x) / len(d)), jump5=("hit", "mean"), jump1=("hit1", "mean")).round(3).T.to_string()
    for name, k, q in (("seconds since the last jump", d.since, BIN), ("spread (c)", d.spread * 100, [0, 1.5, 2.5, 3.5, 5.5, 100]), ("depth vs its 2-min median", d.dep, [0, .1, .25, .5, .75, 1.25, 2, 1e9]),
                       ("contracts traded in 5s", d.vol, [0, 1e-9, 50, 500, 5000, 1e9]), ("book updates a second vs last minute", d.upd / d.base, [0, .1, .3, .6, 1, 2, 4, 1e9])):
        print(f"\n{name}\n{s(k, q)}")
