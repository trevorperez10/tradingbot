"""How the consistent tennis winners trade (descriptive; selection rule in tennis_wallets.py).   python ... OUT"""
import sys
from pathlib import Path
import numpy as np, pandas as pd
from tennis_wallets import prepare, pooled
O = Path(sys.argv[1]); pd.set_option("display.width", 260, "display.max_columns", 60, "display.max_rows", 200)
m, f, wm = prepare(O)
nm = pd.read_parquet(O / "wallets.parquet")
act = pd.read_parquet(O / "active.parquet")
core = act[act.sel & (act["style"] != "sniper")].index
win = m.winner.to_numpy()
f["p0"] = np.where(f.oi == 0, f.p, 1 - f.p).astype("float64")
f["d0"] = np.where(f.buy == (f.oi == 0), 1, -1)                      # +1 = gains if outcome 0 wins
f["cp"] = np.where(f.d0 == 1, f.p0, 1 - f.p0)                        # price of the side they end up backing
f["start"] = m.start_ts.to_numpy()[f.mid]
tape = f[f.taker][["mid", "ts", "p0"]]
end = tape[tape.p0.between(.03, .97)].groupby("mid").ts.max()        # last undecided print
f["to_end"] = f.mid.map(end) - f.ts
T = tape.sort_values("ts").rename(columns={"ts": "t2", "p0": "x"})
def mark(g, h):
    k = g[["mid", "ts", "p0", "d0"]].assign(k=g.ts + h).sort_values("k")
    r = pd.merge_asof(k, T, left_on="k", right_on="t2", by="mid", direction="backward", allow_exact_matches=h > 0)
    return ((r.x - r.p0) * r.d0).set_axis(k.index)                    # cents in their favour
def prof(ws, lab):
    g = f[f.w.isin(ws)].copy()
    v = g.q * g.cp                                                    # dollars at risk on the side backed
    wavg = lambda x: np.average(np.asarray(x, float), weights=v)
    mk = {h: mark(g, h) for h in (-1800, -300, -60, -10, 5, 30, 60, 300, 1800)}
    out = {"fills": len(g), "matches": g.mid.nunique(), "$/fill p50": g.usd.median(), "p90": g.usd.quantile(.9), "taker": wavg(g.taker),
           "SELL rows": wavg(~g.buy), "presched": wavg(g.ts < g.start), ">6h pre": wavg(g.ts < g.start - 21600),
           "last3h": wavg(g.to_end < 3 * 3600), "last30m": wavg(g.to_end < 1800), "avg px": wavg(g.cp), "ATP": wavg(m.game.to_numpy()[g.mid] == "atp")}
    c = g.assign(dq=g.d0 * g.q).groupby(["w", "mid"]).agg(net=("dq", "sum"), gross=("q", "sum"))
    out["held to result"] = c.net.abs().sum() / c.gross.sum()
    for h, x in mk.items():
        out[f"{h:+d}s"] = 100 * np.average(x.dropna(), weights=g.q[x.dropna().index])
    out["result c"] = 100 * (g.q * ((g.d0 == 1) == (win[g.mid] == 0)) - g.q * g.cp).sum() / g.q.sum()
    print(f"\n### {lab}\n  " + "  ".join(f"{k} {x:,.2f}" for k, x in out.items()))
    b = pd.cut(g.cp, [0, .05, .2, .35, .5, .65, .8, .95, 1])
    print("  by price: " + " | ".join(f"{i.left:.2f}-{i.right:.2f}: {x.usd.sum() / g.usd.sum():.0%} roi {x.pnl.sum() / (x.q * x.cp).sum():+.1%}" for i, x in g.groupby(b, observed=True) if len(x) > 5))
    for lab2, msk in (("pre (>15m before sched.)", g.ts < g.start - 900), ("after sched., >3h to end", (g.ts >= g.start) & (g.to_end > 10800)),
                      ("after sched., 30m-3h to end", (g.ts >= g.start) & g.to_end.between(1800, 10800)), ("last 30m", (g.ts >= g.start) & (g.to_end < 1800))):
        x = g[msk]
        if len(x) > 20: print(f"    {lab2:28s} {len(x):6d} fills, ${(x.q * x.cp).sum():>12,.0f} at risk, pnl ${x.pnl.sum():>9,.0f} ({x.pnl.sum() / (x.q * x.cp).sum():+.1%})")
    hr = pd.to_datetime(g.ts, unit="s").dt.hour.value_counts(normalize=True)
    print(f"    hours of day active (>1% fills) {(hr > .01).sum()}; fills a match p50 {g.groupby(['w', 'mid']).size().median():.0f}")
# same operator? overlap of (match, side, minute)
keys = {w: set(zip(x.mid, x.d0, x.ts // 60)) for w, x in f[f.w.isin(core)].groupby("w")}
print("share of wallet A's (match, side, minute) also in B")
J = pd.DataFrame({a: {b: len(keys[a] & keys[b]) / len(keys[a]) for b in keys} for a in keys}).round(2)
print(J.to_string())
cl = [w for w in core if sum(J[w][b] > .15 and J[b][w] > .15 for b in core if b != w) >= 2]   # overlap both ways
print("cluster:", cl, nm.name[cl].tolist())
single = [w for w in core if w not in cl]
ALL, cut = f, int(len(m) * .6)
f = ALL[ALL.mid >= cut]
print("\n======== CHECK matches only ========")
for w in single:
    if (f.w == w).sum() > 50:
        prof([w], f"{w} {nm.name[w][:20]} [{act['style'][w]}] SELECT ${act.pnl[w]:,.0f} CHECK ${act.c_pnl[w]:,.0f}")
prof(act[(act["style"] == "taker") & ~act.sel].index, "BENCHMARK: other active takers")
prof(act[(act["style"] == "maker") & ~act.sel].index, "BENCHMARK: other active makers")
f = ALL[ALL.mid < cut]
print("\n======== SELECT matches (no meaningful CHECK sample) ========")
prof(cl, "CLUSTER of linked wallets"); prof([21487], "blinki")
f = ALL
# How much of a fast taker's gain is left for someone copying h seconds later, at the next taker print on the same side?
print("\nCopy delay (CHECK): gain to the result per share, cents, if filled at the next print backing the same side, h seconds later (before fees)")
pr = ALL[ALL.taker][["mid", "ts", "d0", "cp"]].sort_values("ts").rename(columns={"ts": "t2", "cp": "y"})
ALL["won"] = ((ALL.d0 == 1) == (win[ALL.mid] == 0)).astype(float)
for lab, ws in (("thestingsnake", [23]), ("SchruteBucks", [280]), ("ojg", [85]), ("dmoralez (takes)", [2336]), ("AshHaykArs", [2063])):
    g = ALL[ALL.w.isin(ws) & ALL.taker & (ALL.mid >= cut)]
    o = [f"own {100 * np.average(g.won - g.cp, weights=g.q):+.2f}"]
    for h in (2, 5, 10, 30, 60):
        k = g[["mid", "ts", "d0", "q", "won"]].assign(k=g.ts + h).sort_values("k")
        r = pd.merge_asof(k, pr, left_on="k", right_on="t2", by=["mid", "d0"], direction="forward", tolerance=300).dropna(subset="y")
        x = pd.DataFrame({"mid": r.mid, "v": r.q * (r.won - r.y), "q": r.q}).groupby("mid").sum()
        mean = x.v.sum() / x.q.sum(); se = np.sqrt(((x.v - mean * x.q) ** 2).sum()) / x.q.sum()
        o.append(f"{h}s {100 * mean:+.2f}±{100 * se:.2f}")
    print(f"  {lab:18s}", "  ".join(o))
# The slow pre-match winner: closing-line value, and the same bets by everybody
pre = ALL[ALL.ts < ALL.start - 900]
close = ALL[ALL.taker & (ALL.ts < ALL.start)].groupby("mid").p0.last()
def clv(g, lab):
    c = np.where(g.d0 == 1, g.mid.map(close), 1 - g.mid.map(close)) - g.cp
    x = pd.DataFrame({"mid": g.mid, "v": g.q * (g.won - g.cp), "c": g.q * c, "u": g.q * g.cp}).groupby("mid").sum()
    r = x.v.sum() / x.u.sum(); se = np.sqrt(((x.v - r * x.u) ** 2).sum()) / x.u.sum()
    k = x.c.sum() / x.u.sum(); ke = np.sqrt(((x.c - k * x.u) ** 2).sum()) / x.u.sum()
    print(f"  {lab:46s} {len(x):5d} matches  held {r:+.1%} ± {se:.1%}   closing-line gain {k:+.2%} ± {ke:.2%}")
print("\nPre-match")
b = pre[pre.w == 140]
clv(b, "bahn-cuon-baby"); clv(b[b.mid < cut], "  SELECT"); clv(b[b.mid >= cut], "  CHECK")
tk = pre[pre.taker & pre.buy]
for lo, hi in ((.5, .65), (.65, .8), (.8, .95)):
    clv(tk[tk.cp.between(lo, hi)], f"all taker buys {lo}-{hi}"); clv(tk[tk.cp.between(lo, hi) & (tk.ts < tk.start - 21600)], "    6h+ before")
