"""Every table in the audit report, from build.py's and stress.py's files. Descriptive except the fill ladder (rule in sim.py).

    arch -x86_64 .venv/bin/python research/hedge_audit/report.py AUDIT_DIR"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

D = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
LINES: list[str] = []


def say(s=""):
    print(s)
    LINES.append(str(s))


def rd(k):
    return pd.read_parquet(D / f"{k}.parquet")


def cl(p, w, g):
    """Pooled p / w with errors clustered by g."""
    p, w, g = np.asarray(p, float), np.asarray(w, float), np.asarray(g)
    ok = ~np.isnan(p) & ~np.isnan(w)
    p, w, g = p[ok], w[ok], g[ok]
    if not len(p) or w.sum() == 0:
        return dict(r=np.nan, se=np.nan, t=np.nan, m=0)
    r = p.sum() / w.sum()
    e = pd.Series(p - r * w).groupby(g).sum()
    se = np.sqrt((e ** 2).sum()) / w.sum() if len(e) > 1 else np.nan
    return dict(r=r, se=se, t=r / se if se else np.nan, m=len(e))


def pc(z):
    return f"{z['r']:+7.2%} +/- {z['se']:5.2%} (t {z['t']:+5.2f}, {z['m']:3} m)"


def c_(z):
    return f"{100 * z['r']:+6.2f}c +/- {100 * z['se']:4.2f} (t {z['t']:+6.2f})"


def wq(v, w, q):
    v, w = np.asarray(v, float), np.asarray(w, float)
    i = np.argsort(v)
    return np.interp(q, (w[i].cumsum() - w[i] / 2) / w.sum(), v[i])


def cut(x, edges, labels):
    return pd.cut(x, [-np.inf, *edges, np.inf], labels=labels, right=False)


def attribution(L):
    say("\n== 5. WHERE THE MONEY COMES FROM (dollars; FIFO lots; 1 - p0 - p1 on a pair, payout - p0 on the rest)")
    for part, x in [("pooled", L), *L.groupby("part")]:
        p, u = x[x["paired"]], x[~x["paired"]]
        op, cp = (p["q"] * (p["m0"] - p["p0"])).sum(), (p["q"] * ((1 - p["m1"]) - p["p1"])).sum()
        dr = (p["q"] * (p["m1"] - p["m0"])).sum()
        ou, du = (u["q"] * (u["m0"] - u["p0"])).sum(), (u["q"] * (u["payout"] - u["m0"])).sum()
        cost = (p["q"] * (p["p0"] + p["p1"])).sum() + (u["q"] * u["p0"]).sum()
        say(f"  {part:7} total ${x['pnl'].sum():+7.0f} on ${cost:,.0f} bought ({x['pnl'].sum() / cost:+.2%}) | pairs ${p['pnl'].sum():+.0f} = discount when opened ${op:+.0f} + price moves until paired ${dr:+.0f} + discount when closed ${cp:+.0f}"
            f" | unpaired ${u['pnl'].sum():+.0f} = discount ${ou:+.0f} + move to the result ${du:+.0f}")
    p, u = L[L["paired"]], L[~L["paired"]]
    say(f"  pairs: {p['q'].sum():,.0f} pairs, profit a pair {c_(cl(p['pnl'], p['q'], p['cid']))}; {p.loc[p['pnl'] > 0, 'q'].sum() / p['q'].sum():.0%} of pairs cost under $1; return {pc(cl(p['pnl'], p['q'] * (p['p0'] + p['p1']), p['cid']))}")
    say(f"  unpaired: {u['q'].sum():,.0f} contracts, a contract {c_(cl(u['pnl'], u['q'], u['cid']))}; return {pc(cl(u['pnl'], u['q'] * u['p0'], u['cid']))}")
    d = lambda col, w=L["q"]: c_(cl(w * col, w, L["cid"]))
    say(f"  every opening contract: discount to global's mid when it filled {d(L['m0'] - L['p0'])}; price move while open {d(L['m1'] - L['m0'])}")


def inventory(L):
    say("\n== 1. INVENTORY LIFE (a lot = contracts opened by one fill, first in first out)")
    q, dur = L["q"], L["t1"] - L["t0"]
    pr = L["paired"]
    say(f"  {q.sum():,.0f} contracts opened; {q[pr].sum() / q.sum():.1%} later paired, {q[~pr].sum() / q.sum():.1%} held to the result")
    say("  still unpaired after: " + ", ".join(f"{n} {q[(dur > s) | ~pr].sum() / q.sum():.0%}" for n, s in (("10s", 10), ("1 min", 60), ("5 min", 300), ("15 min", 900), ("30 min", 1800), ("1 h", 3600), ("2 h", 7200))))
    say("  time to pair (paired contracts): " + ", ".join(f"{int(z * 100)}% {wq(dur[pr], q[pr], z) / 60:.1f} min" for z in (.1, .25, .5, .75, .9, .99)))
    say("  worst mark against us before pairing or the result (global mid - price paid, contracts): " + ", ".join(f"{int(z * 100)}% {100 * wq(L['worst'], q, z):+.1f}c" for z in (.01, .05, .1, .25, .5)))
    for h in (60, 300, 900, 1800, 3600):
        x = L[L[f"v{h}"].notna()]
        say(f"  mark {h // 60:3} min after opening, contracts still open ({x['q'].sum() / q.sum():4.0%}): {c_(cl(x['q'] * x[f'v{h}'], x['q'], x['cid']))}")
    say("  time open -> result of the lot (selection by how it went: not a rule anyone could follow)")
    for k, x in L.groupby(cut(dur.where(pr, np.inf), [60, 300, 1800, 1e9], ["paired < 1 min", "1-5 min", "5-30 min", "30+ min", "never"]), observed=True):
        say(f"    {k:15} {x['q'].sum() / q.sum():4.0%} of contracts  a contract {c_(cl(x['pnl'], x['q'], x['cid']))}  ${x['pnl'].sum():+.0f}")
    say("  if every lot had simply been held to the result, never paired:")
    say(f"    opening lots {pc(cl(q * (L['payout'] - L['p0']), q * L['p0'], L['cid']))}")
    F = rd("fills")
    f = F.merge(L.groupby(["cid", "team", "t0"], as_index=False)["q"].sum().rename(columns={"t0": "ts", "q": "opened"}), on=["cid", "team", "ts"], how="left").fillna({"opened": 0})
    z = f["contracts"] - f["opened"]
    say(f"    closing contracts, held alone {pc(cl(z * (f['payout'] - f['price']), z * f['price'], f['cid']))}")
    say("  value of each fill on its own, with no hindsight (global's mid later, or the result, minus the price paid):")
    for n, w in (("opening", f["opened"]), ("closing", z.clip(lower=0))):
        d0 = f["mid"] - f["price"]
        say(f"    {n} fills: at the fill {c_(cl(w * d0, w, f['cid']))}, 60s {c_(cl(w * (d0 + f['d60']), w, f['cid']))}, 5 min {c_(cl(w * (d0 + f['d300']), w, f['cid']))}, 30 min {c_(cl(w * (d0 + f['d1800']), w, f['cid']))}, result {c_(cl(w * (d0 + f['dend']), w, f['cid']))}")
    cap = pd.concat([pd.DataFrame(dict(t=L["t0"], d=q * L["p0"])), pd.DataFrame(dict(t=L["t1"], d=-q * L["p0"]))]).sort_values("t")
    lv, dt = cap["d"].cumsum().to_numpy(), np.diff(cap["t"], append=cap["t"].iloc[-1])
    dt = np.minimum(dt, 6 * 3600)                                                 # the gap between the two samples
    M = rd("match")
    days = M.groupby("part")["start_ts"].agg(lambda s: (s.max() - s.min()) / 86400).sum()
    say(f"  capital in open inventory: average ${np.average(lv, weights=dt):.0f}, 95% of the time under ${wq(lv, dt, .95):.0f}, most ${lv.max():.0f}; a dollar stays in a median {wq(dur, q * L['p0'], .5) / 60:.0f} min, 90% under {wq(dur, q * L['p0'], .9) / 3600:.1f} h; ${L['pnl'].sum() / days:.0f} a day")
    say("\n  BREAKDOWNS: share of opened contracts never paired | median min to pair | return of all lots | return of the unpaired ones")
    x = L.merge(F.drop_duplicates(["cid", "team", "ts"])[["cid", "team", "ts", "vol5m", "us_bid", "us_ask", "gask", "gbid", "league", "d60", "range5m"]].rename(columns={"ts": "t0"}), on=["cid", "team", "t0"], suffixes=("", "_f"))
    mv = x["d60"]
    groups = {"global's move for our team in the 60s after": cut(mv, [-.05, -.02, -.005, .005, .02, .05], ["fell 5c+", "fell 2-5c", "fell 0.5-2c", "flat", "rose 0.5-2c", "rose 2-5c", "rose 5c+"]),
              "time since the listed start": cut((x["t0"] - x["start_ts"]) / 60, [0, 30, 60, 120, 180], ["before it", "0-30 min", "30-60 min", "1-2 h", "2-3 h", "3 h+"]),
              "contracts traded on US in the 5 min before": cut(x["vol5m"], [10, 100, 1000], ["< 10", "10-100", "100-1,000", "1,000+"]),
              "US spread": cut(x["us_ask"] - x["us_bid"], [.0151, .0251, .0401, .0601], ["1c", "2c", "3-4c", "5-6c", "7c+"]), "global spread": cut(x["gask"] - x["gbid"], [.0151, .0251, .0401], ["1c", "2c", "3-4c", "over 4c"]),
              "price paid": cut(x["p0"], [.3, .5, .7], ["< 30c", "30-50c", "50-70c", "70c+"]), "game": x["game"], "tournament (10 biggest)": x["league"].where(x["league"].isin(x.groupby("league")["q"].sum().nlargest(10).index), "all others")}
    for name, by in groups.items():
        say(f"  {name}")
        for k, y in x.groupby(by, observed=True):
            u, p = y[~y["paired"]], y[y["paired"]]
            cost = y["q"] * (y["p0"] + y["p1"].fillna(0))
            say(f"    {str(k)[:26]:26} {y['q'].sum():7,.0f}  never {u['q'].sum() / y['q'].sum():4.0%}  {wq(p['t1'] - p['t0'], p['q'], .5) / 60 if len(p) else np.nan:5.1f} min  {pc(cl(y['pnl'], cost, y['cid']))}  unpaired {pc(cl(u['pnl'], u['q'] * u['p0'], u['cid'])) if len(u) > 1 else '-'}")


def adverse(F, I, M):
    say("\n== 2. ADVERSE SELECTION: change in global's price for the team we bought, after the fill (cents a contract)")
    say(f"  {'':34}{'already in the 5s before':28}" + "".join(f"{h:>22}" for h in ("1s", "5s", "30s", "1 min", "5 min", "30 min", "result")))
    big = F["contracts"]
    rows = [("our fills, mid", F, big, "d"), ("our fills, executable bid", F, big, "x"), ("our fills by the clock (each = 1)", F, pd.Series(1.0, F.index), "d")]
    rows += [(f"{k}, mid", x, x["contracts"], "d") for k, x in I.groupby("kind")]
    near = M[(M["mid"] - M["price"]).between(.02, .05) & M["mid"].between(.15, .85) & (M["gask"] - M["gbid"] <= .0401)]
    band = M[M["mid"].between(.15, .85) & (M["gask"] - M["gbid"] <= .0401)]
    rows += [("every real resting order filled", band, band["contracts"], "d"), ("real ones 2-5c under global", near, near["contracts"], "d"), ("  the same, each capped at 10", near, near["contracts"].clip(upper=10), "d")]
    for name, x, w, k in rows:
        cols = ["before5"] + [f"{k}{h}" for h in (1, 5, 30, 60, 300, 1800)] + ["dend"]
        z = [cl(w * x[c], w, x["cid"]) for c in cols]
        say(f"  {name:34}{100 * z[0]['r']:+6.2f}c{'':20}" + "".join(f"{100 * y['r']:+9.2f} +/- {100 * y['se']:4.2f}  " for y in z[1:]))
    say("  value left = discount at the fill + the move after it (cents a contract), our fills")
    d0 = F["mid"] - F["price"]
    for n, col in [("at the fill", 0), *[(f"{h}s", F[f"d{h}"]) for h in (1, 5, 30, 60, 300, 1800)], ("result", F["dend"])]:
        say(f"    {n:12} {c_(cl(big * (d0 + col), big, F['cid']))}")
    for n, x in (("real resting orders 2-5c under", near), ("all real resting orders", band)):
        w = x["contracts"]
        say(f"    {n}: at the fill {c_(cl(w * (x['mid'] - x['price']), w, x['cid']))}, 60s {c_(cl(w * (x['mid'] - x['price'] + x['d60']), w, x['cid']))}, 30 min {c_(cl(w * (x['mid'] - x['price'] + x['d1800']), w, x['cid']))}, result {c_(cl(w * (x['payout'] - x['price']), w, x['cid']))}")
    say(f"  share of filled contracts where global's mid fell 1c+ within 5s: ours {big[F['d5'] <= -.0099].sum() / big.sum():.1%}; random moments {(I.loc[I['kind'] == 'random moment', 'd5'] <= -.0099).mean():.1%}; rose 1c+: ours {big[F['d5'] >= .0099].sum() / big.sum():.1%}, random {(I.loc[I['kind'] == 'random moment', 'd5'] >= .0099).mean():.1%}")
    say("  by how global had moved in the 5s before the fill:")
    for k, x in F.groupby(cut(F["before5"], [-.015, -.005, .005, .015], ["fell 1.5c+", "fell 0.5-1.5c", "flat", "rose 0.5-1.5c", "rose 1.5c+"]), observed=True):
        w = x["contracts"]
        say(f"    {k:15} {w.sum() / big.sum():4.0%}  next 60s {c_(cl(w * x['d60'], w, x['cid']))}  held {pc(cl(w * (x['payout'] - x['price']), w * x['price'], x['cid']))}")
    bad, w = F["d5"] <= -.05, big
    say(f"  caught by a jump (global falls 5c+ within 5s of the fill): {w[bad].sum() / w.sum():.1%} of contracts, held ${(w * (F['payout'] - F['price']))[bad].sum():+.0f}; all other fills ${(w * (F['payout'] - F['price']))[~bad].sum():+.0f}; biggest single fall after a fill {100 * F['d5'].min():.0f}c")
    say("  by the age of global's last change when we were filled:")
    for k, x in F.groupby(cut(F["g_age"], [.25, 1, 5, 30, 120], ["< 0.25s", "0.25-1s", "1-5s", "5-30s", "30-120s", "2 min+"]), observed=True):
        w = x["contracts"]
        say(f"    {k:15} {w.sum() / big.sum():4.0%}  discount {100 * (w * (x['mid'] - x['price'])).sum() / w.sum():+.2f}c  next 60s {c_(cl(w * x['d60'], w, x['cid']))}  held {pc(cl(w * (x['payout'] - x['price']), w * x['price'], x['cid']))}")


def fills(F, S):
    say("\n== 3. FILL MODEL")
    w = F["contracts"]
    for name, by in (("where our quote stood when placed", F["rank"]), ("how it was filled", F["through"].map({True: "trade went past our price", False: "trade at our price, after the queue"})),
                     ("contracts ahead when placed", cut(F["ahead"], [.01, 50, 500], ["none", "1-50", "50-500", "500+"])), ("how long it had been resting", cut(F["age"], [1, 10, 60, 600], ["< 1s", "1-10s", "10-60s", "1-10 min", "10 min+"]))):
        say(f"  {name}")
        for k, x in F.groupby(by, observed=True):
            y = x["contracts"]
            say(f"    {k:36} {y.sum() / w.sum():4.0%} of contracts  held {pc(cl(y * (x['payout'] - x['price']), y * x['price'], x['cid']))}  30 min {pc(cl(y * (x['mid'] + x['d1800'] - x['price']), y * x['price'], x['cid']))}")
    say(f"  {'':40}{'pooled, held':24}{'pooled, 30 min':24}{'Dec 13-26, held':24}{'Dec 2-6, held':24}matches contracts    $  worst match")
    res = {}
    for name, x in S.groupby("cell", sort=False):
        z = [cl(y[c], y["cost"], y["cid"]) for y, c in ((x, "pnl"), (x, "m30"), (x[x["part"] == "test"], "pnl"), (x[x["part"] == "first"], "pnl"))]
        res[name] = z[0]
        say(f"  {name:40}" + "".join(f"{y['r']:+7.2%} (t {y['t']:+5.2f})      " for y in z) + f"{len(x):4} {x['contracts'].sum():9,.0f} {x['pnl'].sum():+6.0f}  {x['pnl'].min():+.0f}")
    g = {k[:2]: v for k, v in res.items() if k[0] == "F"}
    if g["F2"]["r"] <= 0 or g["F3"]["r"] <= 0:
        v = "ARTIFACT"
    elif g["F4"]["r"] <= 0 or min(g["F2"]["t"], g["F3"]["t"]) < 2:
        v = "DEPENDS ON FILLS"
    elif min(g[k]["t"] for k in ("F2", "F3", "F4")) >= 2:
        v = "ROBUST TO THE FILL MODEL"
    else:
        v = "BETWEEN: F2 and F3 hold, F4 is positive with t < 2"
    say(f"  READING (rule in sim.py): {v}")


def anchor(F, P):
    say("\n== 4. IS GLOBAL'S PRICE A FAIR ANCHOR?")
    X = rd("leadlag")
    f = lambda k: X[f"c{k}"].sum() / X[f"n{k}"].sum() / np.sqrt(X["vg"].mean() * X["vu"].mean())
    say("  correlation of 1s changes, US this many seconds after global (minus = US first): " + ", ".join(f"{k:+d}s {f(k):+.3f}" for k in range(-10, 11) if k in (-10, -5, -3, -2, -1, 0, 1, 2, 3, 5, 10)))
    J = rd("jumps")
    for k, x in J.groupby("first"):
        o = "global" if k == "US" else "US"
        one = np.ones(len(x))
        say(f"  {k} jumps 2c+ in 5s while {o} is still ({len(x):,} times, avg {100 * x['size'].mean():.1f}c): {o} follows " + ", ".join(f"{h}s {c_(cl(x[f'other{h}'], one, x['cid']))}" for h in (5, 30, 60)) + f"; {k} itself then {c_(cl(x['own60'], one, x['cid']))} in 60s")
    A = rd("accuracy")
    b = (A["U"] - A["y"]) ** 2 - (A["G"] - A["y"]) ** 2
    z = cl(b, np.ones(len(b)), A["cid"])
    say(f"  accuracy, one price a minute: Brier global {((A['G'] - A['y']) ** 2).mean():.4f}, US {((A['U'] - A['y']) ** 2).mean():.4f}, US worse by {z['r']:+.5f} +/- {z['se']:.5f}")
    big = A[(A["G"] - A["U"]).abs() >= .02]
    w = np.sign(big["G"] - big["U"])
    e = cl(w * (big["y"] - big["U"]), np.ones(len(big)), big["cid"])
    say(f"  when they differ by 2c+ ({len(big):,} minutes, avg gap {100 * (big['G'] - big['U']).abs().mean():.1f}c): the result beats US's price toward global's by {c_(e)}")
    n = P["n"].sum()
    say(f"  US buyers ({n:,.0f} contracts): paid over global's mid {P['over_mid'].sum() / n:.0%}, over global's ask {P['over_ask'].sum() / n:.0%}, over it with both venues' taker fees {P['over_all_in'].sum() / n:.0%}; on average {c_(cl(P['usd_mid'], P['n'], P['cid']))} over the mid, {c_(cl(P['usd_ask'], P['n'], P['cid']))} over the ask, {c_(cl(P['usd_all_in'], P['n'], P['cid']))} all in")
    w = F["contracts"]
    for n, d in (("mid", F["mid"]), ("executable bid (what we could sell at)", F["gbid"])):
        say(f"  our fills against global's {n}: {c_(cl(w * (d - F['price']), w, F['cid']))}; under it on {w[F['price'] < d - 1e-9].sum() / w.sum():.0%}")
    say(f"  same, global's bid 60s later: {c_(cl(w * (F['gbid'] + F['x60'] - F['price']), w, F['cid']))}; 5 min later {c_(cl(w * (F['gbid'] + F['x300'] - F['price']), w, F['cid']))}")


def robust(L, F, M):
    say("\n== 6. ROBUSTNESS (held to the result, base fills)")
    F = F.assign(pnl=F["contracts"] * (F["payout"] - F["price"]), cost=F["contracts"] * F["price"], day=(F["start_ts"] // 86400).astype(int))
    m = F.groupby("cid").agg(pnl=("pnl", "sum"), cost=("cost", "sum"), day=("day", "first"), league=("league", "first"), game=("game", "first"), part=("part", "first"), start_ts=("start_ts", "first")).reset_index().merge(M[["cid", "volume", "vol", "t0", "t1"]], on="cid")
    tot = m["pnl"].sum()
    say(f"  errors by match {pc(cl(m['pnl'], m['cost'], m['cid']))}; by day {pc(cl(m['pnl'], m['cost'], m['day']))}; by tournament {pc(cl(m['pnl'], m['cost'], m['league']))}; by tournament and day {pc(cl(m['pnl'], m['cost'], m['league'].astype(str) + m['day'].astype(str)))}")
    rng = np.random.default_rng(0)
    for name, key in (("matches", "cid"), ("whole days", "day")):
        g = m.groupby(key)[["pnl", "cost"]].sum().to_numpy()
        i = rng.integers(0, len(g), (10000, len(g)))
        r = g[i, 0].sum(1) / g[i, 1].sum(1)
        say(f"  resampling {name}: 95% interval {np.quantile(r, .025):+.2%} to {np.quantile(r, .975):+.2%}, share at or below zero {np.mean(r <= 0):.2%}")
    s = m.sort_values("pnl", ascending=False)["pnl"].to_numpy()
    say(f"  {len(m)} matches with a fill of {len(M)}; {np.mean(s > 0):.0%} made money, median ${np.median(s):+.2f}, best ${s[0]:+.0f}, worst ${s[-1]:+.0f}; total ${tot:+.0f}")
    for z in (.05, .1, .2):
        k = int(np.ceil(z * len(s)))
        say(f"    top {z:.0%} ({k} matches) made ${s[:k].sum():+.0f} = {s[:k].sum() / tot:.0%} of the total; bottom {z:.0%} ${s[-k:].sum():+.0f}; without both ${s[k:-k].sum():+.0f} ({s[k:-k].sum() / tot:.0%})")
    mm = m.set_index("cid")
    x = F.assign(volume=F["cid"].map(mm["volume"]), vol=F["cid"].map(mm["vol"]))
    q3 = lambda v: pd.qcut(v, 3, labels=["low", "middle", "high"])
    groups = {"week": pd.to_datetime(F["start_ts"], unit="s").dt.strftime("week %U"), "day": pd.to_datetime(F["start_ts"], unit="s").dt.strftime("%b %d"), "game": F["game"],
              "tournament (12 biggest)": F["league"].where(F["league"].isin(F.groupby("league")["cost"].sum().nlargest(12).index), "all others"),
              "match volume on US (thirds of matches)": F["cid"].map(q3(mm["volume"])), "global's volatility over the match (thirds)": F["cid"].map(q3(mm["vol"])), "price levels ahead of us or level when placed": cut(F["levels"], [.5, 1.5, 2.5, 3.5], ["0", "1", "2", "3", "4+"]),
              "time until US trading ended": cut(F["left"] / 60, [15, 30, 60, 120], ["< 15 min", "15-30", "30-60", "1-2 h", "2 h+"]), "global's range in the 5 min before": cut(F["range5m"], [.02, .05, .1], ["< 2c", "2-5c", "5-10c", "10c+"])}
    for name, by in groups.items():
        say(f"  {name}")
        t = [(k, cl(y["pnl"], y["cost"], y["cid"]), y) for k, y in x.groupby(by, observed=True)]
        for k, z, y in t:
            say(f"    {str(k)[:30]:30} {y['cost'].sum() / F['cost'].sum():4.0%} of dollars  {pc(z)}  ${y['pnl'].sum():+.0f}")
    big = F.sort_values("ts")
    say(f"  days up: {(m.groupby('day')['pnl'].sum() > 0).sum()} of {m['day'].nunique()}")
    G = {k: cl(y["pnl"], y["cost"], y["cid"]) for k, y in F.groupby(F["game"].eq("cs2"))}
    say(f"  cs2 against the other two games: {G[True]['r'] - G[False]['r']:+.2%} +/- {np.hypot(G[True]['se'], G[False]['se']):.2%}")
    say(f"  break-even: {100 * F['pnl'].sum() / F['contracts'].sum():.2f}c a contract")
    c = big["pnl"].cumsum()
    say(f"  deepest fall of the running total ${(c.cummax().clip(lower=0) - c).max():.0f}")
    say(f"  calibration (result - global's mid 30 min after the fill): {c_(cl(F['contracts'] * (F['payout'] - F['mid'] - F['d1800']), F['contracts'], F['cid']))}")


def main():
    L, F, I, K, M = rd("lots"), rd("fills"), rd("idle"), rd("makers"), rd("match")
    say(f"{M['cid'].nunique()} matches ({M.groupby('part')['cid'].nunique().to_dict()}), {F['contracts'].sum():,.0f} contracts filled; quotes placed {M['quotes'].sum():,}, with a fill {M['quotes_filled'].sum() / M['quotes'].sum():.1%}")
    assert abs(L["pnl"].sum() - (F["contracts"] * (F["payout"] - F["price"])).sum()) < 1, "pairs and leftovers must add up to the fills held to the result"
    attribution(L)
    inventory(L)
    adverse(F, I, K)
    fills(F, rd("stress"))
    anchor(F, rd("premium"))
    robust(L, F, M)
    (D / "report.txt").write_text("\n".join(LINES) + "\n")


if __name__ == "__main__":
    main()
