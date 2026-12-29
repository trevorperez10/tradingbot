"""Checks run after the verdict (descriptive, never part of it): impossible prices, late trades, alpha to index funds, break-even
cost, small books, and the funds missing from the test (SEC Form N-CEN, needs census.py first).

    python research/cef/extras.py OUT"""

from __future__ import annotations

import io
import sys
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from book import picks, run, stat  # noqa: E402
from fetch import chart, day  # noqa: E402
from panel import daily, monthly, usable  # noqa: E402
from study import COST, PARTS, excess  # noqa: E402

A, B, END = PARTS["test"]
F = lambda s: f"{100 * s['ann']:+.2f}% (t {s['t']:.1f})"


def etf(sym: str) -> pd.Series:
    j = chart(sym, END)
    s = pd.Series(j["indicators"]["adjclose"][0]["adjclose"], day(j["timestamp"]), dtype=float)
    return s.groupby(s.index.to_period("M")).last().pct_change().shift(-1).rename(sym)


def alpha(z: pd.Series, X: pd.DataFrame) -> tuple[dict, np.ndarray]:
    d = pd.concat([z.rename("z"), X], axis=1).dropna()
    M = np.c_[np.ones(len(d)), d[X.columns]]
    b = np.linalg.lstsq(M, d.z, rcond=None)[0]
    return stat(d.z - M[:, 1:] @ b[1:]), b[1:].round(2)


def census(o: Path) -> pd.DataFrame:
    """Listed closed-end funds' price and NAV per share at each fiscal year end."""
    def one(p):
        with zipfile.ZipFile(p) as z:
            rd = lambda n: pd.read_csv(io.BytesIO(z.read(n + ".tsv")), sep="\t", dtype=str, on_bad_lines="skip", quoting=3)
            f, s, t = rd("FUND_REPORTED_INFO"), rd("SUBMISSION"), rd("SECURITY_RELATED_ITEM")
        c = t.SECURITY_CLASS_TITLE.fillna("")
        t = t[t.TICKER_SYMBOL.notna() & t.EXCHANGE.notna() & c.str.contains("common|shares|stock|beneficial", case=False) & ~c.str.contains("prefer", case=False)]
        t = t.groupby("FUND_ID").TICKER_SYMBOL.first().rename("tick").reset_index()
        return f[["FUND_ID", "ACCESSION_NUMBER", "MARKET_PRICE_PER_SHARE", "NAV_PER_SHARE"]].merge(t, on="FUND_ID").merge(
            s[["ACCESSION_NUMBER", "CIK", "REPORT_ENDING_PERIOD"]], on="ACCESSION_NUMBER")
    with ThreadPoolExecutor(4) as ex:
        d = pd.concat(ex.map(one, sorted((o / "ncen").glob("*.zip"))))
    d["day"] = pd.to_datetime(d.REPORT_ENDING_PERIOD, format="%d-%b-%Y")
    d["disc"] = pd.to_numeric(d.MARKET_PRICE_PER_SHARE, errors="coerce") / pd.to_numeric(d.NAV_PER_SHARE, errors="coerce") - 1
    d["tick"] = d.tick.str.upper().str.replace(r"[^A-Z]", "", regex=True)
    return d[d.disc.abs() < 0.6].sort_values("day").drop_duplicates(["CIK", "day"], keep="last")


def missing(o: Path) -> None:
    d = census(o)
    now, inside = (set(pd.read_csv(o / f, keep_default_na=False).t) for f in ("candidates.csv", "funds.csv"))
    last = d.groupby("CIK").tail(1).set_index("CIK")
    k = pd.Series(np.select([last.tick.isin(inside), last.tick.isin(now), last.day >= "2025-07-01"],
                            ["in the test", "listed, no NAV series", "recent, other ticker"], "gone"), last.index)
    d["kind"] = d.CIK.map(k)
    g = d.groupby("CIK")
    d["next"], d["wait"] = g.disc.shift(-1), (g.day.shift(-1) - d.day).dt.days
    x = d[d.wait.between(330, 400)]
    for n, q in [("in the test", x[x.kind == "in the test"]), ("gone", x[x.kind == "gone"]), ("all", x)]:
        e = (1 + q.next) / (1 + q.disc) - 1
        wide = q.disc <= -0.12
        print(f"{n}: funds {q.CIK.nunique()}, price gain from the discount alone over the next year: all {100 * e.mean():+.1f}%, wide discounts "
              f"{100 * e[wide].mean():+.1f}% +/- {100 * e[wide].std() / wide.sum()**.5:.1f} ({int(wide.sum())})")
    z = d[d.kind == "gone"].groupby("CIK").tail(1).disc
    print(f"gone funds: {len(z)}, last discount seen {100 * z.mean():.1f}% on average, worst {100 * z.min():.0f}%")


def main() -> None:
    o = Path(sys.argv[1])
    w = daily(o, END)
    m = monthly(w)
    r = excess(m, A, B)
    show = lambda n, x: print(f"{n:28s} A {F(stat(x.A))}  B {F(stat(x.B))}")
    show("as registered", r)
    c = m.copy()
    c.loc[(c.fwd_px - c.fwd_nav).abs() > 0.6, ["fwd_px", "fwd_nav"]] = np.nan
    show("impossible months removed", excess(c, A, B))
    for late in (1, 2, 5, 10):
        show(f"{late} days late", excess(monthly(w, late), A, B))
    free, t = excess(m, A, B, 0), 12 * r.traded.mean()
    print(f"break-even cost per dollar traded: A at 1.5% {100 * (stat(free.A)['ann'] - .015) / t:.2f}%, B {100 * stat(free.B)['ann'] / t:.2f}% (charged {100 * COST:.2f}%)")
    X = pd.concat([etf(s) for s in ("SPY", "LQD", "HYG", "MUB", "EEM")], axis=1)
    for cols in (["SPY"], list(X)):
        for n, z in (("net return", r.ret), ("B", r.B)):
            s, b = alpha(z, X[cols])
            print(f"{n} against {'+'.join(cols)}: alpha {F(s)}, betas {b}")
    p = X[(X.index >= A) & (X.index <= B)]
    dd = lambda q: 100 * ((1 + q).cumprod() / (1 + q).cumprod().cummax() - 1).min()
    print(f"book {100 * 12 * r.ret.mean():.1f}% a year, volatility {100 * stat(r.ret)['vol']:.1f}%, worst month-end drop {dd(r.ret):.0f}%; SPY "
          f"{100 * 12 * p.SPY.mean():.1f}%, {100 * stat(p.SPY)['vol']:.1f}%, {dd(p.SPY):.0f}%")
    u = usable(c)
    u = u[(u.month >= A) & (u.month <= B)]
    every = run(c, {k: sorted(g.t) for k, g in u.groupby("month")}, 0).gross
    rng, H = np.random.default_rng(0), picks(u, "both", .1, .3)
    res = []
    for _ in range(100):                                               # ten funds at a time, kept while they stay in the full book
        held, small = [], {}
        for k in sorted(H):
            held = [t for t in held if t in H[k]]
            held += list(rng.permutation([t for t in H[k] if t not in held])[:10 - len(held)])
            small[k] = sorted(held)
        q = run(c, small, COST)
        res.append((stat(q.ret - q.nav)["ann"], stat(q.ret - every)["ann"]))
    q = 100 * np.array(res)
    print(f"random 10-fund versions (100): A median {np.median(q[:, 0]):.1f}% (5-95% {np.percentile(q[:, 0], 5):.1f} to {np.percentile(q[:, 0], 95):.1f}), B "
          f"{np.median(q[:, 1]):.1f}% ({np.percentile(q[:, 1], 5):.1f} to {np.percentile(q[:, 1], 95):.1f})")
    if (o / "ncen").exists():
        missing(o)


if __name__ == "__main__":
    main()
