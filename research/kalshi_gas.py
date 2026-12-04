"""Kalshi daily US gas price (KXAAAGASD) vs a public-data model (Dec 3 2026). Research only: reads data on disk, no
orders.

    .venv/bin/python research/kalshi_gas_fetch.py /var/tmp/kalshi_gas     # markets, hourly candles, RBOB futures
    .venv/bin/python research/kalshi_gas.py /var/tmp/kalshi_gas           # writes report.txt there

Market: event D = "AAA national average regular gas price on day D strictly greater than $X", a ladder of strikes 0.5c
apart (`greater`, floor_strike). Opens 13:00 UTC on D-1, closes 04:59 UTC on D, settles on AAA's day-D number (~12:06
UTC on D; `expiration_value`, 4 decimals). The previous event settles before the next one opens, so AAA's day D-1 value
is public at every decision below. Fee: quadratic, multiplier 1 (0.07 x p(1-p) per contract, unrounded to $0.0001).

RULE (fixed Dec 3 2026 before any candle or futures price was fetched; sha256 of the text between the RULE and END RULE
lines is printed in report.txt):

Data: every settled KXAAAGASD event (live /markets and /historical/markets); y_D = the event's expiration_value (events
whose markets disagree on it are dropped). Hourly candles per market (bid / ask close, carried forward at most 3 hours).
RBOB gasoline front-month futures daily closes (Yahoo chart API, RB=F), a close dated d known from 19:30 UTC on d.

Decision times for event D: T1 = 14:00 UTC on D-1 (an hour after open), T2 = 20:00 UTC on D-1, T3 = 02:00 UTC on D.

Model (fitted on train only): OLS for dy_D = y_D - y_{D-1} on dy_{D-1}, dy_{D-2}, mean(dy_{D-7..D-1}), and the RBOB
change over the last 5 and the last 10 closes known at T1 (the same features at every T). Missing days: an event is
used only if y_{D-1} .. y_{D-8} all exist and both RBOB changes exist. Forecast distribution Normal(prediction, train
residual SD). P(yes) for strike X = 1 - Phi((X - prediction) / SD). Clipped to [0.001, 0.999].

Trades, at each decision time, every market of the event with a candle bid >= 0.01 and ask - bid <= 0.05:
- YES at the ask a if p / (a + fee(a)) - 1 >= E; NO at 1 - bid b if (1 - p) / (1 - b + fee(1 - b)) - 1 >= E.
- E in {5%, 10%, 20%, 40%}; 1 contract; held to the result.
Variants: time (T1/T2/T3) x side (yes / no / both) x E = 36.
Statistics: ROI = sum P&L / sum cost, pooled over trades; standard error clustered by event day (never one vote per day).

Split: events ordered by D; first 60% train, last 40% test. Pick the variant with the highest train t among those with
>= 30 train days with trades. PASS needs the pick's test ROI > 0 with t >= 2 on >= 30 test days, and both halves of the
test period positive. Otherwise NOT SUPPORTED.

Also reported, not in the verdict: Brier of the model vs the market mid on every market with a usable quote at each time
(paired by event day), the market mid's calibration, every variant's test result, and the volume traded after each
decision time. A PASS only earns a forward paper log; nothing here trades.
END RULE
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

FEE = 0.07


def phi(z):
    return 0.5 * (1 + np.vectorize(math.erf)(np.asarray(z, float) / math.sqrt(2)))

TIMES = {"T1": 14 * 3600 - 86400, "T2": 20 * 3600 - 86400, "T3": 2 * 3600}  # seconds from 00:00 UTC on D
EDGES = (0.05, 0.10, 0.20, 0.40)


def rule_hash() -> str:
    d = __doc__
    return hashlib.sha256(d[d.index("RULE (fixed"):d.index("END RULE")].encode()).hexdigest()[:8]


def fee(p):
    return FEE * p * (1 - p)


def load(D: Path):
    M = pd.read_parquet(D / "markets.parquet")
    C = pd.read_parquet(D / "candles.parquet")
    R = pd.read_parquet(D / "rbob.parquet")
    return M, C, R


def daily_series(M: pd.DataFrame) -> pd.Series:
    g = M.groupby("day").expiration_value.agg(["min", "max"])
    g = g[(g["max"] - g["min"]).abs() < 1e-9]
    return g["min"].sort_index()


def features(y: pd.Series, R: pd.DataFrame) -> pd.DataFrame:
    days = pd.DatetimeIndex(y.index)
    full = pd.Series(y.values, index=days).asfreq("D")
    dy = full.diff()
    X = pd.DataFrame(index=full.index)
    X["y_prev"] = full.shift(1)
    X["dy"] = dy
    X["dy1"] = dy.shift(1)
    X["dy2"] = dy.shift(2)
    X["dy7"] = dy.shift(1).rolling(7).mean()
    X["complete"] = full.shift(1).rolling(8).count() == 8
    # RBOB closes known at T1 = 14:00 UTC on D-1: closes dated <= D-2 (a close dated d is known from 19:30 UTC on d)
    r = R.set_index("date").close.sort_index()
    known = [r[r.index <= d - pd.Timedelta(days=2)] for d in X.index]
    X["rb5"] = [k.iloc[-1] - k.iloc[-6] if len(k) >= 6 else np.nan for k in known]
    X["rb10"] = [k.iloc[-1] - k.iloc[-11] if len(k) >= 11 else np.nan for k in known]
    X["y"] = full
    X = X[X.complete & X.y.notna() & X.y_prev.notna() & X.rb5.notna() & X.rb10.notna()]
    return X


COLS = ["dy1", "dy2", "dy7", "rb5", "rb10"]


def fit(X: pd.DataFrame):
    A = np.column_stack([np.ones(len(X))] + [X[c].values for c in COLS])
    b, *_ = np.linalg.lstsq(A, X.dy.values, rcond=None)
    res = X.dy.values - A @ b
    return b, float(np.sqrt((res ** 2).sum() / (len(X) - A.shape[1])))


def predict(X, b):
    A = np.column_stack([np.ones(len(X))] + [X[c].values for c in COLS])
    return X.y_prev.values + A @ b


def quotes(M: pd.DataFrame, C: pd.DataFrame, when: str) -> pd.DataFrame:
    """Bid / ask of every market at decision time `when`, last candle at or before it, at most 3h old."""
    m = M[["ticker", "day", "strike", "result"]].copy()
    m["ts"] = ((pd.to_datetime(m.day) - pd.Timestamp(0)) / pd.Timedelta(seconds=1)).astype("int64") + TIMES[when]
    c = C.sort_values("end_ts", kind="stable")
    q = pd.merge_asof(m.sort_values("ts", kind="stable"), c[["ticker", "end_ts", "bid", "ask", "volume"]],
                      left_on="ts", right_on="end_ts", by="ticker", direction="backward", tolerance=3 * 3600)
    after = c.assign(k=1).merge(m[["ticker", "ts"]], on="ticker")
    after = after[after.end_ts > after.ts].groupby("ticker").volume.sum()
    q["vol_after"] = q.ticker.map(after).fillna(0)
    q["time"] = when
    return q


def stat(t: pd.DataFrame) -> dict:
    if t.empty:
        return dict(trades=0, days=0, roi=np.nan, se=np.nan, t=np.nan)
    g = t.groupby("day").agg(pnl=("pnl", "sum"), cost=("cost", "sum"))
    n = len(g)
    r = g.pnl.sum() / g.cost.sum()
    se = math.sqrt(n / (n - 1) * ((g.pnl - r * g.cost) ** 2).sum()) / g.cost.sum() if n > 1 else np.nan
    return dict(trades=len(t), days=n, roi=100 * r, se=100 * se, t=r / se if se and se > 0 else np.nan)


def trades(Q: pd.DataFrame, side: str, E: float) -> pd.DataFrame:
    q = Q[(Q.bid >= 0.01) & (Q.ask - Q.bid <= 0.05 + 1e-9) & Q.p.notna()]
    out = []
    if side in ("yes", "both"):
        c = q.ask + fee(q.ask)
        y = q[q.p / c - 1 >= E]
        out.append(pd.DataFrame({"day": y.day, "cost": (y.ask + fee(y.ask)).values,
                                 "pnl": (y.result == "yes").astype(float).values - (y.ask + fee(y.ask)).values}))
    if side in ("no", "both"):
        nb = 1 - q.bid
        c = nb + fee(nb)
        y = q[(1 - q.p) / c - 1 >= E]
        cost = (1 - y.bid) + fee(1 - y.bid)
        out.append(pd.DataFrame({"day": y.day, "cost": cost.values,
                                 "pnl": (y.result == "no").astype(float).values - cost.values}))
    return pd.concat(out, ignore_index=True)


def main(D: Path):
    lines = [f"Kalshi daily gas price (KXAAAGASD) backtest; rule hash {rule_hash()}"]
    M, C, R = load(D)
    y = daily_series(M)
    X = features(y, R)
    days = sorted(X.index)
    cut = days[int(len(days) * 0.6)]
    tr, te = X[X.index < cut], X[X.index >= cut]
    b, sd = fit(tr)
    X["pred"] = predict(X, b)
    X["sd"] = sd
    lines.append(f"events with a value: {len(y)} ({y.index.min()} .. {y.index.max()}); usable for the model: {len(X)}; "
                 f"train {len(tr)} to {cut.date()} / test {len(te)}")
    lines.append(f"model: dy = {b[0]:+.5f} + " + " + ".join(f"{v:+.4f} {c}" for v, c in zip(b[1:], COLS))
                 + f"; train residual SD {sd * 100:.3f}c; daily change SD train {tr.dy.std() * 100:.3f}c")
    te_res = te.dy.values - (predict(te, b) - te.y_prev.values)
    lines.append(f"test residual SD {np.std(te_res) * 100:.3f}c (naive 'no change' {te.dy.std() * 100:.3f}c)")
    M = M.copy()
    M["day"] = pd.to_datetime(M.day)
    P = X[["pred", "sd"]]
    allq = []
    for when in TIMES:
        q = quotes(M, C, when).merge(P, left_on="day", right_index=True, how="inner")
        q["p"] = np.clip(1 - phi((q.strike - q.pred) / q.sd), 0.001, 0.999)
        allq.append(q)
    Q = pd.concat(allq, ignore_index=True)
    Q["half"] = np.where(Q.day < cut, "train", "test")
    rows = []
    for when in TIMES:
        for side in ("yes", "no", "both"):
            for E in EDGES:
                qq = Q[Q.time == when]
                t = trades(qq, side, E)
                t["day"] = pd.to_datetime(t.day)
                a, s = stat(t[t.day < cut]), stat(t[t.day >= cut])
                rows.append(dict(time=when, side=side, E=E, tr_days=a["days"], tr_roi=a["roi"], tr_t=a["t"],
                                 te_trades=s["trades"], te_days=s["days"], te_roi=s["roi"], te_se=s["se"], te_t=s["t"],
                                 _t=t))
    V = pd.DataFrame(rows)
    elig = V[V.tr_days >= 30]
    lines.append("\nVariants (roi / se in %; t clustered by event day):")
    lines.append(V.drop(columns="_t").round(2).to_string(index=False))
    if elig.empty:
        lines.append("\nNo variant has 30 train days with trades. VERDICT: NOT SUPPORTED")
    else:
        pk = elig.sort_values("tr_t", ascending=False).iloc[0]
        t = pk["_t"]
        tt = t[t.day >= cut]
        tdays = sorted(tt.day.unique())
        mid = tdays[len(tdays) // 2] if tdays else cut
        h1, h2 = stat(tt[tt.day < mid]), stat(tt[tt.day >= mid])
        ok = pk.te_days >= 30 and pk.te_roi > 0 and pk.te_t >= 2 and h1["roi"] > 0 and h2["roi"] > 0
        lines.append(f"\nPick (train t): {pk.time} {pk.side} E>={pk.E:.0%}: train {pk.tr_roi:+.2f}% (t {pk.tr_t:.2f}) -> "
                     f"test {pk.te_roi:+.2f}% +/- {pk.te_se:.2f} (t {pk.te_t:.2f}, {pk.te_days} days, {pk.te_trades} trades); "
                     f"test halves {h1['roi']:+.2f}% / {h2['roi']:+.2f}%")
        lines.append("VERDICT: " + ("PASS (worth a forward paper log)" if ok else "NOT SUPPORTED"))
        lines.append(f"test variants positive: {(V.te_roi > 0).sum()} of {V.te_roi.notna().sum()}")
    # accuracy
    lines.append("\nBrier, model vs market mid (markets with bid >= 0.01, spread <= 5c), by time and period:")
    u = Q[(Q.bid >= 0.01) & (Q.ask - Q.bid <= 0.05 + 1e-9)].copy()
    u["o"] = (u.result == "yes").astype(float)
    u["mid"] = (u.bid + u.ask) / 2
    for (when, half), g in u.groupby(["time", "half"]):
        d = g.assign(bm=(g.p - g.o) ** 2, bk=(g.mid - g.o) ** 2).groupby("day")[["bm", "bk"]].mean()
        diff = d.bm - d.bk
        lines.append(f"  {when} {half:5s}: model {d.bm.mean():.4f}  market {d.bk.mean():.4f}  diff {diff.mean():+.4f} "
                     f"+/- {diff.std() / math.sqrt(len(d)):.4f} ({len(d)} days, {len(g)} quotes)")
    lines.append("\nMarket mid calibration (all usable quotes):")
    u["bin"] = pd.cut(u.mid, [0, .05, .15, .3, .5, .7, .85, .95, 1])
    cal = u.groupby("bin", observed=True).agg(n=("o", "size"), mid=("mid", "mean"), won=("o", "mean"))
    lines.append(cal.round(3).to_string())
    lines.append("\nContracts traded after each decision time (median per event, all markets):")
    for when in TIMES:
        g = Q[Q.time == when].groupby("day").vol_after.sum()
        lines.append(f"  {when}: median {g.median():,.0f}, p25 {g.quantile(.25):,.0f}, p75 {g.quantile(.75):,.0f}")
    txt = "\n".join(lines)
    (D / "report.txt").write_text(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "/var/tmp/kalshi_gas"))
