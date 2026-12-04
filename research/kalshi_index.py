"""Do Kalshi's S&P 500 / Nasdaq-100 markets lag the index, so a taker can buy below a model fair value?

    .venv/bin/python research/kalshi_index.py /var/tmp/kalshi_index

Data: research/kalshi_index_fetch.py (settled events since Nov 2 2026 of KXINXU and KXNASDAQ100U (hourly above/below),
KXINX and KXNASDAQ100 (daily close ranges), KXINX15M (S&P up in 15 min); every trade print, 1-minute Kalshi
candles; Yahoo 1-minute bars of ^GSPC, ^NDX, ^VIX). Refuses to run if failures.json isn't empty.

RULES, FIXED BEFORE RUNNING (Nov 30 2026; don't change after looking):

Index level known at time t: the close of the last Yahoo 1-minute bar that has ended (bar start + 60s <= t). That is
0-60s old (a live trader would see seconds-old prices), a handicap for the model, so a lag edge must survive it.
Settlement value: the market's own `expiration_value` / `result`.

Fair value. Driftless lognormal over the remaining time to the market's close_ts:
  P(I_T >= K) = Phi((ln(I_t / K) - V / 2) / sqrt(V)),  V = sum over the remaining regular-hours minutes of v(m),
  v(m) = k_idx * (VIX_t / 100)^2 / (252 * 390) * s_idx(bucket(m)).
VIX_t is the last completed ^VIX bar (VXN has no 1m bars on Yahoo; k_idx absorbs NDX's higher vol). s_idx is the
TRAIN mean squared 1m log return in each 30-minute bucket of the session, divided by its overall train mean (first
bar of each day excluded: overnight gap). k_idx = train mean squared 1m return / train mean of (VIX/100)^2/(252*390)
at the same minutes. Both fitted on train days only, no Kalshi data. Brackets: above-K = P(I_T >= floor); between =
P(>= floor) - P(> cap); below = 1 - P(>= cap). KXINX15M: P(I_T >= floor_strike), close_ts = window end.

Prints. Every Kalshi print on the settlement day with t in 09:31 ET .. close_ts - 120s, regular hours only, is an
ask someone took: buying the taker's side at that price was possible (YES at yes_price, NO at 1 - yes_price). Side
price 0.05-0.95. Fee 0.07 x P x (1 - P) per contract (unrounded; real fills round to $0.0001). Edge = fair_side /
(price + fee) - 1. A signal buys min(count, 100) contracts at the print price and holds to settlement.

Variants (16): min edge {0.02, 0.05, 0.10, 0.20} x group {hourly (KXINXU + KXNASDAQ100U), daily (KXINX +
KXNASDAQ100), 15m (KXINX15M), all}.

Split: the earliest 60% of trading days are train, the rest test. Returns pooled (sum P&L / sum cost), errors
clustered by event (one index's one settlement time; ratio estimator). Pick: highest train t among variants with >= 30
train events traded. PASS only if, on TEST: ROI > 0, event-clustered t >= 3.0, day-clustered t >= 2.0, and both halves
of the test days (split at the median day) positive. Anything else is NOT SUPPORTED. Others are reported, don't count.

Descriptive, no rule:
- Every ask: each traded market's 1-minute candle (ask / bid at the minute's close), YES at ask and NO at 1 - bid,
  one each per market-minute, same fair (bar ending at the candle's end) and same variants. No taker selection, but
  fills assume the quote is still there.
- Markouts of signal buys: model fair of the side at t + 60s / 300s (bars ending by then) minus price, and Kalshi's own
  next print >= t + 10s (oriented to the side) minus price.
- Lag: for prints with price 0.10-0.90 and >= 5 min left, mean squared error of (yes price - fair) when fair uses the
  index linearly interpolated between bar closes at t + delta, delta in -120..+120s. The delta with the smallest error
  is where Kalshi prices sit relative to the index (delta < 0: Kalshi lags; > 0: Kalshi leads the minute bars).
- Validity: Yahoo bar close at the settlement minute vs Kalshi expiration_value.
- Calibration: Brier of the model vs the Kalshi print price at the same prints. Capacity: print $ per day.
"""
from __future__ import annotations

import json
import sys
from math import erf
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

ET = ZoneInfo("America/New_York")
EDGES = (0.02, 0.05, 0.10, 0.20)
GROUPS = {"hourly": ("KXINXU", "KXNASDAQ100U"), "daily": ("KXINX", "KXNASDAQ100"), "15m": ("KXINX15M",),
          "all": ("KXINXU", "KXNASDAQ100U", "KXINX", "KXNASDAQ100", "KXINX15M")}
MINUTE_VAR_SCALE = 252 * 390
_erf = np.vectorize(erf)


def phi(x):
    x = np.asarray(x, dtype=float)
    return 0.5 * (1 + _erf(x / np.sqrt(2)))


def fee(p):
    return 0.07 * p * (1 - p)


# ---------------------------------------------------------------- index model
def session_minute(ts: np.ndarray) -> np.ndarray:
    """Minutes since 09:30 ET for each unix ts (may be fractional)."""
    d = pd.DatetimeIndex(pd.to_datetime(np.asarray(ts, dtype=float), unit="s", utc=True)).tz_convert(ET)
    return (d.hour * 60 + d.minute + d.second / 60 - 570).to_numpy(dtype=float)


def et_day(ts) -> np.ndarray:
    return pd.DatetimeIndex(pd.to_datetime(np.asarray(ts, dtype=float), unit="s", utc=True)).tz_convert(ET).strftime("%Y-%m-%d").to_numpy()


class IndexModel:
    def __init__(self, bars: pd.DataFrame, train_days: set[str]):
        self.series = {}
        vix = bars[bars.sym == "VIX"].sort_values("ts")
        self.vix_end = (vix.ts.to_numpy() + 60).astype(float)
        self.vix_close = vix.close.to_numpy(dtype=float)
        self.k, self.s = {}, {}
        for sym in ("SPX", "NDX"):
            b = bars[bars.sym == sym].sort_values("ts").copy()
            b["day"] = et_day(b.ts)
            b["min"] = session_minute(b.ts.to_numpy())
            b = b[(b["min"] >= 0) & (b["min"] < 390)]
            self.series[sym] = (b.ts.to_numpy(dtype=float) + 60, b.close.to_numpy(dtype=float))
            b["r"] = np.log(b.close).groupby(b.day).diff()
            tr = b[b.day.isin(train_days) & b.r.notna() & (b["min"] > 0)].copy()
            tr["bucket"] = (tr["min"] // 30).astype(int)
            tr["r2"] = tr.r ** 2
            prof = tr.groupby("bucket").r2.mean() / tr.r2.mean()
            self.s[sym] = np.array([prof.get(i, 1.0) for i in range(13)])
            vx = self.vix_at(tr.ts.to_numpy(dtype=float) + 60)
            self.k[sym] = tr.r2.mean() / np.nanmean((vx / 100) ** 2 / MINUTE_VAR_SCALE)
        # cumulative profile, per minute of session, to integrate v(m) quickly
        self.cum = {sym: np.concatenate([[0.0], np.cumsum(np.repeat(self.s[sym], 30)[:390])]) for sym in self.s}

    def vix_at(self, t):
        i = np.searchsorted(self.vix_end, t, side="right") - 1
        out = np.where(i >= 0, self.vix_close[np.clip(i, 0, None)], np.nan)
        return out

    def level_at(self, sym, t):
        """Close of the last bar ended by t."""
        end, close = self.series[sym]
        i = np.searchsorted(end, t, side="right") - 1
        return np.where(i >= 0, close[np.clip(i, 0, None)], np.nan), np.where(i >= 0, end[np.clip(i, 0, None)], np.nan)

    def level_interp(self, sym, t):
        end, close = self.series[sym]
        return np.interp(t, end, close)

    def variance(self, sym, t, close_ts):
        m0 = np.clip(session_minute(t), 0, 390)
        m1 = np.clip(session_minute(close_ts), 0, 390)
        c = self.cum[sym]

        def cumf(m):
            lo = np.floor(m).astype(int)
            hi = np.clip(lo + 1, 0, 390)
            return c[lo] + (m - lo) * (c[hi] - c[lo])
        prof = cumf(m1) - cumf(m0)
        vx = self.vix_at(t)
        return self.k[sym] * (vx / 100) ** 2 / MINUTE_VAR_SCALE * prof

    def fair_yes(self, sym, level, V, strike_type, floor, cap):
        sd = np.sqrt(np.maximum(V, 1e-12))

        def p_above(K):
            with np.errstate(divide="ignore", invalid="ignore"):
                return phi((np.log(level / K) - V / 2) / sd)
        st = np.asarray(strike_type)
        f = np.asarray(floor, dtype=float)
        c = np.asarray(cap, dtype=float)
        out = np.full(len(st), np.nan)
        above = np.isin(st, ["greater", "greater_or_equal"])
        out[above] = p_above(f)[above]
        between = st == "between"
        out[between] = (p_above(f) - p_above(c))[between]
        below = np.isin(st, ["less", "less_or_equal"])
        out[below] = (1 - p_above(c))[below]
        return np.clip(out, 1e-6, 1 - 1e-6)


# ---------------------------------------------------------------- stats
def pooled(df: pd.DataFrame, cluster: str) -> dict:
    if df.empty:
        return {"n": 0, "clusters": 0, "cost": 0.0, "pnl": 0.0, "roi": np.nan, "se": np.nan, "t": np.nan}
    g = df.groupby(cluster).agg(cost=("cost", "sum"), pnl=("pnl", "sum"))
    C, P = g.cost.sum(), g.pnl.sum()
    roi = P / C
    n = len(g)
    if n < 2:
        se = np.nan
    else:
        u = g.pnl - roi * g.cost
        se = np.sqrt(n / (n - 1) * (u ** 2).sum()) / C
    return {"n": len(df), "clusters": n, "cost": C, "pnl": P, "roi": roi, "se": se, "t": roi / se if se else np.nan}


def fmt(r: dict) -> str:
    return (f"n {r['n']:>6}  clusters {r['clusters']:>4}  cost ${r['cost']:>10,.0f}  pnl ${r['pnl']:>9,.0f}  "
            f"ROI {100 * r['roi']:+6.2f}% +/- {100 * r['se']:.2f}  t {r['t']:+.2f}")


# ---------------------------------------------------------------- main
def main(data: Path) -> int:
    fails = json.loads((data / "failures.json").read_text())
    if fails:
        print("failures.json not empty:", len(fails))
        return 1
    bars = pd.read_parquet(data / "index_1m.parquet")
    mk = pd.read_parquet(data / "markets.parquet")
    tr = pd.read_parquet(data / "trades.parquet")
    cd = pd.read_parquet(data / "candles.parquet")
    mk = mk[mk.result.isin(["yes", "no"])].copy()
    mk["day"] = et_day(mk.close_ts)
    days = sorted(set(et_day(bars[bars.sym == "SPX"].ts)))
    days = [d for d in days if d in set(mk.day)]
    ntrain = int(round(0.6 * len(days)))
    train_days, test_days = set(days[:ntrain]), days[ntrain:]
    print(f"trading days {len(days)}: train {days[0]}..{days[ntrain - 1]} ({ntrain}), "
          f"test {test_days[0]}..{test_days[-1]} ({len(test_days)})")
    model = IndexModel(bars, train_days)
    print("k (realized / VIX-implied var):", {k: round(v, 3) for k, v in model.k.items()})
    print("intraday var profile (30-min buckets):", {k: np.round(v, 2).tolist() for k, v in model.s.items()})

    # validity: Yahoo close at the settle minute vs expiration_value
    ev = mk.drop_duplicates("event_ticker")[["series", "index", "event_ticker", "close_ts", "expiration_value"]].copy()
    ev["ev"] = pd.to_numeric(ev.expiration_value, errors="coerce")
    lv = np.full(len(ev), np.nan)
    for sym in ("SPX", "NDX"):
        m = (ev["index"] == sym).to_numpy()
        lv[m] = model.level_at(sym, ev.close_ts.to_numpy(dtype=float)[m])[0]
    ev["yahoo"] = lv
    ev["diff_bp"] = (ev.yahoo / ev.ev - 1) * 1e4
    print("\nValidity: Yahoo close at the settle minute vs Kalshi expiration_value (bp):")
    print(ev.groupby("series").diff_bp.describe()[["count", "mean", "50%", "std", "min", "max"]].round(2).to_string())

    # ---- prints
    tr = tr.merge(mk[["ticker", "series", "index", "event_ticker", "strike_type", "floor", "cap", "close_ts",
                      "result", "day"]], on="ticker")
    tr = tr[(tr.ts <= tr.close_ts - 120) & (session_minute(tr.ts.to_numpy()) >= 1) & (et_day(tr.ts) == tr.day)]
    tr = tr[session_minute(tr.ts.to_numpy()) < 390].copy()

    def add_fair(df, tcol):
        lvl = np.full(len(df), np.nan)
        V = np.full(len(df), np.nan)
        t = df[tcol].to_numpy(dtype=float)
        for sym in ("SPX", "NDX"):
            m = (df["index"] == sym).to_numpy()
            lvl[m] = model.level_at(sym, t[m])[0]
            V[m] = model.variance(sym, t[m], df.close_ts.to_numpy(dtype=float)[m])
        df["level"] = lvl
        df["V"] = V
        df["fair_yes"] = model.fair_yes(None, lvl, V, df.strike_type.to_numpy(), df["floor"].to_numpy(),
                                        df["cap"].to_numpy())
        return df

    tr = add_fair(tr, "ts")
    tr = tr[tr.level.notna() & tr.V.notna()]
    tr["side_yes"] = tr.taker_side == "yes"
    tr["price"] = np.where(tr.side_yes, tr.yes_price, 1 - tr.yes_price)
    tr["fair"] = np.where(tr.side_yes, tr.fair_yes, 1 - tr.fair_yes)
    tr["won"] = np.where(tr.side_yes, tr.result == "yes", tr.result == "no").astype(float)
    tr = tr[(tr.price >= 0.05) & (tr.price <= 0.95)].copy()
    tr["edge"] = tr.fair / (tr.price + fee(tr.price)) - 1
    tr["q"] = np.minimum(tr["count"], 100)
    tr["cost"] = tr.q * (tr.price + fee(tr.price))
    tr["pnl"] = tr.q * tr.won - tr.cost
    tr["split"] = np.where(tr.day.isin(train_days), "train", "test")
    print(f"\nPrints used: {len(tr):,} on {tr.event_ticker.nunique()} events; "
          f"$ volume (capped) {tr.cost.sum():,.0f}; all prints uncapped ${(tr['count'] * tr.price).sum():,.0f}")

    # calibration: model vs Kalshi price (yes side), all prints
    yes_out = (tr.result == "yes").astype(float)
    print("\nBrier at prints (yes side), model vs Kalshi print price:")
    for sp in ("train", "test"):
        m = tr.split == sp
        print(f"  {sp}: model {np.mean((tr.fair_yes[m] - yes_out[m]) ** 2):.4f}  "
              f"kalshi {np.mean((tr.yes_price[m] - yes_out[m]) ** 2):.4f}  n {m.sum():,}")

    # ---- variants on prints
    print("\nPRINTS (buy alongside the taker), by variant: train | test")
    res = []
    for g, ser in GROUPS.items():
        for e in EDGES:
            s = tr[tr.series.isin(ser) & (tr.edge >= e)]
            a = pooled(s[s.split == "train"], "event_ticker")
            b = pooled(s[s.split == "test"], "event_ticker")
            res.append((g, e, a, b))
            print(f"  {g:>6} edge>={e:.2f}  TRAIN {fmt(a)}\n  {'':>6} {'':>10}  TEST  {fmt(b)}")
    elig = [r for r in res if r[2]["clusters"] >= 30 and np.isfinite(r[2]["t"])]
    if not elig:
        print("No variant has >= 30 train events: NOT SUPPORTED (no pick)")
        elig = [max(res, key=lambda r: r[2]["clusters"])]  # carry on for the descriptive sections only
    pick = max(elig, key=lambda r: r[2]["t"])
    g, e = pick[0], pick[1]
    s = tr[tr.series.isin(GROUPS[g]) & (tr.edge >= e)]
    te = s[s.split == "test"].copy()
    b_ev = pooled(te, "event_ticker")
    b_day = pooled(te, "day")
    med = test_days[len(test_days) // 2]
    h1 = pooled(te[te.day < med], "event_ticker")
    h2 = pooled(te[te.day >= med], "event_ticker")
    passed = b_ev["roi"] > 0 and b_ev["t"] >= 3 and b_day["t"] >= 2 and h1["roi"] > 0 and h2["roi"] > 0
    print(f"\nPICK (train t): group {g}, edge >= {e}")
    print(f"  train          {fmt(pick[2])}")
    print(f"  test by event  {fmt(b_ev)}")
    print(f"  test by day    {fmt(b_day)}")
    print(f"  test half 1    {fmt(h1)}  (days < {med})")
    print(f"  test half 2    {fmt(h2)}")
    print(f"  VERDICT: {'PASS' if passed else 'NOT SUPPORTED'}")

    # ---- markouts for the picked signal (all days)
    sig = s.copy()
    for N in (60, 300):
        t2 = sig.ts.to_numpy(dtype=float) + N
        lvl = np.full(len(sig), np.nan)
        V = np.full(len(sig), np.nan)
        for sym in ("SPX", "NDX"):
            m = (sig["index"] == sym).to_numpy()
            lvl[m] = model.level_at(sym, t2[m])[0]
            V[m] = model.variance(sym, np.minimum(t2[m], sig.close_ts.to_numpy(dtype=float)[m]),
                                  sig.close_ts.to_numpy(dtype=float)[m])
        fy = model.fair_yes(None, lvl, V, sig.strike_type.to_numpy(), sig["floor"].to_numpy(), sig["cap"].to_numpy())
        sig[f"mk{N}"] = np.where(sig.side_yes, fy, 1 - fy) - sig.price
    # Kalshi next print >= t+10s on the same market
    allp = tr.sort_values("ts")[["ticker", "ts", "yes_price"]]
    nxt = []
    by = {k: (v.ts.to_numpy(), v.yes_price.to_numpy()) for k, v in allp.groupby("ticker")}
    for tk, t0, sy in zip(sig.ticker, sig.ts, sig.side_yes):
        ts_, yp = by[tk]
        i = np.searchsorted(ts_, t0 + 10)
        nxt.append(np.nan if i >= len(ts_) else (yp[i] if sy else 1 - yp[i]))
    sig["mk10k"] = np.array(nxt) - sig.price
    w = sig.q
    print("\nMarkouts of the picked signal, contract-weighted, cents (all days):")
    for c, lab in (("mk10k", "Kalshi next print >= 10s"), ("mk60", "model fair at +60s"), ("mk300", "model fair at +300s")):
        m = sig[c].notna()
        print(f"  {lab:<26} {100 * np.average(sig[c][m], weights=w[m]):+.2f}c  (n {m.sum():,})")
    print(f"  claimed edge at signal      {100 * np.average(sig.fair - sig.price, weights=w):+.2f}c")

    # ---- every ask (candles)
    cd = cd.merge(mk[["ticker", "series", "index", "event_ticker", "strike_type", "floor", "cap", "close_ts",
                      "result", "day"]], on="ticker")
    cd = cd.sort_values(["ticker", "ts"])
    cd[["ask", "bid"]] = cd.groupby("ticker")[["ask", "bid"]].ffill()
    cd = cd[(cd.ts <= cd.close_ts - 120) & (session_minute(cd.ts.to_numpy()) >= 1)
            & (session_minute(cd.ts.to_numpy()) < 390) & (et_day(cd.ts) == cd.day)].copy()
    cd = add_fair(cd, "ts")
    rows = []
    for side in ("yes", "no"):
        x = cd.copy()
        x["price"] = x.ask if side == "yes" else 1 - x.bid
        x["fair"] = x.fair_yes if side == "yes" else 1 - x.fair_yes
        x["won"] = ((x.result == "yes") if side == "yes" else (x.result == "no")).astype(float)
        rows.append(x)
    ea = pd.concat(rows)
    ea = ea[ea.price.between(0.05, 0.95) & ea.level.notna()].copy()
    ea["edge"] = ea.fair / (ea.price + fee(ea.price)) - 1
    ea["cost"] = ea.price + fee(ea.price)
    ea["pnl"] = ea.won - ea.cost
    ea["split"] = np.where(ea.day.isin(train_days), "train", "test")
    print(f"\nEVERY ASK (1 contract per market-minute per side, candle quotes): {len(ea):,} quotes")
    for gg, ser in GROUPS.items():
        for e2 in EDGES:
            x = ea[ea.series.isin(ser) & (ea.edge >= e2)]
            print(f"  {gg:>6} edge>={e2:.2f}  TRAIN {fmt(pooled(x[x.split == 'train'], 'event_ticker'))}\n"
                  f"  {'':>6} {'':>10}  TEST  {fmt(pooled(x[x.split == 'test'], 'event_ticker'))}")
    x = ea[ea.edge < 0]
    print(f"  (control) edge < 0, all  {fmt(pooled(x, 'event_ticker'))}")
    print("  Brier on every-ask minutes (yes side, mid where spread <= 5c):")
    y = cd[(cd.ask - cd.bid <= 0.05) & cd.level.notna()].copy()
    y["mid"] = (y.ask + y.bid) / 2
    yo = (y.result == "yes").astype(float)
    print(f"    model {np.mean((y.fair_yes - yo) ** 2):.4f}  kalshi mid {np.mean((y.mid - yo) ** 2):.4f}  n {len(y):,}")

    # ---- lag: where Kalshi prices sit vs the index in time
    lg = tr[tr.yes_price.between(0.10, 0.90) & (tr.close_ts - tr.ts >= 300)].copy()
    print(f"\nLAG: prints 0.10-0.90 with >= 5 min left ({len(lg):,}); MSE of yes price - fair(index at t + delta)")
    out = []
    for d in (-120, -90, -60, -45, -30, -15, 0, 15, 30, 45, 60, 90, 120):
        lvl = np.full(len(lg), np.nan)
        V = np.full(len(lg), np.nan)
        t = lg.ts.to_numpy(dtype=float)
        for sym in ("SPX", "NDX"):
            m = (lg["index"] == sym).to_numpy()
            lvl[m] = model.level_interp(sym, t[m] + d)
            V[m] = model.variance(sym, t[m], lg.close_ts.to_numpy(dtype=float)[m])
        fy = model.fair_yes(None, lvl, V, lg.strike_type.to_numpy(), lg["floor"].to_numpy(), lg["cap"].to_numpy())
        err = lg.yes_price.to_numpy() - fy
        out.append((d, np.mean(err ** 2) * 1e4, np.mean(np.abs(err)) * 100))
        for grp in ("hourly", "15m", "daily"):
            mm = lg.series.isin(GROUPS[grp]).to_numpy()
            out[-1] = out[-1] + (np.mean(err[mm] ** 2) * 1e4 if mm.any() else np.nan,)
    print("  delta_s   MSE(c^2) all   MAE(c)   MSE hourly   MSE 15m   MSE daily")
    for d, mse, mae, h, f15, dd in out:
        print(f"  {d:>+6}   {mse:>10.2f}   {mae:>6.2f}   {h:>10.2f}   {f15:>7.2f}   {dd:>8.2f}")
    best = min(out, key=lambda r: r[1])
    print(f"  best delta {best[0]:+d}s (negative = Kalshi prices match an older index level, i.e. lag)")

    # ---- capacity
    print("\nCapacity:")
    tr["usd"] = tr["count"] * tr.price
    vol = tr.groupby(["day", "series"]).usd.sum().unstack().fillna(0)
    print("  print $ per day by series (median):", vol.median().round(0).to_dict())
    sd = s.groupby("day").cost.sum()
    print(f"  picked signal, capped $ per day: median {sd.median():,.0f}, mean {sd.mean():,.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1])))
