"""Maker test on the live matches since Nov 9 with the bot's own Polymarket CLOB mid (fresher than prints). Rules fixed
Nov 25 2026 before the lookups were read.

    .venv/bin/python research/maker_live.py LIVE_DIR

Fair = the CLOB mid the bot logged LAT seconds before the print (spread <= 4c, mid 5-95%). We rest an offer for team j at
s = fair + m rounded up to the cent, only when it would improve the best Kalshi ask shown then and not cross the best
bid. A print of team j at a >= s + 1c fills us at s (price priority). P&L s - won, capital 1 - s, no maker fee, at most
20 contracts a print, first $100 of capital a match in time order, match-clustered.
Grid: m in 0,1,2,3,4,6c x LAT 2 / 5s x in-play / pre-match = 24. PASS: first half of matches t >= 3, second half t >= 2.
"""
import sys
import numpy as np, pandas as pd
import maker_backtest as M


def main(V):
    pd.set_option("display.width", 230); k = pd.read_parquet(f"{V}/mk.parquet"); q = pd.read_csv(f"{V}/mkl.csv.gz")
    k["rk"] = k.r.round(1); q["rk"] = q.r.round(1); k = k.merge(q.drop(columns="r").drop_duplicates(["tj", "rk"]), on=["tj", "rk"], how="left").sort_values("ts", kind="stable").reset_index(drop=True)
    print(len(k), "prints;", round(k.f2.notna().mean(), 3), "with a book 2s before"); cut = k.groupby("m").start.first().median(); rows = []; best = {}
    for lat in (2, 5):
        f, sp, a, b = (k[f"{c}{lat}"].to_numpy(float) for c in "fsab")
        for ph in (1, 0):
            for m in (0, 1, 2, 3, 4, 6):
                s = np.ceil((f + m / 100) * 100 - 1e-6) / 100
                ok = (f >= .05) & (f <= .95) & (sp <= .0401) & (k.inplay.to_numpy() == ph) & (s < a - 1e-9) & ~(s <= b + 1e-9) & (s >= .03) & (s <= .97) & (k.a.to_numpy() >= s + .01 - 1e-9)
                x = k[ok].copy(); x["s"] = s[ok]; n = np.minimum(x["count"], 20); x["n_"] = n; x["u"] = n * (1 - x.s); x["p"] = n * (x.s - x.won)
                tr, te, al = M.st(x[x.start < cut]), M.st(x[x.start >= cut]), M.st(x); nc = M.st(x, None)
                rows.append(dict(lat=lat, phase="in-play" if ph else "pre", m=m, prints=len(x), tr_roi=tr["roi"], tr_t=tr["t"], te_roi=te["roi"], te_t=te["t"], all_roi=al["roi"], se=al["se"], matches=al["matches"], usd=al["usd"], nocap_roi=nc["roi"], nocap_se=nc["se"], PASS=tr["t"] >= 3 and te["t"] >= 2)); best[(lat, ph, m)] = x
    print(pd.DataFrame(rows).round(2).to_string(index=False)); return k, best, cut


if __name__ == "__main__":
    main(sys.argv[1])
