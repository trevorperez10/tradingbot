"""Is there more structure in the prices than chance would show? Counts of |t| >= 3 cells for (later value - today's mid), against the same scan with each match's results flipped at random.

    arch -x86_64 .venv/bin/python research/soccer_alpha/placebo.py OUT NAME [FLIPS]

The flip multiplies every (later - mid) of a match by the same random +1 or -1: no real pattern survives, while the overlap of rows inside a match, the sizes of moves and the number of overlapping cells stay as they are."""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mine as N  # noqa: E402

if __name__ == "__main__":
    t0, o, name, flips = time.time(), Path(sys.argv[1]), sys.argv[2], int((sys.argv[3:] or [40])[0])
    d = N.prepare(o, name)
    g = d.groupby(["g", "phase"], observed=True).ngroup().to_numpy()
    codes = []
    for f in N.FEATURES:
        c, e = N.bands(d[f].to_numpy().astype("float32"), 8)
        k = max(len(e) - 1, 1)
        codes.append((np.where((g < 0) | (c < 0), -1, g * k + c), (g.max() + 1) * k))
    m, M = d["m"].to_numpy().astype("int64"), int(d["m"].max()) + 1
    S = np.random.default_rng(7).choice([-1.0, 1.0], (flips, M))
    print(f"{len(d):,} rows, {d.m.nunique()} matches, {flips} placebo runs")
    for h in ("m5", "m60", "pay"):
        x = (d[h] - d["mid"]).to_numpy(float)

        def one(a):
            code, n = a
            ok = (code >= 0) & np.isfinite(x)
            u, inv = np.unique(code[ok].astype("int64") * M + m[ok], return_inverse=True)
            s, q, cu, mu = np.bincount(inv, x[ok]), np.bincount(inv).astype(float), u // M, u % M
            rows, k = np.bincount(cu, q, n), np.bincount(cu, minlength=n)
            keep = (rows >= 300) & (k >= 60)

            def tt(s):
                a = np.bincount(cu, s, n) / np.maximum(rows, 1)
                e = np.sqrt(np.bincount(cu, (s - q * a[cu]) ** 2, n))
                return (a * rows / np.where(e > 0, e, np.inf))[keep]
            return tt(s), [tt(s * v[mu]) for v in S]

        with ThreadPoolExecutor(6) as ex:
            r = list(ex.map(one, codes))
        real = np.concatenate([a for a, _ in r])
        fake = [np.concatenate([b[i] for _, b in r]) for i in range(flips)]
        for lim in (2, 3, 4):
            c = np.array([(np.abs(f) >= lim).sum() for f in fake])
            n = (np.abs(real) >= lim).sum()
            print(f"  {h:4} |t| >= {lim}: {n:5} of {len(real):,} cells; placebo median {np.median(c):6.0f}, 95th {np.quantile(c, .95):6.0f}, share of placebos at least as many {(c >= n).mean():.2f}")
        b = np.array([np.abs(f).max() for f in fake])
        print(f"  {h:4} largest |t| {np.abs(real).max():.1f}; placebo median {np.median(b):.1f}, 95th {np.quantile(b, .95):.1f}")
    print(f"{time.time() - t0:.0f}s")
