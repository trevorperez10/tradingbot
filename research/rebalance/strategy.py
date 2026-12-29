"""The front-running strategy of Harvey, Mazzoleni and Melone (NBER w33554, version of Jan 14 2026), eqs. (B.1), (B.2)
and section 4. Pure functions on daily returns: no I/O. Row t holds what is known at the close of day t."""

from __future__ import annotations

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar

DELTAS = np.round(np.arange(0, 26) * 0.001, 4)  # 0% .. 2.5% in 0.1% steps
SCALE = 0.015
LAST_DAYS = 5
BDAY = pd.offsets.CustomBusinessDay(calendar=USFederalHolidayCalendar())  # only for the unfinished last month


def drift(w: float, rs: float, rb: float) -> float:
    a = w * (1 + rs)
    return a / (a + (1 - w) * (1 + rb))


def month_ends(idx: pd.DatetimeIndex) -> np.ndarray:
    """True on the last business day of a month. The last row counts only if the next weekday is in another month."""
    m = idx.month.to_numpy()
    e = np.r_[m[1:] != m[:-1], False]
    e[-1] = (idx[-1] + BDAY).month != m[-1]
    return e


def threshold(rs: np.ndarray, rb: np.ndarray, delta: float, literal: bool) -> np.ndarray:
    """literal: the day after a breach the weight IS 60% (B.1 as printed). Otherwise the fund trades back to 60% at the
    close of the breach day and the next day's returns move it again."""
    out, w = np.zeros(len(rs)), 0.6
    for t in range(len(rs)):
        if abs(w - 0.6) >= delta and t:
            w = 0.6 if literal else drift(0.6, rs[t], rb[t])
        else:
            w = drift(w, rs[t], rb[t])
        out[t] = w - 0.6
    return out


def calendar(rs: np.ndarray, rb: np.ndarray, ends: np.ndarray, literal: bool) -> np.ndarray:
    out, w = np.zeros(len(rs)), 0.6
    for t in range(len(rs)):
        if t and ends[t - 1]:
            w = 0.6 if literal else drift(0.6, rs[t], rb[t])
        else:
            w = drift(w, rs[t], rb[t])
        out[t] = w - 0.6
    return out


def days_to_end(idx: pd.DatetimeIndex, ends: np.ndarray) -> np.ndarray:
    """0 on the month's last business day, 1 the day before, ... For an unfinished last month, count weekdays."""
    n, out = len(idx), np.zeros(len(idx), int)
    if ends[-1]:
        k = 0
    else:
        k = len(pd.date_range(idx[-1], idx[-1] + pd.offsets.MonthEnd(0), freq=BDAY)) - 1
    out[-1] = k
    for t in range(n - 2, -1, -1):
        out[t] = 0 if ends[t] else out[t + 1] + 1
    return out


def signals(rs: pd.Series, rb: pd.Series, literal: bool = False, by_return_day: bool = True) -> pd.DataFrame:
    """Weights set at the close of day t. by_return_day: the calendar rules ("last week", "first business day") describe
    the day the return is earned (t+1), as the paper's signals are "measured at the end of the previous trading day".
    False: they describe day t itself."""
    s, b = rs.to_numpy(float), rb.to_numpy(float)
    ends = month_ends(rs.index)
    f = pd.DataFrame(index=rs.index)
    f["thr"] = np.mean([threshold(s, b, d, literal) for d in DELTAS], axis=0)
    f["cal"] = calendar(s, b, ends, literal)
    left = days_to_end(rs.index, ends)  # 0 = the month's last business day
    cal = f.cal.to_numpy()
    if by_return_day:
        last_week = (left >= 1) & (left <= LAST_DAYS)
        first, back = ends, f.cal.shift(3).to_numpy()  # 4th-last business day, seen from the last one
    else:
        last_week = left < LAST_DAYS
        first, back = np.r_[False, ends[:-1]], f.cal.shift(4).to_numpy()
    f["w_thr"] = -f.thr / SCALE
    f["w_cal"] = np.where(first, np.sign(np.nan_to_num(back)), np.where(last_week, -np.sign(cal), 0.0))
    f["w"] = (f.w_thr + f.w_cal) / 2
    return f


def pnl(w: pd.Series, rs: pd.Series, rb: pd.Series, cost: float = 0.0) -> pd.Series:
    """Return of day t+1 on the weight set at the close of day t; `cost` = one-way cost per dollar traded in EACH leg."""
    gross = w.shift(1) * (rs - rb)
    turn = w.diff().abs().shift(1).fillna(0.0)
    return (gross - 2 * cost * turn).iloc[1:]


def stats(r: pd.Series) -> dict:
    m, s, n = r.mean(), r.std(ddof=1), len(r)
    x = (r - m).to_numpy()
    v = (x @ x) / n + 2 * sum((1 - k / 6) * (x[k:] @ x[:-k]) / n for k in range(1, 6))  # Newey-West, 5 lags
    return {"n": n, "ann": 252 * m, "vol": s * 252**0.5, "sharpe": m / s * 252**0.5, "se": 252 * (v / n) ** 0.5,
            "t": m / (v / n) ** 0.5, "skew": float(((x / s) ** 3).mean())}
