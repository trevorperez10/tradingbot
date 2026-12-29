"""CS2 team ratings from results only (fetch.py results). Pure functions, no prices. Every rating uses only matches that had closed before the forecast time.

    arch -x86_64 .venv/bin/python research/cs2_ratings/ratings.py OUT     # tunes on Jun - Sep results, prints log loss, no prices anywhere
"""
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

LEAD = 600.0                                   # forecast (and price) time: 10 minutes before the scheduled start
MIN_GAMES = 5
D = 86400.0
ts = lambda s: pd.Timestamp(s, tz="UTC").timestamp()
sig = lambda x: 1 / (1 + np.exp(-np.asarray(x, float)))


def team_keys(d: pd.DataFrame) -> dict[str, str]:
    """Lower-cased name -> team key. Names that share a Kalshi team id are one team, unless only one of them is an academy side."""
    names = d.name.str.strip().str.lower()
    key = {n: n for n in names.unique()}

    def root(n):
        while key[n] != n:
            n = key[n]
        return n
    for _, g in names.groupby(d.team):
        u = sorted(g.unique())
        for n in u[1:]:
            if ("academy" in n) == ("academy" in u[0]):
                key[root(n)] = root(u[0])
    return {n: root(n) for n in key}


def secs(s: pd.Series) -> pd.Series:
    return (pd.to_datetime(s, utc=True, format="ISO8601") - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)


def matches(d: pd.DataFrame) -> pd.DataFrame:
    """One row a match: teams a / b (ticker order), y = 1 if a won (NaN = void), maps won by each, start, close."""
    k = team_keys(d)
    d = d.assign(key=d.name.str.strip().str.lower().map(k), t=secs(d.close), t0=secs(d.open)).sort_values("ticker")
    g = d[d.series.isin(["KXCS2GAME", "KXCSGOGAME"])].groupby("event")
    m = pd.DataFrame(dict(n=g.size(), ta=g.ticker.first(), tb=g.ticker.last(), a=g.key.first(), b=g.key.last(), ra=g.result.first(), rb=g.result.last(),
                          close=g.t.max(), open=g.t0.min(), start=g.start.first(), tournament=g.tournament.first())).reset_index()
    m = m[(m.n == 2) & (m.a != m.b)]
    m["y"] = np.where((m.ra == "yes") & (m.rb == "no"), 1.0, np.where((m.ra == "no") & (m.rb == "yes"), 0.0, np.nan))
    p = d[d.series.isin(["KXCS2MAP", "KXCSGOMAP"]) & (d.result == "yes")].copy()
    p["match"] = p.event.str.replace("MAP-", "GAME-", n=1, regex=False).str.replace(r"-\d+$", "", regex=True)
    w = p.groupby(["match", "key"]).size()
    m["ma"] = [w.get((e, a), 0) for e, a in zip(m.event, m.a)]
    m["mb"] = [w.get((e, b), 0) for e, b in zip(m.event, m.b)]
    m["start"] = m.start.fillna(m.close - 3 * 3600)
    m["at"] = m.start - LEAD
    return m.sort_values(["at", "event"]).reset_index(drop=True)


def share(m: pd.DataFrame, use_maps: float) -> np.ndarray:
    """What an update learns from a match: 1 / 0, mixed with the share of maps won (weight `use_maps`) where the maps are known."""
    y, n = m.y.to_numpy(), (m.ma + m.mb).to_numpy()
    return np.where(n > 0, (1 - use_maps) * y + use_maps * m.ma.to_numpy() / np.maximum(n, 1), y)


def elo(m: pd.DataFrame, k0: float, dec: float, use_maps: float, off: float = 5.0) -> np.ndarray:
    """Columns: rating gap in log odds, games a, games b. A result counts from its close."""
    R, N, out = {}, {}, np.empty((len(m), 3))
    s, y, a, b = share(m, use_maps), m.y.to_numpy(), m.a.to_numpy(), m.b.to_numpy()
    done, order, j = m.close.to_numpy(), np.argsort(m.close.to_numpy(), kind="stable"), 0
    for i, at in enumerate(m["at"].to_numpy()):
        while j < len(order) and done[order[j]] < at:
            q = order[j]
            j += 1
            if y[q] != y[q]:
                continue
            na, nb = N.get(a[q], 0), N.get(b[q], 0)
            e = s[q] - 1 / (1 + np.exp(R.get(b[q], 0.0) - R.get(a[q], 0.0)))
            R[a[q]], R[b[q]] = R.get(a[q], 0.0) + k0 / (na + off) ** dec * e, R.get(b[q], 0.0) - k0 / (nb + off) ** dec * e
            N[a[q]], N[b[q]] = na + 1, nb + 1
        out[i] = R.get(a[i], 0.0) - R.get(b[i], 0.0), N.get(a[i], 0), N.get(b[i], 0)
    return out


def paired(m: pd.DataFrame, half: float, ridge: float, use_maps: float, first: float) -> np.ndarray:
    """Bradley-Terry strengths refitted every UTC day on all earlier results, older ones fading with a half-life of `half` days, pulled to 0 by `ridge`."""
    ids = {t: i for i, t in enumerate(sorted(set(m.a) | set(m.b)))}
    A, Bt = m.a.map(ids).to_numpy(), m.b.map(ids).to_numpy()
    s, ok, close, at = share(m, use_maps), m.y.notna().to_numpy(), m.close.to_numpy(), m["at"].to_numpy()
    out, r, n = np.full((len(m), 3), np.nan), np.zeros(len(ids)), len(ids)
    for day in np.arange(np.floor(first / D), np.floor(at.max() / D) + 1):
        z = np.flatnonzero(np.floor(at / D) == day)
        if not len(z):
            continue
        q = np.flatnonzero(ok & (close < day * D))
        w = .5 ** ((day * D - close[q]) / D / half)
        for _ in range(4):
            p = sig(r[A[q]] - r[Bt[q]])
            g = np.bincount(A[q], w * (s[q] - p), n) - np.bincount(Bt[q], w * (s[q] - p), n) - ridge * r
            h = w * p * (1 - p)
            H = np.zeros((n, n))
            np.add.at(H, (A[q], Bt[q]), -h)
            H += H.T
            H[np.arange(n), np.arange(n)] = np.bincount(A[q], h, n) + np.bincount(Bt[q], h, n) + ridge
            step = np.linalg.solve(H, g)
            r = r + step
            if np.abs(step).max() < 1e-3:
                break
        c = np.bincount(A[q], minlength=n) + np.bincount(Bt[q], minlength=n)
        out[z] = np.column_stack([r[A[z]] - r[Bt[z]], c[A[z]], c[Bt[z]]])
    return out


def logit(y: np.ndarray, X: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Logistic regression: coefficients and standard errors. X carries its own constant if one is wanted."""
    b = np.zeros(X.shape[1])
    for _ in range(40):
        p = sig(X @ b)
        H = X.T @ (X * (p * (1 - p))[:, None])
        step = np.linalg.solve(H, X.T @ (y - p))
        b += step
        if np.abs(step).max() < 1e-9:
            break
    return b, np.sqrt(np.diag(np.linalg.inv(H)))


def features(e: np.ndarray) -> np.ndarray:
    """Rating gap and experience gap. No constant: a and b are only ticker order."""
    return np.column_stack([e[:, 0], np.log1p(e[:, 1]) - np.log1p(e[:, 2])])


def logloss(y, p):
    return -np.log(np.where(y == 1, p, 1 - p))


def score(job) -> tuple:
    """Walk-forward log loss on Jul - Sep, scaling fitted on the 60 days before each month (results only)."""
    kind, args, m = job
    e = elo(m, *args) if kind == "elo" else paired(m, *args, first=ts("2026-05-01"))
    X, y, at = features(e), m.y.to_numpy(), m["at"].to_numpy()
    ok = (np.minimum(e[:, 1], e[:, 2]) >= MIN_GAMES) & (y == y)
    L = []
    for mo in ("2026-07-01", "2026-08-01", "2026-09-01"):
        t = ts(mo)
        fit, z = ok & (at < t) & (at >= t - 60 * D), ok & (at >= t) & (at < t + 31 * D) & (at < ts("2026-10-01"))
        b, _ = logit(y[fit], X[fit])
        L.append(logloss(y[z], sig(X[z] @ b)))
    L = np.concatenate(L)
    return L.mean(), len(L), kind, args


GRID = [("elo", (k, d, u)) for k in (.6, 1.0, 1.6) for d in (.2, .4) for u in (0., .5)] + \
       [("paired", (h, r, u)) for h in (60., 120., 240.) for r in (.5, 1.5) for u in (0., .5)]
# the best setting sat on the grid's edge, so the grid was extended once (results only, before any price)
GRID += [("paired", (h, r, u)) for h in (240., 480.) for r in (.1, .25, .5) for u in (.5, .8)]

if __name__ == "__main__":
    m = matches(pd.read_parquet(Path(sys.argv[1]) / "results.parquet"))
    print(f"{len(m):,} matches, {m.y.isna().mean():.1%} void, {len(set(m.a) | set(m.b))} teams, maps known for {((m.ma + m.mb) > 0).mean():.0%}")
    m = m[m["at"] < ts("2026-10-01")].reset_index(drop=True)          # the test period isn't touched, not even its results
    with ProcessPoolExecutor(5) as ex:
        for r in sorted(ex.map(score, [(k, a, m) for k, a in dict.fromkeys(GRID)])):
            print("%.4f  n=%d  %s %s" % r)
