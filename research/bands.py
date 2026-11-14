import sys, pandas as pd, numpy as np
S, tag = sys.argv[1], sys.argv[2]
k = pd.read_parquet(f"{S}/lag_prints.parquet")
k["count"] = k["count"].clip(upper=100)            # we'd only get part of a big print
k["usd"] = k["count"] * k.cost; k["pnl"] = k.usd * k.ret
k["band"] = pd.cut(k.edge, [-1, 0, .02, .04, .06, .10, .20, 10])
rows = []
for (ph, b), d in k.groupby(["phase", "band"], observed=True):
    g = d.groupby("condition_id").agg(pnl=("pnl", "sum"), usd=("usd", "sum"), s=("start_ts", "first")).sort_values("s")
    h = len(g) // 2
    rows.append({"phase": ph, "edge band": str(b), "prints": len(d), "matches": len(g), "usd_k": g.usd.sum() / 1e3,
                 "ROI": g.pnl.sum() / g.usd.sum(), "t": g.pnl.mean() / (g.pnl.std() / np.sqrt(len(g))),
                 "1st half": g.pnl[:h].sum() / g.usd[:h].sum(), "2nd half": g.pnl[h:].sum() / g.usd[h:].sum()})
print(f"## {tag}"); print(pd.DataFrame(rows).round(3).to_string(index=False))
