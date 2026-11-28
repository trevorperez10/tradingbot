"""NOTE: the "quiet third" PASS is look-ahead (same 14 days pick and score); see CLAUDE.md.

Kalshi liquidity rewards: reward share vs pick-off losses. Assumptions fixed Nov 25 2026 before looking.

    .venv/bin/python research/lip_study.py lip2.json

Sample: 260 random markets with a running liquidity program (max 2 per event). We rest N contracts a side at the best bid
of each side, all day. Reward (help-center rules): reference price = first level where cumulative size reaches target/5;
orders count until the target is reached; score = size x DF^(ticks below the reference); share per side, half the pool
each; no reward if a side can't reach the target; a program paying under $1 in total pays nothing. Book = one snapshot.
Pick-off: every public trade of the last 14 days filled us for N/(N + size shown at that side's best) of its contracts, at
most 3N a side a day; P&L per contract = trade price vs the mid 24h later (hourly candles; the last candle if newer), less
the maker fee where the series has one. Capital = N x (yes bid + no bid) x 2 (one refill). Error bars by event.
PASS: net > 0 with t >= 2 on event-half B, for the rule (all / quiet third / spread >= 2c / price 10-90c) that is best on half A.
"""
import json, math, sys, zlib
import numpy as np, pandas as pd


def side(levels):
    return sorted([(round(float(p), 4), float(q)) for p, q in levels or [] if float(q) > 0], reverse=True)


def share(lv, n, target, df):
    """Our share of one side's score when we add n at its best price; None if the side can't reach the target."""
    if not lv: return None
    L = [(lv[0][0], lv[0][1] + n)] + lv[1:]; cum = 0; ref = None; tot = 0; ours = 0
    for i, (p, q) in enumerate(L):
        if cum >= target - 1e-9: break
        cum += q
        if ref is None and cum >= target / 5 - 1e-9: ref = p
    if cum < target - 1e-9: return None
    cum = 0
    for i, (p, q) in enumerate(L):
        if cum >= target - 1e-9: break
        m = 1.0 if p >= ref - 1e-9 else df ** round((ref - p) * 100); tot += q * m; cum += q
        if i == 0: ours = n * m
    return ours / tot


def fee(p, f):
    return 0.0175 * p * (1 - p) * float(f[1] or 1) if f and f[0] == "quadratic_with_maker_fees" else 0.0


def study(R, n, horizon=24 * 3600):
    out = []
    for r in R:
        y, o = side(r["yes"]), side(r["no"])
        if not y or not o: continue
        sy, so = share(y, n, r["target"], r["df"]), share(o, n, r["target"], r["df"]); d = max(r["days"])
        rew = 0.0 if sy is None or so is None else r["perday"] * (sy + so) / 2
        if rew * d < 1: rew = 0.0
        c = [(t, float(b), float(a)) for t, b, a in r["candles"] if b is not None and a is not None and float(a) > float(b) >= 0 and float(a) <= 1]
        if len(c) < 24: continue
        ct = np.array([x[0] for x in c]); cm = np.array([(x[1] + x[2]) / 2 for x in c]); span = (ct[-1] - ct[0]) / 86400
        fr = {"yes": n / (n + o[0][1]), "no": n / (n + y[0][1])}   # a YES taker hits the NO bid, and the other way round
        day, loss, qty, fees = {}, 0.0, 0.0, 0.0
        for tm, px, cnt, tk in r["trades"]:
            ts = pd.Timestamp(tm).timestamp()
            if ts < ct[0] or ts > ct[-1]: continue
            k = (int(ts // 86400), tk); q = min(cnt * fr[tk], 3 * n - day.get(k, 0.0))
            if q <= 0: continue
            day[k] = day.get(k, 0.0) + q; j = min(int(np.searchsorted(ct, ts + horizon)), len(ct) - 1)
            g = (px - cm[j]) if tk == "yes" else (cm[j] - px); loss += q * g; qty += q; fees += q * fee(px, r["fee"])
        cap = 2 * n * (y[0][0] + o[0][0]); sp = 1 - y[0][0] - o[0][0]
        out.append(dict(t=r["t"], event=r["event"], cat=r["fee"][2], cap=cap, reward=rew, trade=(loss - fees) / span, fills=qty / span, net=rew + (loss - fees) / span, spread=sp, price=y[0][0] + sp / 2, vol=sum(x[2] for x in r["trades"]) / span, paid=rew > 0, per=100 * (loss - fees) / qty if qty else np.nan, depth=y[0][1] + o[0][1], half="A" if zlib.crc32(r["event"].encode()) % 2 else "B"))
    return pd.DataFrame(out)


def line(d, col="net"):
    g = d.groupby("event")[[col, "cap"]].sum(); r = g[col].sum() / g.cap.sum(); se = math.sqrt(((g[col] - r * g.cap) ** 2).sum()) / g.cap.sum()
    return dict(markets=len(d), events=len(g), reward=d.reward.sum(), trading=d.trade.sum(), net=d.net.sum(), capital=d.cap.sum(), pct_day=100 * r, se=100 * se, t=r / se if se else np.nan, median_net=d.net.median(), win=100 * (d.net > 0).mean())


if __name__ == "__main__":
    pd.set_option("display.width", 220); R = json.load(open(sys.argv[1]))
    for n in (50, 100, 300):
        d = study(R, n); q = d.vol.quantile(1 / 3); F = {"all": d.t != "", "quiet third": d.vol <= q, "spread >= 2c": d.spread >= .0199, "price 10-90c": d.price.between(.1, .9)}
        print(f"\nN = {n} a side: {len(d)} markets, {100*d.paid.mean():.0f}% would earn a reward; fills/day median {d.fills.median():.1f}; trading P&L a contract filled {100*d.trade.sum()/d.fills.sum():+.2f}c")
        T = {k: line(d[f]) for k, f in F.items()}; print(pd.DataFrame(T).T.round(2).to_string())
        A = {k: line(d[f & (d.half == "A")]) for k, f in F.items()}; best = max(A, key=lambda k: A[k]["t"]); b = line(d[F[best] & (d.half == "B")]); print(f"half A picks '{best}' (t {A[best]['t']:.2f}); half B: {b['pct_day']:+.2f}%/day +/- {b['se']:.2f}, t {b['t']:.2f} -> {'PASS' if b['t'] >= 2 and b['net'] > 0 else 'FAIL'}")
    d = study(R, 100); print("\nby category (N=100)"); print(d.groupby("cat").apply(lambda x: pd.Series(line(x)), include_groups=False).round(2)[["markets", "reward", "trading", "net", "pct_day", "t"]].sort_values("net").to_string()); print("\nworst / best markets"); print(d.sort_values("net")[["t", "reward", "trade", "net", "fills"]].iloc[[0, 1, 2, -3, -2, -1]].round(2).to_string())
    for h in (4, 24, 72): x = study(R, 100, h * 3600); print(f"horizon {h}h: net {line(x)['pct_day']:+.2f}%/day +/- {line(x)['se']:.2f}; trading P&L per filled contract {100*x.trade.sum()/x.fills.sum():+.2f}c")
