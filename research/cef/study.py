"""Does buying closed-end funds at unusually wide discounts to net asset value (NAV) pay after costs? Research only: free daily
prices from files, no keys, no orders. Idea: Patro, Piccotti & Wu (2014, sample to 2011); this is our own simple version, not theirs.

    python research/cef/universe.py OUT; python research/cef/fetch.py OUT 2011-12-30; python research/cef/study.py OUT study
    python research/cef/fetch.py OUT 2026-12-24; python research/cef/study.py OUT test

RULE (fixed Dec 28 2026, before any fund price or NAV after 2011-12-30 was stored, printed or computed on. Seen before fixing: the
years to 2011, with 20 variants (4 signals x 5 book sizes; all positive), the dates and ratios of later splits, and which funds still
exist. Study years, Jun 2000 - Dec 2011, this rule: +7.6% a year against the funds' own NAVs (t 3.7), +4.6% against holding every
fund (t 2.5). Don't change this text after looking: a deliberate change goes in experiments.toml `changes` with a new fingerprint.)
- Funds: every US-listed closed-end fund in universe.py's list. Usable at a month's end: a year of discounts, |discount| under 50%,
  price $2+, median $100,000 a day traded over 60 days. SURVIVORS ONLY: funds that merged or liquidated are missing.
- discount = price / NAV - 1, both from the day before the month's last trading day, so the trade never uses that day's numbers.
- score = (past-year average discount - discount) - discount / 2: cheap against its own history, and cheap outright.
- Book: at the close of the month's last trading day buy the 10% with the highest score, keep each until it leaves the top 30%,
  equal weights, no short positions, no borrowing. Distributions count on the ex-date.
- Cost: 0.35% of every dollar bought or sold (the paper's 0.67% spread, there and back).
- Test period: months formed from 2011-12 to 2026-11, i.e. returns from January 2012 to December 24 2026.
- A = net return minus the return of the same funds' NAVs. B = net return minus the return of holding every usable fund equally,
  before costs. Yearly means with Newey-West errors (3 lags) on monthly returns; halves split at the middle month.
- A must beat 1.5% a year, not 0: a NAV return is after the fund's own fees (about 1.2%), which an investor holding the same assets in
  index funds would not pay.
- PASS: (A - 1.5%) t >= 2 and B t >= 2; A and B positive in both halves; A - 1.5% and B still positive at double cost and when every
  trade is 5 trading days late.
- FAIL: A <= 1.5% or B <= 0. Otherwise INCONCLUSIVE. One look.
- Because of the missing funds a PASS is recorded as a LEAD until their effect has been bounded, and earns paper trading and a
  discussion, nothing automatic.
- Descriptive, never part of the verdict: by year, other signals and book sizes, municipal and other funds, funds trading $500,000+
  a day, costs of 0 and 3x, alpha to stocks and bonds.
END RULE
"""

from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from book import picks, run, stat  # noqa: E402
from panel import daily, monthly, usable  # noqa: E402

KIND, ENTER, LEAVE, COST, HURDLE, T_PASS, LATE = "both", 0.1, 0.3, 0.0035, 0.015, 2.0, 5
PARTS = {"study": ("2000-06", "2011-11", "2011-12-30"), "test": ("2011-12", "2026-11", "2026-12-24")}


def excess(m: pd.DataFrame, a: str, b: str, cost: float = COST, kind: str = KIND, enter: float = ENTER, leave: float = LEAVE,
           usd: float = 100_000, only=None) -> pd.DataFrame:
    """Monthly book with A and B. Only months a..b exist for it, so it starts from cash."""
    u = usable(m, usd)
    u = u[(u.month >= a) & (u.month <= b)]
    if only is not None:
        u = u[u.t.isin(only)]
    every = run(m, {k: sorted(g.t) for k, g in u.groupby("month")}, 0.0)
    r = run(m, picks(u, kind, enter, leave), cost)
    return r.assign(A=r.ret - r.nav, B=r.ret - every.gross, every=every.gross, every_nav=every.nav)


def verdict(r: pd.DataFrame, dear: pd.DataFrame, late: pd.DataFrame) -> tuple[str, dict]:
    a, b, k = stat(r.A - HURDLE / 12), stat(r.B), len(r) // 2
    s = {"A": a["ann"] + HURDLE, "A_se": a["se"], "A_t": a["t"], "B": b["ann"], "B_se": b["se"], "B_t": b["t"]}
    s |= {f"{c}{i}": 12 * h[c].mean() for c in "AB" for i, h in ((1, r.iloc[:k]), (2, r.iloc[k:]))}
    s |= {f"{n}_{c}": 12 * x[c].mean() for n, x in (("dear", dear), ("late", late)) for c in "AB"}
    if s["A"] <= HURDLE or s["B"] <= 0:
        return "FAIL", s
    ok = min(a["t"], b["t"]) >= T_PASS and min(s["A1"], s["A2"], s["B1"], s["B2"]) > 0
    ok &= min(s["dear_A"], s["late_A"]) > HURDLE and min(s["dear_B"], s["late_B"]) > 0
    return ("PASS" if ok else "INCONCLUSIVE"), s


def line(name: str, r: pd.DataFrame) -> str:
    f = lambda x: f"{100 * x['ann']:+.1f}% +/- {100 * x['se']:.1f} (t {x['t']:.1f})"
    return f"| {name} | {r.n.mean():.0f} | {100 * 12 * r.ret.mean():+.1f}% | {f(stat(r.A))} | {f(stat(r.B))} | {12 * r.traded.mean():.1f} |"


def report(o: Path, part: str) -> str:
    a, b, end = PARTS[part]
    w = daily(o, end)
    m, lm = monthly(w), monthly(w, LATE)
    r = excess(m, a, b)
    v, s = verdict(r, excess(m, a, b, 2 * COST), excess(lm, a, b))
    names = pd.read_csv(o / "funds.csv", keep_default_na=False).set_index("t").name
    muni = set(names.index[names.str.contains("muni|tax|AMT", case=False)])
    p = lambda x: f"{100 * x:+.2f}%"
    L = [f"# Closed-end fund discounts, {part}: {len(r)} months formed {r.index[0]} to {r.index[-1]}", "",
         f"**{'VERDICT' if part == 'test' else 'Study years, not a verdict'}: {v}**", "",
         f"A (against the funds' own NAVs) {p(s['A'])} a year +/- {100 * s['A_se']:.2f}, t against 1.5% {s['A_t']:.2f}; halves {p(s['A1'])} / {p(s['A2'])}; double cost "
         f"{p(s['dear_A'])}; 5 days late {p(s['late_A'])}.",
         f"B (against holding every fund) {p(s['B'])} +/- {100 * s['B_se']:.2f}, t {s['B_t']:.2f}; halves {p(s['B1'])} / {p(s['B2'])}; double cost {p(s['dear_B'])}; "
         f"5 days late {p(s['late_B'])}.", "",
         "| Version | Funds held | Net return | A | B | Traded a year |", "|---|---|---|---|---|---|", line("The rule", r)]
    for n, x in (("No cost", excess(m, a, b, 0)), ("3x cost", excess(m, a, b, 3 * COST)), ("5 days late", excess(lm, a, b)),
                 ("$500,000+ a day", excess(m, a, b, usd=5e5)), ("Municipal funds", excess(m, a, b, only=muni)),
                 ("Other funds", excess(m, a, b, only=set(names.index) - muni)),
                 ("Signal: discount only", excess(m, a, b, kind="level")), ("Signal: against own average only", excess(m, a, b, kind="gap")),
                 ("Signal: z-score", excess(m, a, b, kind="z")), ("Top 20%, keep to 40%", excess(m, a, b, enter=.2, leave=.4)),
                 ("Top 10%, no patience", excess(m, a, b, leave=.1))):
        L.append(line(n, x))
    L += ["", f"Every usable fund: {100 * 12 * r.every.mean():+.1f}% a year, their NAVs {100 * 12 * r.every_nav.mean():+.1f}%.", "",
          "| Year | Net return | Every fund | A | B |", "|---|---|---|---|---|"]
    y = (r.index + 1).year
    for k, g in r.groupby(y):
        L.append(f"| {k} | " + " | ".join(f"{100 * x:+.1f}%" for x in ((1 + g.ret).prod() - 1, (1 + g.every).prod() - 1, g.A.sum(), g.B.sum())) + " |")
    r.to_csv(o / f"book_{part}.csv")
    return "\n".join(L)


def main() -> None:
    o, part = Path(sys.argv[1]), sys.argv[2]
    txt = report(o, part)
    (o / f"report_{part}.txt").write_text(txt + "\n")
    print(txt)


if __name__ == "__main__":
    main()
