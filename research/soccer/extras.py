"""After the verdict, descriptive only: both halves of the data together, size, concentration, league size, hedging. Decides nothing.

    arch -x86_64 .venv/bin/python research/soccer/extras.py OUT"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import goals as G  # noqa: E402
from quotes import Q  # noqa: E402
from goal_study import MAIN  # noqa: E402

CELLS = MAIN | {f"{n}, 50 a quote, 100 net": c | dict(size=50.0, net=100.0) for n, c in MAIN.items()} | {f"{n}, 250 a quote, 500 net": c | dict(size=250.0, net=500.0) for n, c in MAIN.items()}

if __name__ == "__main__":
    o = Path(sys.argv[1])
    a, b = zip(*(G.run(o, p, CELLS) for p in ("dev", "test")))
    g, f, days = pd.concat(a), pd.concat(b), 12.2
    vol = pd.read_parquet(o / "volume.parquet").set_index("us_event")["us"]
    for n in CELLS:
        x = f[f.cell == n]
        v = (x.contracts * (x.m300 - x.price)).groupby(x.ev).sum().sort_values()
        w = x[~x.ev.isin(v.index[-5:])]
        k = x.groupby(["slug", "j"]).contracts.sum().unstack(fill_value=0)
        print(f"{n:28}{Q.line(x, days)}  5-min value ${v.sum() / days:+.1f}/day, held ${(x.contracts * (x.payout - x.price)).sum() / days:+.1f}/day; without its best 5 matches 5 min {100 * Q.roi(w, 'm300')[0]:+.1f}%; paired {2 * k.min(axis=1).sum() / k.sum().sum():.0%}")
    x = f[f.cell == "D1"]
    big = x.ev.map(vol) >= vol[x.ev.unique()].median()
    for n, m in (("busier matches", big), ("quieter matches", ~big), ("price under 50c", x.price < .5), ("price 50c+", x.price >= .5)):
        print(f"  D1 {n:26}{Q.line(x[m], days)}")
    print(f"goals {g.groupby('ev').t.nunique().sum()} on {g.ev.nunique()} matches; D1 filled on {x.ev.nunique()}")
