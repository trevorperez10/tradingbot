"""Around the clock and across leagues: is any hour, weekday or league different, for takers and for resting orders? Exploration.

    arch -x86_64 .venv/bin/python research/soccer_alpha/hours_view.py OUT NAME"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine as N  # noqa: E402

if __name__ == "__main__":
    o, name = Path(sys.argv[1]), sys.argv[2]
    d = N.prepare(o, name)
    t = pd.to_datetime(d["ko"], unit="s")
    d["kick"], d["day"] = (t.dt.hour // 4 * 4).astype("float32"), t.dt.dayofweek.astype("float32")
    d["busy"] = d["match"].map(d.groupby("match", observed=True)["volume"].max()).astype("float32")
    n = d.drop_duplicates("match")["ko"].astype(int).value_counts()
    d["same_time"] = d["ko"].astype(int).map(n).astype("float32")                      # matches kicking off at the same moment (people's attention is split)
    d["play"] = pd.cut(d["minute"], [-999, 0, 999], labels=["before", "in play"])
    z = N.scan(d, ["g", "play"], ["kick", "day", "busy", "same_time"], hs=("m5", "m60", "pay"))
    N.show(z, 14)
    big = d["league"].isin(d.drop_duplicates("match")["league"].value_counts().loc[lambda v: v >= 25].index)
    d["one"] = 1.0
    e = d[big]
    for by in (["league", "play"],):
        m, h = e["m"].to_numpy(), e["half"].to_numpy()
        gid = e.groupby(by, observed=True).ngroup().to_numpy()
        lab = e.assign(_g=gid).drop_duplicates("_g").set_index("_g")[by].astype(str).agg(" / ".join, axis=1)
        for hz in ("m5", "pay"):
            for a, (ok, x, _) in N.payoffs(e, hz).items():
                c = N.cells(np.where(ok, gid, -1), gid.max() + 1, m, x, h)
                c = c[(c["matches"] >= 20) & (c["rows"] >= 200)].assign(lab=lab)
                c = c.sort_values("t", ascending=False)
                print(f"\nleagues, {a}, {hz}: {len(c)} cells, t >= 3: {(c.t >= 3).sum()}, best three:", "; ".join(f"{r.lab} {r.mean:+.1f}c (t {r.t:+.1f}, {r.matches} m)" for r in c.head(3).itertuples()))
