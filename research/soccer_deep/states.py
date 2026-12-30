"""Ideas 2, 4, 5, 6: buy every side at the quote, grouped by kind, price, time, score, type of team and the last move. Every cell printed is counted.

    arch -x86_64 .venv/bin/python research/soccer_deep/states.py OUT explore"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from model import buys, line  # noqa: E402

BIG = ["Real Madrid", "Barcelona", "Manchester United", "Manchester City", "Liverpool", "Arsenal", "Chelsea", "Tottenham", "PSG", "Paris Saint", "Bayern", "Juventus", "Inter", "AC Milan", "Milan", "Atletico", "Dortmund",
       "Club America", "America", "Chivas", "Guadalajara", "Inter Miami", "Flamengo", "Boca", "River Plate", "Al Nassr", "Benfica", "Porto", "Galatasaray", "Fenerbahce", "Celtic"]
PRICE = [0, .05, .1, .2, .35, .5, .65, .8, .9, .95, 1]


def main(o, part):
    d = pd.read_parquet(o / f"snap_{part}.parquet")
    d = d[d["result"].isin(["yes", "no"])]
    z = buys(d)
    z["band"] = pd.cut(z["px"], PRICE)
    z["phase"] = pd.cut(z["minute"], [-2000, -1000, -100, 0, 45, 65, 85, 200], labels=["24h", "6h", "last hour", "1st half", "half time", "to 65'", "late"])
    rows = []

    def add(idea, name, x):
        if x["match"].nunique() >= 60:
            r, t, s = line(x)
            st = x.groupby("match")["ko"].first().sort_values(kind="stable")
            h = [line(x[x["match"].isin(i)])[0] for i in (st.index[:len(st) // 2], st.index[len(st) // 2:])]
            rows.append((idea, name, r, t, min(h), s))

    for (k, s, p, b), x in z.groupby(["kind", "side", "phase", "band"], observed=True):
        add("2 calibration", f"{k} {s} {p} {b}", x)
    g = z[(z["kind"] == "GAME") & (z["minute"] > 0)].copy()
    tie = g["ticker"].str.endswith("-TIE")
    g["margin"] = np.where(tie, 0, np.where(g["first"] == 1, g["lead"], -g["lead"]))
    g["who"] = np.where(tie, "draw", "team")
    g["state"] = np.where(tie, "gap " + g["lead"].abs().clip(upper=3).astype(int).astype(str), "team " + g["margin"].clip(-2, 2).astype(int).map("{:+d}".format))
    g["pre"] = g["ticker"].map(d[d["minute"] == -5].assign(mid=lambda x: (x["bid"] + x["ask"]) / 2).set_index("ticker")["mid"])
    g["was"] = np.where(tie, "", np.where(g["pre"] >= .5, " favourite", " underdog"))
    for (w, s, p, st, f), x in g.groupby(["who", "side", "phase", "state", "was"], observed=True):
        add("4 game state", f"{w} {st}{f} {s} {p}", x)
    t = z[(z["kind"] == "TOTAL") & (z["minute"] > 0) & z["strike"].notna()].copy()
    t["need"] = (t["strike"] + .5 - t["goals"]).clip(1, 4)
    for (s, p, n, l), x in t.groupby(["side", "phase", "need", t["lead"].abs().clip(upper=2)], observed=True):
        add("4 game state", f"over needing {n:.0f}, gap {l:.0f}, {s} {p}", x)
    b = z[(z["minute"] < 0) & (z["kind"] == "GAME")].copy()
    tie = b["ticker"].str.endswith("-TIE")
    b["grp"] = np.where(tie, "draw", np.where(b["label"].fillna("").map(lambda s: any(s == c or s.startswith(c + " ") for c in BIG)), "big club", "other team"))
    for (gr, s, p), x in b.groupby(["grp", "side", "phase"], observed=True):
        add("5 teams", f"{gr} {s} {p}", x)
    m = d[d["minute"].isin([-1440, -60, -5])].assign(mid=lambda x: (x["bid"] + x["ask"]) / 2).pivot_table(index="ticker", columns="minute", values="mid")
    for a, c in ((-1440, -60), (-60, -5)):
        v = z[z["minute"] == c].copy()
        v["move"] = v["ticker"].map(m[c] - m[a]) * np.where(v["side"] == "yes", 1, -1)
        v["mv"] = pd.cut(v["move"], [-1, -.04, -.015, .015, .04, 1])
        for (k, q), x in v.groupby([np.where(v["kind"] == "GAME", "winner", "side markets"), "mv"], observed=True):
            add("6 drift", f"{k}, moved {q} from {a} to {c} min", x)
    r = pd.DataFrame(rows, columns=["idea", "name", "roi", "t", "worst_half", "text"])
    r.to_parquet(o / f"states_{part}.parquet")
    print(f"{len(r)} cells: {(r.t >= 3).sum()} with t >= 3, {(r.t >= 2).sum()} with t >= 2 (chance alone {.0228 * len(r):.0f}), {(r.t <= -3).sum()} with t <= -3, median return {100 * r.roi.median():+.1f}%")
    for i, x in r.groupby("idea"):
        print(f"\n{i}: {len(x)} cells, best ten")
        for q in x.sort_values("t", ascending=False).head(10).itertuples():
            print(f"  {q.name:58}{q.text}  worse half {100 * q.worst_half:+.1f}%")
    print("\nby kind, everything bought (what a taker loses on average)")
    for (k, s), x in z.groupby(["kind", "side"]):
        print(f"  {k:10}{s:4}{line(x)[2]}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
