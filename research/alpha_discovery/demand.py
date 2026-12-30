"""What do ordinary Polymarket US takers want? Side, favourites, the listed-first team, repeat premiums by team, and round trips. DEV unless `hold`.

    arch -x86_64 .venv/bin/python research/alpha_discovery/demand.py esports|sports [hold]"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import A, cl, load, show  # noqa: E402

pd.set_option("display.width", 220)
kind, part = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "dev"
d = load(kind, part)
d["buys"] = 1 - d["team"]                                                    # the team the taker ends up long
d["paid"], d["tfair"], d["tpay"] = 1 - d["px"], 1 - d["fair"], 1 - d["payout"]
lt = 0 if kind == "sports" else d["slug"].astype(str).map(pd.read_csv(A / "matches.csv.gz").drop_duplicates("slug").set_index("slug")["side0"].map(lambda s: 0 if s == 0 else 1))
d["buys_long"] = d["buys"] == lt
r = d[(d["tc"] == "open") & d["fair"].notna() & (d["la"] - d["lb"] <= 0.04)].copy()
r["premium"], r["q"] = 100 * (r["paid"] - r["tfair"]), r["qty"].clip(upper=100)
r["phase"] = np.where(r["t"] < r["start_ts"], "before", "after start")


def seg(by, x=r):
    o = []
    for k, y in x.groupby(by, observed=True):
        if y["ev"].nunique() < 8:
            continue
        p, s, n = cl(y["q"] * y["premium"], y["q"], y["ev"])
        l, sl, _ = cl(100 * y["q"] * (y["tpay"] - y["paid"]), y["q"], y["ev"])
        o.append(dict(zip(by, k), events=n, ct_k=y["qty"].sum() / 1e3, premium=p, t=p / s, taker_result=l, t_res=l / sl))
    return pd.DataFrame(o)


print(kind, part, "retail opening buys: premium = paid - leader's mid, cents; taker_result = result - paid, before the taker fee; at most 100 contracts a print")
r["taker_px"] = pd.cut(r["paid"], [0, .1, .2, .35, .5, .65, .8, .9, 1])
r["wd"], r["hr"] = pd.to_datetime(r["t"], unit="s").dt.dayofweek >= 5, pd.cut((r["t"] // 3600) % 24, [-1, 5, 11, 17, 23])
vol = r.groupby("ev", observed=True)["qty"].sum()
r["volume"] = pd.qcut(r["ev"].astype(str).map(dict(zip(vol.index.astype(str), vol))), 4, labels=["quiet", "2", "3", "busy"], duplicates="drop")
for by in (["phase"], ["grp"], ["taker_px"], ["phase", "taker_px"], ["buys_long"], ["wd"], ["hr"], ["volume"]):
    show(" x ".join(by), seg(by))
# one-sidedness: share of retail opening contracts on the favourite, and does a lopsided side lose more?
g = r.groupby(["ev", "slug"], observed=True).apply(lambda y: pd.Series(dict(fav=(y["q"] * (y["tfair"] > .5)).sum() / y["q"].sum(), long=(y["q"] * y["buys_long"]).sum() / y["q"].sum(), n=y["q"].sum())), include_groups=False)
print("\nshare of retail buys on the leader's favourite: mean %.3f, on the listed-first (long) side: %.3f, markets %d" % (g["fav"].mean(), g["long"].mean(), len(g)))
# is a team's premium a lasting trait? odd against even matches of the same team
if kind == "esports":
    m = pd.read_csv(A / "matches.csv.gz").drop_duplicates("cid").set_index("cid")
    r["team_name"] = np.where(r["buys"] == 0, r["ev"].astype(str).map(m["name0"]), r["ev"].astype(str).map(m["name1"]))
    e = r.groupby(["team_name", "ev"], observed=True).apply(lambda y: pd.Series(dict(p=(y["q"] * y["premium"]).sum() / y["q"].sum(), q=y["q"].sum(), t=y["start_ts"].iloc[0])), include_groups=False).reset_index()
    e = e[e["q"] >= 200].sort_values("t")
    e["odd"] = e.groupby("team_name").cumcount() % 2
    z = e.pivot_table(index="team_name", columns="odd", values="p").dropna()
    print("team premium, odd vs even matches:", len(z), "teams, correlation", round(z.corr().iloc[0, 1], 3), "+/-", round(1 / np.sqrt(len(z)), 3))
