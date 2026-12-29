"""Polymarket US: do orders resting behind the best price, or buys after a sweep, earn the overshoot of large market orders?

    arch -x86_64 .venv/bin/python research/orderflow/sweeps.py dev|final OUT

RULE (fixed Dec 26 2026, after the train / validation diagnostic maker_check.py and before any test-period result.)
Why: on train + validation trades, makers gained +1.9c on trades printing through the best quote and ~+0.3c on trades at it.
Same data, split, latency (0.7s), size (10 contracts), queue model and fees as study.py. Polymarket US only.
- DEEP k (1, 2, 3, 5 cents): at each grid time rest a bid k cents below the best bid and an offer k cents above the best ask
  for 30s. Queue = size shown at that price on arrival; if that price is outside the 5 stored levels, only trades through it
  fill. SIGNAL variant: only the side study.py's ALL model (trained on TRAIN) predicts a move toward (> 0).
- FADE m (2, 3, 5 cents): a taker trade printing >= m cents beyond the mid of 1s earlier; 0.7s later buy the other side at the
  best price then shown, paying the full taker fee; one per market per 60s; skipped if the spread is then > 10c.
- P&L = value 300s after the fill - price - fee; held to the result beside it. Pick per style: best VALIDATION t among variants
  positive with >= 50 events. PASS as in study.py (t >= 3.0, halves, without best 5 events, held t > -2, >= $2 a day).
END RULE
"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402
import flow as F  # noqa: E402
import study as S  # noqa: E402

KS, MS, LAT = (1, 2, 3, 5), (2, 3, 5), 0.7


def one(a):
    l, t, res = a
    bk = B.us_book(B.rows("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? AND ts BETWEEN ? AND ? ORDER BY ts", l.slug, l.start_ts - 10800, l.start_ts + 8 * 3600), res)
    if bk is None:
        return []
    tp = B.tape(B.rows("SELECT ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY ts", l.slug))
    if not len(tp.ts) or not len(t):
        return []
    out, meta = [], dict(g=l.us_event, grp=l.grp, start=l.start_ts)

    def add(var, s, tt, n, px, fee, when, side):
        v = [bk.value(when + h) for h in (300, 900)]
        r = np.full(len(tt), np.nan if res is None else res)
        f = lambda x: x if s > 0 else 1 - x
        out.append(pd.DataFrame(dict(var=var, side=s, t=tt, n=n, price=px, fee=fee, v=f(v[0]), v900=f(v[1]), res=f(r), **meta)))

    b, k = F.at(bk.ts, bk.bp[:, 0], t), F.at(bk.ts, bk.ap[:, 0], t)
    for d in KS:
        pb, pa = np.round(b - d / 100, 4), np.round(k + d / 100, 4)
        pb[pb < 0.01], pa[pa > 0.99] = np.nan, np.nan
        i = np.maximum(np.searchsorted(bk.ts, t + LAT, side="right") - 1, 0)
        seen_b = (bk.bq[i, 4] == 0) | (bk.bp[i, 4] <= pb + 1e-6)        # is our price inside the stored levels?
        seen_a = (bk.aq[i, 4] == 0) | (bk.ap[i, 4] >= pa - 1e-6)
        r = F.resting(bk, tp, t, pb, pa, LAT)
        for s, side, px, seen in ((1, "buy", pb, seen_b), (-1, "sell", pa, seen_a)):
            n = r[f"p_{side}_n"]
            m = (n > 0) & (seen | (n >= F.SIZE))
            if not m.all() and (~seen & (n > 0)).any():                   # unseen level: require a trade through the price
                for j in np.flatnonzero(~seen & (n > 0)):
                    lo, hi = np.searchsorted(tp.ts, [t[j] + LAT, t[j] + LAT + F.TTL], side="right")
                    m[j] = ((tp.sign[lo:hi] == -s) & (s * (tp.price[lo:hi] - px[j]) < -1e-6)).any()
            p = px[m] if s > 0 else 1 - px[m]
            add(f"DEEP {d}c", s, t[m], n[m], p, 0 * p, (t + r[f"p_{side}_t"])[m], side)
    was = F.at(bk.ts, bk.mid, tp.ts - 1)
    for m_ in MS:
        with np.errstate(invalid="ignore"):
            hit = np.flatnonzero(tp.sign * (tp.price - was) >= m_ / 100 - 1e-6)
        keep, last = [], -np.inf
        for i in hit:
            if tp.ts[i] - last >= 60 and t[0] <= tp.ts[i] <= t[-1]:
                keep.append(i)
                last = tp.ts[i]
        if not keep:
            continue
        w = tp.ts[keep] + LAT
        i = np.maximum(np.searchsorted(bk.ts, w, side="right") - 1, 0)
        for s in (1, -1):
            j = (tp.sign[keep] == -s) & (bk.spread[i] <= 0.10 + 1e-6)
            p = bk.ap[i, 0][j] if s > 0 else 1 - bk.bp[i, 0][j]
            n = np.minimum((bk.aq if s > 0 else bk.bq)[i, 0][j], F.SIZE)
            add(f"FADE {m_}c", s, w[j], n, p, 0.0695 * p * (1 - p), w[j], None)
    return out


def main():
    final, out = sys.argv[1] == "final", Path(sys.argv[2])
    d = S.load(out, "us", final)
    tr, va, te = S.parts(d)
    use = te if final else va
    pr = S.Ridge(tr, S.ALL, "y300")(use)
    pred = pd.DataFrame(dict(market=use["market"].astype(str), t=use["t"], pred=pr))
    L = use.groupby("market", observed=True).agg(us_event=("event", "first"), grp=("grp", "first"), start_ts=("start_ts", "first"))
    times = {k: x.to_numpy() for k, x in use.groupby("market", observed=True)["t"]}
    B.init(str(out / "mmk" / "mmk.db"))
    res = dict(B.rows("SELECT slug, settlement FROM mk_results"))
    jobs = [(SimpleNamespace(slug=k, us_event=str(r["us_event"]), grp=str(r["grp"]), start_ts=float(r["start_ts"])), times[k], res.get(k)) for k, r in L.iterrows()]
    del d, tr
    got = []
    with ProcessPoolExecutor(8, initializer=B.init, initargs=(str(out / "mmk" / "mmk.db"),)) as ex:
        for (l, _, _), r in zip(jobs, ex.map(one, jobs, chunksize=8)):
            for x in r:
                got.append(x.assign(market=l.slug))
    f = pd.concat(got, ignore_index=True)
    f = f[f["n"] > 0].merge(pred, on=["market", "t"], how="left")
    f["g"] = pd.factorize(f["g"])[0]
    f.to_parquet(out / f"sweeps_{sys.argv[1]}.parquet")
    days = (use["t"].max() - use["t"].min()) / 86400
    S.say(f"{'TEST' if final else 'VALIDATION'}: {len(jobs)} markets, {days:.1f} days")
    sets = {}
    for v in [f"DEEP {k}c" for k in KS] + [f"FADE {m}c" for m in MS]:
        x = f[f["var"] == v]
        sets[v] = x
        if v.startswith("DEEP"):
            sets[v + " signal"] = x[x["side"] * x["pred"] > 0]
    for v, x in sets.items():
        S.say(f"  {v:16} {S.line(S.pnl(x))}   held {100 * S.pnl(x, 'res')['r']:+.2f}% (t {S.pnl(x, 'res')['t']:+.1f})")
    if final:
        for v in sys.argv[3:]:
            v = v.replace("_", " ")
            ok, q, h, hv, rest, per = S.judge(sets[v], days)
            S.say(f"\n  {v}: {'PASS' if ok else 'FAIL'}; halves {100 * hv[0]:+.2f}% / {100 * hv[1]:+.2f}%, without best 5 events ${rest:+,.0f}, ${per:+.2f} a day, held {S.line(h)}")
            for g, x in sets[v].groupby("grp"):
                S.say(f"      {g:9} {S.line(S.pnl(x))}")
    (out / f"report_sweeps_{sys.argv[1]}.txt").write_text("\n".join(S.OUT_LINES) + "\n")


if __name__ == "__main__":
    main()
