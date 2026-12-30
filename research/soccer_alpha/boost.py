"""Small gradient-boosted trees (squared error, histogram splits) in numpy, and what they find in the panel. Exploration.

    arch -x86_64 .venv/bin/python research/soccer_alpha/boost.py OUT NAME

Trained on the first 60% of matches by kick-off, judged on the rest: does the forecast of a payoff pick rows whose payoff is positive after costs? A forecast that only ranks losses is not a trade."""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine as N  # noqa: E402
import quote as Q  # noqa: E402

BINS = 24


class Trees:
    def __init__(self, n=80, depth=3, rate=.1, leaf=400, frac=.5, seed=0):
        self.n, self.depth, self.rate, self.leaf, self.frac, self.rng = n, depth, rate, leaf, frac, np.random.default_rng(seed)

    def bin(self, X):
        return np.column_stack([np.where(np.isfinite(X[:, j]), np.searchsorted(e, X[:, j], side="right") + 1, 0) for j, e in enumerate(self.edges)]).astype("uint8")

    def fit(self, X, y):
        s = X[self.rng.permutation(len(X))[:200_000]]
        self.edges = [np.unique(np.nanquantile(s[:, j], np.linspace(0, 1, BINS)[1:-1])) if np.isfinite(s[:, j]).any() else np.array([]) for j in range(X.shape[1])]
        B, F = self.bin(X), X.shape[1]
        self.base, p, self.trees, self.gain = y.mean(), np.full(len(y), y.mean()), [], np.zeros(F)
        for _ in range(self.n):
            ix = np.flatnonzero(self.rng.random(len(y)) < self.frac)
            r, b, node, tree = (y - p)[ix], B[ix], np.zeros(len(ix), int), []
            for d in range(self.depth):
                k, best = 2 ** d, []
                C, S = [np.bincount(node, minlength=k)], [np.bincount(node, r, k)]
                sc = np.full((k, F, BINS + 1), -np.inf)
                for j in range(F):
                    q = node * (BINS + 2) + b[:, j]
                    c, t = (np.bincount(q, w, k * (BINS + 2)).reshape(k, -1).cumsum(1)[:, :BINS + 1] for w in (None, r))
                    c2, t2 = C[0][:, None] - c, S[0][:, None] - t
                    ok = (c >= self.leaf) & (c2 >= self.leaf)
                    sc[:, j][ok] = (t[ok] ** 2 / c[ok] + t2[ok] ** 2 / c2[ok]) - (S[0] ** 2 / np.maximum(C[0], 1))[:, None].repeat(BINS + 1, 1)[ok]
                for i in range(k):
                    j, c = np.unravel_index(np.argmax(sc[i]), sc[i].shape)
                    best.append((j, c) if np.isfinite(sc[i, j, c]) else (0, 255))
                    self.gain[j] += max(sc[i, j, c], 0) if np.isfinite(sc[i, j, c]) else 0
                tree.append(np.array(best))
                node = node * 2 + (b[np.arange(len(b)), tree[-1][node, 0]] > tree[-1][node, 1])
            k = 2 ** self.depth
            v = self.rate * np.bincount(node, r, k) / (np.bincount(node, minlength=k) + 50)
            self.trees.append((tree, v))
            p += self._one(B, tree, v)
        return self

    @staticmethod
    def _one(B, tree, v):
        node, a = np.zeros(len(B), int), np.arange(len(B))
        for t in tree:
            node = node * 2 + (B[a, t[node, 0]] > t[node, 1])
        return v[node]

    def predict(self, X):
        B = self.bin(X)
        return self.base + sum(self._one(B, t, v) for t, v in self.trees)


FEAT = ["mid", "spr", "ret1", "ret5", "ret15", "ret60", "vol1", "vol5", "vol30", "lflow5", "lflow30", "opening", "st", "sj", "gjump", "minute", "goals", "lead", "off1", "gap", "fit", "rate", "d1", "d2", "dn", "up", "dipb", "popa", "age", "oi"]


def clipped(d):
    return d[FEAT].to_numpy("float32")


if __name__ == "__main__":
    o, name = Path(sys.argv[1]), sys.argv[2]
    d = Q.panel(o, name)
    d = d[d["g"] != "none"]
    cut = d.drop_duplicates("match")["ko"].quantile(.6)
    tr, X = (d["ko"] <= cut).to_numpy(), clipped(d)
    print(f"{len(d):,} rows, {d.m.nunique()} matches, train {d[tr].m.nunique()}")
    rng = np.random.default_rng(1)
    for h in ("m5", "pay"):
        P = N.payoffs(d, h)
        for a in ("buy", "sell", "bid", "bid+", "offer", "offer+"):
            t0, (ok, y, _) = time.time(), P[a]
            ok = ok & np.isfinite(y)
            i = np.flatnonzero(ok & tr)
            i = i[rng.random(len(i)) < min(1, 400_000 / len(i))]
            j = np.flatnonzero(ok & ~tr)
            t = Trees().fit(X[i], y[i])
            p = t.predict(X[j])
            z = d.iloc[j][["m"]].assign(y=y[j], p=p)
            top = [FEAT[q] for q in np.argsort(-t.gain)[:5]]
            out = []
            for q in (.10, .03, .01):
                s = z[z["p"] >= np.quantile(p, 1 - q)]
                r, tt = Q.stat(s, "y")
                out.append(f"top {q:.0%}: {r:+5.2f}c (t {tt:+4.1f}, {s.m.nunique()} m)")
            pos = z[z["p"] > .005]
            r, tt = Q.stat(pos, "y") if len(pos) else (np.nan, 0)
            print(f"{h:4}{a:7} all {100 * z.y.mean():+5.2f}c  {'  '.join(out)}  forecast > 0.5c: {r:+5.2f}c (t {tt:+4.1f}) {len(pos):,} rows  | {', '.join(top)}  {time.time() - t0:.0f}s", flush=True)
