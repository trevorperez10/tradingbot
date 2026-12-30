"""What was visible before a trade that tells a resting order whether the trade will be good or bad for it? Univariate buckets, DEV events only unless `hold`.

    arch -x86_64 .venv/bin/python research/alpha_discovery/before.py esports|sports [hold]

One row per taker order and price (at most 10 contracts counted). Every feature uses only what was known before the order: the last book, the leader, earlier trades."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load, show, table  # noqa: E402

pd.set_option("display.width", 250)


SEEN = 0.25


def x_minus(x):
    return x - SEEN


def features(d: pd.DataFrame) -> pd.DataFrame:
    d = d.sort_values(["slug", "t"], kind="stable").reset_index(drop=True)
    d["pro"] = (d["tc"] == "pro").astype(float)
    # only trades at least SEEN seconds old: later rows of the same order would give its own label away (that leak made a first version look far too good)
    t, pro, team = d["t"].to_numpy(float), d["pro"].to_numpy() == 1, d["team"].to_numpy()
    for c in ("since_pro", "since_ret", "pro_share_sofar"):
        d[c] = np.nan
    out = {c: np.full(len(d), np.nan) for c in ("since_pro", "since_ret", "pro_share_sofar")}
    for ix in d.groupby("slug", observed=True).indices.values():
        x, p, q = t[ix], pro[ix], x_minus(t[ix])
        n = np.searchsorted(x, q, side="right")
        cs = np.r_[0, np.cumsum(p)]
        out["pro_share_sofar"][ix] = np.where(n >= 20, cs[n] / np.maximum(n, 1), np.nan)
        for j in (0, 1):
            w = team[ix] == j
            for c, k in (("since_pro", p), ("since_ret", ~p)):
                h = x[w & k]
                i = np.searchsorted(h, q[w], side="right") - 1
                out[c][ix[w]] = np.where(i >= 0, x[w] - (h[np.maximum(i, 0)] if len(h) else np.nan), np.nan)
    for c, v in out.items():
        d[c] = v
    d["discount"] = 100 * (d["fair"] - d["px"])                                  # how far under the leader the maker bought
    d["lead_move"] = 100 * (d["fair"] - d["lead10"])                             # leader's move for the maker's team, last 10s
    d["spread_c"] = 100 * (d["other"] - d["best"])
    d["imb"] = d["q_own"] / (d["q_own"] + d["q_opp"])
    d["dimb"] = d["d_own"] / (d["d_own"] + d["d_opp"])
    d["depth"] = d["d_own"] + d["d_opp"]
    d["mins"] = (d["t"] - d["start_ts"]) / 60
    d["lead_spread"] = 100 * (d["la"] - d["lb"])
    d["hour"] = ((d["t"] // 3600) % 24)
    return d


BINS = dict(discount=[-99, -3, -1, 0, 1, 2, 3, 5, 99], lead_move=[-99, -3, -1, -.01, .01, 1, 3, 99], spread_c=[0, 1.01, 2.01, 3.01, 5.01, 99], imb=[0, .1, .3, .5, .7, .9, 1],
            dimb=[0, .1, .3, .5, .7, .9, 1], since_pro=[0, 1, 5, 30, 300, 1e9], since_ret=[0, 1, 5, 30, 300, 1e9], pro_share_sofar=[-1, .05, .1, .2, .3, .5, 1],
            mins=[-1e9, -1440, -360, -60, -10, 0, 30, 60, 120, 1e9], depth=[0, 100, 500, 2000, 10000, 1e9], hour=[-1, 5, 11, 17, 23])

if __name__ == "__main__":
    kind, part = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "dev"
    d = features(load(kind, part))
    d = d[d["open"] == 1]
    print(kind, part, f"{len(d):,}; cents a contract kept by the maker, at most 10 a print")
    for f, b in BINS.items():
        t = table(d.assign(**{f: pd.cut(d[f], b)}), [f], cols=("u5", "u300", "l300", "u1800", "payout"), cap=10)
        t["pro_taker_share"] = d.groupby(pd.cut(d[f], b), observed=True)["pro"].mean().reindex(t[f]).to_numpy()
        show(f, t)
