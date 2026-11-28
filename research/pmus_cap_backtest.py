"""Per-match cap comparison for the hold-to-the-end Polymarket US trade (Nov 26 2026). Descriptive, no pass rule.

    .venv/bin/python research/pmus_cap_backtest.py /var/tmp/pmus_hist /var/tmp/lag_esports

Same buys as research/pmus_stop_backtest.py (matches up to Nov 7, 60s fill I primary, 70s beside it). Each buy spends
$10 (history has no sizes), in time order, until the match has $CAP in it; later buys on that match are skipped.
Held to the result. One $1,000 account, P&L booked on the match's start day (UTC); cash limits ignored.
Reports total P&L, ROI, worst match / day / week, daily P&L spread and max drawdown on $1,000 + cumulative P&L by day.
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P

STAKE, BANK = 10.0, 1000.0
CAPS = (10, 25, 50, 100, None)


def buys(U, H, off, mode):
    K = pd.read_parquet(f"{U}/links.parquet").assign(src="hist"); hist = pd.read_parquet(f"{U}/hist.parquet")
    K = K[K.start_ts < pd.Timestamp("2026-11-08", tz="UTC").timestamp()]
    x = P.build(K, hist[hist.cid.isin(K.cid)], P.fair_src(H), 2.0 - off)
    y = P.trades(x, .04, .35, mode).reset_index(drop=True)
    y = y.merge(K[["cid", "start_ts"]].rename(columns={"cid": "m"}), on="m", how="left").sort_values("t", kind="stable")
    y["r"] = y.won / y.cost - 1
    return y


def one(y, cap):
    spent = y.groupby("m").cumcount() * STAKE if cap is None else None
    used = {}; take = np.zeros(len(y))
    for i, m in enumerate(y.m.to_numpy()):
        left = math.inf if cap is None else cap - used.get(m, 0.0)
        s = min(STAKE, left)
        if s > 0: take[i] = s; used[m] = used.get(m, 0.0) + s
    d = y.assign(usd=take)[take > 0]; d["pnl"] = d.usd * d.r
    m = d.groupby("m").agg(pnl=("pnl", "sum"), usd=("usd", "sum"), st=("start_ts", "first"))
    m["day"] = pd.to_datetime(m.st, unit="s", utc=True).dt.floor("D")
    day = m.groupby("day").pnl.sum()
    day = day.reindex(pd.date_range(day.index.min(), day.index.max(), freq="D"), fill_value=0.0)
    wk = day.resample("W").sum()
    eq = BANK + day.cumsum(); dd = (eq.cummax() - eq).max()
    roi = m.pnl.sum() / m.usd.sum(); se = math.sqrt(((m.pnl - roi * m.usd) ** 2).sum()) / m.usd.sum()
    return dict(cap="none" if cap is None else f"${cap}", matches=len(m), deployed=m.usd.sum(), per_day=m.usd.sum() / len(day),
                pnl=m.pnl.sum(), pnl_per_day=day.mean(), roi_pct=100 * roi, t=roi / se, worst_match=m.pnl.min(),
                worst_day=day.min(), worst_week=wk.min(), day_sd=day.std(), losing_days_pct=100 * (day < 0).mean(),
                losing_weeks_pct=100 * (wk < 0).mean(), max_drawdown=dd)


def main(U, H):
    pd.set_option("display.width", 240)
    for off, mode in ((60, "I"), (70, "I"), (60, "W")):
        y = buys(U, H, off, mode)
        print(f"\noffset {off}s, fill {mode}: {len(y)} buys, {y.m.nunique()} matches, "
              f"{pd.to_datetime(y.t.min(), unit='s').date()} to {pd.to_datetime(y.t.max(), unit='s').date()}")
        print(pd.DataFrame([one(y, c) for c in CAPS]).round(2).to_string(index=False))


if __name__ == "__main__":
    main(*sys.argv[1:3])
