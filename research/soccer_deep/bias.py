"""Before any cost: is the middle price itself wrong anywhere? mid minus result, in cents, errors by match. Positive = YES overpriced.

    arch -x86_64 .venv/bin/python research/soccer_deep/bias.py OUT explore"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def cell(x):
    r = x["mid"] - x["w"]
    m = r.mean()
    s = np.sqrt((((r - m).groupby(x["match"]).sum()) ** 2).sum()) / len(x)
    return m, m / s if s else 0.0


def main(o, part):
    d = pd.read_parquet(o / f"snap_{part}.parquet")
    d = d[d["result"].isin(["yes", "no"]) & (d["ask"] - d["bid"] <= .05 + 1e-6)]
    d = d.assign(mid=(d["bid"] + d["ask"]) / 2, w=(d["result"] == "yes") * 1.0)
    d = d[d["mid"].between(.02, .98)]
    d["phase"] = pd.cut(d["minute"], [-2000, -1000, -100, 0, 20, 45, 65, 80, 95, 200], labels=["24h", "6h", "last hour", "0-20", "to 45", "half time", "to 80", "to 95", "stoppage"])
    d["cheap"] = pd.cut(d["mid"], [0, .1, .25, .5, .75, .9, 1])
    G = d[d["kind"] == "GAME"].copy()
    tie = G["ticker"].str.endswith("-TIE")
    m = np.where(G["first"] == 1, G["lead"], -G["lead"])
    pre = d[d["minute"] == -5].set_index("ticker")["mid"]
    G["pre"] = np.where(G["ticker"].map(pre) >= .5, "favourite", "other")
    G["what"] = np.where(tie, np.where(G["lead"] == 0, "draw, level", np.where(G["lead"].abs() == 1, "draw, one goal in it", "draw, 2+ in it")),
                         np.where(m == 0, "team, level", np.where(m == 1, "team, one up", np.where(m == -1, "team, one down", "team, 2+ apart"))))
    G["what"] += np.where(tie, "", " (" + G["pre"] + ")")
    T = d[(d["kind"] == "TOTAL") & d["strike"].notna()].copy()
    T["what"] = "over, needs " + (T["strike"] + .5 - T["goals"]).clip(1, 4).astype(int).astype(str) + np.where(T["lead"].abs() >= 2, ", one-sided", ", close")
    n, rows = 0, []
    for name, x, by in (("kind x price", d, ["kind", "cheap"]), ("winner by state", G[G["minute"] > 0], ["what", "phase"]), ("totals by state", T[T["minute"] > 0], ["what", "phase"]), ("kind x time", d, ["kind", "phase"])):
        for k, g in x.groupby(by, observed=True):
            if g["match"].nunique() >= 60:
                rows.append((name, f"{k[0]} {k[1]}", *cell(g), len(g), g["match"].nunique(), g["mid"].mean(), g["w"].mean()))
    r = pd.DataFrame(rows, columns=["table", "cell", "bias", "t", "n", "matches", "mid", "won"])
    r.to_parquet(o / f"bias_{part}.parquet")
    print(f"{len(r)} cells; |t| >= 3: {(r.t.abs() >= 3).sum()}, |t| >= 2: {(r.t.abs() >= 2).sum()} (chance {.0455 * len(r):.0f})")
    for n, g in r.groupby("table"):
        print(n)
        for q in g.reindex(g.t.abs().sort_values(ascending=False).index).head(9).itertuples():
            print(f"   {q.cell:44}{100 * q.bias:+5.2f}c (t {q.t:+4.1f})  priced {q.mid:.1%} won {q.won:.1%}  {q.matches} matches")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
