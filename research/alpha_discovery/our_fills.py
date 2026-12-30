"""Which simulated fills of the frozen hedged-quoting rule go bad? Joins the audit's fills to the labelled trade that caused each. DEV matches unless `hold`.

    arch -x86_64 .venv/bin/python research/alpha_discovery/our_fills.py [hold]"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from before import features  # noqa: E402
from common import cl, load  # noqa: E402


def joined(part):
    f = pd.read_parquet("/var/tmp/hedge_audit/fills.parquet")
    d = features(load("esports", part))
    d["ev"] = d["ev"].astype(str)
    f = f[f["cid"].isin(set(d["ev"]))].sort_values("ts")
    d = d.sort_values("t")
    d["tt"] = d["t"]
    keep = ["t", "tt", "ev", "team", "tc", "order", "prices", "since_pro", "since_ret", "dimb", "depth", "spread_c", "pro_share_sofar", "mins", "lead_spread", "lead_move"]
    j = pd.merge_asof(f, d[keep], left_on="ts", right_on="t", left_by=["cid", "team"], right_by=["ev", "team"], direction="nearest", tolerance=0.5)
    j["v300"], j["v1800"], j["res"] = j["mid"] + j["d300"] - j["price"], j["mid"] + j["d1800"] - j["price"], j["payout"] - j["price"]
    return j


def tab(j, by):
    o = []
    for k, x in j.groupby(by, observed=True, dropna=False):
        r = {"by": by if isinstance(by, str) else "", "value": k, "matches": x["cid"].nunique(), "ct": x["contracts"].sum()}
        for c in ("v300", "v1800", "res"):
            a, s, _ = cl(100 * x["contracts"] * x[c], x["contracts"], x["cid"])
            r[c] = f"{a:+.2f} ({a / s:+.1f})" if s else "-"
        o.append(r)
    return pd.DataFrame(o)


if __name__ == "__main__":
    j = joined("hold" if "hold" in sys.argv else "dev")
    print(len(j), "fills", j["cid"].nunique(), "matches; matched to a labelled trade:", f"{j['tc'].notna().mean():.1%}; cents a contract")
    cut = lambda c, b: j.assign(**{c: pd.cut(j[c], b)})
    print(pd.concat([tab(j.assign(all="all"), "all"), tab(j, "tc"), tab(j, "game"), tab(j, "rank"), tab(cut("since_pro", [0, 1, 5, 30, 300, 1e9]), "since_pro"), tab(cut("dimb", [0, .2, .4, .6, .8, 1]), "dimb"),
                     tab(cut("depth", [0, 500, 2000, 5000, 1e9]), "depth"), tab(cut("pro_share_sofar", [-1, .1, .2, .3, .5, 1]), "pro_share_sofar"), tab(cut("order", [0, 1, 10, 100, 1000, 1e9]), "order"),
                     tab(cut("prices", [0, 1, 2, 4, 99]), "prices"), tab(cut("mins", [-1e9, 30, 60, 120, 1e9]), "mins"), tab(cut("price", [0, .2, .4, .6, .8, 1]), "price")]).to_string(index=False, float_format=lambda v: f"{v:,.0f}"))
    print("\nGates, using only what was known before the fill (share of contracts kept; kept vs dropped)")
    G = {"pro hit this side 0.25-1s ago": ~j["since_pro"].between(0.25, 1), "0.25-2s": ~j["since_pro"].between(0.25, 2), "five-level depth >= 500": ~(j["depth"] < 500), "pros <= 50% of orders so far": ~(j["pro_share_sofar"] > 0.5),
         "pros <= 40%": ~(j["pro_share_sofar"] > 0.4)}
    G["1s + 500 + 50%"] = G["pro hit this side 0.25-1s ago"] & G["five-level depth >= 500"] & G["pros <= 50% of orders so far"]
    for n, k in G.items():
        r = [f"{k_n}: " + " / ".join(f"{100 * a:+.2f} ({a / s:+.1f})" for a, s, _ in [cl(x["contracts"] * x[c], x["contracts"], x["cid"]) for c in ("v300", "v1800", "res")]) for k_n, x in (("kept", j[k]), ("dropped", j[~k]))]
        print(f"  {n:32} {j.loc[k, 'contracts'].sum() / j['contracts'].sum():.0%}  " + "   ".join(r))
