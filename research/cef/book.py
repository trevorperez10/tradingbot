"""Long-only book of closed-end funds: which to hold each month, and what it earns against the funds' own NAVs. No network."""

from __future__ import annotations

import numpy as np
import pandas as pd


def signal(m: pd.DataFrame, kind: str) -> pd.Series:
    """Higher = cheaper. level: discount now; gap: discount against its own past-year average; z: gap in its own standard deviations."""
    gap = m.disc_avg - m.disc
    return {"level": -m.disc, "gap": gap, "z": gap / m.disc_sd.clip(lower=0.01), "both": gap - m.disc / 2}[kind]


def picks(u: pd.DataFrame, kind: str, enter: float, leave: float) -> dict:
    """Month -> funds held: buy when among the cheapest `enter` share, keep until out of the cheapest `leave` share."""
    held, out = set(), {}
    s = u.assign(s=signal(u, kind))
    for k, g in s.groupby("month"):
        r = g.set_index("t").s.rank(pct=True, ascending=False)
        held = set(r[r <= enter].index) | (held & set(r[r <= leave].index))
        out[k] = sorted(held)
    return out


def run(m: pd.DataFrame, held: dict, cost: float) -> pd.DataFrame:
    """Equal weights reset monthly. cost: per dollar bought or sold. ret: net return of the shares; nav: return of the same funds'
    NAVs; traded: dollars bought + sold per dollar of book. A fund without a next-month return is left out that month."""
    T = m.set_index(["month", "t"])
    rows, w = [], pd.Series(dtype=float)
    for k in sorted(held):
        names = held[k]
        x = T.loc[k].reindex(names)[["fwd_px", "fwd_nav"]].dropna() if names else pd.DataFrame(columns=["fwd_px", "fwd_nav"])
        t = pd.Series(1 / len(x), x.index) if len(x) else pd.Series(dtype=float)
        traded = t.sub(w, fill_value=0).abs().sum()
        g, n = (t * x.fwd_px).sum(), (t * x.fwd_nav).sum()
        rows.append((k, len(x), g - cost * traded, g, n, traded))
        w = t * (1 + x.fwd_px) / (1 + g) if len(x) else t
    return pd.DataFrame(rows, columns=["month", "n", "ret", "gross", "nav", "traded"]).set_index("month")


def stat(x: pd.Series, lags: int = 3) -> dict:
    """Yearly mean, its error (Newey-West) and t of monthly returns."""
    x = x.dropna()
    n, m = len(x), x.mean()
    e = (x - m).to_numpy()
    v = (e @ e) / n + 2 * sum((1 - k / (lags + 1)) * (e[k:] @ e[:-k]) / n for k in range(1, lags + 1))
    return {"n": n, "ann": 12 * m, "se": 12 * (v / n) ** 0.5, "t": m / (v / n) ** 0.5, "vol": x.std() * 12**0.5}
