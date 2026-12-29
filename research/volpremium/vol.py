"""The four VIX strategies of "The Volatility Edge" (Zarattini, Mele, Aziz 2025), sections 3-4. No network. Row t is what
is known at the close of day t; the paper reads its signals at 15:45 and trades at the close, we use the close for both."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

SHORT_FEE, LONG_FEE, BAND = 0.008, 0.005, 0.02


def load(o: Path, end: str) -> pd.DataFrame:
    rd = lambda k: pd.read_csv(o / f"{k}_{end}.csv", index_col=0, parse_dates=True)
    spy = rd("SPY")
    f = pd.DataFrame({"spy": spy.adj.pct_change(), "spy_px": spy.close.pct_change()})
    at = lambda s: s.reindex(f.index).ffill(limit=2)
    f["vix"] = at(rd("VIX").close)
    f["vix3m"] = at(rd("VIX3M").close.combine_first(rd("Y3M").close.dropna()))
    f["short"] = at(rd("SHORTVOL").close).pct_change() - SHORT_FEE / 252
    f["long"] = at(rd("LONGVOL").close).pct_change() - LONG_FEE / 252
    for k in ("VXX", "SVXY", "VIXY"):
        p = rd(k)
        f[k.lower()] = p.adj.pct_change().reindex(f.index)
        f[k.lower() + "_open"] = ((p.open * p.adj / p.close).shift(-1) / (p.open * p.adj / p.close) - 1).reindex(f.index)
    return f


def signals(f: pd.DataFrame) -> pd.DataFrame:
    """Target weight of the portfolio at the close: + = short volatility, - = long volatility."""
    rv = f.spy_px.rolling(10).std(ddof=1) * 252**0.5 * 100
    rich, calm = f.vix > rv, f.vix < f.vix3m
    v = f.vix / 100
    g = pd.DataFrame({"evrp": f.vix - rv, "calm": calm}, index=f.index)
    g["passive"] = 0.2
    g["evrp_only"] = np.where(rich, 0.2, 0.0)
    g["boc"] = np.select([rich & calm, ~rich & calm, ~rich & ~calm], [0.2, 0.1, -0.2], 0.0)
    g["sized"] = np.select([rich & calm, ~rich & calm, ~rich & ~calm], [v, 0.5 * v, -v], 0.0)
    return g


def run(target: pd.Series, short: pd.Series, long: pd.Series, cost: float = 5e-4, band: float = BAND, mult: float = 1.0,
        late: int = 0) -> pd.DataFrame:
    """Portfolio with drifting weights. Trades at the close when the weight is more than `band` from the target. `mult`:
    dollars of the short product per unit of short target (2 for the -0.5x SVXY). Cash earns nothing."""
    t, s, l = target.shift(late).fillna(0).to_numpy(), short.fillna(0).to_numpy(), long.fillna(0).to_numpy()
    n = len(t)
    ret, traded, pos = np.zeros(n), np.zeros(n), np.zeros(n)
    ws = wl = 0.0  # dollars held in the short and the long product, as shares of the portfolio
    for i in range(n):
        g = 1 + ws * s[i] + wl * l[i]
        ret[i] = g - 1
        ws, wl = ws * (1 + s[i]) / g, wl * (1 + l[i]) / g
        if abs(ws / mult - wl - t[i]) > band or (t[i] == 0 and ws + wl > 0):
            a, b = max(t[i], 0) * mult, max(-t[i], 0)
            traded[i] = abs(a - ws) + abs(b - wl)
            ret[i] -= cost * traded[i]
            ws, wl = a, b
        pos[i] = ws / mult - wl
    return pd.DataFrame({"ret": ret, "traded": traded, "pos": pos}, index=target.index)


def stats(r: pd.Series) -> dict:
    m, s, n = r.mean(), r.std(ddof=1), len(r)
    x = (r - m).to_numpy()
    v = (x @ x) / n + 2 * sum((1 - k / 6) * (x[k:] @ x[:-k]) / n for k in range(1, 6))
    nav = (1 + r).cumprod()
    return {"n": n, "ann": 252 * m, "cagr": nav.iloc[-1] ** (252 / n) - 1, "vol": s * 252**0.5, "sharpe": m / s * 252**0.5,
            "se": 252 * (v / n) ** 0.5, "t": m / (v / n) ** 0.5, "mdd": float((nav / np.maximum(nav.cummax(), 1) - 1).min())}


def alpha(r: pd.Series, m: pd.Series) -> tuple[float, float, float]:
    """Yearly return not explained by holding stocks, its t-stat (heteroskedasticity-robust), and the beta."""
    x = np.c_[np.ones(len(r)), m.to_numpy()]
    inv = np.linalg.inv(x.T @ x)
    b = inv @ x.T @ r.to_numpy()
    e = r.to_numpy() - x @ b
    se = np.sqrt(np.diag(inv @ (x.T * e**2) @ x @ inv))
    return 252 * b[0], b[0] / se[0], b[1]
