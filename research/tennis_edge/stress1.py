import pickle, sys
from pathlib import Path
import numpy as np, pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parent))
import maker as Q
from look import at
o = Path(sys.argv[1]); B = dict(anchor="low", k=.04, agree=.01)
C = {"base (4c, both venues, agree 1c)": B, "k 3.5c": B | dict(k=.035), "k 4.5c": B | dict(k=.045), "k 5c": B | dict(k=.05), "delay 0.05s": B | dict(lat=.05), "delay 0.5s": B | dict(lat=.5), "delay 1s": B | dict(lat=1.0), "delay 2s": B | dict(lat=2.0), "delay 5s": B | dict(lat=5.0), "prices 60s old": B | dict(lat=60.0),
     "only trades past us": B | dict(through=1), "net 10": B | dict(net=10.0), "net 40": B | dict(net=40.0), "25 a quote, 50 net": B | dict(size=25.0, net=50.0), "no lean": B | dict(skew=0.0), "lean 2c": B | dict(skew=.02), "band 0": B | dict(band=0.0), "band 2c": B | dict(band=.02), "agree 0.5c": B | dict(agree=.005), "agree 2c": B | dict(agree=.02), "calm 5s": B | dict(calm=5), "imb 1c": B | dict(imb=.01)}
if __name__ == "__main__":
    f = Q.grid(o, "dev", C)
    for n in C:
        x = f[f.cell == n]
        print(f"{n:34}", Q.line(x, 5.7), f"  requests a match {x.groupby('ev').sent.first().mean():.0f}")
    x = f[f.cell == list(C)[0]].copy()
    print("\nby tour"); [print(f"  {k:20}", Q.line(y, 5.7)) for k, y in x.groupby("tour")]
    print("by day"); [print(f"  {k}", Q.line(y, 1)) for k, y in x.groupby(pd.to_datetime(x.start, unit="s").dt.date) if y.ev.nunique() > 5]
    x["pr"] = pd.cut(x.price, [0, .2, .35, .5, .65, .85]); print("by price"); [print(f"  {k}", Q.line(y, 5.7)) for k, y in x.groupby("pr", observed=True)]
    pl = (x.contracts * (x.payout - x.price)).groupby(x.ev).sum().sort_values()
    c = (x.contracts * x.price).sum()
    print(f"total ${pl.sum():.0f} on ${c:.0f}; best 5 matches ${pl[-5:].sum():.0f}, worst 5 ${pl[:5].sum():.0f}; without the best 10: ${pl[:-10].sum():.0f}; matches up {np.mean(pl > 0):.0%}")
    n = x.groupby(["ev", "j"]).contracts.sum().unstack(fill_value=0); print(f"paired share of contracts {2 * n.min(axis=1).sum() / n.sum().sum():.0%}")
    # exact timing on the sampled tapes: Kalshi's real last trade around each fill
    rows = []
    for ev, y in x.groupby("ev"):
        s = [p for p in (o / "tape").glob(f"*{ev}.0.parquet")]
        if not s: continue
        a, b = pd.read_parquet(s[0]), pd.read_parquet(str(s[0]).replace(".0.parquet", ".1.parquet"))
        t = pd.concat([a[["ts", "p"]], b.assign(p=1 - b.p)[["ts", "p"]]]).sort_values("ts", kind="stable")
        for h in (-5, -1, -.25, 0, .25, 1, 5, 60):
            v = at(t.ts.to_numpy(), t.p.to_numpy(), y.ts.to_numpy() + h); v = np.where(y.j == 0, v, 1 - v)
            rows += [(ev, h, n_, 100 * (q - pr)) for q, pr, n_ in zip(v, y.price, y.contracts)]
    r = pd.DataFrame(rows, columns=["ev", "h", "n", "d"]).dropna()
    print(f"\nKalshi's last actual trade minus our price, {r.ev.nunique()} sampled matches: " + "  ".join(f"{h}s {np.average(z.d, weights=z.n):+.2f}c" for h, z in r.groupby("h")))
