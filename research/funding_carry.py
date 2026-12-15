"""Crypto funding carry: can hedged spot / perpetual positions (or two perpetuals on two venues) earn more than T-bills
after fees, slippage, basis moves, capital tied up and forced exits? Research only: reads files on disk, no keys, no
orders, no exchange account.

    python research/funding_fetch.py OUT            # data (funding, 1m spot + perp klines, T-bills) -> OUT
    python research/funding_carry.py run OUT        # the fixed test below -> OUT/report.txt

RULE (fixed Dec 8 2026, before any funding history or price history was downloaded. Seen before fixing: response
shapes of each venue's API, about a dozen current funding rates printed by those probes, and which venues answer from
a US IP. The fee numbers below were looked up the same day; anything marked "unverified" could not be read from the
venue's own page. Don't change this text after looking at results: a deliberate change goes in experiments.toml
`changes` with a new fingerprint.)

QUESTION A (spot-perp carry; the test of record). Evidence venue: Binance (spot + USD-M perpetuals; not open to US
persons, so this answers "does the carry exist", not "can a US account collect it").
- Data: Binance USD-M settled funding rates (data.binance.vision fundingRate archive; each row's own settlement time,
  whatever the interval), Binance spot and USD-M perp 1-minute klines, for BTCUSDT, ETHUSDT, SOLUSDT, from the first
  month the funding archive has for the symbol to 2026-11-30 23:59 UTC. T-bills: FRED DTB3 (3-month, daily, carried
  forward over gaps), the opportunity cost of every dollar of capital.
- Position (per asset, its own book): long spot and short perp, the same coin quantity, notional N at entry.
- Signal, evaluated at each funding settlement time T of that symbol using only rates settled before T:
  F = mean of the settled rates in the 24h before T, annualized as F x (settlements a year at the current interval).
  Enter (from flat) when F >= H; exit (from in) when F < H / 2. Variants H in {0 (always in), 10%, 20%, 30%}
  annualized: 4 variants. H = 0 means enter at the first settlement and never exit before the end.
- Execution: orders fill at the open of the 1-minute bar starting at T + 1 min (so the settlement at T is collected
  or not according to the position held before T). Spot at that minute's open x (1 +/- slip), perp likewise. Taker fees on every leg.
- Funding: a short perp held over a settlement time receives rate x quantity x perp close of the minute before T
  (pays when the rate is negative).
- Costs, scenario S1 (the verdict): spot taker 0.10% (Binance VIP 0, read from its fee page Dec 8 2026), perp taker
  0.05% (Binance USD-M VIP 0; unverified, Hyperliquid's tier 0 is 0.045%), slippage per leg 2 bp BTC / ETH, 5 bp SOL.
  Scenario S2 (US retail, reported only): spot taker 0.90% (Coinbase Advanced US entry tier as reported by third
  parties after Sep 16 2026; unverified), perp taker 0.10% (unverified guess), same slippage.
- Capital: spot notional fully paid + perp margin at 3x (1/3 of perp notional) = 4/3 N while in; while flat the
  capital earns T-bills. Return = P&L / capital, daily, compounded nowhere (fixed N per asset).
- Margin and forced exits: the perp margin is separate from the spot (no cross-collateral). At 00:00 UTC daily, if
  the perp's loss since entry or the last reset exceeds 50% of its margin, reset: close and reopen both legs at
  that minute (full costs both ways; the trade counts as continuing). Liquidation: if any 1-minute perp HIGH reaches
  the price where the perp loss equals 90% of the margin, the perp is closed at that price plus a 1% liquidation
  fee and the spot is sold at that minute's close with fee and slippage; the book is flat until the next signal.
- Stress replay (per asset, H = picked variant, held in for the replay whatever the signal): windows
  2021-05-19, 2021-12-04, 2022-05-09..12, 2022-11-08..10, 2024-08-05, 2025-10-10..11 (those inside the data). In
  each, the perp venue is unreachable for 60 minutes starting at the minute of the window's largest absolute 1m
  perp return; at the end of the outage both legs are closed at the worst 1m price seen during the outage (spot at the
  lowest low, perp at the highest high) with S1 costs. Loss reported as % of capital.
- Statistics: daily excess return (strategy return minus T-bill return on the same capital) of the equal-weight
  portfolio of the three assets (each asset's capital 1/3); t-stat on weekly sums (ISO weeks, as clusters; funding
  is persistent day to day). Annualized mean excess, 95% CI, max drawdown of cumulative excess.
- Split: train = first data to 2023-12-31, test = 2024-01-01 to 2026-11-30. Pick H on train: the best weekly t of
  portfolio excess return under S1.
- PASS (A): the picked H on test has annualized excess return > 0 with weekly t >= 2.5, positive in both halves of
  the test period (split at its middle date), max drawdown of cumulative excess on test <= 10% of capital, no
  liquidation in test, and every stress-replay loss <= 5% of capital. FAIL: the test excess return's 95% upper
  bound < 0, or any other PASS condition unmet. A PASS means "the carry exists after costs at an offshore venue"; the
  US question then needs the forward log (Coinbase's US perpetual-style futures have no public funding history; their
  candles start Jul 18 2025).
- Reported, never the verdict: S2 costs; each asset alone; every H on test; realized vs the rate known 1 settlement
  earlier (timing); gross funding, fees, slippage, basis P&L and liquidation / reset costs separately.

QUESTION B (cross-venue funding spread; descriptive, can only produce a lead). Short the perp on the venue with the
higher trailing-24h funding, long the other, Binance USD-M vs Hyperliquid (hourly), BTC / ETH / SOL, from Hyperliquid's
first funding row. Enter when the annualized spread of the trailing means >= 10%, exit below 5%, perp taker fees 0.05%
(Binance) and 0.045% (Hyperliquid, tier 0, read from its docs Dec 8 2026) per leg, 2 / 5 bp slippage, capital 2/3 N
(two margins at 3x). No Hyperliquid price history is used: the two perps are assumed to track each other, so basis
between venues is not measured (a known blind spot; it makes B optimistic). Reported: annualized excess over T-bills,
weekly t, by year. Same split dates as A.
END RULE
"""

from __future__ import annotations

import argparse
import math
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

# Frozen constants (tests/test_funding_carry.py checks them against the docstring's numbers).
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT")
H_GRID = (0.0, 0.10, 0.20, 0.30)
EXIT_FRAC = 0.5
TRAIL_S = 24 * 3600
SPOT_FEE_S1, PERP_FEE_S1 = 0.0010, 0.0005
SPOT_FEE_S2, PERP_FEE_S2 = 0.0090, 0.0010
SLIP = {"BTCUSDT": 0.0002, "ETHUSDT": 0.0002, "SOLUSDT": 0.0005}
LEVERAGE = 3.0
RESET_LOSS_FRAC, LIQ_LOSS_FRAC, LIQ_FEE = 0.50, 0.90, 0.01
END_TS = "2026-11-30 23:59:00"
TRAIN_END, TEST_START = "2023-12-31", "2024-01-01"
T_PASS, MAX_DD, MAX_STRESS_LOSS = 2.5, 0.10, 0.05
STRESS = (("2021-05-19", "2021-05-19"), ("2021-12-04", "2021-12-04"), ("2022-05-09", "2022-05-12"),
          ("2022-11-08", "2022-11-10"), ("2024-08-05", "2024-08-05"), ("2025-10-10", "2025-10-11"))
OUTAGE_MIN = 60
B_ENTER, B_EXIT, HL_FEE = 0.10, 0.05, 0.00045

# Implementation choices the rule leaves open (fixed here before the first run, stated in the report):
CAPITAL = 1.0                       # per asset; notional N = CAPITAL / (1 + 1 / LEVERAGE) = 0.75
NOTIONAL = CAPITAL / (1 + 1 / LEVERAGE)
DAY = 86400
WEEKS_A_YEAR = 365.25 / 7


# ---------------------------------------------------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------------------------------------------------

@dataclass
class Bars:
    """1-minute bars; ts = bar open (unix s). A missing minute reads the nearest bar on the right side of time."""
    ts: np.ndarray
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray

    @classmethod
    def of(cls, df: pd.DataFrame) -> "Bars":
        df = df.sort_values("ts")
        return cls(*(df[c].to_numpy(dtype="int64" if c == "ts" else float) for c in ("ts", "open", "high", "low", "close")))

    def open_at(self, t: int) -> float:
        """Open of the bar starting at t, or of the next bar if that minute is missing."""
        i = min(np.searchsorted(self.ts, t, "left"), len(self.ts) - 1)
        return float(self.open[i])

    def close_before(self, t: int) -> float:
        """Close of the last bar that ended by t (bar open <= t - 60)."""
        i = max(np.searchsorted(self.ts, t - 60, "right") - 1, 0)
        return float(self.close[i])

    def span(self, a: int, b: int) -> slice:
        return slice(np.searchsorted(self.ts, a, "left"), np.searchsorted(self.ts, b, "left"))


# ---------------------------------------------------------------------------------------------------------------------
# Question A: spot-perp carry, one asset
# ---------------------------------------------------------------------------------------------------------------------

def trailing_signal(fund: pd.DataFrame) -> pd.DataFrame:
    """Per settlement T: F = mean of rates settled in [T - 24h, T), annualized at the interval of the last rate before T."""
    f = fund.sort_values("ts").reset_index(drop=True)
    ts, r = f["ts"].to_numpy(), f["rate"].to_numpy()
    c = np.concatenate([[0.0], np.cumsum(r)])
    lo = np.searchsorted(ts, ts - TRAIL_S, "left")
    hi = np.arange(len(ts))                     # rates strictly before T
    n = hi - lo
    mean = np.where(n > 0, (c[hi] - c[lo]) / np.maximum(n, 1), np.nan)
    prev_iv = np.concatenate([[np.nan], f["interval_h"].to_numpy(dtype=float)[:-1]])
    f["F"] = mean * (8760.0 / prev_iv)
    return f


@dataclass
class Book:
    qty: float = 0.0
    spot_ref: float = 0.0               # mid prices at entry / last reset (price P&L is measured from these)
    perp_ref: float = 0.0
    margin_ref: float = 0.0             # perp price the margin was posted at (entry or last reset)
    comp: dict = field(default_factory=lambda: dict(funding=0.0, fees=0.0, slippage=0.0, liq_fee=0.0, price=0.0))
    reset_cost: float = 0.0
    resets: list = field(default_factory=list)
    liqs: list = field(default_factory=list)
    entries: int = 0

    @property
    def is_in(self) -> bool:
        return self.qty > 0

    def unrealized(self, spot: float, perp: float) -> float:
        return self.qty * (spot - self.spot_ref) - self.qty * (perp - self.perp_ref) if self.is_in else 0.0

    def value(self, spot: float, perp: float) -> float:
        return sum(self.comp.values()) + self.unrealized(spot, perp)

    def trade_costs(self, spot: float, perp: float, fees: tuple[float, float], slip: float) -> float:
        fee = self.qty * (spot * fees[0] + perp * fees[1])
        sl = self.qty * (spot + perp) * slip
        self.comp["fees"] -= fee
        self.comp["slippage"] -= sl
        return fee + sl

    def open(self, spot: float, perp: float, fees, slip) -> float:
        self.qty = NOTIONAL / spot
        self.spot_ref, self.perp_ref, self.margin_ref = spot, perp, perp
        self.entries += 1
        return self.trade_costs(spot, perp, fees, slip)

    def close(self, spot: float, perp: float, fees, slip) -> float:
        cost = self.trade_costs(spot, perp, fees, slip)
        self.comp["price"] += self.unrealized(spot, perp)
        self.qty = 0.0
        return cost


def simulate_asset(sym: str, spot: Bars, perp: Bars, fund: pd.DataFrame, H: float, fees: tuple[float, float],
                   end_ts: int) -> tuple[pd.DataFrame, Book]:
    """Daily P&L (on CAPITAL), seconds in the position per day, and the book (components, resets, liquidations)."""
    slip = SLIP[sym]
    f = trailing_signal(fund)
    f = f[f["ts"] <= end_ts]
    first_day = int(f["ts"].iloc[0]) // DAY * DAY
    last_day = end_ts // DAY * DAY + DAY
    events = [(int(t), 0, i) for i, t in enumerate(f["ts"])] + [(d, 1, -1) for d in range(first_day + DAY, last_day + 1, DAY)]
    events.sort(key=lambda e: (e[0], e[1]))            # at 00:00: the settlement first, then the day record + reset check
    b = Book()
    pending: list[tuple[int, str]] = []                # (execution time, "open" / "close")
    rows, v_prev, in_s, t_prev = [], 0.0, 0.0, first_day
    rates, Fs = f["rate"].to_numpy(), f["F"].to_numpy()

    def advance(t_to: int):
        """Run executions due before t_to and the liquidation scan up to t_to."""
        nonlocal t_prev, in_s
        while True:
            due = [p for p in pending if p[0] < t_to]
            nxt = min(due)[0] if due else t_to
            # liquidation scan on [t_prev, nxt)
            if b.is_in and nxt > t_prev:
                liq_px = b.margin_ref * (1 + LIQ_LOSS_FRAC / LEVERAGE)
                sl = perp.span(t_prev, nxt)
                hit = np.nonzero(perp.high[sl] >= liq_px)[0]
                if len(hit):
                    k = sl.start + int(hit[0])
                    t_liq = int(perp.ts[k])
                    in_s += t_liq - t_prev
                    s_px = float(spot.close[min(np.searchsorted(spot.ts, t_liq, "left"), len(spot.ts) - 1)])
                    # perp bought back at liq_px (+1% fee); spot sold at that minute's close with fee and slippage
                    b.comp["fees"] -= b.qty * (s_px * fees[0])
                    b.comp["slippage"] -= b.qty * s_px * slip
                    b.comp["liq_fee"] -= b.qty * liq_px * LIQ_FEE
                    b.comp["price"] += b.unrealized(s_px, liq_px)
                    b.liqs.append(t_liq)
                    b.qty = 0.0
                    pending[:] = [p for p in pending if p[1] != "close"]
                    t_prev = t_liq + 60
                    continue
            if b.is_in:
                in_s += nxt - t_prev
            t_prev = max(t_prev, nxt)
            if not due:
                return
            p = min(due)
            pending.remove(p)
            t, what = p
            if what == "open" and not b.is_in:
                b.open(spot.open_at(t), perp.open_at(t), fees, slip)
            elif what == "close" and b.is_in:
                b.close(spot.open_at(t), perp.open_at(t), fees, slip)

    for t, kind, i in events:
        advance(t)
        if kind == 0:                                   # settlement at t
            if b.is_in:
                b.comp["funding"] += rates[i] * b.qty * perp.close_before(t)
            F = Fs[i]
            want_in = b.is_in or any(p[1] == "open" for p in pending)
            if H == 0.0:
                if not want_in:
                    pending.append((t + 60, "open"))
            elif not want_in and F == F and F >= H:
                pending.append((t + 60, "open"))
            elif want_in and F == F and F < H * EXIT_FRAC:
                pending.append((t + 60, "close"))
        else:                                           # day record at midnight t, then the reset check
            v = b.value(spot.close_before(t), perp.close_before(t))
            rows.append({"date": pd.Timestamp(t - DAY, unit="s").date(), "pnl": v - v_prev, "in_s": min(in_s, DAY),
                         **{k: x for k, x in b.comp.items()}})
            v_prev, in_s = v, 0.0
            exiting = any(p[1] == "close" for p in pending)
            if b.is_in and not exiting:
                px = perp.open_at(t)
                if b.qty * (px - b.margin_ref) > RESET_LOSS_FRAC * b.qty * b.margin_ref / LEVERAGE:
                    s_px = spot.open_at(t)
                    c = b.close(s_px, px, fees, slip)
                    c += b.open(s_px, px, fees, slip)
                    b.entries -= 1
                    b.reset_cost += c
                    b.resets.append(t)
    d = pd.DataFrame(rows)
    for k in b.comp:                                    # cumulative -> daily components
        d[k] = d[k].diff().fillna(d[k])
    return d, b


# ---------------------------------------------------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------------------------------------------------

def tbill_daily(tb: pd.DataFrame, dates: pd.Index) -> pd.Series:
    t = tb.assign(date=pd.to_datetime(tb["date"]).dt.date).set_index("date")["rate"].dropna()
    t = t.reindex(sorted(set(t.index) | set(dates))).ffill()
    return (t.reindex(dates) / 100.0 / 365.0).fillna(0.0)


def excess(d: pd.DataFrame, tb: pd.Series) -> pd.Series:
    """Daily excess over T-bills on CAPITAL: the flat part of a day earns T-bills, so only time in the position counts."""
    x = d.set_index("date")
    return (x["pnl"] - tb.reindex(x.index).fillna(0.0) * CAPITAL * x["in_s"] / DAY).rename("excess")


def weekly(x: pd.Series) -> dict:
    """Annualized mean, weekly-sum t, 95% CI, max drawdown of the cumulative series (all on capital)."""
    x = x.dropna()
    if len(x) < 2:
        return {"days": len(x), "ann": math.nan, "se_ann": math.nan, "t": math.nan, "ci_lo": math.nan, "ci_hi": math.nan, "max_dd": math.nan, "total": float(x.sum())}
    idx = pd.to_datetime(pd.Index(x.index))
    w = x.groupby(idx.to_period("W-SUN")).sum()
    m, se = w.mean(), w.std(ddof=1) / math.sqrt(len(w))
    cum = x.cumsum()
    dd = float((cum - np.maximum.accumulate(np.maximum(cum.to_numpy(), 0.0))).min())
    return {"days": len(x), "weeks": len(w), "ann": m * WEEKS_A_YEAR, "se_ann": se * WEEKS_A_YEAR, "t": m / se if se > 0 else math.nan,
            "ci_lo": (m - 1.96 * se) * WEEKS_A_YEAR, "ci_hi": (m + 1.96 * se) * WEEKS_A_YEAR, "max_dd": dd, "total": float(x.sum())}


def window(x: pd.Series, a: str | None, b: str | None) -> pd.Series:
    i = pd.to_datetime(pd.Index(x.index))
    keep = np.ones(len(x), bool)
    if a:
        keep &= i >= pd.Timestamp(a)
    if b:
        keep &= i <= pd.Timestamp(b)
    return x[keep]


def portfolio(per_asset: dict[str, pd.Series]) -> pd.Series:
    """Equal weight: each asset holds a third of the capital; an asset without data that day earns T-bills (excess 0)."""
    df = pd.concat(per_asset, axis=1).fillna(0.0)
    return df.sum(axis=1) / len(per_asset)


# ---------------------------------------------------------------------------------------------------------------------
# Stress replay
# ---------------------------------------------------------------------------------------------------------------------

def stress(sym: str, spot: Bars, perp: Bars) -> list[dict]:
    out = []
    slip = SLIP[sym]
    for a, b in STRESS:
        t0, t1 = int(pd.Timestamp(a).timestamp()), int(pd.Timestamp(b).timestamp()) + DAY
        sl = perp.span(t0, t1)
        if sl.stop - sl.start < 2:
            continue
        o, c = perp.open[sl], perp.close[sl]
        k = sl.start + int(np.nanargmax(np.abs(c / o - 1)))
        ts = int(perp.ts[k])
        s0, p0 = spot.open_at(ts), perp.open_at(ts)
        qty = NOTIONAL / s0
        ps, ss = perp.span(ts, ts + OUTAGE_MIN * 60), spot.span(ts, ts + OUTAGE_MIN * 60)
        p_hi, s_lo = float(perp.high[ps].max()), float(spot.low[ss].min())
        price = qty * (s_lo - s0) - qty * (p_hi - p0)
        costs = qty * (s_lo * (SPOT_FEE_S1 + slip) + p_hi * (PERP_FEE_S1 + slip))
        out.append({"symbol": sym, "window": a if a == b else f"{a}..{b}", "outage_start": pd.Timestamp(ts, unit="s"),
                    "spot_move": s_lo / s0 - 1, "perp_move": p_hi / p0 - 1, "loss": (price - costs) / CAPITAL})
    return out


# ---------------------------------------------------------------------------------------------------------------------
# Question B: Binance vs Hyperliquid perp funding spread (descriptive)
# ---------------------------------------------------------------------------------------------------------------------

def cross_venue(sym: str, fb: pd.DataFrame, fh: pd.DataFrame, end_ts: int) -> pd.DataFrame:
    """Hourly: spread = Hyperliquid trailing-24h annualized - Binance's. Short the higher, long the lower at notional
    1.5 x capital (two 3x margins = 2/3 N = capital). Daily P&L on capital (no T-bill yet)."""
    slip, n = SLIP[sym], CAPITAL * 1.5
    h = fh.assign(ts=fh["ts"] // 3600 * 3600).drop_duplicates("ts").sort_values("ts")
    h = h[h["ts"] <= end_ts]
    hb = trailing_signal(fb.assign(interval_h=fb["interval_h"]))
    bts, bF, brate = hb["ts"].to_numpy(), hb["F"].to_numpy(), hb["rate"].to_numpy()
    hts, hr = h["ts"].to_numpy(), h["rate"].to_numpy()
    hc = np.concatenate([[0.0], np.cumsum(hr)])
    cost_leg = PERP_FEE_S1 + HL_FEE + 2 * slip      # one side (open or close) of both legs
    pos, rows, pnl, in_s = 0, {}, 0.0, {}
    for j, t in enumerate(hts):
        lo = np.searchsorted(hts, t - TRAIL_S, "left")
        hF = (hc[j] - hc[lo]) / max(j - lo, 1) * 8760 if j > lo else np.nan
        k = np.searchsorted(bts, t, "right") - 1     # Binance's latest signal known at t (computed at its last settlement)
        if k < 0 or hF != hF or bF[k] != bF[k]:
            continue
        day = pd.Timestamp(t, unit="s").date()
        # funding settled at t on whatever is held before t
        if pos:
            pnl_t = n * hr[j] * (1 if pos == 1 else -1)          # pos 1: short Hyperliquid, long Binance
            if bts[k] == t:
                pnl_t += n * brate[k] * (-1 if pos == 1 else 1)
            rows[day] = rows.get(day, 0.0) + pnl_t
            in_s[day] = in_s.get(day, 0) + 3600
        s = hF - bF[k]
        if pos == 0 and abs(s) >= B_ENTER:
            pos = 1 if s > 0 else -1
            rows[day] = rows.get(day, 0.0) - n * cost_leg
        elif pos and s * pos < B_EXIT:
            pos = 0
            rows[day] = rows.get(day, 0.0) - n * cost_leg
    d = pd.DataFrame({"pnl": pd.Series(rows), "in_s": pd.Series(in_s)}).fillna(0.0)
    d.index.name = "date"
    return d.reset_index()


# ---------------------------------------------------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------------------------------------------------

def load(out: Path) -> dict:
    fund = pd.read_parquet(out / "funding_binance.parquet")
    data = {}
    for s in SYMBOLS:
        data[s] = {"spot": Bars.of(pd.read_parquet(out / "klines" / f"spot_{s}.parquet")),
                   "perp": Bars.of(pd.read_parquet(out / "klines" / f"perp_{s}.parquet")),
                   "fund": fund[fund["symbol"] == s].reset_index(drop=True)}
    return {"assets": data, "tbill": pd.read_parquet(out / "tbill.parquet"),
            "hl": pd.read_parquet(out / "funding_hyperliquid.parquet")}


def fmt(w: dict) -> str:
    if not w or w["ann"] != w["ann"]:
        return "n/a"
    return (f"{w['ann'] * 100:+.2f}%/yr +/- {w['se_ann'] * 100:.2f} (t {w['t']:.2f}, CI {w['ci_lo'] * 100:+.1f} to {w['ci_hi'] * 100:+.1f}), "
            f"max DD {w['max_dd'] * 100:.1f}%, {w['days']} days")


def run(out: Path) -> str:
    D = load(out)
    end_ts = int(pd.Timestamp(END_TS).timestamp())
    L = [f"Crypto funding carry (research/funding_carry.py, rule fingerprint 63478646). Data {out}.",
         "Returns are on capital (spot paid in full + perp margin at 3x; notional 0.75 of capital), excess over 3-month T-bills,",
         "t on ISO-week sums. Portfolio = 1/3 of capital per asset (an asset before its first data earns T-bills).", ""]
    sims, xs = {}, {}
    for scen, fees in (("S1", (SPOT_FEE_S1, PERP_FEE_S1)), ("S2", (SPOT_FEE_S2, PERP_FEE_S2))):
        for H in H_GRID:
            for s in SYMBOLS:
                a = D["assets"][s]
                d, b = simulate_asset(s, a["spot"], a["perp"], a["fund"], H, fees, end_ts)
                dates = pd.Index(d["date"])
                tb = tbill_daily(D["tbill"], dates)
                sims[(scen, H, s)] = (d, b)
                xs[(scen, H, s)] = excess(d, tb)
    port = {(scen, H): portfolio({s: xs[(scen, H, s)] for s in SYMBOLS}) for scen in ("S1", "S2") for H in H_GRID}

    L.append("QUESTION A, scenario S1 (the verdict): portfolio excess over T-bills")
    L.append(f"{'H':>5}  {'train (to ' + TRAIN_END + ')':<78} test")
    tr = {H: weekly(window(port[("S1", H)], None, TRAIN_END)) for H in H_GRID}
    te = {H: weekly(window(port[("S1", H)], TEST_START, END_TS[:10])) for H in H_GRID}
    for H in H_GRID:
        L.append(f"{H * 100:4.0f}%  train {fmt(tr[H])}")
        L.append(f"{'':5}  test  {fmt(te[H])}")
    pick = max(H_GRID, key=lambda H: tr[H]["t"] if tr[H]["t"] == tr[H]["t"] else -math.inf)
    t_pick = te[pick]
    test_x = window(port[("S1", pick)], TEST_START, END_TS[:10])
    mid = pd.Timestamp(TEST_START) + (pd.Timestamp(END_TS[:10]) - pd.Timestamp(TEST_START)) / 2
    h1, h2 = weekly(window(test_x, None, str(mid.date()))), weekly(window(test_x, str((mid + pd.Timedelta(days=1)).date()), None))
    liq_test = {s: [x for x in sims[("S1", pick, s)][1].liqs if x >= pd.Timestamp(TEST_START).timestamp()] for s in SYMBOLS}
    st = [r for s in SYMBOLS for r in stress(s, D["assets"][s]["spot"], D["assets"][s]["perp"])]
    worst = min((r["loss"] for r in st), default=0.0)
    checks = {"excess > 0 and t >= 2.5": t_pick["ann"] > 0 and t_pick["t"] >= T_PASS,
              "both test halves positive": h1["ann"] > 0 and h2["ann"] > 0,
              "max drawdown <= 10%": -t_pick["max_dd"] <= MAX_DD,
              "no liquidation in test": not any(liq_test.values()),
              "every stress loss <= 5%": -worst <= MAX_STRESS_LOSS}
    fail_bound = t_pick["ci_hi"] < 0
    verdict = "PASS" if all(checks.values()) else "FAIL"
    L += ["", f"Picked on train: H = {pick * 100:.0f}% (best train t {tr[pick]['t']:.2f}).",
          f"Test: {fmt(t_pick)}", f"  halves: {fmt(h1)}", f"          {fmt(h2)}"]
    L += [f"  [{'x' if ok else ' '}] {k}" for k, ok in checks.items()]
    L.append(f"VERDICT (A): {verdict}" + (" (test 95% upper bound below 0)" if fail_bound else ""))
    L += ["", "Stress replays (held in; 60-min perp outage at the window's biggest 1m move; exit at the worst prices; S1 costs):"]
    for r in st:
        L.append(f"  {r['symbol']} {r['window']:<24} outage from {r['outage_start']}  spot low {r['spot_move'] * 100:+.1f}%  "
                 f"perp high {r['perp_move'] * 100:+.1f}%  P&L {r['loss'] * 100:+.2f}% of capital")
    L += ["", f"Components, S1, H = {pick * 100:.0f}%, whole period, % of capital (sum over days) and counts:"]
    for s in SYMBOLS:
        d, b = sims[("S1", pick, s)]
        comp = ", ".join(f"{k} {d[k].sum() * 100:+.1f}%" for k in b.comp)
        L.append(f"  {s}: {comp}; entries {b.entries}, resets {len(b.resets)} (cost {b.reset_cost * 100:.1f}%), "
                 f"liquidations {len(b.liqs)} {[str(pd.Timestamp(x, unit='s')) for x in b.liqs]}; days in {(d['in_s'] > 0).mean() * 100:.0f}%")
    L += ["", "Each asset alone, S1, picked H (reported, not the verdict):"]
    for s in SYMBOLS:
        L.append(f"  {s} train {fmt(weekly(window(xs[('S1', pick, s)], None, TRAIN_END)))}")
        L.append(f"  {'':8}test  {fmt(weekly(window(xs[('S1', pick, s)], TEST_START, END_TS[:10])))}")
    L += ["", "Scenario S2 (US retail costs, unverified; reported only): portfolio"]
    for H in H_GRID:
        L.append(f"  {H * 100:4.0f}% train {fmt(weekly(window(port[('S2', H)], None, TRAIN_END)))}")
        L.append(f"  {'':5} test  {fmt(weekly(window(port[('S2', H)], TEST_START, END_TS[:10])))}")
    L += ["", "By calendar year, S1, picked H (portfolio):"]
    px = port[("S1", pick)]
    for y, x in px.groupby(pd.to_datetime(pd.Index(px.index)).year):
        L.append(f"  {y}: {fmt(weekly(x))}")
    L += ["", "Timing: the rate paid vs the one settled just before it (what a trader sees when deciding):"]
    for s in SYMBOLS:
        r = D["assets"][s]["fund"].sort_values("ts")["rate"].to_numpy()
        L.append(f"  {s}: corr {np.corrcoef(r[1:], r[:-1])[0, 1]:.2f}, mean |change| {np.abs(np.diff(r)).mean() * 1e4:.2f} bp, "
                 f"same sign {np.mean(np.sign(r[1:]) == np.sign(r[:-1])) * 100:.0f}%, negative {np.mean(r < 0) * 100:.0f}% of settlements")
    L += ["", "QUESTION B (descriptive): Binance vs Hyperliquid perp funding spread, enter >= 10%, exit < 5%, S1 perp fees:"]
    for s in SYMBOLS:
        coin = s.replace("USDT", "")
        d = cross_venue(s, D["assets"][s]["fund"], D["hl"][D["hl"]["coin"] == coin], end_ts)
        if d.empty:
            continue
        tb = tbill_daily(D["tbill"], pd.Index(d["date"]))
        x = excess(d, tb)
        L.append(f"  {coin} all   {fmt(weekly(x))}; days in {(d['in_s'] > 0).sum()}")
        L.append(f"  {coin} train {fmt(weekly(window(x, None, TRAIN_END)))}")
        L.append(f"  {coin} test  {fmt(weekly(window(x, TEST_START, END_TS[:10])))}")
    L += ["", "Implementation notes (choices the rule left open, fixed before the first run):",
          "- Book value = funding + fees + slippage + liquidation fees + price P&L (spot minus perp, from entry / reset mids);",
          "  marked daily at the close of 23:59. Fixed notional 0.75 of capital per asset; a reset reopens at the same notional.",
          "- H = 0 re-enters at the next settlement after a liquidation. A pending exit skips that midnight's reset check.",
          "- T-bills: DTB3 / 365 per calendar day, carried forward; only the time in the position is charged (flat time earns them).",
          "- Question B uses no prices: fixed notional, funding and entry / exit costs only (cross-venue basis not measured).",
          "  Its daily series has rows only on days with a position or a trade, so its 'days' are active days.",
          "- Stress loss is measured from both legs' opens at the outage's first minute (the window's biggest 1m move).",
          "  When that minute is a crash wick on the perp (ETH / SOL on 2021-05-19: the perp recovered 40-65% within the",
          "  hour on real closes, not one print), starting there exaggerates the loss; BTC's windows have no such wicks."]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("run",))
    ap.add_argument("out")
    a = ap.parse_args(argv)
    rep = run(Path(a.out))
    (Path(a.out) / "report.txt").write_text(rep + "\n")
    print(rep)
    return 0


if __name__ == "__main__":
    sys.exit(main())
