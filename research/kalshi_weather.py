"""Do free weather-model forecasts beat Kalshi's daily-high-temperature prices?

    .venv/bin/python research/kalshi_weather.py /var/tmp/kalshi_weather

Data: research/kalshi_weather_fetch.py (20 US daily-high series, days Aug 1 - Nov 29 2026, hourly Kalshi candles,
Open-Meteo 00z single runs of GFS (gfs_seamless) and ECMWF IFS 0.25). Refuses to run if failures.json isn't empty.

RULES, FIXED BEFORE RUNNING (Nov 30 2026; don't change after looking):

Markets. Each event is one city's high on local day D, split into 6 brackets: `less X` (high <= X-1), `between
lo hi` (lo..hi), `greater X` (high >= X+1). The settled high is the market's `expiration_value` (an integer degF).

Decision times (local clock, zoneinfo):
- T1 = D-1 14:00 (day before), forecast = the 00z run of D-1.
- T2 = D 10:00 (morning of), forecast = the 00z run of D.
Both runs are public by ~08 UTC (GFS ~04:30, ECMWF open data ~08:00), before either time in every city, so no
look-ahead. Fresher runs (06z / 12z) are ignored: a handicap against the market, which can use them.

Forecast. For each model, the max of hourly 2 m temperature over the local-standard-time day D (the climate-report
day), at the station's coordinates. Probability model, fitted separately for T1 and T2 on TRAIN days only, one per
city: OLS high = a + b * gfs_max + c * ecmwf_max; error Normal(0, sigma_city) with sigma from the train residuals
(ddof 3). Bracket probability with integer highs: P(lo - 0.5 <= high < hi + 0.5). One model, no model search.

Prices. Kalshi hourly candle (best yes bid / ask at the end of each hour) last ending at or before T, no older than
3h. YES is bought at the ask, NO at 1 - bid. A side is tradable only at 0.02-0.98. Candles are quotes, not prints, so
there's no "ask someone already took" bias, but sizes aren't known: fills assume 10 contracts at the quoted price
(liquidity is reported separately). Fee: engine.kalshi_taker_fee (0.07 x C x P x (1 - P), up to $0.0001). Held to
settlement. Edge = p / (price + fee per contract) - 1 for the side bought.

Variants (24): time {T1, T2} x side {yes, no, both} x min edge {0.05, 0.10, 0.20, 0.40}. One 10-contract buy per
market per decision time when its edge clears the threshold.

Split: the earliest 60% of calendar days are train, the rest test. Returns are pooled (sum P&L / sum cost), errors
clustered by city-day (ratio estimator). Pick: the highest train t among variants with >= 50 train city-days traded.
PASS only if its TEST ROI > 0, test t >= 3.0 and both halves of the test days (split at the median day) are positive.
Anything else is NOT SUPPORTED. Other variants' test results are reported but don't count.

Descriptive (no rule): Kalshi calibration by price bucket at fixed hours before the close (mid when spread <= 10c),
model vs Kalshi Brier on the test days, and liquidity (contracts per market and per city-day, hourly volume near
the decision times).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from math import erf


class norm:  # noqa: N801  (scipy isn't in the venv)
    _v = np.vectorize(lambda x: 0.5 * (1 + erf(x / np.sqrt(2))) if np.isfinite(x) else float(x > 0))

    @staticmethod
    def cdf(x):
        return norm._v(np.asarray(x, dtype=float))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from engine import kalshi_taker_fee  # noqa: E402
from kalshi_weather_fetch import CITIES, MODELS  # noqa: E402

CONTRACTS = 10
TIMES = {"T1": (-1, 14), "T2": (0, 10)}  # (day offset from D, local hour)
EDGES = (0.05, 0.10, 0.20, 0.40)
SIDES = ("yes", "no", "both")
TRAIN_FRAC = 0.6
MIN_TRAIN_DAYS = 50
PASS_T = 3.0
MAX_AGE_S = 3 * 3600


def std_offset(tz: str) -> pd.Timedelta:
    """Local standard time offset (January), for the climate day."""
    return pd.Timestamp("2026-01-15 12:00").tz_localize(ZoneInfo(tz)).utcoffset()


def local_ts(day: pd.Timestamp, offset_days: int, hour: int, tz: str) -> float:
    t = (day + pd.Timedelta(days=offset_days)).replace(hour=hour).tz_localize(ZoneInfo(tz))
    return t.timestamp()


def forecasts(runs: pd.DataFrame, days: pd.DataFrame) -> pd.DataFrame:
    """Per (series, day, time): model max over the LST day from that time's run."""
    out = []
    runs = runs.set_index(["series", "run"]).sort_index()
    for (series, day), _ in days.groupby(["series", "day"]):
        tz = CITIES[series][4]
        off = std_offset(tz)
        d0 = pd.Timestamp(day)
        lo = (d0 - off).tz_localize("UTC")
        hi = lo + pd.Timedelta(days=1)
        for k, (doff, _h) in TIMES.items():
            run = (d0 + pd.Timedelta(days=doff)).tz_localize("UTC")
            if (series, run) not in runs.index:
                continue
            r = runs.loc[(series, run)]
            w = r[(r.time_utc >= lo) & (r.time_utc < hi)]
            if len(w) < 24 or w[list(MODELS)].isna().any().any():
                continue
            out.append({"series": series, "day": day, "time": k,
                        **{m: float(w[m].max()) for m in MODELS}})
    return pd.DataFrame(out)


def fit(fc: pd.DataFrame) -> dict:
    """Per (time, series) OLS on train rows: coefficients and residual sigma."""
    par = {}
    for (k, s), g in fc[fc.train & fc.high.notna()].groupby(["time", "series"]):
        X = np.column_stack([np.ones(len(g)), g[MODELS[0]], g[MODELS[1]]])
        beta, *_ = np.linalg.lstsq(X, g.high.values, rcond=None)
        res = g.high.values - X @ beta
        par[(k, s)] = (beta, float(np.sqrt((res ** 2).sum() / max(len(g) - 3, 1))), len(g))
    return par


def bracket_prob(mk: pd.DataFrame, mu: np.ndarray, sd: np.ndarray) -> np.ndarray:
    st = mk.strike_type.values
    lo = np.where(st == "less", -np.inf, np.where(st == "greater", mk.floor + 0.5, mk.floor - 0.5))
    hi = np.where(st == "less", mk.cap - 0.5, np.where(st == "greater", np.inf, mk.cap + 0.5))
    return norm.cdf((hi - mu) / sd) - norm.cdf((lo - mu) / sd)


def price_at(cd: pd.DataFrame, keys: pd.DataFrame) -> pd.DataFrame:
    """Latest candle at or before keys.t (per ticker), within MAX_AGE_S."""
    cd = cd.sort_values("ts")
    k = keys.sort_values("t").copy()
    k["t_i"] = k.t.astype("int64")
    m = pd.merge_asof(k, cd.rename(columns={"ts": "cts"}).assign(cts=lambda d: d.cts.astype("int64")),
                      left_on="t_i", right_on="cts", by="ticker", direction="backward")
    stale = (m.t_i - m.cts) > MAX_AGE_S
    m.loc[stale | m.cts.isna(), ["ask", "bid"]] = np.nan
    return m.drop(columns=["t_i"])


def ratio_stats(df: pd.DataFrame, cl: str = "cluster") -> dict:
    if df.empty:
        return {"n": 0, "clusters": 0, "cost": 0.0, "pnl": 0.0, "roi": np.nan, "se": np.nan, "t": np.nan}
    g = df.groupby(cl)[["pnl", "cost"]].sum()
    r = g.pnl.sum() / g.cost.sum()
    G = len(g)
    e = g.pnl - r * g.cost
    se = np.sqrt(G / max(G - 1, 1) * (e ** 2).sum()) / g.cost.sum() if G > 1 else np.nan
    return {"n": len(df), "clusters": G, "cost": g.cost.sum(), "pnl": g.pnl.sum(), "roi": r, "se": se,
            "t": r / se if se and se > 0 else np.nan}


def fee_pc(p: np.ndarray) -> np.ndarray:
    return np.array([kalshi_taker_fee(round(float(x), 2), CONTRACTS) / CONTRACTS for x in p])


def build_trades(q: pd.DataFrame) -> pd.DataFrame:
    """All candidate buys (both sides) with model p, price, edge, P&L for CONTRACTS contracts."""
    rows = []
    for side in ("yes", "no"):
        price = q.ask if side == "yes" else 1 - q.bid
        p = q.p if side == "yes" else 1 - q.p
        won = (q.result == "yes") if side == "yes" else (q.result == "no")
        ok = price.between(0.02, 0.98) & price.notna()
        d = q[ok].copy()
        d["side"] = side
        d["price"] = price[ok].round(2)
        d["pside"] = p[ok]
        d["won"] = won[ok]
        fpc = fee_pc(d.price.values)
        d["cost"] = CONTRACTS * (d.price + fpc)
        d["edge"] = d.pside / (d.price + fpc) - 1
        d["pnl"] = CONTRACTS * d.won.astype(float) - d.cost
        rows.append(d)
    return pd.concat(rows, ignore_index=True)


def fmt(s: dict) -> str:
    return (f"n {s['n']:5d}  city-days {s['clusters']:4d}  cost ${s['cost']:8.0f}  pnl ${s['pnl']:8.0f}  "
            f"ROI {100 * s['roi']:+6.1f}% +/- {100 * s['se']:4.1f}  t {s['t']:+5.2f}")


def main() -> None:
    d = Path(sys.argv[1])
    fails = json.loads((d / "failures.json").read_text())
    if fails:
        sys.exit(f"{len(fails)} failed downloads in failures.json: finish the fetch first")
    mk = pd.read_parquet(d / "markets.parquet")
    cd = pd.read_parquet(d / "candles.parquet")
    runs = pd.read_parquet(d / "runs.parquet")
    mk = mk[mk.result.isin(["yes", "no"])].copy()
    # the event's high: any market's numeric expiration_value (some carry a bracket label instead)
    mk["high"] = mk.groupby("event").high.transform("max")
    print(f"events without a numeric high (kept for trading, left out of the fit): "
          f"{mk[mk.high.isna()].event.nunique()}")
    mk["day"] = pd.to_datetime(mk.day)
    mk["city"] = mk.series.map(lambda s: CITIES[s][0])
    mk["cluster"] = mk.series + "|" + mk.day.dt.strftime("%Y-%m-%d")

    # sanity: the settled high agrees with the bracket results
    chk = mk[mk.high.notna()]
    chk = chk.assign(p1=bracket_prob(chk, chk.high.values, np.full(len(chk), 1e-6)))
    bad = ((chk.p1 > 0.5) != (chk.result == "yes")).sum()
    print(f"markets {len(mk)}, city-days {mk.cluster.nunique()}, bracket/high disagreements {bad}")

    days = sorted(mk.day.unique())
    cut = days[int(len(days) * TRAIN_FRAC)]
    print(f"days {pd.Timestamp(days[0]).date()} .. {pd.Timestamp(days[-1]).date()}; train < {pd.Timestamp(cut).date()}")

    ev = mk.groupby(["series", "day"]).high.first().reset_index()
    fc = forecasts(runs, ev).merge(ev, on=["series", "day"])
    fc["day"] = pd.to_datetime(fc.day)
    fc["train"] = fc.day < cut
    par = fit(fc)
    fc["mu"] = np.nan
    fc["sd"] = np.nan
    for i, r in fc.iterrows():
        if (r.time, r.series) in par:
            beta, sd, _ = par[(r.time, r.series)]
            fc.at[i, "mu"] = beta @ [1, r[MODELS[0]], r[MODELS[1]]]
            fc.at[i, "sd"] = sd
    fc = fc.dropna(subset=["mu"])

    print("\n## Forecast skill (|error| degF, by time)")
    for k in TIMES:
        for tr in (True, False):
            g = fc[(fc.time == k) & (fc.train == tr) & fc.high.notna()]
            err = g.high - g.mu
            z = err / g.sd
            print(f"{k} {'train' if tr else 'test '}: city-days {len(g)}, MAE fitted {err.abs().mean():.2f}, "
                  f"raw GFS {(g.high - g[MODELS[0]]).abs().mean():.2f}, raw ECMWF {(g.high - g[MODELS[1]]).abs().mean():.2f}, "
                  f"bias {err.mean():+.2f}, mean sigma {g.sd.mean():.2f}, |z|<1 {100 * (z.abs() < 1).mean():.0f}% (68% if calibrated)")

    # quotes at each decision time
    qs = []
    for k, (doff, hr) in TIMES.items():
        m = mk.copy()
        m["time"] = k
        m["t"] = [local_ts(dd, doff, hr, CITIES[s][4]) for dd, s in zip(m.day, m.series)]
        qs.append(m)
    q = pd.concat(qs, ignore_index=True)
    q = price_at(cd[["ticker", "ts", "ask", "bid"]], q)
    q = q.merge(fc[["series", "day", "time", "mu", "sd", "train"]], on=["series", "day", "time"], how="inner")
    q["p"] = bracket_prob(q, q.mu.values, q.sd.values)
    q["mid"] = (q.ask + q.bid) / 2
    print(f"\nquotes with a forecast: {len(q)}; with a usable ask {q.ask.between(0.02, 0.98).sum()}")

    tr = build_trades(q)

    print("\n## Variants (train / test), 10 contracts a buy, pooled ROI, errors clustered by city-day")
    res = []
    for k in TIMES:
        for side in SIDES:
            for e in EDGES:
                sel = tr[(tr.time == k) & (tr.edge >= e) & ((tr.side == side) if side != "both" else True)]
                a, b = ratio_stats(sel[sel.train]), ratio_stats(sel[~sel.train])
                res.append({"time": k, "side": side, "edge": e, "train": a, "test": b})
                print(f"{k} {side:4s} >= {e:.2f} | train {fmt(a)} | test ROI {100 * b['roi']:+6.1f}% t {b['t']:+5.2f} "
                      f"({b['clusters']} city-days)")
    elig = [r for r in res if r["train"]["clusters"] >= MIN_TRAIN_DAYS and not np.isnan(r["train"]["t"])]
    pick = max(elig, key=lambda r: r["train"]["t"])
    sel = tr[(tr.time == pick["time"]) & (tr.edge >= pick["edge"])
             & ((tr.side == pick["side"]) if pick["side"] != "both" else True) & ~tr.train]
    tdays = sorted(sel.day.unique())
    mid = tdays[len(tdays) // 2] if tdays else None
    h1, h2 = ratio_stats(sel[sel.day < mid]), ratio_stats(sel[sel.day >= mid])
    te = pick["test"]
    passed = te["roi"] > 0 and te["t"] >= PASS_T and h1["roi"] > 0 and h2["roi"] > 0
    print(f"\n## Pick on train: {pick['time']} {pick['side']} edge >= {pick['edge']:.2f}")
    print(f"train {fmt(pick['train'])}")
    print(f"test  {fmt(te)}")
    print(f"test halves: {100 * h1['roi']:+.1f}% (t {h1['t']:+.2f}, {h1['clusters']} city-days) / "
          f"{100 * h2['roi']:+.1f}% (t {h2['t']:+.2f}, {h2['clusters']} city-days)")
    print(f"VERDICT: {'PASS' if passed else 'NOT SUPPORTED'}")
    n_pos = sum(r["test"]["roi"] > 0 for r in res if r["test"]["n"])
    print(f"variants positive in test: {n_pos} of {sum(1 for r in res if r['test']['n'])}")

    # model vs market as forecasts on test days, same markets
    print("\n## Model vs Kalshi mid as forecasts (test days, markets with spread <= 10c)")
    for k in TIMES:
        g = q[(q.time == k) & ~q.train & (q.ask - q.bid <= 0.10) & q.ask.notna() & q.bid.notna()]
        y = (g.result == "yes").astype(float)
        bm, bk = ((g.p - y) ** 2).mean(), ((g.mid - y) ** 2).mean()
        blend = ((0.5 * g.p + 0.5 * g.mid - y) ** 2).mean()
        print(f"{k}: markets {len(g)}, Brier model {bm:.4f}, Kalshi mid {bk:.4f}, 50/50 blend {blend:.4f}")

    # by-side by-price diagnostics for the edge >= 0.05 sets (descriptive)
    print("\n## Test buys with edge >= 0.05 by price bucket (descriptive)")
    bins = [0, 0.1, 0.3, 0.5, 0.7, 0.9, 1.0]
    for k in TIMES:
        g = tr[(tr.time == k) & (tr.edge >= 0.05) & ~tr.train].copy()
        g["b"] = pd.cut(g.price, bins)
        for (side, b), h in g.groupby(["side", "b"], observed=True):
            s = ratio_stats(h)
            print(f"{k} {side:3s} {str(b):11s} n {s['n']:5d} mean p {h.pside.mean():.2f} won {h.won.mean():.2f} "
                  f"ROI {100 * s['roi']:+6.1f}% t {s['t']:+5.2f}")

    # Kalshi calibration by hours before close (all days)
    print("\n## Kalshi calibration: mid (spread <= 10c) vs result, all days, by local time (close = D 23:59)")
    snaps = {"D-1 14:00": (-1, 14), "D 00:00": (0, 0), "D 06:00": (0, 6), "D 10:00": (0, 10),
             "D 14:00": (0, 14), "D 18:00": (0, 18)}
    cb = [0, 0.05, 0.15, 0.30, 0.50, 0.70, 0.85, 0.95, 1.0]
    cal_rows = []
    for name, (doff, hr) in snaps.items():
        m = mk.copy()
        m["t"] = [local_ts(dd, doff, hr, CITIES[s][4]) for dd, s in zip(m.day, m.series)]
        m = price_at(cd[["ticker", "ts", "ask", "bid"]], m)
        m = m[(m.ask - m.bid <= 0.10) & m.ask.notna() & m.bid.notna()]
        m["mid"] = (m.ask + m.bid) / 2
        m["y"] = (m.result == "yes").astype(float)
        m["b"] = pd.cut(m.mid, cb, include_lowest=True)
        # ROI of buying YES at the ask (1 contract, fee) per bucket
        m = m[m.ask.between(0.01, 0.99)]
        fpc = np.array([kalshi_taker_fee(round(float(x), 2), 1) for x in m.ask])
        m["cost"] = m.ask + fpc
        m["pnl"] = m.y - m.cost
        for b, h in m.groupby("b", observed=True):
            s = ratio_stats(h)
            cal_rows.append({"time": name, "bucket": str(b), "markets": len(h), "mean_mid": h.mid.mean(),
                             "won": h.y.mean(), "se_won": h.y.std() / np.sqrt(len(h)) if len(h) > 1 else np.nan,
                             "roi_yes_at_ask": s["roi"], "t": s["t"]})
    cal = pd.DataFrame(cal_rows)
    with pd.option_context("display.width", 200, "display.max_rows", 200, "display.float_format", "{:.3f}".format):
        print(cal.to_string(index=False))

    # liquidity
    print("\n## Liquidity")
    vm = mk.volume
    cdv = mk.groupby("cluster").volume.sum()
    print(f"contracts per market: median {vm.median():.0f}, p25 {vm.quantile(.25):.0f}, p75 {vm.quantile(.75):.0f}; "
          f"per city-day median {cdv.median():.0f}; total {vm.sum() / 1e6:.1f}M over {mk.day.nunique()} days")
    byc = mk.groupby("city").volume.sum() / mk.groupby("city").day.nunique()
    print("per city-day by city: " + ", ".join(f"{c} {v / 1e3:.0f}k" for c, v in byc.sort_values(ascending=False).items()))
    hv = cd.merge(mk[["ticker", "series", "day"]], on="ticker")
    for k, (doff, hr) in TIMES.items():
        t0 = np.array([local_ts(dd, doff, hr, CITIES[s][4]) for dd, s in zip(hv.day, hv.series)])
        w = hv[(hv.ts > t0) & (hv.ts <= t0 + 3 * 3600)]
        per = w.groupby("ticker").volume.sum().reindex(mk.ticker, fill_value=0)
        print(f"{k}: contracts traded per market in the 3h after: median {per.median():.0f}, mean {per.mean():.0f}")
    pk = sel.copy()
    if len(pk):
        print(f"pick in test: {len(pk)} buys on {pk.cluster.nunique()} city-days over {len(tdays)} days "
              f"({len(pk) / max(len(tdays), 1):.1f} buys a day, median price {pk.price.median():.2f})")

    cal.to_csv(d / "calibration.csv", index=False)
    tr.to_parquet(d / "trades.parquet", index=False)


if __name__ == "__main__":
    main()
