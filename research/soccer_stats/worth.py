"""At best, how much could live expected-goals data move a fair price, if everyone else ignored it? Back of an envelope, not a backtest.

    arch -x86_64 .venv/bin/python research/soccer_stats/worth.py OUT

Uses the in-play coefficient printed in arXiv 2605.16066 (one extra expected goal shortens a team's time to its next goal by a factor exp(-0.10), shape 1.41 in the second half: rate x exp(0.141)), this season's
match-level expected goals for how far teams stray from normal (scaled by the square root of the time played), closing odds for the goal rates, and simulated scores. Cost = taker fee + half a 1c spread."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from stats import devig, read  # noqa: E402

fee = lambda p: .07 * p * (1 - p)


def grid(lh, la, n=9):
    k = np.arange(n)
    f = np.cumprod(np.r_[1, k[1:]])
    a, b = np.exp(-lh)[:, None] * lh[:, None] ** k / f, np.exp(-la)[:, None] * la[:, None] ** k / f
    return a[:, :, None] * b[:, None, :]


def main(out):
    d = read(out / "fd")
    d = d[(d.season == "2627") & d.HxG.notna()].reset_index(drop=True)
    r = np.random.default_rng(0)
    p = devig(d.AvgCH, d.AvgCD, d.AvgCA)
    tot = 2.7 * np.exp(1.1 * (devig(d["AvgC>2.5"].to_numpy(), d["AvgC<2.5"].to_numpy())[:, 0] - .52))
    sup = 2.0 * (p[:, 0] - p[:, 2])
    lh, la = np.clip((tot + sup) / 2, .2, None), np.clip((tot - sup) / 2, .2, None)
    dh, da = d.HxG.to_numpy() - lh, d.AxG.to_numpy() - la                                        # how far expected goals strayed from what the price implied
    print(f"{len(d)} matches; full-match expected goals stray by {np.std(np.r_[dh, da]):.2f} a team")
    i, j = np.meshgrid(np.arange(9), np.arange(9), indexing="ij")
    for m in (30, 45, 60, 75):
        s, left = np.sqrt(m / 90), 1 - m / 95
        gh, ga = r.poisson(lh * m / 95), r.poisson(la * m / 95)
        out_ = []
        for x, y in ((0, 0), (dh * s, da * s)):
            q = grid(lh * left * np.exp(.141 * x) if np.ndim(x) else lh * left, la * left * np.exp(.141 * y) if np.ndim(y) else la * left)
            t = (gh - ga)[:, None, None] + i - j
            g = (gh + ga)[:, None, None] + i + j
            out_.append(np.column_stack([(q * (t > 0)).sum((1, 2)), (q * (g > 2.5)).sum((1, 2))]))
        a, b = out_
        for k, n in enumerate(("winner", "over 2.5")):
            live = (a[:, k] > .05) & (a[:, k] < .95)
            z, c = np.abs(b[live, k] - a[live, k]), fee(a[live, k]) + .005
            print(f"  minute {m}, {n:<8} fair price moves {100 * z.mean():.1f}c on average (top tenth {100 * np.quantile(z, .9):.1f}c); costs {100 * c.mean():.1f}c; beats the cost {np.mean(z > c):.0%} of the time, by {100 * (z - c)[z > c].mean():.1f}c")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
