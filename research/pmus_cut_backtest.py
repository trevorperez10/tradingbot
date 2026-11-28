"""Backtest of the cut-losers rule on Polymarket US history. Rules fixed Nov 26 2026 before the data was downloaded.

    .venv/bin/python research/pmus_cut_backtest.py /var/tmp/pmus_hist /var/tmp/lag_esports

Independent of how the rule was chosen: it was picked on live data from Nov 25-26; this uses matches up to Nov 7 only.
Data: Polymarket US 1-minute prices (/v1/price-history; a label is the start of its minute, real time ~label + 60-90s)
and global Polymarket taker prints (fair = median of the last 5, known 2s before, newest <= 60s old).
Buy (as research/pmus_backtest.py): in-play, gap >= 4% after the rebated API fee (0.0695 x 30%), side >= 35%, US
long + short <= 1.06, ask 5-95c; $1 a buy, one buy per side per 5 min, at most 20 a match.
  I = at that minute's ask (optimistic); W = at the next minute's ask, only if no worse (harsh).
Exit 3 minutes after the buy: the US bid for that side at the first point 180-240s later (long bid = 1 - shortPrice,
short bid = 1 - longPrice). Policies on the same buys:
  HOLD  hold everything to the result
  SELL  sell everything at 3 minutes (no bid then: hold)
  CUT   sell at 3 minutes only if the bid after the fee is below the price paid, else hold   <- the rule under test
Sales pay the rebated fee at the bid; a sensitivity sells 1c lower. Measure: pooled return per $1, errors by match.
Timing offset 60s is primary (cautious); 70s is reported beside it.
SUPPORTS the rule if, at 60s, CUT has ROI > 0 with t >= 2 and both halves (by match start) positive, under both I and W.
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P

FEE = P.TH * 0.3


def net(p, fee=FEE):
    return p - fee * p * (1 - p)


def run(U, H, off, mode, penalty=0.0):
    K = pd.read_parquet(f"{U}/links.parquet"); hist = pd.read_parquet(f"{U}/hist.parquet")
    K = K[K.start_ts < pd.Timestamp("2026-11-08", tz="UTC").timestamp()]
    K = K.assign(src="hist")                         # a label pmus_backtest.build expects (plumbing, not a rule)
    x = P.build(K, hist[hist.cid.isin(K.cid)], P.fair_src(H), 2.0 - off)
    y = P.trades(x, .04, .35, mode)
    s0 = K.set_index("cid").side0
    hb = hist.merge(K[["cid"]], on="cid").sort_values(["cid", "t"]).drop_duplicates(["cid", "t"])
    by = {c: (g.t.to_numpy(float), (1 - g.sp).to_numpy(float), (1 - g.lp).to_numpy(float)) for c, g in hb.groupby("cid")}
    t_buy = y.t + (60 if mode == "W" else 0)
    bids = []
    for (cid, j, tb) in zip(y.m, y.j, t_buy):
        ts, b_long, b_short = by[cid]
        us = s0[cid] if j == 0 else 1 - s0[cid]
        b = b_long if us == 0 else b_short
        k = int(np.searchsorted(ts, tb + 180))
        bids.append(b[k] if k < len(ts) and ts[k] <= tb + 240 and 0.01 <= b[k] <= 0.99 else np.nan)
    y = y.assign(bid=np.array(bids) - penalty)
    each = y.cost
    sale = net(y.bid.clip(lower=0.01)) / each - 1
    hold = y.won / each - 1
    y["HOLD"] = hold
    y["SELL"] = np.where(y.bid.notna(), sale, hold)
    y["CUT"] = np.where(y.bid.notna() & (net(y.bid.clip(lower=0.01)) < each), sale, hold)
    y["cut_share"] = y.bid.notna() & (net(y.bid.clip(lower=0.01)) < each)
    return y


def stat(y, col):
    g = y.groupby("m")[col].agg(["sum", "size"])
    r = g["sum"].sum() / g["size"].sum(); se = math.sqrt(((g["sum"] - r * g["size"]) ** 2).sum()) / g["size"].sum()
    med = y.groupby("m").start.first().median()
    h = [y[y.start < med][col].mean(), y[y.start >= med][col].mean()]
    return dict(roi=100 * r, se=100 * se, t=r / se, half1=100 * h[0], half2=100 * h[1], matches=len(g), buys=int(g["size"].sum()))


def main(U, H):
    pd.set_option("display.width", 220); rows = []; verdict = {}
    for off in (60, 70):
        for mode in ("I", "W"):
            for pen in (0.0, 0.01):
                y = run(U, H, off, mode, pen)
                for pol in ("HOLD", "SELL", "CUT"):
                    s = stat(y, pol); rows.append(dict(offset=off, fill=mode, sale_penalty_c=int(100 * pen), policy=pol, **s, cut_pct=100 * y.cut_share.mean() if pol == "CUT" else np.nan))
                    if off == 60 and pen == 0 and pol == "CUT":
                        verdict[mode] = s["roi"] > 0 and s["t"] >= 2 and s["half1"] > 0 and s["half2"] > 0
                d = (y.CUT - y.HOLD).groupby(y.m).sum()
                rows[-1]["cut_minus_hold"] = 100 * d.sum() / len(y)
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    print("\nRULE (offset 60s, no penalty, CUT: ROI > 0, t >= 2, both halves > 0) ->", verdict, "->", "SUPPORTS" if all(verdict.values()) else "DOES NOT SUPPORT")


if __name__ == "__main__":
    main(*sys.argv[1:3])
