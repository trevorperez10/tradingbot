import sys, numpy as np, pandas as pd
S = sys.argv[1]
wm = pd.read_parquet(f"{S}/wallet_match.parquet")
t = pd.read_parquet(f"{S}/fills2.parquet")
half = np.median(wm.groupby("condition_id").start_ts.first())
wm["late"] = wm.start_ts >= half
def st(g):
    r = g.pnl
    return pd.Series({"matches": len(g), "pnl": r.sum(), "vol": g.vol.sum(), "fills": g.fills.sum(),
                      "t": r.mean() / (r.std(ddof=1) / np.sqrt(len(g))) if len(g) > 2 and r.std() > 0 else np.nan,
                      "win_m": (r > 0).mean(), "top_share": r.clip(lower=0).max() / max(r.clip(lower=0).sum(), 1e-9),
                      "pnl_early": r[~g.late].sum(), "pnl_late": r[g.late].sum(),
                      "m_early": (~g.late).sum(), "m_late": g.late.sum()})
w = wm.groupby("wallet").apply(st, include_groups=False)
w["roi"] = w.pnl / w.vol
# behaviour features (dollar-weighted)
t["n"] = t["notional"]
f = t.assign(mk=t.n * ~t.taker, ip=t.n * t.inplay, sell=t.n * (t.side == "SELL"), sn=t.n * t.sniper,
             pb=t.n * t.price * (t.side == "BUY"), bn=t.n * (t.side == "BUY"),
             pre60=t.n * ((t.mins_to_start > 0) & (t.mins_to_start <= 60)),
             early=t.n * (t.mins_to_start > 360)).groupby("wallet", observed=True)[
    ["n", "mk", "ip", "sell", "sn", "pb", "bn", "pre60", "early"]].sum()
feat = pd.DataFrame({"maker": f.mk / f.n, "inplay": f.ip / f.n, "sell": f.sell / f.n, "snipe": f.sn / f.n,
                     "avg_buy_px": f.pb / f.bn, "last_hour": f.pre60 / f.n, "6h_plus": f.early / f.n})
games = wm.pivot_table(index="wallet", columns="game", values="vol", aggfunc="sum", fill_value=0)
feat["main_game"] = games.idxmax(axis=1); feat["main_game_share"] = games.max(axis=1) / games.sum(axis=1)
names = t.groupby("wallet", observed=True)["wallet"].size()
w = w.join(feat)
w.to_parquet(f"{S}/wallets.parquet")
