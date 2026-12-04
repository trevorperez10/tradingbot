import sys, numpy as np, pandas as pd
pd.set_option("display.width", 250)
S = sys.argv[1]
w = pd.read_parquet(f"{S}/wallets30.parquet")
t = pd.read_parquet(f"{S}/fills2.parquet", columns=["wallet", "condition_id", "outcome_index", "side", "price", "size", "ts", "taker", "inplay", "notional"])
t["p0"] = np.where(t.outcome_index == 0, t.price, 1 - t.price)
tape = t[t.taker][["condition_id", "ts", "p0"]].sort_values("ts")
groups = {
    "top in-play takers": w[(w.t > 2) & (w.matches >= 100) & (w.inplay > .7) & (w.maker < .3)].index,
    "top in-play makers": w[(w.t > 2) & (w.matches >= 100) & (w.inplay > .7) & (w.maker >= .5)].index,
    "snipers": w[(w.arch == "resolution sniper") & (w.t > 2)].index,
    "all in-play takers": w[(w.arch == "in-play taker")].index,
}
for name, ws in groups.items():
    f = t[t.wallet.isin(ws) & t.inplay].copy()
    d = np.where((f.side == "BUY") == (f.outcome_index == 0), 1, -1)   # +1 = long outcome 0
    f["d"] = d
    f = f.sort_values("ts")
    res = {"wallets": len(ws), "fills": len(f), "taker_share": np.average(f.taker, weights=f.notional)}
    for h in (-60, -10, 5, 15, 30, 60, 300):
        key = f.assign(k=f.ts + h).sort_values("k")
        if h < 0:
            m = pd.merge_asof(key, tape.rename(columns={"ts": "k2", "p0": "px"}), left_on="k", right_on="k2", by="condition_id", direction="backward")
        else:
            m = pd.merge_asof(key, tape.rename(columns={"ts": "k2", "p0": "px"}), left_on="k", right_on="k2", by="condition_id", direction="forward", tolerance=900)
        mv = (m.px - m.p0) * m.d
        res[f"{h:+d}s"] = np.average(mv.fillna(0), weights=m.notional) * 100   # cents, in the trader's favour
    print(name, {k: (round(v, 2) if isinstance(v, float) else v) for k, v in res.items()})
