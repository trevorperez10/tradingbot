"""Daily total returns of stocks and 10-year Treasuries. Stocks: SPY (S&P 500 total return index before use of IEF).
Bonds: IEF from its second day (July 2002); before that a 10-year par bond repriced from the FRED DGS10 yield."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def par_bond(y: pd.Series) -> pd.Series:
    """One-day return of a 10-year par bond bought at yesterday's yield (semiannual coupons) and repriced today."""
    y0, y1 = y.shift(1).to_numpy() / 100, y.to_numpy() / 100
    days = np.r_[np.nan, np.diff(y.index.to_numpy()) / np.timedelta64(1, "D")]
    d = (1 + y1 / 2) ** -20
    price = y0 / y1 * (1 - d) + d
    return pd.Series(price - 1 + y0 * days / 365, index=y.index)


def load(o: Path, end: str) -> pd.DataFrame:
    rd = lambda k: pd.read_csv(o / f"{k}_{end}.csv", index_col=0, parse_dates=True)
    spy, ief, tr = rd("SPY"), rd("IEF"), rd("SPTR")
    y = rd("DGS10").iloc[:, 0]
    f = pd.DataFrame(index=spy.index)
    f["rs"] = spy.adj.pct_change()
    f["rs_index"] = tr.adj.reindex(f.index).pct_change()
    f["rb"] = ief.adj.pct_change().reindex(f.index)
    f["rb_yield"] = par_bond(y.reindex(f.index).ffill())
    f["rb"] = f.rb.fillna(f.rb_yield)
    for k, p in (("s", spy), ("b", ief)):   # open -> next open total return, for trading the morning after the signal
        o_adj = (p.open * p.adj / p.close).reindex(f.index)
        f[f"r{k}_open"] = o_adj.shift(-1) / o_adj - 1   # earned from this morning's open to the next one's
    return f[f.index >= "1997-09-10"]
