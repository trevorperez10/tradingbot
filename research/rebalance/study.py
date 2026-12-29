"""Does front-running 60/40 rebalancing (Harvey, Mazzoleni & Melone, NBER w33554) still pay after the paper's sample?
Research only: daily prices from files, no keys, no orders.

    python research/rebalance/data.py OUT 2023-03-17 && python research/rebalance/study.py OUT paper
    python research/rebalance/data.py OUT 2026-12-24 && python research/rebalance/study.py OUT test

RULE (fixed Dec 28 2026, before any price after 2023-03-17 was downloaded for this study. Seen before fixing: the paper,
and our replication on its own sample, 1997-09-10 to 2023-03-17. Two ambiguous details (the weight the day after a reset;
whether "last week" and "first business day" name the day the signal is read or the day the return is earned) were settled
by matching the paper's printed figures on that sample: ours 10.2% a year, volatility 9.1%, Sharpe 1.12 before costs; the
paper's 10.20%, 9.17%, 1.11. Don't change this text after looking: a deliberate change goes in experiments.toml `changes`
with a new fingerprint.)
- Strategy: strategy.signals(by_return_day=True), nothing re-fitted. Weight w at the close of day t; the next day earns
  w x (stocks - 10-year Treasuries). w = average of -Threshold/1.5% (mean of 26 thresholds, 0% to 2.5%) and the Calendar
  piece (against the month's drift in the last 5 business days, with it on the first business day of the next month).
- Prices: SPY and IEF total returns. Test period: returns from 2023-03-20 to 2026-12-24, signals carried over from history.
- Costs: 1 bp of the dollars traded in each leg, each way (primary). Shorting fees and futures financing not included.
- Test: mean daily net return, Newey-West standard error (5 lags), halves split at the middle trading day.
- PASS: t >= 1.65 (one-sided 5%), both halves positive, still positive at 3 bp, and still positive at 1 bp when traded at
  the next morning's open instead of the close.
- FAIL: net return <= 0, or the one-sided 95% upper bound under 5% a year (about half of the paper's result).
- Otherwise INCONCLUSIVE. Known limit: with 3.8 years, even the paper's full strength gives an expected t of only ~2, so a
  live edge passes about 6 times in 10 and one at half strength about 1 in 4.
- A PASS earns paper trading and a discussion, nothing automatic.
- Descriptive, never part of the verdict: the two pieces apart, by calendar year, since the first public version
  (January 2025), 5 bp, the other calendar timing, one day late, placebo weeks earlier in the month, exposure to stocks.
END RULE
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import load  # noqa: E402
from strategy import pnl, signals, stats  # noqa: E402

FROM, TO, PAPER_END, PUBLIC = "2023-03-20", "2026-12-24", "2023-03-17", "2025-02-01"
COST, STRESS, T_PASS, MIN_UPPER = 1e-4, 3e-4, 1.65, 0.05


def next_open(w: pd.Series, f: pd.DataFrame, cost: float) -> pd.Series:
    """The weight of close t bought at the open of t+1 and held to the open of t+2 (dated t+1)."""
    held = w.shift(1)
    return (held * (f.rs_open - f.rb_open) - 2 * cost * held.diff().abs()).dropna()


def verdict(net: pd.Series, stress: pd.Series, late: pd.Series) -> tuple[str, dict]:
    s = stats(net)
    k = len(net) // 2
    s |= {"h1": 252 * net.iloc[:k].mean(), "h2": 252 * net.iloc[k:].mean(), "stress": 252 * stress.mean(),
          "open": 252 * late.mean(), "upper": s["ann"] + 1.645 * s["se"]}
    if s["ann"] <= 0 or s["upper"] < MIN_UPPER:
        return "FAIL", s
    ok = s["t"] >= T_PASS and min(s["h1"], s["h2"], s["stress"], s["open"]) > 0
    return ("PASS" if ok else "INCONCLUSIVE"), s


def line(name: str, r: pd.Series) -> str:
    s = stats(r)
    return f"| {name} | {s['n']:,} | {100 * s['ann']:+.1f}% +/- {100 * s['se']:.1f} | {100 * s['vol']:.1f}% | {s['sharpe']:.2f} | {s['t']:.1f} |"


def report(f: pd.DataFrame, a: str, b: str, judge: bool) -> str:
    g = signals(f.rs, f.rb)
    cut = lambda r: r[a:b]
    net = cut(pnl(g.w, f.rs, f.rb, COST))
    L = [f"# Rebalancing front-run, {net.index[0].date()} to {net.index[-1].date()}", ""]
    if judge:
        v, s = verdict(net, cut(pnl(g.w, f.rs, f.rb, STRESS)), cut(next_open(g.w, f, COST)))
        L += [f"**VERDICT: {v}**", "", f"Net {100 * s['ann']:+.2f}% a year +/- {100 * s['se']:.2f}, t {s['t']:.2f}, Sharpe {s['sharpe']:.2f}, "
              f"95% upper bound {100 * s['upper']:.1f}%. Halves {100 * s['h1']:+.1f}% / {100 * s['h2']:+.1f}%. At 3 bp {100 * s['stress']:+.1f}%. "
              f"At the next open {100 * s['open']:+.1f}%.", ""]
    L += ["| Version | Days | Return a year | Volatility | Sharpe | t |", "|---|---|---|---|---|---|"]
    L.append(line("No costs", cut(pnl(g.w, f.rs, f.rb))))
    L.append(line("1 bp (primary)", net))
    for c in (3, 5):
        L.append(line(f"{c} bp", cut(pnl(g.w, f.rs, f.rb, c * 1e-4))))
    L.append(line("Next open, 1 bp", cut(next_open(g.w, f, COST))))
    L.append(line("One day late, 1 bp", cut(pnl(g.w.shift(1).fillna(0), f.rs, f.rb, COST))))
    L.append(line("Threshold piece, 1 bp", cut(pnl(g.w_thr, f.rs, f.rb, COST))))
    L.append(line("Calendar piece, 1 bp", cut(pnl(g.w_cal, f.rs, f.rb, COST))))
    L.append(line("Other calendar timing, 1 bp", cut(pnl(signals(f.rs, f.rb, by_return_day=False).w, f.rs, f.rb, COST))))
    for k in (5, 10):  # the same calendar piece, run k trading days too early
        L.append(line(f"Placebo: calendar days {k} days earlier, 1 bp", cut(pnl(placebo(g, k), f.rs, f.rb, COST))))
    if judge:
        L.append(line("Since Feb 2025, 1 bp", net[PUBLIC:]))
    L += [""] + ["| Year | Net return | t |", "|---|---|---|"]
    for y, r in net.groupby(net.index.year):
        L.append(f"| {y} | {100 * r.sum():+.1f}% | {stats(r)['t']:.1f} |")
    dd = float((net.cumsum() - net.cumsum().cummax()).min())
    x = f.rs[net.index]
    top = net.sort_values(ascending=False)
    L += ["", f"Worst drop {100 * dd:.1f}%. Correlation with stocks {net.corr(x):.2f}. Average position {g.w[a:b].abs().mean():.2f}x, "
          f"largest {g.w[a:b].abs().max():.2f}x. Dollars traded a year, both legs: {2 * 252 * g.w.diff().abs()[a:b].mean():.0f}x.",
          f"Best 5 days {100 * top[:5].sum():+.1f}% ({', '.join(str(d.date()) for d in top.index[:5])}); worst 5 {100 * top[-5:].sum():+.1f}%."]
    return "\n".join(L)


def placebo(g: pd.DataFrame, k: int) -> pd.Series:
    """The calendar piece on the same number of days, k trading days earlier, against the drift known on those days."""
    on = g.w_cal.shift(-k).fillna(0)
    against = np.sign(-g.cal) * np.sign(g.cal.shift(-k)).fillna(0) * on  # keep each day's role (against / with the drift)
    return -against.abs() * np.sign(g.cal)


def main() -> None:
    o, part = Path(sys.argv[1]), sys.argv[2]
    end = PAPER_END if part == "paper" else TO
    txt = report(load(o, end), "1997-09-10" if part == "paper" else FROM, end, part == "test")
    (o / f"report_{part}.txt").write_text(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
