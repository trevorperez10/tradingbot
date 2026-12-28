"""Do order-book and order-flow signals predict prices on Polymarket US and Kalshi, and is anything left after costs?

    arch -x86_64 .venv/bin/python research/orderflow/study.py dev OUT      # train + validation only; test rows are dropped on load
    arch -x86_64 .venv/bin/python research/orderflow/study.py final OUT    # adds the test period (report.txt)

RULE (fixed Dec 26 2026, before any forward return in these tables was looked at.)
Data: OUT/table_us, table_kalshi (build.py; Dec 3-15 log: tennis, soccer, NBA, NHL, NFL, college football, men's and women's
college basketball, esports), OUT/table_esports (Polymarket US esports with global Polymarket as the other venue). Rows every
10s in play and every 60s in the 2h before, spread <= 10c, mid 3-97c, no feed drop within 60s. Earlier uses of the same
log: the resting-order tests mm_sim / mmk_sim (failed). Kalshi trades: a random set of events (fetch_kalshi.py).
Split by listed start, whole events: TRAIN Dec 3-7, VALIDATION Dec 8-10, TEST Dec 11-15. SECOND TEST: esports matches starting
from Dec 15 13:00 UTC (no overlap with the log above), Polymarket US, own-book model only.
All standard errors cluster by event. Signals, latency, queue and fill rules: flow.py.

Part 1, prediction. For each signal, venue and horizon (1, 5, 15, 60, 300, 900s): slope of the future change in the mid on the
signal in SD units (clipped at the train 0.5 / 99.5 percentiles), alone and after removing BASE (10s and 60s returns, price
level, spread). A signal PREDICTS on a venue if at 60s (the one primary horizon) its TEST slope has the TRAIN sign with
t >= 3.5 both alone and after BASE. (|t| 3.5 covers ~100 looks.) Also reported: the mean move in the signal's top and
bottom 5% tails (train cut-offs) against the cost of crossing (half-spread + taker fee).
Out-of-sample R2 at 60s and 300s of nested ridge models: BASE, + book, + OFI, + trades, + liquidity, + spoofing, + cross-venue.

Part 2, trading. A ridge model per venue on TRAIN predicts the 300s change, from OWN signals or ALL (plus cross-venue).
- TAKER: at a grid time, if predicted change minus half-spread minus fee > THR on a side, buy that side with a limit at the
  best price seen; it arrives 0.7s later, fills up to 10 contracts at the size then shown if the price is no worse. One
  entry a side and market per 300s. Taker fee: Polymarket US 0.0695, Kalshi 0.07, x p(1-p), no rebate.
- PASSIVE: if the predicted change toward a side > THR, join that side's best price for 30s (flow.resting: back of the queue,
  only trades shorten it, trade-through fills all, 10 contracts). One order a side and market per 30s. CANCEL variant: the
  order is dropped at the first later grid time with a prediction <= 0. Maker fee: Polymarket US 0; Kalshi 0.0175 x p(1-p)
  outside esports, 0 in esports.
- P&L per contract = value 300s after the fill (mid; settlement if over) - price - fee. No exit cost is charged: the
  position is held to the result, whose expected value is the later mid. Held-to-result P&L is reported beside it.
- Choice: per venue and style, the model x THR (0, 0.25, 0.5, 1, 2 cents) x cancel combination with the best VALIDATION t among
  those with >= 50 events and a positive return. Nothing positive = that style fails without a test.
- PASS on TEST: return on cost > 0 with t >= 3.0, both halves (by start) positive, still positive without its 5 best
  events, held-to-result t > -2, and >= $2 a day. Baselines: no trade (0) and PASSIVE on both sides with no signal.
Part 3, descriptive only: other latencies (0.25s, 2s), sport groups (each also with a model that never saw that group), depth,
price, time and volatility splits, and the SECOND TEST for the Polymarket US picks refitted without cross-venue signals.
A PASS earns a forward shadow test, nothing more.
Known limits: 5-level books on Polymarket US, best level only on Kalshi (polled each ~1s in play, 5s before); no order ids, so
cancelled and filled volume are separated only by the trade tape; one 12-day period; no Kalshi book history outside sport.
END RULE
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow as F  # noqa: E402

VAL0, TEST0, SECOND0 = 1796688000, 1796947200, 1797339600
FEE = {"us": 0.0695, "kalshi": 0.07}
THRS, RIDGE = (0.0, 0.0025, 0.005, 0.01, 0.02), 1e-3
STEPS = [("BASE", F.BASE), ("+ book", F.BOOK), ("+ OFI", F.OFI), ("+ trades", F.TRADE), ("+ liquidity", F.LIQ),
         ("+ spoofing", F.SPOOF), ("+ cross-venue", F.CROSS)]
OWN = F.BASE + F.BOOK + F.OFI + F.TRADE + F.LIQ + F.SPOOF
ALL = OWN + F.CROSS
OUT_LINES: list[str] = []


def say(s=""):
    print(s, flush=True)
    OUT_LINES.append(s)


def cl(num, den, g):
    """Pooled num / den with an event-clustered error."""
    n, d = np.bincount(g, num), np.bincount(g, den)
    k = np.bincount(g) > 0
    n, d = n[k], d[k]
    if len(n) < 2 or d.sum() <= 0:
        return dict(r=np.nan, se=np.nan, t=np.nan, ev=len(n), num=n, den=d)
    r = n.sum() / d.sum()
    se = np.sqrt(len(n) / (len(n) - 1) * ((n - r * d) ** 2).sum()) / d.sum()
    return dict(r=r, se=se, t=r / se if se else np.nan, ev=len(n), num=n, den=d)


def slope(x, y, g):
    x = x - x.mean()
    y = y - y.mean()
    s = (x * x).sum()
    if s <= 0:
        return np.nan, np.nan
    b = (x * y).sum() / s
    se = np.sqrt((np.bincount(g, x * (y - b * x)) ** 2).sum()) / s
    return b, b / se if se else np.nan


class Prep:
    """Clip and scale fitted on train."""

    def __init__(self, d, cols):
        self.cols = [c for c in cols if d[c].notna().any()]
        x = d[self.cols].to_numpy(np.float64)
        self.lo, self.hi = np.nanpercentile(x, [0.5, 99.5], axis=0)
        x = np.clip(x, self.lo, self.hi)
        self.m, self.s = np.nanmean(x, 0), np.nanstd(x, 0)
        self.s[self.s < 1e-12] = np.inf

    def __call__(self, d):
        x = (np.clip(d[self.cols].to_numpy(np.float64), self.lo, self.hi) - self.m) / self.s
        return np.nan_to_num(x, nan=0.0)


class Ridge:
    def __init__(self, d, cols, y):
        self.p = Prep(d, cols)
        x, t = self.p(d), d[y].to_numpy(np.float64)
        ok = ~np.isnan(t)
        x, t = x[ok], t[ok]
        self.b0 = t.mean()
        self.b = np.linalg.solve(x.T @ x + RIDGE * len(x) * np.eye(x.shape[1]), x.T @ (t - self.b0))

    def __call__(self, d):
        return self.p(d) @ self.b + self.b0


def load(out, kind, final):
    d = pd.read_parquet(out / f"table_{kind}.parquet")
    if not final:
        d = d[d["start_ts"] < TEST0]
    d = d.sort_values(["market", "t"], kind="stable").reset_index(drop=True)
    d["g"] = pd.factorize(d["event"])[0]
    return d


def parts(d):
    s = d["start_ts"]
    return d[s < VAL0], d[(s >= VAL0) & (s < TEST0)], d[(s >= TEST0) & (s < SECOND0)]


def predict_table(tr, ev, venue):
    P, B = Prep(tr, F.SIGNALS), Prep(tr, F.BASE)
    Xt, Xe = P(tr), P(ev)
    Bt, Be = (np.column_stack([np.ones(len(d)), B(d)]) for d in (tr, ev))
    gt, ge = tr["g"].to_numpy(), ev["g"].to_numpy()
    resid = lambda b, z: z - b @ np.linalg.lstsq(b, z, rcond=None)[0]
    cost = (ev["spread"] / 2 + FEE[venue] * ev["mid"] * (1 - ev["mid"])).to_numpy(np.float64)
    rows = []
    rXt, rXe = resid(Bt, Xt), resid(Be, Xe)
    for h in F.HORIZONS:
        yt, ye = tr[f"y{h}"].to_numpy(np.float64) * 100, ev[f"y{h}"].to_numpy(np.float64) * 100
        ryt, rye = resid(Bt, yt), resid(Be, ye)
        for i, c in enumerate(P.cols):
            has = ~ev[c].isna().to_numpy()
            ht = ~tr[c].isna().to_numpy()
            b0, _ = slope(Xt[ht, i], yt[ht], gt[ht])
            b, t = slope(Xe[has, i], ye[has], ge[has])
            br, _ = slope(rXt[ht, i], ryt[ht], gt[ht])
            bi, ti = slope(rXe[has, i], rye[has], ge[has])
            r = dict(signal=c, h=h, train=b0, b=b, t=t, train_inc=br, b_inc=bi, t_inc=ti)
            if h in (60, 300):
                s = np.sign(b0)
                lo, hi = np.percentile(Xt[ht, i], [5, 95])
                a, z = (Xe[:, i] >= hi) & has & (hi > 0), (Xe[:, i] <= lo) & has & (lo < 0)
                e = np.concatenate([s * ye[a], -s * ye[z]])
                q = cl(e, np.ones(len(e)), np.concatenate([ge[a], ge[z]])) if len(e) else cl(np.zeros(1), np.zeros(1), np.zeros(1, int))
                mv = e[np.abs(e) > 1e-6]
                r.update(tail=q["r"], tail_se=q["se"], cost=100 * np.concatenate([cost[a], cost[z]]).mean() if len(e) else np.nan,
                         hit=(mv > 0).mean() if len(mv) else np.nan, moved=len(mv) / max(len(e), 1), big=(np.abs(e) >= 3).mean() if len(e) else np.nan)
            rows.append(r)
    return pd.DataFrame(rows)


def nested(tr, ev):
    cols, out = [], []
    for name, add in STEPS:
        cols = cols + add
        r = {"model": name}
        for h in (60, 300):
            m, y = Ridge(tr, cols, f"y{h}"), ev[f"y{h}"].to_numpy(np.float64)
            p, base = m(ev), tr[f"y{h}"].mean()
            q = cl((y - base) ** 2 - (y - p) ** 2, (y - base) ** 2, ev["g"].to_numpy())
            r[f"R2_{h}"], r[f"t_{h}"] = 100 * q["r"], q["t"]
            r[f"corr_{h}"] = np.corrcoef(p, y)[0, 1]
        out.append(r)
    return pd.DataFrame(out)


def cooldown(d, idx, secs):
    """Rows of idx kept with at most one per market per secs (d sorted by market, t)."""
    mk, t = d["market"].cat.codes.to_numpy(), d["t"].to_numpy()
    keep, last, lm = [], -np.inf, -1
    for i in idx:
        if mk[i] != lm or t[i] - last >= secs - 1e-6:
            keep.append(i)
            last, lm = t[i], mk[i]
    return np.array(keep, dtype=int)


COLS = ("n", "price", "fee", "v", "v900", "res", "g", "start", "grp", "i")


def taker(d, pred, thr, venue, lat=F.LATS[0]):
    parts_ = []
    for s in (1, -1):
        seen = d["ask"].to_numpy(np.float64) if s > 0 else 1 - d["bid"].to_numpy(np.float64)
        fair = d["mid"].to_numpy(np.float64) if s > 0 else 1 - d["mid"].to_numpy(np.float64)
        fee = FEE[venue] * seen * (1 - seen)
        with np.errstate(invalid="ignore"):
            i = cooldown(d, np.flatnonzero(fair + s * pred - seen - fee > thr), 300)
        if not len(i):
            continue
        px = d[f"x_ask_{lat}"].to_numpy(np.float64)[i] if s > 0 else 1 - d[f"x_bid_{lat}"].to_numpy(np.float64)[i]
        q = d[f"x_qa_{lat}" if s > 0 else f"x_qb_{lat}"].to_numpy(np.float64)[i]
        with np.errstate(invalid="ignore"):
            n = np.where(px <= seen[i] + 1e-6, np.minimum(q, F.SIZE), 0.0)
        ok = n > 0
        i, px, n = i[ok], px[ok], n[ok]
        parts_.append(frame(d, i, s, n, px, FEE[venue] * px * (1 - px),
                            fair[i] + s * d["y300"].to_numpy(np.float64)[i], fair[i] + s * d["y900"].to_numpy(np.float64)[i]))
    return pd.concat(parts_) if parts_ else pd.DataFrame(columns=COLS)


def frame(d, i, s, n, px, fee, v, v9):
    r = d["result"].to_numpy(np.float64)[i]
    return pd.DataFrame(dict(n=n, price=px, fee=fee, v=v, v900=v9, res=r if s > 0 else 1 - r, g=d["g"].to_numpy()[i],
                             start=d["start_ts"].to_numpy()[i], grp=d["grp"].astype(str).to_numpy()[i], i=i))


def passive(d, pred, thr, venue, cancel):
    mk, t, parts_ = d["market"].cat.codes.to_numpy(), d["t"].to_numpy(), []
    for s, side in ((1, "buy"), (-1, "sell")):
        want = np.ones(len(d), bool) if pred is None else s * pred > thr
        i = cooldown(d, np.flatnonzero(want & (d[f"p_{side}_ok"].to_numpy() > 0)), 30)
        if not len(i):
            continue
        n, tf = d[f"p_{side}_n"].to_numpy(np.float64)[i], d[f"p_{side}_t"].to_numpy(np.float64)[i]
        if cancel and pred is not None:
            for k in (1, 2):
                j = np.minimum(i + k, len(d) - 1)
                dead = (mk[j] == mk[i]) & (t[j] - t[i] + 0.7 < np.nan_to_num(tf, nan=0)) & (s * pred[j] <= 0)
                n = np.where(dead, 0, n)
        ok = n > 0
        i, n = i[ok], n[ok]
        px = d["bid"].to_numpy(np.float64)[i] if s > 0 else 1 - d["ask"].to_numpy(np.float64)[i]
        fee = 0 * px if venue == "us" else np.where(d["grp"].astype(str).to_numpy()[i] == "esports", 0, 0.0175 * px * (1 - px))
        val = lambda h: d[f"p_{side}_v{h}"].to_numpy(np.float64)[i] if s > 0 else 1 - d[f"p_{side}_v{h}"].to_numpy(np.float64)[i]
        parts_.append(frame(d, i, s, n, px, fee, val(300), val(900)))
    return pd.concat(parts_) if parts_ else pd.DataFrame(columns=COLS)


def pnl(f, col="v"):
    f = f[f[col].notna()] if len(f) else f
    if not len(f):
        return cl(np.zeros(1), np.zeros(1), np.zeros(1, int)) | dict(n=0, usd=0.0, pnl=0.0, cents=np.nan)
    c = (f["n"] * (f["price"] + f["fee"])).to_numpy(float)
    p = (f["n"] * f[col]).to_numpy(float) - c
    return cl(p, c, f["g"].to_numpy(int)) | dict(n=len(f), usd=c.sum(), pnl=p.sum(), cents=100 * p.sum() / f["n"].sum())


def line(q):
    return (f"{100 * q['r']:+6.2f}% +/- {100 * q['se']:.2f} (t {q['t']:+.2f}; {q['n']:,} fills, {q['ev']} events, ${q['usd']:,.0f}, "
            f"{q['cents']:+.2f}c a contract)")


def judge(f, days):
    q, h = pnl(f), pnl(f, "res")
    st = f.groupby("g")["start"].first()
    a, b = (pnl(f[f["g"].isin(st[k].index)])["r"] for k in (st < st.median(), st >= st.median()))
    o = np.argsort(q["num"])[::-1][5:]
    rest = q["num"][o].sum()
    per = q["pnl"] / days
    ok = q["r"] > 0 and q["t"] >= 3 and min(a, b) > 0 and rest > 0 and h["t"] > -2 and per >= 2
    return ok, q, h, (a, b), rest, per


def venue_study(out, venue, final):
    d = load(out, venue, final)
    tr, va, te = parts(d)
    ev, name = (te, "TEST") if final else (va, "VALIDATION")
    say(f"\n{'=' * 110}\n{venue.upper()}   train {len(tr):,} rows / {tr['g'].nunique()} events; validation {len(va):,} / {va['g'].nunique()}; "
        f"test {len(te):,} / {te['g'].nunique()}")
    P = predict_table(tr, ev, venue)
    P.to_csv(out / f"predict_{venue}_{name.lower()}.csv", index=False)
    say(f"\nPart 1: slope at 60s on {name}, cents per 1 SD of the signal; tail = mean move in the signal's direction in its extreme 5% tails")
    say(f"{'signal':15}{'1s t':>7}{'5s t':>7}{'15s t':>7}{'60s':>8}{'t':>7}{'after BASE t':>13}{'300s t':>8}{'900s t':>8} | "
        f"{'tail 60s':>14}{'tail 300s':>15}{'cost':>6}{'right side':>11}  predicts?")
    for c, x in P.groupby("signal", sort=False):
        x = x.set_index("h")
        r, q = x.loc[60], x.loc[300]
        ok = r["b"] * r["train"] > 0 and abs(r["t"]) >= 3.5 and r["b_inc"] * r["train_inc"] > 0 and abs(r["t_inc"]) >= 3.5
        say(f"{c:15}" + "".join(f"{x.loc[h, 't']:7.1f}" for h in (1, 5, 15)) + f"{r['b']:+8.3f}{r['t']:7.1f}{r['t_inc']:13.1f}{q['t']:8.1f}"
            f"{x.loc[900, 't']:8.1f} | {r['tail']:+6.2f} +/- {r['tail_se']:.2f}{q['tail']:+7.2f} +/- {q['tail_se']:.2f}{r['cost']:6.2f}{r['hit']:11.0%}  {'YES' if ok else ''}")
    say(f"\nOut-of-sample R2 (%) on {name}, nested models\n" + nested(tr, ev).round(3).to_string(index=False))

    models = {"OWN": Ridge(tr, OWN, "y300"), "ALL": Ridge(tr, ALL, "y300")}
    say(f"\nPart 2: chosen on VALIDATION ({(TEST0 - VAL0) / 86400:.0f} days)")
    pv = {k: m(va) for k, m in models.items()}
    va_, res, picks = va.reset_index(drop=True), [], {}
    for k in models:
        for thr in THRS:
            res.append(("TAKER", k, thr, False, pnl(taker(va_, pv[k], thr, venue))))
            for c in (False, True):
                res.append(("PASSIVE", k, thr, c, pnl(passive(va_, pv[k], thr, venue, c))))
    for style in ("TAKER", "PASSIVE"):
        for s, k, thr, c, q in res:
            if s == style:
                say(f"  {s:8}{k:4} thr {100 * thr:.2f}c {'cancel' if c else '      '} {line(q)}")
        good = [r for r in res if r[0] == style and r[4]["ev"] >= 50 and r[4]["r"] > 0]
        picks[style] = max(good, key=lambda r: r[4]["t"]) if good else None
        say(f"  -> {style} pick: " + (f"{picks[style][1]} thr {100 * picks[style][2]:.2f}c cancel={picks[style][3]}" if good else "none positive: FAIL without a test"))
    say(f"  baseline PASSIVE both sides, no signal: {line(pnl(passive(va_, None, 0, venue, False)))}")
    if not final:
        return
    te_ = te.reset_index(drop=True)
    days = (te["t"].max() - te["t"].min()) / 86400
    pt = {k: m(te_) for k, m in models.items()}
    say(f"\nPart 2 verdicts on TEST ({days:.1f} days)")
    say(f"  baseline PASSIVE both sides, no signal: {line(pnl(passive(te_, None, 0, venue, False)))}")
    for style, p in picks.items():
        if p is None:
            say(f"  {style}: FAIL (nothing positive on validation)")
            continue
        _, k, thr, c, _ = p
        f = taker(te_, pt[k], thr, venue) if style == "TAKER" else passive(te_, pt[k], thr, venue, c)
        f.to_parquet(out / f"trades_{venue}_{style.lower()}.parquet")
        ok, q, h, hv, rest, per = judge(f, days)
        say(f"  {style} ({k}, thr {100 * thr:.2f}c, cancel={c}): {'PASS' if ok else 'FAIL'}\n    300s value  {line(q)}\n    held        {line(h)}\n"
            f"    900s value  {line(pnl(f, 'v900'))}\n    halves {100 * hv[0]:+.2f}% / {100 * hv[1]:+.2f}%; without best 5 events ${rest:+,.0f}; ${per:+.2f} a day")
        for g, x in f.groupby("grp"):
            say(f"      {g:9} {line(pnl(x))}")
    say("\nPart 3 (descriptive): every combination on TEST")
    for k in models:
        for thr in THRS:
            say(f"  TAKER   {k:4} thr {100 * thr:.2f}c        {line(pnl(taker(te_, pt[k], thr, venue)))}")
            for c in (False, True):
                say(f"  PASSIVE {k:4} thr {100 * thr:.2f}c {'cancel' if c else '      '} {line(pnl(passive(te_, pt[k], thr, venue, c)))}")
    for lat in F.LATS[1:]:
        say(f"  TAKER   ALL  thr 0.50c, latency {lat}s: {line(pnl(taker(te_, pt['ALL'], 0.005, venue, lat)))}")
    say("  Model that never saw the group, TAKER ALL thr 0.50c / PASSIVE ALL thr 0.50c cancel; corr(prediction, 300s move) unseen vs seen")
    for g in sorted(te_["grp"].astype(str).unique()):
        x = te_[te_["grp"].astype(str) == g].reset_index(drop=True)
        q = Ridge(tr[tr["grp"].astype(str) != g], ALL, "y300")(x)
        y = x["y300"].to_numpy(float)
        say(f"    {g:9} corr {np.corrcoef(q, y)[0, 1]:+.3f} vs {np.corrcoef(models['ALL'](x), y)[0, 1]:+.3f}; {line(pnl(taker(x, q, 0.005, venue)))}\n"
            f"{'':30}{line(pnl(passive(x, q, 0.005, venue, True)))}")
    splits(tr, te_, models, venue)


def splits(tr, te, models, venue):
    say("\n  Slopes at 60s (cents per SD, t) on TEST by group of market; pred = the ALL model's own 300s prediction")
    sig = ["imb1", "ofi60", "tfi60", "withdraw_quote", "gap"]
    P, X = Prep(tr, sig), None
    X = P(te)
    pr = models["ALL"](te)
    y, g = te["y60"].to_numpy(float) * 100, te["g"].to_numpy()
    q = lambda c: pd.qcut(te[c].rank(method="first"), 3, labels=["low", "mid", "high"]).astype(str)
    age = te["t"] - te["start_ts"]
    vol = te["ret60"].abs()
    cuts = {"sport": te["grp"].astype(str), "depth": q("depth"), "price": pd.cut(np.minimum(te["mid"], 1 - te["mid"]), [0, .1, .25, .5]).astype(str),
            "time": pd.cut(age, [-1e9, 0, 3600, 7200, 1e9], labels=["pre-match", "first hour", "second hour", "later"]).astype(str),
            "last 60s move": pd.cut(vol, [-1, .0049, .02, 1], labels=["< 0.5c", "0.5-2c", "> 2c"]).astype(str)}
    say(f"  {'':28}{'rows':>10}{'events':>8}" + "".join(f"{s:>18}" for s in sig + ["pred"]))
    for k, lab in cuts.items():
        for v in sorted(lab.unique()):
            m = (lab == v).to_numpy()
            cells = [slope(X[m, i], y[m], g[m]) for i in range(len(P.cols))] + [slope(pr[m] / pr.std(), y[m], g[m])]
            say(f"  {k:14}{v:14}{m.sum():10,}{len(np.unique(g[m])):8}" + "".join(f"{b:+10.3f} ({t:+5.1f})" for b, t in cells))


def second(out):
    d = pd.read_parquet(out / "table_esports.parquet").sort_values(["market", "t"], kind="stable").reset_index(drop=True)
    d["g"] = pd.factorize(d["event"])[0]
    us = load(out, "us", False)
    tr = us[us["start_ts"] < VAL0]
    e = d[d["start_ts"] >= SECOND0].reset_index(drop=True)
    m, p = Ridge(tr, OWN, "y300"), None
    p = m(e)
    say(f"\n{'=' * 110}\nSECOND TEST: esports from Dec 15, {len(e):,} rows / {e['g'].nunique()} matches; corr(prediction, 300s move) {np.corrcoef(p, e['y300'])[0, 1]:+.3f}")
    for thr in THRS:
        say(f"  TAKER   OWN thr {100 * thr:.2f}c        {line(pnl(taker(e, p, thr, 'us')))}")
        say(f"  PASSIVE OWN thr {100 * thr:.2f}c cancel {line(pnl(passive(e, p, thr, 'us', True)))}")
    a, b = d[d["start_ts"] < SECOND0], e
    say("  Global Polymarket as the other venue (trained on Dec 7-15 esports): nested R2 on the second test\n" + nested(a, b).round(3).to_string(index=False))
    m = Ridge(a, ALL, "y300")
    p = m(e)
    for thr in THRS:
        say(f"  TAKER   ALL (global) thr {100 * thr:.2f}c        {line(pnl(taker(e, p, thr, 'us')))}")
        say(f"  PASSIVE ALL (global) thr {100 * thr:.2f}c cancel {line(pnl(passive(e, p, thr, 'us', True)))}")
    say(f"  baseline PASSIVE both sides {line(pnl(passive(e, None, 0, 'us', False)))}")


def main():
    final, out = sys.argv[1] == "final", Path(sys.argv[2])
    for v in ("us", "kalshi"):
        if (out / f"table_{v}.parquet").exists() and (len(sys.argv) < 4 or sys.argv[3] == v):
            venue_study(out, v, final)
    if final and len(sys.argv) < 4:
        second(out)
    (out / f"report_{sys.argv[1]}{'_' + sys.argv[3] if len(sys.argv) > 3 else ''}.txt").write_text("\n".join(OUT_LINES) + "\n")


if __name__ == "__main__":
    main()
