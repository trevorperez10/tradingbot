"""Do Kalshi's BTC / ETH price markets lag spot? (research only; rules fixed here before any data was analysed)

    .venv/bin/python research/kalshi_crypto.py backtest DATA_DIR      # data from research/kalshi_crypto_fetch.py
    .venv/bin/python research/kalshi_crypto.py live LIVE_DIR          # data from research/kalshi_crypto_record.py
    .venv/bin/python research/kalshi_crypto.py prints DATA_DIR        # the prints section alone

Markets (checked Nov 30 2026, public /series and /events): every crypto series settles on CF Benchmarks' Real-Time
Index (BRTI for BTC, ETHUSD_RTI for ETH), as the simple average of the 60 one-second RTI values before the close.
  KXBTC15M / KXETH15M   one market every 15 min: YES if the closing 60s average >= the opening 60s average (the
                        strike, `floor_strike`, known at the open). Sub-cent price grid ("tapered_deci_cent").
  KXBTCD / KXETHD       hourly "above X" ladders (~188 / 300 strikes), each event open for 1 hour (5pm ET for a day).
  KXBTC / KXETH         hourly range brackets (thin; not tested).
Fees: series `fee_type` quadratic, `fee_multiplier` 1, i.e. the standard taker fee 0.07 x C x P x (1 - P), charged
unrounded per contract here (real fills round to $0.0001, negligible at size).

FAIR VALUE (fixed before running)
  Spot = Binance BTCUSDT / ETHUSDT 1-second closes (the deepest spot venue; free daily archives). RTI is USD, so the
  basis RTI / Binance is taken from the latest 15M market that opened at or before t: its strike (an RTI 60s average)
  over Binance's average of the same 60 seconds. For a 15M market's own decisions that cancels exactly: the strike in
  Binance units is Binance's own opening average. No value after t is used.
  Volatility: sigma^2 per second = sum of squared 10-second Binance log returns over the 3,600 s before t / 3,600.
  Settlement A = mean of the 60 one-second prices before the close. With tau = close - t seconds:
    tau >= 60:  ln A ~ N(ln S_t, sigma^2 (tau - 40))                 (60s average: tau - 60 + 60/3)
    tau < 60:   A = (k M + tau F) / 60, k = 60 - tau seconds already observed with mean M,
                ln F ~ N(ln S_t, sigma^2 tau / 3)
  fair(YES) = P(A >= K_binance). No drift term. One model, no alternatives tried.

SIGNALS AND FILLS (candle test; this is the test of record)
  Decision points: every 1-minute candle of a market (Kalshi /markets/candlesticks, close of the minute's best yes
  bid / ask), at times t with open + 60 <= t <= close - 60. Spot = the Binance 1s close ending at t.
  Markets: every KXBTC15M / KXETH15M market closing Oct 31 - Nov 30 2026 ("15M"), and every KXBTCD / KXETHD market
  whose strike was within 2% of spot at the event open ("hourly"), chosen before outcomes are known.
  YES: price = yes ask, edge = fair / (price + fee) - 1. NO: price = 1 - yes bid, edge = (1 - fair) / (price + fee) - 1.
  At most one buy per decision (the larger edge), 1 contract, held to settlement. Fee 0.07 p (1 - p) per contract.
  Fill I: at that candle's price. Fill W: at the worse of that price and the same side's price at the next minute's
  candle (if the market has no candle then, the quote is taken as unchanged).
  Variants: edge >= 2% / 5% / 10% / 20%  x  price paid in [0.05, 0.95] or [0.20, 0.80]   (8 per group; groups 15M and
  hourly are picked and judged separately).

TRAIN / TEST AND PASS RULE
  Split each group by event close time: the earliest 60% of events are train, the rest test.
  Returns are pooled (sum P&L / sum cost); errors are clustered by event (the 15-minute market, or the hourly event).
  Pick per group: the variant with the highest train t among those with >= 30 train events (fill I).
  PASS (per group) needs, on test, for the picked variant: ROI > 0 with t >= 3, both halves of test (by event close)
  positive, and fill W ROI > 0. Anything else is NOT SUPPORTED. Nothing else is changed after looking.
Also reported (descriptive, no verdict): every variant train / test; markouts (fair at t + 10 / 60 / 300 s, or the
result once past the close, minus the price paid, cents a contract); Brier of the model vs the Kalshi mid;
capacity from candle volume.

PRINTS (descriptive): a 15% hash sample of the 15M markets, every trade print. Price paid by the taker vs fair from spot
1 s before the print, by gap band, held to settlement. Lag estimate: for k = 0..30 s, the mean squared difference between
the print's yes price and fair(t - k) on prints priced 0.10-0.90; the k that minimises it is the lag at which Kalshi
prices look most like spot.

LIVE (descriptive): ~2 h of 1 s Kalshi books + Coinbase ticks. Lag = (a) cross-correlation of 1 s changes in Kalshi mid
with 1 s changes in fair at leads/lags -5..+30 s, (b) after a spot move of >= 5 bp in 1 s, the share of the implied
fair move that the Kalshi mid has made after 0 / 1 / 2 / 5 / 10 / 30 s. Capacity: contracts at the best ask.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

FEE = 0.07
EDGES = [0.02, 0.05, 0.10, 0.20]
RANGES = [(0.05, 0.95), (0.20, 0.80)]
S15 = {"KXBTC15M", "KXETH15M"}


class norm:  # scipy isn't installed; Abramowitz-Stegun 7.1.26 erf (abs error < 1.5e-7)
    @staticmethod
    def cdf(x):
        x = np.asarray(x, float)
        z = np.abs(x) / np.sqrt(2)
        t = 1 / (1 + 0.3275911 * z)
        y = 1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t \
            * np.exp(-z * z)
        return 0.5 * (1 + np.sign(x) * y)


def fee(p):
    return FEE * p * (1 - p)


class Spot:
    """Binance 1s closes on a dense second grid, with a trailing 1h realized variance from 10s returns."""

    def __init__(self, close: pd.Series):
        idx = close.index.to_numpy().astype(np.int64)
        self.t0 = int(idx[0])
        n = int(idx[-1]) - self.t0 + 1
        px = np.full(n, np.nan)
        px[idx - self.t0] = close.to_numpy()
        px = pd.Series(px).ffill().bfill().to_numpy()
        self.px = px
        self.cum = np.concatenate([[0.0], np.cumsum(px)])
        g = np.log(px[::10])
        sq = np.concatenate([[0.0], np.diff(g) ** 2])
        self.csq = np.cumsum(sq)

    def at(self, t):
        i = np.clip(np.asarray(t, dtype=np.int64) - self.t0, 0, len(self.px) - 1)
        return self.px[i]

    def mean(self, a, b):
        """Mean of seconds in (a, b]."""
        a = np.clip(np.asarray(a, np.int64) - self.t0 + 1, 0, len(self.px))
        b = np.clip(np.asarray(b, np.int64) - self.t0 + 1, 0, len(self.px))
        return (self.cum[b] - self.cum[a]) / np.maximum(b - a, 1)

    def var(self, t):
        """Trailing 1h variance per second; with less than 1h of history, whatever came before t."""
        j = np.clip((np.asarray(t, np.int64) - self.t0) // 10, 1, len(self.csq) - 1)
        lo = np.maximum(j - 360, 0)
        return (self.csq[j] - self.csq[lo]) / (10.0 * (j - lo))


def fair_yes(spot: Spot, t, close, k_bin):
    """P(60s average before close >= k_bin) given spot up to t (vectorised)."""
    t = np.asarray(t, np.int64)
    close = np.asarray(close, np.int64)
    k_bin = np.asarray(k_bin, float)
    tau = (close - t).astype(float)
    s = spot.at(t)
    v = np.maximum(spot.var(t), 1e-12)
    out = np.empty(len(t))
    far = tau >= 60
    sd = np.sqrt(v * np.maximum(tau - 40, 1e-9))
    out[far] = norm.cdf((np.log(s) - np.log(k_bin))[far] / sd[far])
    near = ~far
    if near.any():
        tn = np.maximum(tau[near], 1e-9)
        kobs = 60 - tn
        m = spot.mean(close[near] - 60, t[near])
        fstar = (60 * k_bin[near] - kobs * m) / tn
        sdn = np.sqrt(v[near] * tn / 3)
        pn = np.where(fstar <= 0, 1.0,
                      norm.cdf((np.log(s[near]) - np.log(np.maximum(fstar, 1e-9))) / sdn))
        out[near] = pn
    return np.clip(out, 1e-6, 1 - 1e-6)


def pooled(df: pd.DataFrame, cluster: str = "event") -> dict:
    """ROI = sum pnl / sum cost, t from event-clustered errors of the ratio."""
    if df.empty:
        return dict(n=0, events=0, cost=0.0, pnl=0.0, roi=np.nan, se=np.nan, t=np.nan)
    g = df.groupby(cluster)[["pnl", "cost"]].sum()
    roi = g.pnl.sum() / g.cost.sum()
    resid = g.pnl - roi * g.cost
    se = np.sqrt((resid ** 2).sum()) / g.cost.sum() if len(g) > 1 else np.nan
    return dict(n=len(df), events=len(g), cost=round(g.cost.sum(), 2), pnl=round(g.pnl.sum(), 2),
                roi=roi, se=se, t=roi / se if se and se > 0 else np.nan)


def fmt(r: dict) -> str:
    return (f"n {r['n']:>7}  events {r['events']:>5}  cost {r['cost']:>9.2f}  pnl {r['pnl']:>8.2f}  "
            f"ROI {100 * r['roi']:+6.2f}% +/- {100 * r['se']:.2f}  t {r['t']:+5.2f}")


# ---------------------------------------------------------------- backtest

def load(data: Path):
    ff = data / "failures.json"
    fails = json.loads(ff.read_text()) if ff.exists() else []
    if not ff.exists():
        print("(fetch still running on prints; candle coverage checked below instead of failures.json)")
    if fails:
        raise SystemExit(f"{len(fails)} download failures; finish the download first: {fails[:5]}")
    mk = pd.read_parquet(data / "markets.parquet")
    spots = {a: Spot(pd.read_parquet(data / f"spot_{a}.parquet")["close"]) for a in ("BTC", "ETH")}
    return mk, spots


def add_basis(mk: pd.DataFrame, spots: dict[str, Spot]) -> pd.DataFrame:
    """Strike in Binance units. 15M: Binance's own opening average. Hourly: strike / latest 15M basis at the open."""
    mk = mk.copy()
    mk["k_bin"] = np.nan
    basis_tables = {}
    for asset, sp in spots.items():
        m15 = mk[(mk.asset == asset) & mk.series.isin(S15)].sort_values("open_ts")
        b_avg = sp.mean(m15.open_ts.astype(np.int64) - 60, m15.open_ts.astype(np.int64))
        mk.loc[m15.index, "k_bin"] = b_avg
        basis_tables[asset] = pd.DataFrame({"open_ts": m15.open_ts.to_numpy(),
                                            "basis": (m15.strike / b_avg).to_numpy()})
    mk["basis_open"] = np.nan
    for asset, tab in basis_tables.items():
        sel = (mk.asset == asset) & ~mk.series.isin(S15)
        i = np.searchsorted(tab.open_ts.to_numpy(), mk.loc[sel, "open_ts"].to_numpy(), side="right") - 1
        ok = i >= 0
        b = np.where(ok, tab.basis.to_numpy()[np.maximum(i, 0)], np.nan)
        mk.loc[sel, "basis_open"] = b
        mk.loc[sel, "k_bin"] = mk.loc[sel, "strike"] / b
    mk["group"] = np.where(mk.series.isin(S15), "15M", "hourly")
    return mk


def basis_at(mk: pd.DataFrame, asset: str, t: np.ndarray) -> np.ndarray:
    m15 = mk[(mk.asset == asset) & mk.series.isin(S15)].sort_values("open_ts")
    b = (m15.strike / m15.k_bin).to_numpy()
    i = np.searchsorted(m15.open_ts.to_numpy(), t, side="right") - 1
    return np.where(i >= 0, b[np.maximum(i, 0)], np.nan)


def decisions(data: Path, mk: pd.DataFrame, spots: dict[str, Spot]) -> pd.DataFrame:
    c = pd.read_parquet(data / "candles.parquet").sort_values(["ticker", "t"])
    c = c.merge(mk[["ticker", "event", "series", "asset", "group", "open_ts", "close_ts", "k_bin", "result"]],
                on="ticker")
    # next-minute prices for fill W (if no candle at t + 60, the quote is taken as unchanged)
    nxt = c[["ticker", "t", "ask", "bid"]].copy()
    nxt["t"] = nxt["t"] - 60
    c = c.merge(nxt.rename(columns={"ask": "ask_next", "bid": "bid_next"}), on=["ticker", "t"], how="left")
    c["ask_next"] = c.ask_next.fillna(c.ask)
    c["bid_next"] = c.bid_next.fillna(c.bid)
    c = c[(c.t >= c.open_ts + 60) & (c.t <= c.close_ts - 60)].copy()
    c["fair"] = np.nan
    for asset, sp in spots.items():
        sel = (c.asset == asset).to_numpy()
        c.loc[sel, "fair"] = fair_yes(sp, c.t[sel].to_numpy(np.int64), c.close_ts[sel].to_numpy(np.int64),
                                      c.k_bin[sel].to_numpy())
        for h in (10, 60, 300):
            th = np.minimum(c.t[sel].to_numpy(np.int64) + h, c.close_ts[sel].to_numpy(np.int64) - 1)
            fh = fair_yes(sp, th, c.close_ts[sel].to_numpy(np.int64), c.k_bin[sel].to_numpy())
            past = (c.t[sel].to_numpy() + h) >= c.close_ts[sel].to_numpy()
            res = (c.result[sel] == "yes").to_numpy().astype(float)
            c.loc[sel, f"fair_{h}"] = np.where(past, res, fh)
    c = c[c.k_bin.notna()]
    yes_ok = (c.ask > 0) & (c.ask < 1)
    no_ok = (c.bid > 0) & (c.bid < 1)
    p_yes, p_no = c.ask, 1 - c.bid
    e_yes = np.where(yes_ok, c.fair / (p_yes + fee(p_yes)) - 1, -np.inf)
    e_no = np.where(no_ok, (1 - c.fair) / (p_no + fee(p_no)) - 1, -np.inf)
    side_yes = e_yes >= e_no
    c["side"] = np.where(side_yes, "yes", "no")
    c["edge"] = np.where(side_yes, e_yes, e_no)
    c["price"] = np.where(side_yes, p_yes, p_no)
    c["price_w"] = np.maximum(c.price, np.where(side_yes, c.ask_next, 1 - c.bid_next))
    c["won"] = np.where(side_yes, c.result == "yes", c.result == "no").astype(float)
    for h in (10, 60, 300):
        c[f"fv_{h}"] = np.where(side_yes, c[f"fair_{h}"], 1 - c[f"fair_{h}"])
    c["mid"] = np.where(yes_ok & no_ok, (c.ask + c.bid) / 2, np.nan)
    c["spread"] = c.ask - c.bid
    return c[np.isfinite(c.edge)]


def split(c: pd.DataFrame) -> pd.DataFrame:
    c = c.copy()
    c["phase"] = ""
    c["half"] = 0
    for g, d in c.groupby("group"):
        ev = d.groupby("event").close_ts.max().sort_values()
        cut = ev.iloc[int(len(ev) * 0.6)]
        test_ev = ev[ev >= cut]
        hcut = test_ev.iloc[len(test_ev) // 2] if len(test_ev) else np.inf
        idx = d.index
        c.loc[idx, "phase"] = np.where(d.event.map(ev) >= cut, "test", "train")
        c.loc[idx, "half"] = np.where(d.event.map(ev) >= hcut, 2, 1)
    return c


def trades(c: pd.DataFrame, edge: float, lo: float, hi: float, fill: str = "I") -> pd.DataFrame:
    d = c[(c.edge >= edge) & (c.price >= lo) & (c.price <= hi)].copy()
    p = d.price if fill == "I" else d.price_w
    d["cost"] = p + fee(p)
    d["pnl"] = d.won - d.cost
    return d


def backtest(data: Path) -> None:
    mk, spots = load(data)
    mk = add_basis(mk, spots)
    print("# Markets\n", mk.groupby("series").agg(markets=("ticker", "size"), events=("event", "nunique"),
                                                    volume=("volume", "sum")).to_string())
    # settlement check: Binance 60s average x basis vs Kalshi's expiration value and result
    m15 = mk[mk.series.isin(S15)].copy()
    for asset, sp in spots.items():
        sel = m15.asset == asset
        a = sp.mean(m15.loc[sel, "close_ts"].astype(np.int64) - 60, m15.loc[sel, "close_ts"].astype(np.int64))
        b = basis_at(mk, asset, m15.loc[sel, "open_ts"].to_numpy())
        est = a * b
        err = est / m15.loc[sel, "expiration_value"] - 1
        agree = ((est >= m15.loc[sel, "strike"]) == (m15.loc[sel, "result"] == "yes")).mean()
        print(f"{asset} 15M settlement from Binance x basis: median |err| {1e4 * err.abs().median():.2f} bp, "
              f"p95 {1e4 * err.abs().quantile(0.95):.2f} bp; outcome agrees {100 * agree:.1f}%")
    cand = pd.read_parquet(data / "candles.parquet", columns=["ticker"]).ticker.unique()
    m15all = mk[mk.series.isin(S15)]
    print(f"15M markets with candles: {m15all.ticker.isin(cand).sum()} of {len(m15all)}; "
          f"hourly markets with candles: {(~mk.series.isin(S15) & mk.ticker.isin(cand)).sum()}")
    c = split(decisions(data, mk, spots))
    print(f"\n# Decisions: {len(c)} ({c.groupby('group').size().to_dict()})")
    # calibration: model vs Kalshi mid where the spread is <= 5c
    for g, d in c[c.spread <= 0.05].groupby("group"):
        for ph, e in d.groupby("phase"):
            y = (e.result == "yes").astype(float)
            print(f"Brier {g} {ph}: model {((e.fair - y) ** 2).mean():.4f}  Kalshi mid {((e.mid - y) ** 2).mean():.4f}"
                  f"  ({len(e)} decisions, {e.event.nunique()} events)")
    rows = []
    for g in ("15M", "hourly"):
        cg = c[c.group == g]
        for edge in EDGES:
            for lo, hi in RANGES:
                for ph in ("train", "test"):
                    r = pooled(trades(cg[cg.phase == ph], edge, lo, hi))
                    rows.append(dict(group=g, edge=edge, lo=lo, hi=hi, phase=ph, **r))
    tab = pd.DataFrame(rows)
    print("\n# Every variant (fill I)")
    show = tab.pivot_table(index=["group", "edge", "lo", "hi"], columns="phase", values=["events", "roi", "t"])
    print((show.round(4)).to_string())
    print("\n# Picks and verdict")
    for g in ("15M", "hourly"):
        tr = tab[(tab.group == g) & (tab.phase == "train") & (tab.events >= 30)]
        if tr.empty:
            print(g, "no variant with 30 train events: NOT SUPPORTED")
            continue
        best = tr.sort_values("t", ascending=False).iloc[0]
        cg = c[(c.group == g) & (c.phase == "test")]
        ti = trades(cg, best.edge, best.lo, best.hi)
        tw = trades(cg, best.edge, best.lo, best.hi, "W")
        r, rw = pooled(ti), pooled(tw)
        h1, h2 = pooled(ti[ti.half == 1]), pooled(ti[ti.half == 2])
        ok = (r["roi"] > 0 and r["t"] >= 3 and h1["roi"] > 0 and h2["roi"] > 0 and rw["roi"] > 0)
        print(f"{g}: pick edge >= {best.edge:.0%}, price {best.lo}-{best.hi}; train ROI {100 * best.roi:+.2f}% "
              f"t {best.t:+.2f}")
        print(f"  test I  {fmt(r)}\n  test W  {fmt(rw)}\n  half 1  {fmt(h1)}\n  half 2  {fmt(h2)}")
        print(f"  VERDICT {g}: {'PASS' if ok else 'NOT SUPPORTED'}")
        mo = ti.assign(**{f"m{h}": 100 * (ti[f"fv_{h}"] - ti.cost) for h in (10, 60, 300)})
        mo["mres"] = 100 * mo.pnl
        print("  markouts, cents a contract (fair at +h minus cost; mean +/- se by event): " + "  ".join(
            f"{k} {mo.groupby('event')[k].mean().mean():+.2f} +/- "
            f"{mo.groupby('event')[k].mean().std() / np.sqrt(mo.event.nunique()):.2f}"
            for k in ("m10", "m60", "m300", "mres")))
    # descriptive: every decision by edge band, whole sample, both fills
    print("\n# All decisions by edge band (whole period, price 0.05-0.95)")
    c2 = c[(c.price >= 0.05) & (c.price <= 0.95)].copy()
    c2["band"] = pd.cut(c2.edge, [-np.inf, -0.1, -0.05, 0, 0.02, 0.05, 0.1, 0.2, np.inf])
    for g, d in c2.groupby("group"):
        for band, e in d.groupby("band", observed=True):
            ri = pooled(trades(e, -np.inf, 0, 1))
            rw = pooled(trades(e, -np.inf, 0, 1, "W"))
            print(f"{g:6} {str(band):15} I {fmt(ri)} | W ROI {100 * rw['roi']:+6.2f}% t {rw['t']:+5.2f}")
    # capacity: contracts traded per minute in the candles where the picked-style signals fire
    vol = c.groupby("group").volume.median()
    print("\nMedian contracts traded in a decision minute:", vol.to_dict())
    prints_report(data, mk, spots)


def prints_report(data: Path, mk: pd.DataFrame, spots: dict[str, Spot]) -> None:
    f = data / "prints.parquet"
    if f.exists():
        raw = pd.read_parquet(f)
    else:
        # download unfinished: use only the contiguous prefix of the fetch order (a time slice, not a set shaped by
        # which markets failed); stop at the first sampled market without a chunk
        from kalshi_crypto_fetch import in_sample
        order = mk[mk.series.isin(S15) & mk.ticker.map(in_sample)].ticker
        chunks = data / "prints_chunks"
        have = []
        for tk in order:
            if not (chunks / f"{tk}.parquet").exists():
                break
            have.append(tk)
        if not have:
            return
        print(f"\n(prints download unfinished: first {len(have)} of {len(order)} sampled markets in fetch order)")
        raw = pd.concat([pd.read_parquet(chunks / f"{tk}.parquet") for tk in have])
    p = raw.merge(mk[["ticker", "asset", "close_ts", "k_bin", "result", "open_ts"]], on="ticker")
    p = p[(p.t >= p.open_ts + 60) & (p.t < p.close_ts - 1)].copy()
    p["ts"] = np.floor(p.t).astype(np.int64)
    print(f"\n# Prints: {len(p)} on {p.ticker.nunique()} sampled 15M markets")
    lag_rows = {}
    for k in range(0, 31):
        err = []
        for asset, sp in spots.items():
            s = p[(p.asset == asset) & (p.yes_price >= 0.10) & (p.yes_price <= 0.90)]
            f_k = fair_yes(sp, s.ts.to_numpy() - k, s.close_ts.to_numpy(np.int64), s.k_bin.to_numpy())
            err.append(((s.yes_price.to_numpy() - f_k) ** 2))
        lag_rows[k] = float(np.concatenate(err).mean())
    best_k = min(lag_rows, key=lag_rows.get)
    print("Mean squared (print yes price - fair(t - k)), k seconds: " +
          "  ".join(f"{k}s {1e4 * v:.1f}" for k, v in lag_rows.items() if k in (0, 1, 2, 3, 5, 10, 20, 30)) +
          f"   (x1e-4; minimum at k = {best_k}s)")
    p["fair"] = np.nan
    for asset, sp in spots.items():
        sel = (p.asset == asset).to_numpy()
        p.loc[sel, "fair"] = fair_yes(sp, p.ts[sel].to_numpy() - 1, p.close_ts[sel].to_numpy(np.int64),
                                      p.k_bin[sel].to_numpy())
    yes = p.taker_yes == 1
    p["price"] = np.where(yes, p.yes_price, 1 - p.yes_price)
    p["fv"] = np.where(yes, p.fair, 1 - p.fair)
    p["won"] = np.where(yes, p.result == "yes", p.result == "no").astype(float)
    p = p[(p.price >= 0.05) & (p.price <= 0.95)]
    p["cost"] = p["count"] * (p.price + fee(p.price))
    p["pnl"] = p["count"] * p.won - p.cost
    p["gap"] = p.fv / (p.price + fee(p.price)) - 1
    p["event"] = p.ticker
    p["band"] = pd.cut(p.gap, [-np.inf, -0.1, -0.05, 0, 0.02, 0.05, 0.1, 0.2, np.inf])
    print("Taker prints by gap to fair (1s-old spot), held to settlement, $-weighted:")
    for band, e in p.groupby("band", observed=True):
        print(f"  {str(band):15} {fmt(pooled(e))}")
    print(f"Median print size {p['count'].median():.1f} contracts; prints per market {len(p) / p.ticker.nunique():.0f}")


# ---------------------------------------------------------------- live

def live(d: Path) -> None:
    books = pd.read_csv(d / "books.csv")
    spot = pd.read_csv(d / "spot.csv")
    meta = pd.read_csv(d / "markets.csv").drop_duplicates("ticker")
    print(f"# Live: {len(books)} book rows, {books.ticker.nunique()} markets, "
          f"{(books.ts.max() - books.ts.min()) / 60:.0f} min; spot ticks {len(spot)}; "
          f"Kalshi call median {books.rtt_ms.median():.0f} ms")
    out = []
    for asset in ("BTC", "ETH"):
        s = spot[spot["product"] == asset].copy()
        s["sec"] = np.floor(s.ts).astype(np.int64)
        sec = s.groupby("sec").price.last()
        sec = sec.reindex(np.arange(sec.index.min(), sec.index.max() + 1)).ffill()
        sp = Spot(sec)
        ms = meta[meta.asset == asset]
        b = books[books.ticker.isin(ms.ticker)].merge(ms, on="ticker")
        b = b[b.bid.notna() & b.ask.notna()].copy()
        b["sec"] = np.floor(b.ts).astype(np.int64)
        b = b[(b.sec > sp.t0 + 600)]  # 10 min of spot before the vol estimate is used
        b["mid"] = (b.bid + b.ask) / 2
        # strike in Coinbase units: 15M = Coinbase's own opening 60s average when recorded, else the strike as is
        open15 = (b.close_ts - 900).astype(np.int64)
        have = (open15 - 60) >= sp.t0
        k = b.floor_strike.to_numpy(float).copy()
        is15 = b.series.str.endswith("15M").to_numpy()
        k[is15 & have.to_numpy()] = sp.mean(open15[is15 & have.to_numpy()] - 60, open15[is15 & have.to_numpy()])
        b["k"] = k
        b["fair"] = fair_yes(sp, b.sec.to_numpy(), b.close_ts.to_numpy(np.int64), b.k.to_numpy())
        b = b[(b.close_ts - b.sec >= 60)]
        out.append(b.assign(asset=asset, spot_obj=None))
        # (a) cross-correlation of 1s changes, per market, mid 0.10-0.90
        xs = {}
        for lag in range(-5, 31):
            num, cnt = [], 0
            vals = []
            for tk, g in b[(b.mid > 0.1) & (b.mid < 0.9)].groupby("ticker"):
                g = g.drop_duplicates("sec").set_index("sec").sort_index()
                g = g.reindex(np.arange(g.index.min(), g.index.max() + 1)).ffill()
                dm = g.mid.diff()
                df_ = g.fair.diff().shift(lag)
                ok = dm.notna() & df_.notna()
                if ok.sum() > 30:
                    vals.append((dm[ok].to_numpy(), df_[ok].to_numpy()))
            if vals:
                a = np.concatenate([v[0] for v in vals])
                f_ = np.concatenate([v[1] for v in vals])
                xs[lag] = float(np.corrcoef(a, f_)[0, 1])
        if not xs:
            print(f"{asset}: not enough book data")
            continue
        top = max(xs, key=xs.get)
        print(f"\n{asset}: corr(d Kalshi mid at t, d fair at t - lag): " +
              "  ".join(f"{k:+d}s {v:.3f}" for k, v in xs.items() if k in (-2, -1, 0, 1, 2, 3, 5, 10, 20, 30)) +
              f"   peak at {top}s")
        # (b) event study: spot jumps >= 5 bp in 1 s
        r1 = np.diff(np.log(sp.px))
        jumps = np.where(np.abs(r1) >= 5e-4)[0] + 1 + sp.t0  # second at which the move is complete
        resp = {h: [] for h in (0, 1, 2, 5, 10, 30)}
        for tk, g in b[(b.mid > 0.1) & (b.mid < 0.9)].groupby("ticker"):
            g = g.drop_duplicates("sec").set_index("sec").sort_index()
            g = g.reindex(np.arange(g.index.min(), g.index.max() + 1)).ffill()
            for j in jumps:
                if j - 2 not in g.index or j + 30 not in g.index:
                    continue
                m0 = g.mid.loc[j - 2]
                f0, f1 = g.fair.loc[j - 2], g.fair.loc[j + 1]
                dfair = f1 - f0
                if abs(dfair) < 0.01:
                    continue
                for h in resp:
                    resp[h].append((g.mid.loc[j + h] - m0) / dfair)
        print(f"{asset}: spot jumps >= 5 bp/s: {len(jumps)}; market-jump pairs with a 1c+ fair move: "
              f"{len(resp[0])}. Share of the fair move in the Kalshi mid after h s (median / mean): " +
              "  ".join(f"{h}s {np.median(v):.2f}/{np.mean(v):.2f}" for h, v in resp.items() if v))
    b = pd.concat(out)
    b["is15"] = b.series.str.endswith("15M")
    b["edge"] = b.fair / (b.ask + fee(b.ask)) - 1
    near = b[(b.ask >= 0.2) & (b.ask <= 0.8)]
    for is15, g in near.groupby("is15"):
        name = "15M" if is15 else "hourly"
        print(f"\n{name}: books with ask 0.20-0.80: {len(g)}; median ask size {g.ask_size.median():.0f}, within 2c "
              f"{g.ask_size_2c.median():.0f}; median spread {100 * (g.ask - g.bid).median():.1f}c")
        for e in (0.02, 0.05, 0.10):
            sig = g[g.edge >= e]
            print(f"  ask >= {e:.0%} below fair (YES side): {len(sig)} book-seconds on {sig.ticker.nunique()} markets "
                  f"({100 * len(sig) / max(len(g), 1):.2f}%)")
        # model vs Kalshi level: mean (mid - fair)
        print(f"  mean |mid - fair| {100 * (g.mid - g.fair).abs().mean():.2f}c, corr {np.corrcoef(g.mid, g.fair)[0, 1]:.3f}")


def main() -> None:
    cmd, path = sys.argv[1], Path(sys.argv[2])
    if cmd == "prints":
        mk, spots = load(path)
        prints_report(path, add_basis(mk, spots), spots)
        return
    {"backtest": backtest, "live": live}[cmd](path)


if __name__ == "__main__":
    main()
