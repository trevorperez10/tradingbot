"""Capital, capacity and cost sensitivity of the chosen variants on TEST, and of every plain break. Descriptive, run after `study.py final`.

    arch -x86_64 .venv/bin/python research/breakout/capital.py OUT
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study as S  # noqa: E402

PICKS = (("esports", "A", 60), ("esports", "B", 60), ("kalshi", "A", 1440), ("kalshi", "B", 1440))


def peak(t0, t1, usd):
    """Most dollars tied up at one moment."""
    e = np.r_[np.c_[t0, usd], np.c_[t1, -usd]]
    return np.cumsum(e[np.lexsort((e[:, 1], e[:, 0])), 1]).max()


def main():
    out = Path(sys.argv[1])
    close = pd.read_parquet(out / "sample.parquet").set_index("ticker")["close"]
    S.say("Chosen variants on TEST, 10 contracts a trade")
    for kind, s, h in PICKS:
        f = pd.read_parquet(out / f"trades_{kind}_{s}.parquet")
        f = f[(f["n"] > 0) & f[f"rt{h}"].notna()]
        usd = (f["n"] * (f["price"] + f["fee"])).to_numpy()
        rt = (f["n"] * f[f"rt{h}"]).to_numpy() - usd
        end = f["t"] + 60 * h
        if kind == "kalshi":
            end = np.minimum(end, f["market"].map(close))
        pk = peak(f["t"].to_numpy(), end.to_numpy(), usd)
        S.say(f"  {kind:8}{s}  {len(f):4} trades, ${usd.sum():,.0f} bought, round trip ${rt.sum():+.1f} = {100 * rt.sum() / usd.sum():+.1f}% of dollars bought, {100 * rt.sum() / pk:+.1f}% of the ${pk:,.0f} most tied up at once; "
              f"filled a median {f['n'].median():.1f} of 10; held a median {(end - f['t']).median() / 3600:.1f}h; ${usd.sum() / max((f['t'].max() - f['t'].min()) / 86400, 1):,.0f} bought a day")
    S.say("\nPlain breaks, all dates: value at the middle horizon if trading cost less (return on cost)")
    for kind, h in (("esports", 15), ("us", 15), ("kalshi", 360)):
        d = S.load(out, kind, True)
        b = d[(d["kind"] == "break") & (d["trig"] == "plain") & (d["n"] > 0)]
        for name, x in (("all", b), ("compressed", b[b["compressed"]])):
            r = [S.pnl(x.assign(price=x["price"] + a, fee=x["fee"] * k), f"mk{h}") for a, k in ((0, 1), (0, 0), (0.01, 1))]
            q = r[0]
            S.say(f"  {kind:8}{name:12}as tested {100 * q['r']:+.2f}% (95% {100 * (q['r'] - 1.96 * q['se']):+.2f} to {100 * (q['r'] + 1.96 * q['se']):+.2f});  no fee {100 * r[1]['r']:+.2f}%;  1c worse {100 * r[2]['r']:+.2f}%;  {q['ev']:,} events")
    (out / "report_capital.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    main()
