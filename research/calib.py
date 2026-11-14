"""Unconditional calibration: price at fixed times vs result. Each snapshot = 'buy the side priced at q'."""
import sys, numpy as np, pandas as pd
pd.set_option("display.width", 250)
S = sys.argv[1]
t = pd.read_parquet(f"{S}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker", "start_ts", "winner", "game"])
t = t[t.taker]
t["p0"] = np.where(t.outcome_index == 0, t.price, 1 - t.price)
t = t.sort_values("ts")
m = t.groupby("condition_id").agg(start_ts=("start_ts", "first"), winner=("winner", "first"), game=("game", "first"),
                                  last_ts=("ts", "max")).reset_index()
snaps = []
# pre-match close: last print in the 10 min before start; in-play: every 5 min from start + 5 until 1 min before last print
for _, r in m.iterrows():
    snaps.append((r.condition_id, r.start_ts - 1, "close", 0))
    k = 1
    for s in range(int(r.start_ts) + 300, int(r.last_ts) - 60, 300):
        snaps.append((r.condition_id, s, "in-play", k)); k += 1
sn = pd.DataFrame(snaps, columns=["condition_id", "snap_ts", "phase", "k"]).sort_values("snap_ts")
tape = t[["condition_id", "ts", "p0"]].rename(columns={"ts": "obs_ts"})
sn = pd.merge_asof(sn, tape, left_on="snap_ts", right_on="obs_ts", by="condition_id", direction="backward")
sn = sn.merge(m[["condition_id", "winner", "game", "start_ts"]], on="condition_id")
sn = sn[sn.p0.notna() & (sn.snap_ts - sn.obs_ts <= np.where(sn.phase == "close", 1800, 300))]  # fresh price only
# stack both sides: buy outcome 0 at p0, buy outcome 1 at 1-p0
a = sn.assign(q=sn.p0, w=(sn.winner == 0).astype(int))
b = sn.assign(q=1 - sn.p0, w=(sn.winner == 1).astype(int))
x = pd.concat([a, b])
x = x[(x.q >= 0.03) & (x.q <= 0.97)]
x["bucket"] = pd.cut(x.q, [0, .1, .2, .3, .4, .5, .6, .7, .8, .9, .97])
x["late"] = x.start_ts >= x.start_ts.median()
def tab(d):
    n = d.groupby("condition_id").ngroups
    # return of buying at q + 1c, Kalshi taker fee; one row per snapshot
    c = (d.q + 0.01).clip(upper=0.99); cost = c + 0.07 * c * (1 - c)
    r = d.w / cost - 1
    # cluster by match for t
    pm = r.groupby(d.condition_id).mean()
    return pd.Series({"snaps": len(d), "matches": n, "avg_q": d.q.mean(), "win": d.w.mean(),
                      "gross_ret": (d.w / d.q - 1).mean(), "net_ret": r.mean(),
                      "t_net": pm.mean() / (pm.std() / np.sqrt(len(pm))),
                      "net_early": r[~d.late].mean(), "net_late": r[d.late].mean()})
for ph in ("close", "in-play"):
    print(f"\n## {ph}")
    print(x[x.phase == ph].groupby("bucket", observed=True).apply(tab, include_groups=False).round(3).to_string())
x.drop(columns="bucket").to_parquet(f"{S}/snaps.parquet")
