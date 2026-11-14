"""Event study: when Polymarket jumps 5c+ within 15s, how fast do Kalshi prints catch up?"""
import sys
import numpy as np
import pandas as pd
pd.set_option("display.width", 250)
S = sys.argv[1]
L = pd.read_parquet(f"{S}/links.parquet"); L = L[L.agree]
k = pd.read_parquet(f"{S}/kalshi_trades.parquet")
side = pd.concat([L[["condition_id", "ticker0"]].rename(columns={"ticker0": "ticker"}).assign(i=0),
                  L[["condition_id", "ticker1"]].rename(columns={"ticker1": "ticker"}).assign(i=1)])
k = k.merge(side, on="ticker")
k["k0"] = np.where(k.i == 0, k.yes_price, 1 - k.yes_price)   # Kalshi print as team-0 probability
k = k.sort_values("ts")[["condition_id", "ts", "k0"]]

p = pd.read_parquet(f"{S}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker"])
p = p[p.taker & p.condition_id.isin(L.condition_id)]
p["p0"] = np.where(p.outcome_index == 0, p.price, 1 - p.price)
p = p.sort_values("ts")
med = (p.set_index(pd.to_datetime(p.ts, unit="s")).groupby("condition_id").p0.rolling("10s").median().reset_index())
med["ts"] = (med["ts"] - pd.Timestamp(0)) / pd.Timedelta(seconds=1)
med = med.sort_values("ts")

events = []
for cid, g in med.groupby("condition_id"):
    ts, v = g.ts.to_numpy(), g.p0.to_numpy()
    j = np.searchsorted(ts, ts - 15)                      # value ~15s earlier
    d = v - v[np.clip(j, 0, len(v) - 1)]
    last = -1e18
    for idx in np.flatnonzero(np.abs(d) >= 0.05):
        if ts[idx] - last >= 120 and 0.1 < v[idx] < 0.9:
            events.append((cid, ts[idx], v[j[idx]], v[idx])); last = ts[idx]
ev = pd.DataFrame(events, columns=["condition_id", "t", "p_pre", "p_post"])
ev["move"] = ev.p_post - ev.p_pre
print(f"{len(ev):,} Polymarket jumps of 5c+ in 15s on {ev.condition_id.nunique():,} linked matches")

def kal_at(h, direction):
    q = ev.assign(key=ev.t + h).sort_values("key")
    m = pd.merge_asof(q, k.rename(columns={"ts": "kts"}), left_on="key", right_on="kts", by="condition_id",
                      direction=direction, tolerance=120.0)
    return m.set_index(["condition_id", "t"]).k0

base = kal_at(-20, "backward")
out = {}
for h in (0, 5, 10, 20, 30, 60, 120, 300):
    kv = kal_at(h, "forward")
    e = ev.set_index(["condition_id", "t"])
    frac = ((kv - base) / e.move).replace([np.inf, -np.inf], np.nan)
    stale = (np.sign(e.move) * (e.p_post - kv)) # how far Kalshi still trails Polymarket's post-jump price
    out[f"+{h}s"] = {"n": int(kv.notna().sum()), "median_adjusted": frac.median(),
                     "median_gap_c": stale.median() * 100, "share_gap>3c": (stale > 0.03).mean()}
print(pd.DataFrame(out).round(3).to_string())
