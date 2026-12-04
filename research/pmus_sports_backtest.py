"""Polymarket US vs global hold-to-the-end backtest, by sport. Rules fixed Nov 26 2026 before any of these histories
were analysed.

    .venv/bin/python research/pmus_sports_backtest.py /var/tmp/pmus_sports

Data: research/pmus_sports_fetch.py (90 days, US and global 1-minute price histories, linked by slug or names).
Fair: the last global CLOB price-history point (outcome 0) at or before the US minute's real time minus 2s, at most 120s
old. This is coarser than the esports backtest's median of taker prints, so esports is rerun here as the CONTROL.
Signal and fills exactly as research/pmus_backtest.trades: gap >= 4% after the rebated fee (0.0695 x 30%), side fair
>= 35%, fair <= 95%, ask 5-95c, US long + short <= 1.06, in-play, one buy per side per 5 min, at most 20 per side;
fill I (that minute's price) or W (next point, no worse, within 90s); offsets 60s (primary) and 70s. Held to the result.
Pooled, match-clustered errors. Groups: esports, nba, nhl, nfl, cfb, cbb, wcbb, mlb, tennis (atp + wta), ufc.
METHOD VALID only if the esports control at 60s fill I is positive with t >= 2.
A sport is a LEAD ("worth logging live") only if, at 60s: fill I ROI > 0 with t >= 3 on 100+ matches with buys, both
halves by match start positive, and fill W ROI > 0. Otherwise no.
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P

GROUP = {"cs2": "esports", "lol": "esports", "dota2": "esports", "valorant": "esports", "atp": "tennis", "wta": "tennis"}


def build(K, hist, glob, off):
    h = hist.merge(K[["cid", "side0", "poly_winner", "start_ts", "grp"]], on="cid"); h = h[h.lp.notna() & h.sp.notna()]
    h = h.sort_values(["cid", "t"], kind="stable").drop_duplicates(["cid", "t"])
    for c in ("t", "lp", "sp"): h["n" + c] = h.groupby("cid")[c].shift(-1)
    h["key"] = (h.t + off - 2.0).astype(float); h = h.sort_values("key", kind="stable")
    g = glob.rename(columns={"t": "gt"}).assign(gt=lambda d: d["gt"].astype(float)).sort_values("gt", kind="stable")
    h = pd.merge_asof(h, g, left_on="key", right_on="gt", by="cid", direction="backward", tolerance=120.0); out = []
    for side, a, na in ((0, "lp", "nlp"), (1, "sp", "nsp")):
        j = np.where(h.side0 == 0, side, 1 - side); f = np.where(j == 0, h.p0, 1 - h.p0)
        out.append(pd.DataFrame(dict(m=h.cid, t=h.t, j=j, ask=h[a], nask=h[na], gap=h.nt - h.t, width=h.lp + h.sp, fair=f,
                                     won=(j == h.poly_winner).astype(float), start=h.start_ts, grp=h.grp)))
    x = pd.concat(out); return x[x.t >= x.start].sort_values("t", kind="stable").reset_index(drop=True)


def st(y):
    if y.m.nunique() < 10: return dict(buys=len(y), matches=y.m.nunique(), roi=np.nan, se=np.nan, t=np.nan)
    g = y.groupby("m").ret.agg(["sum", "size"]); r = g["sum"].sum() / g["size"].sum()
    se = math.sqrt(((g["sum"] - r * g["size"]) ** 2).sum()) / g["size"].sum()
    return dict(buys=len(y), matches=len(g), roi=100 * r, se=100 * se, t=r / se)


def main(D):
    pd.set_option("display.width", 240)
    K = pd.read_parquet(f"{D}/links.parquet"); K["grp"] = K.game.map(lambda g: GROUP.get(g, g))
    hist, glob = pd.read_parquet(f"{D}/hist.parquet"), pd.read_parquet(f"{D}/glob.parquet")
    print("linked markets by group:", K.grp.value_counts().to_dict())
    rows, lead, valid = [], [], None
    for off in (60, 70):
        x = build(K, hist, glob, off)
        for grp, xg in x.groupby("grp"):
            cut = K[K.cid.isin(xg.m.unique())].start_ts.median()
            r = {}
            for mode in "IW":
                y = P.trades(xg, .04, .35, mode); a, b, c = st(y[y.start < cut]), st(y[y.start >= cut]), st(y); r[mode] = (a, b, c)
                rows.append(dict(offset=off, group=grp, fill=mode, linked=K[K.grp == grp].shape[0], with_fair=xg[xg.fair.notna()].m.nunique(),
                                 buys=c["buys"], matches=c["matches"], roi=c["roi"], se=c["se"], t=c["t"], first_half=a["roi"], second_half=b["roi"]))
            if off == 60:
                I, W = r["I"][2], r["W"][2]
                if grp == "esports": valid = I["roi"] > 0 and I["t"] >= 2
                if I["matches"] >= 100 and I["roi"] > 0 and I["t"] >= 3 and r["I"][0]["roi"] > 0 and r["I"][1]["roi"] > 0 and W["roi"] > 0: lead.append(grp)
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    print("\nMETHOD (esports control at 60s fill I positive, t >= 2):", "VALID" if valid else "NOT VALID")
    print("LEADS (60s: I t >= 3 on 100+ matches, both halves > 0, W > 0):", ", ".join(l for l in lead if l != "esports") or "none outside esports",
          "| esports:", "lead" if "esports" in lead else "no")


if __name__ == "__main__":
    main(sys.argv[1])
