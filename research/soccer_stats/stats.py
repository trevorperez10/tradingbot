"""Team strength from match statistics (goals, shots on target, shots, corners, expected goals), known before each match. Pure: no network.

Ratings: expected count of stat s for the home team = division's home average x exp(attack_home - defence_away); after each match both move by k x (actual - expected) / average.
Between seasons ratings shrink by CARRY; a team that changes division starts from -NEW (promoted) or +NEW (relegated) of its old level."""
from pathlib import Path

import numpy as np
import pandas as pd

COLS = dict(goals=("FTHG", "FTAG"), sot=("HST", "AST"), shots=("HS", "AS"), corners=("HC", "AC"), xg=("HxG", "AxG"))
RANK = {d: i for g in (["E0", "E1", "E2", "E3"], ["D1", "D2"], ["I1", "I2"], ["SP1", "SP2"], ["F1", "F2"]) for i, d in enumerate(g)}
CARRY, NEW = 0.7, 0.15


def read(folder: Path) -> pd.DataFrame:
    out = []
    for f in sorted(Path(folder).glob("*.csv")):
        s, div = f.stem.split("_")
        x = pd.read_csv(f, encoding="utf-8-sig", on_bad_lines="skip").dropna(subset=["HomeTeam", "FTHG"])
        out.append(pd.concat([x, pd.DataFrame(dict(season=s, div=div), index=x.index)], axis=1))
    d = pd.concat(out, ignore_index=True)
    d["day"] = pd.to_datetime(d["Date"], dayfirst=True, format="mixed")
    return d.sort_values(["day", "div", "HomeTeam"], kind="stable").reset_index(drop=True)


def ratings(d: pd.DataFrame, stat: str, k: float) -> np.ndarray:
    """[match, 2]: log expected home and away count relative to the division average, before the match; NaN averages never happen (first match uses the match's own division prior)."""
    h, a = (d[c].to_numpy(float) for c in COLS[stat])
    H, A, S, V = d["HomeTeam"].to_numpy(), d["AwayTeam"].to_numpy(), d["season"].to_numpy(), d["div"].to_numpy()
    prior = {v: (np.nanmean(h[V == v][:100]), np.nanmean(a[V == v][:100])) for v in np.unique(V)} if len(d) else {}
    att, dfn, seen, avg, out = {}, {}, {}, dict(prior), np.empty((len(d), 3))
    for i in range(len(d)):
        s, v = S[i], V[i]
        for t in (H[i], A[i]):
            last = seen.get(t)
            if last is None:
                att[t] = dfn[t] = 0.0
            elif last[0] != s:
                m = 0.0 if last[1] == v else -NEW if RANK.get(v, 0) < RANK.get(last[1], 0) else NEW
                att[t], dfn[t] = CARRY * att[t] + m, CARRY * dfn[t] + m
            seen[t] = (s, v)
        bh, ba = avg[v]
        eh, ea = att[H[i]] - dfn[A[i]], att[A[i]] - dfn[H[i]]
        out[i] = eh, ea, bh + ba
        if h[i] == h[i] and a[i] == a[i]:
            c = (bh + ba) / 2
            rh, ra = k * (h[i] - bh * np.exp(eh)) / c, k * (a[i] - ba * np.exp(ea)) / c
            att[H[i]] += rh; dfn[A[i]] -= rh; att[A[i]] += ra; dfn[H[i]] -= ra
            avg[v] = (bh + .01 * (h[i] - bh), ba + .01 * (a[i] - ba))
    return out


def context(d: pd.DataFrame) -> pd.DataFrame:
    """Matches played before in these files and days since the last one (at most 14), per side."""
    last, n, out = {}, {}, []
    for h, a, t in zip(d["HomeTeam"], d["AwayTeam"], d["day"]):
        out.append([min((t - last[x]).days, 14) if x in last else 14 for x in (h, a)] + [min(n.get(h, 0), n.get(a, 0))])
        for x in (h, a):
            last[x], n[x] = t, n.get(x, 0) + 1
    return pd.DataFrame(out, columns=["rest_h", "rest_a", "played"], index=d.index)


def devig(*odds) -> np.ndarray:
    q = 1 / np.column_stack(odds)
    return q / q.sum(1, keepdims=True)


sig = lambda x: 1 / (1 + np.exp(-x))
L = lambda p: np.log(p / (1 - p))


def logit(y, X, steps=30):
    b = np.zeros(X.shape[1])
    for _ in range(steps):
        p = sig(X @ b)
        H = (X * (p * (1 - p))[:, None]).T @ X
        b = b + np.linalg.solve(H, X.T @ (y - p))
    return b, np.sqrt(np.diag(np.linalg.inv(H)))


def logloss(y, p):
    p = np.clip(p, 1e-6, 1 - 1e-6)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def by(x, g):
    """Mean and its error, clustered by g."""
    x = np.asarray(x, float)
    s = pd.Series(x - x.mean()).groupby(np.asarray(g)).sum().to_numpy()
    return x.mean(), np.sqrt((s ** 2).sum() * len(s) / max(len(s) - 1, 1)) / len(x)
