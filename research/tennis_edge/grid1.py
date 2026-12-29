import sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import maker as Q
o, t0 = Path(sys.argv[1]), time.time()
C = {f"{a} {int(100*k)}c": dict(anchor=a, k=k) for a in ("K", "U", "avg", "low") for k in (.01, .02, .03, .04, .06, .08)}
C |= {f"low {int(100*k)}c calm{h}": dict(anchor="low", k=k, calm=h) for k in (.02, .03, .04) for h in (5, 30, 120)}
C |= {f"low {int(100*k)}c agree1c": dict(anchor="low", k=k, agree=.01) for k in (.02, .03, .04, .06)}
C |= {f"low {int(100*k)}c imb{i}": dict(anchor="low", k=k, imb=i/100) for k in (.01, .02, .03) for i in (1, 2)}
C |= {f"join best, fair-{k}c": dict(anchor="low", k=k/100, best=1, band=0) for k in (0, .5, 1)}
C |= {f"join best imb{i}, fair-{k}c": dict(anchor="low", k=k/100, best=1, band=0, imb=i/100) for k in (.5, 1) for i in (1, 2)}
C |= {f"low {int(100*k)}c instant": dict(anchor="low", k=k, lat=.05) for k in (.02, .03, .04)}
C |= {f"low {int(100*k)}c pre-match": dict(anchor="low", k=k, live=2) for k in (.01, .02, .03)}
if __name__ == "__main__":
    f = Q.grid(o, "dev", C)
    f.to_parquet(o / "grid1.parquet")
    days = 5.7
    print(len(f), "fills", round(time.time() - t0), "s")
    for n in C:
        x = f[f.cell == n]
        if n.endswith("pre-match"):
            x = x[x.ts < x.start]
        if x.ev.nunique() > 10:
            print(f"{n:26}", Q.line(x, days))
