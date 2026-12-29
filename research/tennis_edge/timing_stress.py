"""Descriptive stress of timing_study.py's two passing filters on its test matches (after the verdict). timing_stress.py OUT"""
import sys
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import esports as E
import maker as Q
A, P = dict(deep=.5), dict(pause=E.BOTH)
V = {"1s delay": dict(lat=1.0), "only trades past us": dict(through=1), "old behaviour": {}}
W = {"book under 40%": dict(deep=.4), "book under 60%": dict(deep=.6), "pause 1s": dict(pause=[("us", 1), ("g", 1)]), "pause 3s": dict(pause=[("us", 3), ("g", 3)]), "pause 5s": dict(pause=[("us", 5), ("g", 5)]), "A + C": A | P}
if __name__ == "__main__":
    o = Path(sys.argv[1])
    b = pd.read_parquet("/var/tmp/tri/budget_test.parquet")
    print("earlier test:", {k: (x.cid.nunique(), round(x.contracts.sum())) for k, x in b.groupby("run") if k.startswith("15 a second, 3c")})
    cells = {"the rule": {}, "A": A, "C": P} | W
    f = E.run(o, "test", cells)
    print("mine:", f[f.cell == "the rule"].ev.nunique(), round(f[f.cell == "the rule"].contracts.sum()))
    E.table(f, 13.5)
    for v, extra in list(V.items())[:2]:
        g = E.run(o, "test", {"the rule": extra, "A": A | extra, "C": P | extra, "A + C": A | P | extra})
        print(f"\nwith {v}")
        E.table(g, 13.5)
    print()
    med = f.groupby("ev").start.first().median()
    for n in ("A", "C", "A + C"):
        s = [("first half", f[f.start < med]), ("second half", f[f.start >= med])] + [(k, x) for k, x in f.groupby("tour")]
        print(n, "30-min difference:", "  ".join(f"{k} {100 * d:+.2f} ({d / se:+.1f})" for k, x in s for d, se in [E.versus(x, n, "m1800")]))
        pl = lambda c: (lambda x: (x.contracts * (x.m1800 - x.price)).groupby(x.ev).sum())(f[f.cell == c])
        z = pl(n).sub(pl("the rule"), fill_value=0).sort_values()
        drop = z.index[-10:]
        d, se = E.versus(f[~f.ev.isin(drop)], n, "m1800")
        print(f"   without the 10 matches that helped it most: {100 * d:+.2f} ({d / se:+.1f})")
