"""Buy Polymarket US tennis when it is cheaper than Kalshi, held to the result (Dec 2 2026). Research only: reads data
already on disk, no network, no orders.

    .venv/bin/python research/kalshi_pmus_tennis.py /var/tmp/kalshi_pmus_tennis     # writes report.txt there

Lead: research/leader_follower.py (tennis, 3-venue links): after a 4c+ gap Polymarket US moved +0.62c +/- 0.16 toward
Kalshi in 15 min and Kalshi was the more accurate venue (Brier -0.0008 +/- 0.0003; 2,688 matches). This asks whether
buying the US side when it is cheap against Kalshi pays after the US taker fee, held to the result.

RULE (fixed Dec 2 2026 before this module was run on any data; sha256 of the text between the RULE and END RULE lines
is printed in report.txt):

Data: US 1-minute price history (/var/tmp/pmus_sports hist.parquet, links.parquet games atp / wta); Kalshi tennis prints
(/var/tmp/lag_tennis kalshi_trades.parquet, Sep 7 - Nov 8 2026); links US slug -> global token0 (copytrade_tennis.db)
-> global condition id -> Kalshi tickers (lag_tennis links.parquet, agree only); markets whose global and US winners
disagree are dropped. Only US minutes inside the Kalshi print period count.

Prices: a US row labelled t is known at t + OFF (OFF = 60s primary, 70s also reported), as in
research/pmus_sports_backtest.py. Ask of side j = lp (long) or sp (short); width lp + sp <= 1.06.
Fair (Kalshi) for side j = volume-weighted price of every Kalshi print in (t + OFF - 2 - 60, t + OFF - 2], each print
turned into team j's price (a print on the other team's ticker counts as 1 - price). No print in that window: no fair.

Signal and fills exactly as research/pmus_backtest.trades (the frozen esports rule): edge = fair / (ask + fee) - 1 >= 4%
with the rebated fee 0.0695 x 30% x p(1-p); side fair 35-95%; ask 5-95c; in play (t >= scheduled start); one buy per
side per 5 min; at most 20 per side. Fill I = that minute's ask; fill W = the next US row, no worse, within 90s.
Held to the result, 1 contract a buy. ROI pooled over cost, standard error clustered by match (never one vote per match).
Also reported, not in the verdict: the full fee (0.0695, from Jan 1 2027), edges 1% / 2% / 6%, ATP vs WTA, gap size
bands, and the same rule with global Polymarket as the fair on the same matches (pmus_sports_backtest's method;
tennis was +0.5% there).

PASS ("worth a live paper log") needs all of, at OFF 60s, edge 4%, rebated fee:
  1. fill I ROI > 0 with clustered t >= 3 on 100+ matches with buys;
  2. both halves (matches split at the median start) positive under fill I;
  3. fill W ROI > 0.
Also stated separately: whether fill I at the FULL fee is > 0 with t >= 2 (the rebate ends Dec 31 2026).
Anything else: NOT SUPPORTED. A PASS earns a read-only live log against real books, nothing more; nothing here trades.
END RULE
"""
from __future__ import annotations

import hashlib
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
SPORTS = Path("/var/tmp/pmus_sports")
LAG_T = Path("/var/tmp/lag_tennis")
TH = 0.0695
REBATED = TH * 0.3


def rule_hash() -> str:
    d = __doc__
    return hashlib.sha256(d[d.index("RULE (fixed"):d.index("END RULE")].encode()).hexdigest()[:8]


def links() -> pd.DataFrame:
    K = pd.read_parquet(SPORTS / "links.parquet")
    K = K[K.game.isin(["atp", "wta"])]
    con = sqlite3.connect(str(ROOT / "copytrade_tennis.db"))
    pm = pd.read_sql("select condition_id, token0 from poly_matches", con)
    con.close()
    L = pd.read_parquet(LAG_T / "links.parquet")
    L = L[L.agree]
    J = (K.merge(pm, left_on="tok0", right_on="token0")
          .merge(L[["condition_id", "ticker0", "ticker1", "poly_winner"]].rename(columns={"poly_winner": "gw"}),
                 on="condition_id"))
    J = J[J.gw == J.poly_winner].drop_duplicates("cid")
    return J


def prep_prints(J: pd.DataFrame) -> tuple[dict, float, float]:
    tick = pd.concat([pd.DataFrame({"ticker": J.ticker0, "cid": J.cid, "flip": 0}),
                      pd.DataFrame({"ticker": J.ticker1, "cid": J.cid, "flip": 1})])
    tr = pd.read_parquet(LAG_T / "kalshi_trades.parquet", columns=["ticker", "yes_price", "count", "ts"],
                         filters=[("ticker", "in", list(tick.ticker))]).merge(tick, on="ticker")
    tr["p0"] = np.where(tr.flip == 1, 1 - tr.yes_price, tr.yes_price)
    tr = tr.sort_values(["cid", "ts"], kind="stable")
    c = {}
    for cid, g in tr.groupby("cid", sort=False):
        ts = g.ts.values.astype(float)
        c[cid] = (ts, np.concatenate([[0.0], np.cumsum(g.p0.values * g["count"].values)]),
                  np.concatenate([[0.0], np.cumsum(g["count"].values.astype(float))]))
    return c, float(tr.ts.min()), float(tr.ts.max())


def fair_at(c: dict, cid: np.ndarray, key: np.ndarray, g0: np.ndarray) -> np.ndarray:
    out = np.full(len(cid), np.nan)
    s = pd.Series(np.arange(len(cid)))
    for m, idx in s.groupby(cid).groups.items():
        g = c.get(m)
        if g is None:
            continue
        idx = np.asarray(idx)
        ts, cpv, cc = g
        q = key[idx]
        hi = np.searchsorted(ts, q, side="right")
        lo = np.searchsorted(ts, q - 60, side="right")
        n = cc[hi] - cc[lo]
        v = np.where(n > 0, (cpv[hi] - cpv[lo]) / np.where(n > 0, n, 1), np.nan)
        out[idx] = np.where(g0[idx] == 1, v, 1 - v)
    return out


def build(J, hist, c, off, t_lo, t_hi, glob=None):
    h = hist.merge(J[["cid", "side0", "poly_winner", "start_ts", "game"]], on="cid")
    h = h[h.lp.notna() & h.sp.notna()].sort_values(["cid", "t"], kind="stable").drop_duplicates(["cid", "t"])
    for col in ("t", "lp", "sp"):
        h["n" + col] = h.groupby("cid")[col].shift(-1)
    h["key"] = (h.t + off - 2.0).astype(float)
    h = h[(h.key >= t_lo + 60) & (h.key <= t_hi)].reset_index(drop=True)
    if glob is not None:
        g = glob.rename(columns={"t": "gt"}).assign(gt=lambda d: d["gt"].astype(float)).sort_values("gt", kind="stable")
        h = pd.merge_asof(h.sort_values("key", kind="stable"), g, left_on="key", right_on="gt", by="cid",
                          direction="backward", tolerance=120.0).reset_index(drop=True)
    out = []
    for side, a, na in ((0, "lp", "nlp"), (1, "sp", "nsp")):
        j = np.where(h.side0 == 0, side, 1 - side)  # global outcome index of this US side
        if glob is None:
            f = fair_at(c, h.cid.values, h.key.values, (j == 0).astype(int))
        else:
            f = np.where(j == 0, h.p0, 1 - h.p0)
        out.append(pd.DataFrame(dict(m=h.cid, t=h.t, j=j, ask=h[a], nask=h[na], gap=h.nt - h.t, width=h.lp + h.sp,
                                     fair=f, won=(j == h.poly_winner).astype(float), start=h.start_ts, game=h.game)))
    x = pd.concat(out)
    return x[x.t >= x.start].sort_values("t", kind="stable").reset_index(drop=True)


def trades(x, E, mode, fee=REBATED, floor=0.35):
    """Exactly research/pmus_backtest.trades."""
    c = x.ask + fee * x.ask * (1 - x.ask)
    ok = (x.fair.notna() & (x.fair >= floor) & (x.fair <= .95) & x.ask.between(.05, .95) & (x.width <= 1.06 + 1e-9)
          & (x.fair / c - 1 >= E))
    if mode == "W":
        ok &= (x.gap <= 90) & (x.nask <= x.ask + 1e-9)
    y = x[ok].copy()
    p = y.nask if mode == "W" else y.ask
    y["cost"] = p + fee * p * (1 - p)
    y["edge"] = y.fair / (y.ask + fee * y.ask * (1 - y.ask)) - 1
    last, keep = {}, []
    for i, t, k in zip(y.index, y.t, zip(y.m, y.j)):
        if t - last.get(k, -1e18) >= 300:
            keep.append(i)
            last[k] = t
    y = y.loc[keep]
    y["ret"] = y.won / y.cost - 1
    n = y.groupby(["m", "j"]).cumcount()
    return y[n < 20]


def st(y) -> dict:
    if y.empty or y.m.nunique() < 10:
        return dict(buys=len(y), matches=y.m.nunique() if len(y) else 0, roi=np.nan, se=np.nan, t=np.nan)
    g = y.assign(pnl=y.won - y.cost).groupby("m").agg(pnl=("pnl", "sum"), cost=("cost", "sum"))
    r = g.pnl.sum() / g.cost.sum()
    n = len(g)
    se = math.sqrt(n / (n - 1) * ((g.pnl - r * g.cost) ** 2).sum()) / g.cost.sum()
    return dict(buys=len(y), matches=n, roi=100 * r, se=100 * se, t=r / se if se > 0 else np.nan)


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 240)
    lines = [f"Kalshi -> Polymarket US tennis backtest; rule hash {rule_hash()}"]
    J = links()
    hist = pd.read_parquet(SPORTS / "hist.parquet")
    hist = hist[hist.cid.isin(J.cid)]
    c, t_lo, t_hi = prep_prints(J)
    lines.append(f"links US-global-Kalshi: {len(J)} markets ({J.game.value_counts().to_dict()}); Kalshi prints "
                 f"{pd.to_datetime(t_lo, unit='s'):%Y-%m-%d} .. {pd.to_datetime(t_hi, unit='s'):%Y-%m-%d}")
    glob = pd.read_parquet(SPORTS / "glob.parquet")
    glob = glob[glob.cid.isin(J.cid)]
    rows, verdict = [], {}
    for off in (60, 70):
        x = build(J, hist, c, off, t_lo, t_hi)
        xg = build(J, hist, c, off, t_lo, t_hi, glob=glob)
        cut = J[J.cid.isin(x.m.unique())].start_ts.median()
        if off == 60:
            lines.append(f"in-play US rows {len(x):,}, with a Kalshi fair {x.fair.notna().sum():,} on "
                         f"{x[x.fair.notna()].m.nunique()} matches; halves split at {pd.to_datetime(cut, unit='s')}")
        for src, xx in (("kalshi", x), ("global", xg)):
            for E in (0.01, 0.02, 0.04, 0.06):
                for mode in "IW":
                    for fee_name, fee in (("rebated", REBATED), ("full", TH)):
                        if fee_name == "full" and mode == "W":
                            continue
                        y = trades(xx, E, mode, fee)
                        a, b, s = st(y[y.start < cut]), st(y[y.start >= cut]), st(y)
                        rows.append(dict(off=off, fair=src, E=E, fill=mode, fee=fee_name, buys=s["buys"],
                                         matches=s["matches"], roi=s["roi"], se=s["se"], t=s["t"],
                                         half1=a["roi"], half2=b["roi"]))
                        if off == 60 and src == "kalshi" and E == 0.04:
                            verdict[(mode, fee_name)] = (s, a, b)
        if off == 60:
            y = trades(x, 0.04, "I")
            det = []
            for g, yy in y.groupby("game"):
                det.append(dict(slice=g, **st(yy)))
            for lo_, hi_ in ((0.04, 0.06), (0.06, 0.10), (0.10, 0.20), (0.20, 9)):
                det.append(dict(slice=f"edge {lo_:.0%}-{hi_:.0%}" if hi_ < 9 else f"edge {lo_:.0%}+",
                                **st(y[(y.edge >= lo_) & (y.edge < hi_)])))
            for lo_, hi_ in ((0.35, 0.5), (0.5, 0.65), (0.65, 0.85), (0.85, 0.951)):
                det.append(dict(slice=f"fair {lo_:.2f}-{min(hi_, .95):.2f}", **st(y[(y.fair >= lo_) & (y.fair < hi_)])))
            first = y.sort_values("t", kind="stable").drop_duplicates("m")
            det.append(dict(slice="first buy per match", **st(first)))
            D = pd.DataFrame(det)
    R = pd.DataFrame(rows)
    lines.append("\nAll variants (roi / se / halves in %; t clustered by match):")
    lines.append(R.round(2).to_string(index=False))
    lines.append("\nSlices at 60s, Kalshi fair, edge 4%, fill I, rebated fee (information only):")
    lines.append(D.round(2).to_string(index=False))
    I, h1, h2 = verdict[("I", "rebated")]
    W = verdict[("W", "rebated")][0]
    F = verdict[("I", "full")][0]
    c1 = I["matches"] >= 100 and I["roi"] > 0 and I["t"] >= 3
    c2 = h1["roi"] > 0 and h2["roi"] > 0
    c3 = W["roi"] > 0
    lines.append(f"\nRule at 60s, edge 4%, rebated fee: fill I ROI {I['roi']:+.2f}% +/- {I['se']:.2f} (t {I['t']:.2f}, "
                 f"{I['matches']} matches, {I['buys']} buys) [{'ok' if c1 else 'fails'}]; halves {h1['roi']:+.2f}% / "
                 f"{h2['roi']:+.2f}% [{'ok' if c2 else 'fails'}]; fill W {W['roi']:+.2f}% [{'ok' if c3 else 'fails'}]")
    lines.append("VERDICT: " + ("PASS (worth a live paper log)" if c1 and c2 and c3 else "NOT SUPPORTED"))
    lines.append(f"Full fee (from Jan 1 2027), fill I: {F['roi']:+.2f}% +/- {F['se']:.2f} (t {F['t']:.2f}): "
                 + ("survives" if F["roi"] > 0 and F["t"] >= 2 else "does not survive"))
    txt = "\n".join(lines)
    (out / "report.txt").write_text(txt + "\n")
    R.to_csv(out / "rows.csv", index=False)
    print(txt)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "/var/tmp/kalshi_pmus_tennis"))
