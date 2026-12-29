"""DEV: resting orders by moment of the point (time since the last jump, how full the book is). grid2.py OUT"""
import sys
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import maker as Q
J = dict(anchor="U", k=0.0, best=1, band=0)
C = {"join best": J, "1c under": dict(anchor="U", k=.01), "2c under": dict(anchor="U", k=.02), "4c under both": dict(anchor="low", k=.04, agree=.01)}
for w in ((2, 10), (2, 15), (2, 20), (5, 15)):
    C[f"join best, {w[0]}-{w[1]}s after"] = J | dict(window=w)
    C[f"join best, {w[0]}-{w[1]}s after, full book"] = J | dict(window=w, deep=.75)
    C[f"1c under, {w[0]}-{w[1]}s after"] = dict(anchor="U", k=.01, window=w)
    C[f"2c under, {w[0]}-{w[1]}s after"] = dict(anchor="U", k=.02, window=w)
    C[f"2c under both, {w[0]}-{w[1]}s after"] = dict(anchor="low", k=.02, window=w)
C |= {"join best, full book": J | dict(deep=.9), "join best, full book, imb 1c": J | dict(deep=.9, k=.005, imb=.01), "join best, 2-15s, imb 1c": J | dict(window=(2, 15), k=.005, imb=.01), "join best, 2-15s, imb 2c": J | dict(window=(2, 15), k=.01, imb=.02),
      "4c under both, 2-20s": C["4c under both"] | dict(window=(2, 20)), "4c under both, 20-60s": C["4c under both"] | dict(window=(20, 60)), "4c under both, 60s+": C["4c under both"] | dict(window=(60, 1e9)), "4c under both, full book": C["4c under both"] | dict(deep=.5)}
if __name__ == "__main__":
    o = Path(sys.argv[1])
    f = Q.grid(o, "dev", C)
    for n in C:
        x = f[f.cell == n]
        if x.ev.nunique() > 10:
            print(f"{n:38}", Q.line(x, 5.7))
    for n in ("join best", "2c under", "4c under both"):
        x = f[f.cell == n]
        for nm, k, q in (("since the last jump", x.since, [0, 2, 5, 10, 20, 30, 50, 80, 130, 1e9]), ("book vs usual, just before", x.dep, [0, .25, .6, .9, 1.2, 1e9])):
            print(f"\n{n}: fills by {nm}")
            for iv, y in x.groupby(pd.cut(k, q, right=False), observed=True):
                print(f"  {str(iv):22}", Q.line(y, 5.7))
