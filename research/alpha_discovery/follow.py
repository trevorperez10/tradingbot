"""Buy the same team at the ask half a second after a labelled taker order, or bid for it. DEV events only.

    arch -x86_64 .venv/bin/python research/alpha_discovery/follow.py esports|sports"""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import A, CLS, cl  # noqa: E402


def one(a):
    s, x = a
    f = A / "bbo" / f"{s}.parquet"
    if not f.exists():
        return None
    b = pd.read_parquet(f)
    t, bid, ask, op = (b[c].to_numpy(float) for c in ("t", "bid", "ask", "open"))
    mid = (np.nan_to_num(bid, nan=0.) + np.nan_to_num(ask, nan=1.)) / 2
    tt, up = x["t"].to_numpy(float), (x["team"] != x["long"]).to_numpy()       # taker long the long team
    i = np.searchsorted(t, tt + 0.5, side="right") - 1
    cost = np.where(up, ask[i], 1 - bid[i])
    k5 = np.searchsorted(t, tt + 300, side="right") - 1
    v = np.where(tt + 300 > t[-1], 1 - x["payout"], np.where(up, mid[k5], 1 - mid[k5]))
    fee = 0.0695 * cost * (1 - cost)
    return x.assign(cost=cost, gain5=100 * (v - cost), gross=100 * (1 - x["payout"] - cost), fee=100 * fee, ok=(op[i] == 1) & (cost > .05) & (cost < .95))


if __name__ == "__main__":
    kind = sys.argv[1]
    d = pd.read_parquet(A / f"{kind}_dev.parquet", columns=["t", "team", "ti", "order", "prices", "payout", "slug", "ev", "grp"])
    d["slug"], d["tc"] = d["slug"].astype(str), d["ti"].astype(str).map(CLS)
    d["long"] = 0 if kind == "sports" else d["slug"].map(pd.read_csv(A / "matches.csv.gz").drop_duplicates("slug").set_index("slug")["side0"].map(lambda s: 0 if s == 0 else 1))
    d = d.drop_duplicates(["slug", "t", "team", "ti"])
    with ProcessPoolExecutor(8) as ex:
        d = pd.concat([x for x in ex.map(one, list(d.groupby("slug")), chunksize=16) if x is not None])
    d = d[d["ok"]]
    d["size"] = pd.cut(d["order"], [0, 10, 100, 1000, 1e9], labels=["<=10", "10-100", "100-1k", ">1k"])
    o = []
    for k, x in d.groupby(["tc", "size"], observed=True):
        r = [cl(x[c], np.ones(len(x)), x["ev"]) for c in ("gain5", "gross")]
        o.append((*k, len(x), x["ev"].nunique(), x["fee"].mean(), *[f"{a:+.2f} ({a / s:+.1f})" for a, s, _ in r]))
    print(kind, "cents a contract after paying the ask 0.5s later, before the fee")
    print(pd.DataFrame(o, columns=["taker", "size", "orders", "events", "fee", "5 min", "result"]).to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
