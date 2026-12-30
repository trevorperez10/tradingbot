"""Do a match's markets fit together, minute by minute? The goals model of soccer_deep/model.py (two Poisson rates fitted to the winner and totals quotes, score read from prices) on every in-play minute.

    arch -x86_64 .venv/bin/python research/soccer_alpha/fair.py OUT NAME            # OUT/fair_NAME.parquet: panel rows of GAME, TOTAL, SPREAD, BTTS, TEAMTOTAL, SCORE + `fair`, `fit`, `gap` = fair - mid

`rate` = goals still expected in the match; `tilt` = share of them for the first team; `d1` / `d2` = how far the fair price moves if the first / second team scores now."""
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402

M = B.load("deep_model", B.R / "soccer_deep" / "model.py")
KINDS = ["GAME", "TOTAL", "SPREAD", "BTTS", "TEAMTOTAL", "SCORE"]
_H, _A = (x.ravel() for x in np.meshgrid(M.G, M.G, indexing="ij"))
_C = {}


def surface(t, sh, sa):
    k = (t, sh, sa)
    if k not in _C:
        if len(_C) > 4000:
            _C.clear()
        w = M.pays(t, _H + sh, _A + sa).reshape(11, 11).astype(float)
        _C[k] = (M.P @ w @ M.P.T).ravel().astype("float32")
    return _C[k]


def one(d):
    win = sorted(x for x in d.loc[d["kind"] == "GAME", "ticker"].unique() if not x.endswith("-TIE"))
    if len(win) != 2:
        return None
    d = d.assign(first=d["ticker"].map({win[0]: 1.0, win[1]: 0.0}))
    T = M.terms(d)
    d = d[d["ticker"].isin(T)].reset_index(drop=True)
    if not len(d):
        return None
    mid, spr, game, tot = d["mid"].to_numpy(), d["spr"].to_numpy(), (d["kind"] == "GAME").to_numpy(), (d["kind"] == "TOTAL").to_numpy()
    use, tick = (game | tot) & (spr <= 6) & (mid >= .03) & (mid <= .97), d["ticker"].to_numpy()
    out = np.full((6, len(d)), np.nan, "float32")
    for _, j in d.groupby("minute", sort=False).indices.items():
        g, l = int(d["goals"].iat[j[0]]), int(d["lead"].iat[j[0]])
        f = j[use[j]]
        if (g + l) % 2 or abs(l) > g or game[f].sum() < 3 or not tot[f].any():
            continue
        sh, sa = (g + l) // 2, (g - l) // 2
        e = sum((surface(T[tick[i]], sh, sa) - mid[i]) ** 2 for i in f) / len(f)
        b = int(np.argmin(e))
        out[0, j] = [surface(T[tick[i]], sh, sa)[b] for i in j]
        out[4, j] = [surface(T[tick[i]], sh + 1, sa)[b] for i in j]
        out[5, j] = [surface(T[tick[i]], sh, sa + 1)[b] for i in j]
        out[4:, j] -= out[0, j]
        out[1, j], out[2, j], out[3, j] = np.sqrt(e[b]), M.H[b] + M.A[b], M.H[b] / (M.H[b] + M.A[b])
    return d["row"].to_numpy(), out


def main(o, name):
    t0 = time.time()
    d = pd.read_parquet(o / f"panel_{name}.parquet", columns=["match", "ticker", "kind", "strike", "minute", "bid", "ask", "goals", "lead"])
    d["row"] = np.arange(len(d))
    d = d[d["kind"].isin(KINDS) & (d["minute"] >= -5)]
    d["mid"], d["spr"] = (d["bid"] + d["ask"]) / 2, ((d["ask"] - d["bid"]) * 100).round()
    d = d.astype({"ticker": str, "kind": str, "match": str}).drop(columns=["bid", "ask"])
    F = np.full((6, pd.read_parquet(o / f"panel_{name}.parquet", columns=["fee"]).shape[0]), np.nan, "float32")
    with ProcessPoolExecutor(8) as ex:
        for r in ex.map(one, [g for _, g in d.groupby("match")], chunksize=8):
            if r is not None:
                F[:, r[0]] = r[1]
    pd.DataFrame(dict(zip(("fair", "fit", "rate", "tilt", "d1", "d2"), F))).to_parquet(o / f"fair_{name}.parquet")
    print(f"{np.isfinite(F[0]).sum():,} rows priced, fit median {np.nanmedian(F[1]):.4f}, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
