"""Shared measures: cents a contract kept by the maker, pooled, with errors clustered by event."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

A = Path("/var/tmp/alpha")
CLS = {"PRO": "pro", "BL": "open", "BS": "open", "SL": "close", "SS": "close"}


def load(kind: str, part: str = "dev") -> pd.DataFrame:
    d = pd.read_parquet(A / f"{kind}_{part}.parquet")
    d["tc"], d["mc"] = d["ti"].astype(str).map(CLS), d["mi"].astype(str).map(CLS)
    d["fair"] = (d["lb"] + d["la"]) / 2
    d["umid"] = (d["best"] + d["other"]) / 2
    return d


def cl(num, den, ev) -> tuple[float, float, int]:
    """sum(num) / sum(den), its clustered error, clusters."""
    num, den = np.asarray(num, float), np.asarray(den, float)
    ok = np.isfinite(num) & np.isfinite(den)
    if not ok.any() or den[ok].sum() == 0:
        return np.nan, np.nan, 0
    num, den, ev = num[ok], den[ok], pd.factorize(np.asarray(ev)[ok])[0]
    r = num.sum() / den.sum()
    s = np.bincount(ev, num - r * den)
    n = len(s)
    return r, np.sqrt((s ** 2).sum() * n / max(n - 1, 1)) / den.sum(), n


def kept(x: pd.DataFrame, col: str, cap: float | None = None) -> tuple[float, float, int]:
    n = x["qty"] if cap is None else x["qty"].clip(upper=cap)
    k = x[col].notna()
    return cl(100 * (n * (x[col] - x["px"]))[k], n[k], x["ev"][k])


def table(d: pd.DataFrame, by, cols=("u5", "u300", "l5", "l300", "payout"), cap=None, min_ev: int = 5) -> pd.DataFrame:
    tot, rows = d["qty"].sum(), []
    for k, x in d.groupby(by, observed=True):
        if x["ev"].nunique() < min_ev:
            continue
        r = dict(zip(by if isinstance(by, list) else [str(by) if not hasattr(by, "name") else by.name], k if isinstance(k, tuple) else (k,)), events=x["ev"].nunique(), trades=len(x), ct_k=x["qty"].sum() / 1e3, share=x["qty"].sum() / tot)
        for c in cols:
            a, s, _ = kept(x, c, cap)
            r[c] = f"{a:+.2f} ({a / s:+.1f})" if s and np.isfinite(s) else "-"
        rows.append(r)
    return pd.DataFrame(rows)


def show(name: str, t: pd.DataFrame) -> None:
    print(f"\n{name}")
    print(t.to_string(index=False, float_format=lambda v: f"{v:,.2f}"))
