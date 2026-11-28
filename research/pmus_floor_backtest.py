"""Backtest of a fixed-price stop on the hold-to-the-end Polymarket US trade. Rules fixed Nov 26 2026 before running.

    .venv/bin/python research/pmus_floor_backtest.py /var/tmp/pmus_hist /var/tmp/lag_esports

Same buys and data as research/pmus_stop_backtest.py. FLOOR L: after the buy, at the first minute where the US bid for
that side is at or below L (a price, i.e. roughly a win chance), sell at that minute's bid (A) or the next minute's (B,
the realistic one); otherwise hold to the result. Rebated fee on the sale. L in 5c, 10c, 15c, 20c.
SUPPORTS a floor if, at 60s with fill I and sale B, its return minus HOLD's (paired by match) is > 0 with t >= 2.5
(four levels tried), and it's also above HOLD with fill W.
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P
from pmus_cut_backtest import net
from pmus_stop_backtest import stat

LS = (0.05, 0.10, 0.15, 0.20)


def run(U, H, off, mode):
    K = pd.read_parquet(f"{U}/links.parquet").assign(src="hist"); hist = pd.read_parquet(f"{U}/hist.parquet")
    K = K[K.start_ts < pd.Timestamp("2026-11-08", tz="UTC").timestamp()]
    x = P.build(K, hist[hist.cid.isin(K.cid)], P.fair_src(H), 2.0 - off)
    y = P.trades(x, .04, .35, mode).reset_index(drop=True)
    s0 = K.set_index("cid").side0
    hb = hist.merge(K[["cid"]], on="cid").sort_values(["cid", "t"]).drop_duplicates(["cid", "t"])
    by = {c: (g.t.to_numpy(float), (1 - g.sp).to_numpy(float), (1 - g.lp).to_numpy(float)) for c, g in hb.groupby("cid")}
    t_buy = y.t + (60 if mode == "W" else 0)
    hold = (y.won / y.cost - 1).to_numpy()
    out, trig, dol = {"HOLD": hold}, {}, {}
    for L in LS:
        A, B, hit = hold.copy(), hold.copy(), np.zeros(len(y), bool)
        for i, (cid, j, tb, c) in enumerate(zip(y.m, y.j, t_buy, y.cost)):
            ts, bl, bs = by[cid]
            us = s0[cid] if j == 0 else 1 - s0[cid]
            b = bl if us == 0 else bs
            k0 = int(np.searchsorted(ts, tb + 1))
            w = np.flatnonzero((b[k0:] <= L) & (b[k0:] >= 0.01))
            if len(w):
                k = k0 + w[0]; hit[i] = True
                A[i] = net(b[k]) / c - 1
                nb = b[k + 1] if k + 1 < len(b) and 0.01 <= b[k + 1] <= 0.99 else 0.01
                B[i] = net(nb) / c - 1
        n = f"FLOOR {int(L*100)}c"
        out[n + " A"], out[n + " B"] = A, B; trig[L] = hit.mean()
        dol[L] = 100 * (y.won.to_numpy()[hit] > 0).mean() if hit.any() else np.nan
    return y, out, trig, dol


def main(U, H):
    pd.set_option("display.width", 220); rows = []; ok = {}
    for off in (60, 70):
        for mode in ("I", "W"):
            y, out, trig, dol = run(U, H, off, mode)
            _, _, hm = stat(y, out["HOLD"])
            for k, v in out.items():
                r, se, m = stat(y, v); d = m - hm; dse = d.std() * math.sqrt(len(d)) / len(y)
                L = next((l for l in LS if f" {int(l*100)}c" in k), None)
                rows.append(dict(offset=off, fill=mode, policy=k, roi=100 * r, se=100 * se, t=r / se, vs_hold=100 * d.sum() / len(y),
                                 vs_hold_t=(d.sum() / len(y)) / dse if dse else np.nan, stopped_pct=100 * trig[L] if L else np.nan,
                                 stopped_then_won_pct=dol[L] if L else np.nan, worst_match=m.min(), match_sd=m.std()))
                if off == 60 and k.endswith(" B"):
                    ok.setdefault(k, []).append((mode, d.sum() / len(y), (d.sum() / len(y)) / dse))
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    sup = [k for k, v in ok.items() if any(m == "I" and dd > 0 and t >= 2.5 for m, dd, t in v) and any(m == "W" and dd > 0 for m, dd, t in v)]
    print("\nRULE (60s, sale at the next minute, beats HOLD paired t >= 2.5 with fill I and above HOLD with fill W):", "SUPPORTS " + ", ".join(sup) if sup else "DOES NOT SUPPORT any floor")


if __name__ == "__main__":
    main(*sys.argv[1:3])
