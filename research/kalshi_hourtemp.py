"""Do Kalshi's hourly temperature markets lag the airport readings they settle on?   python research/kalshi_hourtemp.py OUT

RULE (fixed Dec 15 2026, after checking that the rebuilt index matches official values, before any Kalshi price was fetched)
Markets: KXTEMPNYCHS / KXTEMPMIAH / KXTEMPCHIHS / KXTEMPLAXHS hours whose rules name Synoptic Data, closing Sep 10 - Dec 15 2026, with an
official value. YES wins if the value is above the strike (Kalshi's own result is what pays).
Readings: free one-minute airport temperatures (IEM archive, whole degrees F), a stand-in for the paid Synoptic feed. At time T a
trader is assumed to have readings labelled T - 3 min or earlier. Each station's latest reading must be under 10 min old; at
least 4 stations (NYC 6, Chicago 3). Station offsets are removed (train means).
Fair: index at the close = A(T) + a + b x (A(T) - A(T - 15 min)), fitted on TRAIN per city and minutes to go; the chance of beating the
strike comes from the TRAIN residuals' own distribution, smoothed with a normal kernel of 0.15 F.
TRAIN = first 60% of days, TEST = the rest. Decision times T = 30 / 20 / 10 / 5 / 2 minutes before the close. Buy YES at the ask or NO at
1 - bid (one-minute candle close at T, carried forward) when fair - price - fee >= 3 / 6 / 10 / 15 cents; price 3c to 97c; one contract, one buy a
market and decision time, held. Fee 0.07 p (1 - p).
That is 5 x 4 = 20 variants, all cities and both sides pooled. PICK = best TRAIN t with 100+ TRAIN buys; t clustered by UTC day.
PASS needs, for the pick on TEST: 100+ buys, return on cost > 0 with t >= 3, both halves > 0, and still > 0 when filled a minute later
(only if the price is then no worse than the signal price). Otherwise NOT SUPPORTED. A PASS earns a live paper log with a real feed, not trading.
Descriptive only: accuracy against Kalshi's mid, other reading delays, cities, sides, how prices move after a disagreement, volume.
END RULE
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

TAUS, EDGES, MIN_ST, DELAY = (30, 20, 10, 5, 2), (.03, .06, .10, .15), {"NYC": 6, "MIA": 4, "CHI": 3, "LAX": 4}, 3


_X = np.linspace(-6, 6, 24001)
_P = np.array([.5 * (1 + math.erf(v / math.sqrt(2))) for v in _X])


def ndtr(z):
    return np.interp(z, _X, _P)


def readings(O: Path, city: str) -> pd.DataFrame:
    """Station readings on a full minute grid, each carried forward at most 10 minutes."""
    w = pd.read_parquet(O / f"wide_{city}.parquet")
    return w.reindex(pd.date_range(w.index.min(), w.index.max() + pd.Timedelta(hours=2), freq="min")).ffill(limit=9)


def events(O: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    m = pd.read_parquet(O / "markets.parquet")
    m = m[m.rules.str.contains("Synoptic") & m.result.isin(["yes", "no"]) & m.value.notna()].copy()
    m["close"] = pd.to_datetime(m.close, utc=True, format="ISO8601").dt.tz_localize(None)
    m = m[m.close >= "2026-09-10"]
    e = m.groupby("event").agg(city=("city", "first"), close=("close", "first"), value=("value", "first")).reset_index()
    return m, e


def index_at(w: pd.DataFrame, off: pd.Series, t: pd.Series, need: int) -> np.ndarray:
    x = w.reindex(pd.DatetimeIndex(t)) - off
    return np.where(x.notna().sum(axis=1) >= need, x.mean(axis=1), np.nan)


def forecasts(O: Path, e: pd.DataFrame, cut, delay: int = DELAY) -> tuple[pd.DataFrame, dict]:
    out, res = [], {}
    for city, g in e.groupby("city"):
        w = readings(O, city)
        tr = w[w.index < cut]
        off = (tr.sub(tr.mean(axis=1), axis=0))[tr.notna().sum(axis=1) >= MIN_ST[city]].mean()
        for tau in TAUS:
            T = g.close - pd.Timedelta(minutes=tau + delay)
            a0, a1 = index_at(w, off, T, MIN_ST[city]), index_at(w, off, T - pd.Timedelta(minutes=15), MIN_ST[city])
            d = g.assign(tau=tau, a=a0, slope=a0 - a1).dropna(subset=["a", "slope"])
            t = d[d.close < cut]
            X = np.c_[np.ones(len(t)), t.slope]
            b = np.linalg.lstsq(X, t.value - t.a, rcond=None)[0]
            d["fc"] = d.a + b[0] + b[1] * d.slope
            res[city, tau] = (d.value - d.fc)[d.close < cut].to_numpy()
            out.append(d)
    return pd.concat(out), res


def quotes(O: Path, m: pd.DataFrame) -> pd.DataFrame:
    """Bid / ask in force at T and at T + 1 minute for every market and decision time."""
    q = pd.concat([pd.read_parquet(f) for f in sorted((O / "candles").glob("*.parquet"))], ignore_index=True)
    q = q[q.ticker.isin(m.ticker)].sort_values("ts")
    q["ticker"] = q.ticker.astype(str)
    m = m.assign(c=(m.close - pd.Timestamp(0)) // pd.Timedelta(seconds=1), ticker=m.ticker.astype(str))
    out = []
    for tau in TAUS:
        k = m[["ticker", "event", "strike", "result", "c"]].assign(tau=tau)
        for nm, add in (("", 0), ("_w", 60), ("_5", 300)):
            k = pd.merge_asof(k.assign(k=k.c - tau * 60 + add).sort_values("k"), q[["ticker", "ts", "bid", "ask"]].rename(columns={"bid": "bid" + nm, "ask": "ask" + nm, "ts": "ts" + nm}),
                              left_on="k", right_on="ts" + nm, by="ticker", direction="backward", tolerance=3600)
        v = q.merge(m[["ticker", "c"]], on="ticker"); v = v[(v.ts > v.c - tau * 60) & (v.ts <= v.c - tau * 60 + 60)].groupby("ticker").vol.sum()
        k["vol1"] = k.ticker.map(v).fillna(0)
        out.append(k)
    return pd.concat(out)


def build(O: Path, delay: int = DELAY):
    m, e = events(O)
    days = np.sort(e.close.dt.floor("D").unique()); cut = pd.Timestamp(days[int(len(days) * .6)])
    fc, res = forecasts(O, e, cut, delay)
    d = quotes(O, m).merge(fc[["event", "tau", "city", "close", "value", "fc", "slope"]], on=["event", "tau"])
    p = np.empty(len(d))
    for (c, tau), ix in d.groupby(["city", "tau"]).indices.items():
        z = (d.fc.to_numpy()[ix] - d.strike.to_numpy()[ix])[:, None] + res[c, tau][None, :]
        p[ix] = ndtr(z / .15).mean(axis=1)
    d["p"], d["yes"], d["test"], d["day"] = p, (d.result == "yes").astype(float), d.close >= cut, d.close.dt.floor("D")
    d.loc[~d.bid.between(.0001, .9999), "bid"] = np.nan; d.loc[~d.ask.between(.0001, .9999), "ask"] = np.nan
    d["mid"] = (d.bid + d.ask) / 2
    fee = lambda x: .07 * x * (1 - x)
    ey = (d.p - d.ask - fee(d.ask)).where(d.ask.between(.03, .97)); en = (1 - d.p - (1 - d.bid) - fee(1 - d.bid)).where((1 - d.bid).between(.03, .97))
    d["no"] = en.fillna(-9) > ey.fillna(-9); d["edge"] = np.fmax(ey.fillna(-9), en.fillna(-9))
    d["px"] = np.where(d.no, 1 - d.bid, d.ask); d["px_w"] = np.where(d.no, 1 - d.bid_w, d.ask_w); d["won"] = np.where(d.no, 1 - d.yes, d.yes)
    d["cost"] = d.px + fee(d.px); d["cost_w"] = d.px_w + fee(d.px_w); d["okw"] = d.px_w <= d.px + 1e-9
    return d, cut


def roi(x: pd.DataFrame, cost: str = "cost") -> tuple[float, float, float, int]:
    if len(x) < 2: return np.nan, np.nan, np.nan, len(x)
    g = pd.DataFrame({"d": x.day, "v": x.won - x[cost], "c": x[cost]}).groupby("d").sum(); n = len(g)
    r = g.v.sum() / g.c.sum(); se = np.sqrt(((g.v - r * g.c) ** 2).sum() * n / max(n - 1, 1)) / g.c.sum()
    return r, se, r / se if se > 0 else np.nan, len(x)


fmt = lambda s: f"{s[0]:+6.1%} ± {s[1]:.1%} (t {s[2]:+.1f}, n {s[3]})"


def run(O: Path) -> None:
    d, cut = build(O)
    print(f"{d.event.nunique()} city-hours, {d.ticker.nunique()} markets, {d.day.min():%b %d} - {d.day.max():%b %d}, TEST from {cut:%b %d}; hours by city {d.groupby('city').event.nunique().to_dict()}")
    tr, te = d[~d.test], d[d.test]
    rows = []
    for tau in TAUS:
        for e in EDGES:
            a, b = tr[(tr.tau == tau) & (tr.edge >= e)], te[(te.tau == tau) & (te.edge >= e)]
            rows.append((tau, e, roi(a), roi(b), roi(b[b.okw], "cost_w")))
            print(f"  T-{tau:2d} edge>={e:.2f}  train {fmt(rows[-1][2])}   test {fmt(rows[-1][3])}   test, filled a minute later {fmt(rows[-1][4])}")
    ok = [r for r in rows if r[2][3] >= 100]
    tau, e, a, b, w = max(ok, key=lambda r: r[2][2])
    x = te[(te.tau == tau) & (te.edge >= e)]; h = x.day.median(); h1, h2 = roi(x[x.day < h]), roi(x[x.day >= h])
    good = b[3] >= 100 and b[0] > 0 and b[2] >= 3 and h1[0] > 0 and h2[0] > 0 and w[0] > 0
    print(f"PICK T-{tau} edge>={e}: train {fmt(a)}\n  TEST {fmt(b)}; halves {fmt(h1)} / {fmt(h2)}; a minute later {fmt(w)}\n  VERDICT: {'PASS' if good else 'NOT SUPPORTED'}; test variants positive: {sum(r[3][0] > 0 for r in rows)} of {len(rows)}")
    print("\nDescriptive (TEST): squared error of fair vs Kalshi's mid, quotes both sides, spread <= 10c, mid 3-97c")
    for tau in TAUS:
        y = te[(te.tau == tau) & (te.ask - te.bid <= .10) & te.mid.between(.03, .97)]
        z = y.assign(v=(y.p - y.yes) ** 2 - (y.mid - y.yes) ** 2).groupby("day").v.agg(["sum", "size"]); g = z["sum"].sum() / z["size"].sum(); se = np.sqrt(((z["sum"] - g * z["size"]) ** 2).sum()) / z["size"].sum()
        mv = ((y.bid_5 + y.ask_5) / 2 - y.mid); gap = y.p - y.mid; s = mv.notna() & (gap.abs() >= .05)
        print(f"  T-{tau:2d}: n {len(y):5d} fair {((y.p - y.yes) ** 2).mean():.4f} Kalshi {((y.mid - y.yes) ** 2).mean():.4f} diff {g:+.4f} ± {se:.4f}; spread p50 {(y.ask - y.bid).median():.2f}; "
              f"when they differ by 5c+ ({s.sum()}), mean gap {gap[s].abs().mean() * 100:.1f}c, mid moves {(mv * np.sign(gap))[s].mean() * 100:+.1f}c toward fair in 5 min" if tau > 5 else
              f"  T-{tau:2d}: n {len(y):5d} fair {((y.p - y.yes) ** 2).mean():.4f} Kalshi {((y.mid - y.yes) ** 2).mean():.4f} diff {g:+.4f} ± {se:.4f}; spread p50 {(y.ask - y.bid).median():.2f}")
    print(f"pick by city: " + "; ".join(f"{c} {fmt(roi(g))}" for c, g in x.groupby("city")))
    print(f"pick by side: YES {fmt(roi(x[~x.no]))}; NO {fmt(roi(x[x.no]))}; contracts traded in the next minute p50 {x.vol1.median():.0f}, mean {x.vol1.mean():.0f}")
    sd = {k: round(float(np.std(v)), 2) for k, v in forecasts(O, events(O)[1], cut)[1].items()}; print("train error of the forecast (F):", sd)
    for dl in (0, 1, 2, 5):
        dd, _ = build(O, dl); y = dd[dd.test & (dd.tau == tau) & (dd.edge >= e)]; yy = dd[dd.test & (dd.tau == 2) & (dd.ask - dd.bid <= .1) & dd.mid.between(.03, .97)]
        print(f"reading delay {dl} min: pick on TEST {fmt(roi(y))}; T-2 squared error fair {((yy.p - yy.yes) ** 2).mean():.4f} vs Kalshi {((yy.mid - yy.yes) ** 2).mean():.4f}")


if __name__ == "__main__":
    run(Path(sys.argv[1]))
