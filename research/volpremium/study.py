"""Does timing the volatility premium with VIX products ("The Volatility Edge", Zarattini, Mele & Aziz 2025) still pay after
the paper's sample? Research only: daily prices from files, no keys, no orders.

    python research/volpremium/fetch.py OUT 2025-05-30 && python research/volpremium/study.py OUT paper
    python research/volpremium/fetch.py OUT 2026-12-24 && python research/volpremium/study.py OUT test

RULE (fixed Dec 28 2026, before any price after 2025-05-30 was stored, printed or computed on for this study; a first probe
of the Cboe files downloaded them whole and printed only their first two lines and row counts. Seen before fixing: the paper,
and our replication on its own sample, Jan 2008 - May 30 2025: 15.7% a year, Sharpe 0.98, worst drop -31.5% (paper 16.3%,
1.00, -31.0%); Sharpe 0.87 without 2008, 0.73 from 2012; about 0.7 with the real products. Don't change this text after
looking: a deliberate change goes in experiments.toml `changes` with a new fingerprint.)
- Strategy: the paper's version 4 (vol.signals "sized"), nothing re-fitted. rv = 10-day volatility of SPY, yearly, in points.
  VIX > rv and VIX < VIX3M: short volatility with VIX% of the portfolio; VIX <= rv and VIX < VIX3M: half of that;
  VIX <= rv and VIX >= VIX3M: long volatility with VIX%; otherwise cash. Trade when more than 2 points off target.
- Products: what can really be held. Short = SVXY (-0.5x, so twice the dollars), long = VXX. Cash earns nothing.
- Signals and trades at the same close (the paper: signals at 15:45, closing auction).
- Test period: 2025-06-02 to 2026-12-24, starting with the position the strategy held on 2025-05-30.
- Costs: 5 bp of the dollars traded (the paper's).
- Test: mean daily net return, Newey-West standard error (5 lags), halves split at the middle trading day; alpha = the part
  not explained by holding SPY (regression, robust errors).
- PASS: t >= 1.65 (one-sided 5%), alpha > 0, both halves positive, still positive at 20 bp and when traded one day late.
- FAIL: net return <= 0, or alpha <= 0 (then it is only stock-market risk in another form).
- Otherwise INCONCLUSIVE. Known limit: 19 months is short. At the paper's full strength the expected t is only ~1.2, so a live
  edge passes about 1 time in 3; and a live edge can show a negative stretch this long about 1 time in 10. One look only.
- A PASS earns paper trading and a discussion, nothing automatic.
- Descriptive, never part of the verdict: the index version, the paper's other three versions, no costs, by calendar year,
  days and profit by position, worst drop, best and worst days, SPY over the same period.
END RULE
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from vol import alpha, load, run, signals, stats  # noqa: E402

FROM, TO, PAPER_END = "2025-06-02", "2026-12-24", "2025-05-30"
COST, STRESS, T_PASS = 5e-4, 2e-3, 1.65


def verdict(net: pd.Series, spy: pd.Series, stress: pd.Series, late: pd.Series) -> tuple[str, dict]:
    s = stats(net)
    k = len(net) // 2
    a, at, beta = alpha(net, spy)
    s |= {"h1": 252 * net.iloc[:k].mean(), "h2": 252 * net.iloc[k:].mean(), "stress": 252 * stress.mean(),
          "late": 252 * late.mean(), "alpha": a, "alpha_t": at, "beta": beta}
    if s["ann"] <= 0 or a <= 0:
        return "FAIL", s
    ok = s["t"] >= T_PASS and min(s["h1"], s["h2"], s["stress"], s["late"]) > 0
    return ("PASS" if ok else "INCONCLUSIVE"), s


def line(name: str, r: pd.Series, spy: pd.Series) -> str:
    s = stats(r)
    a, at, beta = alpha(r, spy) if name != "SPY" else (0, 0, 1)
    return (f"| {name} | {100 * s['ann']:+.1f}% +/- {100 * s['se']:.1f} | {100 * s['vol']:.1f}% | {s['sharpe']:.2f} | {s['t']:.1f} | "
            f"{100 * s['mdd']:.1f}% | {100 * a:+.1f}% (t {at:.1f}) | {beta:.2f} |")


def report(f: pd.DataFrame, a: str, b: str, judge: bool) -> str:
    g = signals(f)
    spy = f.spy[a:b]
    real = lambda c=COST, late=0: run(g.sized, f.svxy, f.vxx, c, mult=2, late=late)
    index = lambda k, c=COST: run(g[k], f.short, f.long, c).ret[a:b]
    main = (real() if judge else run(g.sized, f.short, f.long))[a:b]
    L = [f"# Volatility premium timing, {main.index[0].date()} to {main.index[-1].date()}, {len(main)} days", ""]
    if judge:
        v, s = verdict(main.ret, spy, real(STRESS).ret[a:b], real(late=1).ret[a:b])
        L += [f"**VERDICT: {v}**", "", f"Net {100 * s['ann']:+.2f}% a year +/- {100 * s['se']:.2f}, t {s['t']:.2f}, Sharpe {s['sharpe']:.2f}. Alpha "
              f"{100 * s['alpha']:+.1f}% (t {s['alpha_t']:.1f}), beta {s['beta']:.2f}. Halves {100 * s['h1']:+.1f}% / {100 * s['h2']:+.1f}%. At 20 bp "
              f"{100 * s['stress']:+.1f}%. One day late {100 * s['late']:+.1f}%.", ""]
    L += ["| Version | Return a year | Volatility | Sharpe | t | Worst drop | Alpha | Beta |", "|---|---|---|---|---|---|---|---|"]
    if judge:
        L += [line("Real products, 5 bp (primary)", main.ret, spy), line("Real products, no costs", real(0).ret[a:b], spy),
              line("Real products, 20 bp", real(STRESS).ret[a:b], spy), line("Real products, one day late", real(late=1).ret[a:b], spy)]
    for k, n in (("sized", "Index version, 5 bp"), ("boc", "Version 3 (fixed size), index"), ("evrp_only", "Version 2 (premium only), index"),
                 ("passive", "Version 1 (always short), index")):
        L.append(line(n, index(k), spy))
    L += [line("SPY", spy, spy), "", "| Year | Net return | SPY |", "|---|---|---|"]
    for y, r in main.ret.groupby(main.index.year):
        L.append(f"| {y} | {100 * ((1 + r).prod() - 1):+.1f}% | {100 * ((1 + spy[r.index]).prod() - 1):+.1f}% |")
    held = run(g.sized, f.svxy, f.vxx, COST, mult=2).pos.shift(1)[a:b] if judge else run(g.sized, f.short, f.long).pos.shift(1)[a:b]
    L += ["", "| Position overnight | Days | Sum of returns |", "|---|---|---|"]
    for n, m in (("short volatility", held > 0), ("cash", held == 0), ("long volatility", held < 0)):
        L.append(f"| {n} | {int(m.sum())} | {100 * main.ret[m].sum():+.1f}% |")
    top = main.ret.sort_values(ascending=False)
    L += ["", f"Best 5 days {100 * top[:5].sum():+.1f}% ({', '.join(str(d.date()) for d in top.index[:5])}); worst 5 {100 * top[-5:].sum():+.1f}% "
          f"({', '.join(str(d.date()) for d in top.index[-5:])}). Trades a year {252 * (main.traded > 0).mean():.0f}."]
    return "\n".join(L)


def main() -> None:
    o, part = Path(sys.argv[1]), sys.argv[2]
    end = PAPER_END if part == "paper" else TO
    txt = report(load(o, end), "2008-01-01" if part == "paper" else FROM, end, part == "test")
    (o / f"report_{part}.txt").write_text(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
