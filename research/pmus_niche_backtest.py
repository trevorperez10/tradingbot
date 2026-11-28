"""Polymarket US vs global hold-to-the-end backtest on niche leagues. Rules fixed Nov 26 2026 before any of these
histories were analysed; identical to research/pmus_sports_backtest.py (same build, signal, fills, offsets, errors),
whose esports control validated the global price-history fair (+3.5%, t 3.75).

    .venv/bin/python research/pmus_niche_backtest.py /var/tmp/pmus_niche

Groups come from research/pmus_niche_fetch.py (darts, table tennis, cricket, basketball (non-US), hockey (non-NHL), ...).
A group is a LEAD ("worth logging live") only if, at 60s: fill I ROI > 0 with t >= 3 on 100+ matches with buys, both
halves by match start positive, and fill W ROI > 0. Groups under 100 matches with buys are reported, never a lead.
Also printed for information (never a lead): the same numbers by league for leagues with 30+ matches with buys.
"""
import sys
import pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P
from pmus_sports_backtest import build, st


def main(D):
    pd.set_option("display.width", 240)
    K = pd.read_parquet(f"{D}/links.parquet"); K = K[K.cid.notna()]
    hist, glob = pd.read_parquet(f"{D}/hist.parquet"), pd.read_parquet(f"{D}/glob.parquet")
    print("linked markets by group:", K.grp.value_counts().to_dict())
    rows, lg_rows, lead = [], [], []
    for off in (60, 70):
        x = build(K, hist, glob, off).merge(K[["cid", "game"]].rename(columns={"cid": "m"}), on="m")
        for g, xg in x.groupby("grp"):
            cut = K[K.cid.isin(xg.m.unique())].start_ts.median(); r = {}
            for mode in "IW":
                y = P.trades(xg, .04, .35, mode); a, b, c = st(y[y.start < cut]), st(y[y.start >= cut]), st(y); r[mode] = (a, b, c)
                rows.append(dict(offset=off, group=g, fill=mode, linked=(K.grp == g).sum(), buys=c["buys"], matches=c["matches"],
                                 roi=c["roi"], se=c["se"], t=c["t"], first_half=a["roi"], second_half=b["roi"]))
                if off == 60 and mode == "I":
                    for lg, yl in y.groupby("game"):
                        if yl.m.nunique() >= 30: lg_rows.append(dict(group=g, league=lg, **st(yl)))
            I = r["I"]
            if off == 60 and I[2]["matches"] >= 100 and I[2]["roi"] > 0 and I[2]["t"] >= 3 and I[0]["roi"] > 0 and I[1]["roi"] > 0 and r["W"][2]["roi"] > 0:
                lead.append(g)
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    print("\nBy league (60s, fill I, 30+ matches; information only):")
    print(pd.DataFrame(lg_rows).round(2).sort_values("matches", ascending=False).to_string(index=False) if lg_rows else "none")
    print("\nLEADS (60s: I t >= 3 on 100+ matches, both halves > 0, W > 0):", ", ".join(lead) or "none")


if __name__ == "__main__":
    main(sys.argv[1])
