"""Monthly table of closed-end funds from daily prices, NAVs and distributions. No network, no choices about what to buy."""

from __future__ import annotations

from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd

STALE = 7        # calendar days a price or NAV may be carried forward


def daily(o: Path, end: str) -> dict[str, pd.DataFrame]:
    """Wide day x fund tables. nav is put on the share price's scale (later splits)."""
    d = pd.read_parquet(o / f"daily_{end}.parquet")
    d = d[d.px > 0]
    w = {k: d.pivot(index="day", columns="t", values=k).sort_index() for k in ("px", "nav", "div", "vol")}
    for t, s in pd.read_csv(o / "splits.csv", parse_dates=["day"]).groupby("t"):
        if t in w["nav"]:
            w["nav"][t] = rescale(w["px"][t], w["nav"][t], s)
    w["div"] = w["div"].fillna(0.0)
    w["nav"] = clean(w["nav"], w["div"])
    return w


def rescale(px: pd.Series, nav: pd.Series, s: pd.DataFrame) -> pd.Series:
    """Yahoo restates some NAVs for later splits and not others. Between splits, use the product of later split ratios (all, some or
    none) that puts the NAV closest to the share price: the wrong one is off by the split ratio, 1.5x or more."""
    s, nav, edge = s[(s.mult.apply(np.log).abs() > 0.3)].sort_values("day"), nav.copy(), pd.Timestamp(0)
    for i in range(len(s) + 1):
        stop = s.day.iloc[i] if i < len(s) else pd.Timestamp.max
        seg = (nav.index >= edge) & (nav.index < stop)
        gap = np.log(px[seg] / nav[seg]).dropna()
        if len(gap):
            f = {float(np.prod(c)) for k in range(len(s) - i + 1) for c in combinations(s.mult.iloc[i:], k)}
            nav[seg] *= min(f, key=lambda v: (abs((gap - np.log(v)).median()), v))
        edge = stop
    return nav


def clean(nav: pd.DataFrame, div: pd.DataFrame, jump: float = 0.25, back: int = 3) -> pd.DataFrame:
    """Drop bad NAV prints: a move over `jump` (after distributions) that is mostly undone within `back` readings."""
    out = nav.where(nav > 0).copy()
    for t in out:
        s = out[t].dropna()
        for _ in range(3):
            r = (s + div[t].reindex(s.index).fillna(0)) / s.shift(1) - 1
            bad = pd.Series(False, s.index)
            for k in range(1, back + 1):
                bad |= (r.abs() > jump) & ((s.shift(-k) / s.shift(1) - 1).abs() < jump / 3)
            if not bad.any():
                break
            s = s[~bad]
        out[t] = s.reindex(out.index)
    return out


def growth(p: pd.DataFrame, div: pd.DataFrame) -> pd.DataFrame:
    """Total-return index. A distribution counts on its ex-date, or at the next reading if there is none that day."""
    q = p.ffill(limit=5)
    r = (q + div.where(q.notna(), 0)) / q.shift(1) - 1
    return (1 + r.fillna(0)).cumprod().where(q.notna())


def monthly(w: dict[str, pd.DataFrame], late: int = 0) -> pd.DataFrame:
    """One row per fund and month m. Everything called `disc*` uses prices and NAVs dated before the last trading day of m; the
    trade is at the close of that day. fwd_px / fwd_nav: total return of the share / of the NAV over the next month. `late`: trade that many trading days later (both ends)."""
    px, nav, div, vol = w["px"], w["nav"], w["div"], w["vol"]
    days = px.index[px.notna().sum(axis=1) >= 5]
    px, nav, div, vol = (x.reindex(days) for x in (px, nav, div, vol))
    last = pd.Series(days, days).groupby(days.to_period("M")).max()
    gp, gn = growth(px, div), growth(nav, div)
    disc = (px / nav - 1).ffill(limit=5).shift(1)
    usd = (px * vol).rolling(60, min_periods=30).median().shift(1)
    yld = div.rolling(252, min_periods=200).sum() / px
    at = lambda x: x.reindex(last.to_numpy()).set_axis(last.index)
    P, N = at(gp.shift(-late)), at(gn.shift(-late))
    m = {"disc": at(disc), "usd": at(usd), "yld": at(yld.shift(1)), "fwd_px": P.shift(-1) / P - 1, "fwd_nav": N.shift(-1) / N - 1,
         "px": at(px.ffill(limit=5))}
    avg, sd = (getattr(disc.rolling(252, min_periods=200), k)() for k in ("mean", "std"))
    m |= {"disc_avg": at(avg), "disc_sd": at(sd), "disc_1m": at(disc.shift(21))}
    t = pd.concat({k: v.stack() for k, v in m.items()}, axis=1)
    t.index.names = ["month", "t"]
    return t[t.disc.notna()].reset_index()


def usable(m: pd.DataFrame, usd: float = 100_000) -> pd.DataFrame:
    """Funds one could judge and trade at that month's end: a year of discounts, sane data, some trading."""
    return m[(m.disc.abs() < 0.5) & m.disc_avg.notna() & (m.usd >= usd) & (m.px >= 2)].copy()
