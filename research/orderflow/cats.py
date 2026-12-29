"""Trade-flow signals on Kalshi outside sport: does aggressive buying or selling predict the next minutes, by category?

    arch -x86_64 .venv/bin/python research/orderflow/cats.py OUT       # reads cats.parquet + cat/ from fetch_kalshi.py

RULE (fixed Dec 26 2026, before any forward return in this sample was looked at.)
Data: the random cross-category sample of fetch_kalshi.py (settled Nov 16 - Dec 25 2026), 1-minute bid / ask closes and the trade
tape, last 72h before the close. Book depth history doesn't exist for these markets, so only trade-flow signals are testable.
A row per market-minute in which at least one trade happened in the last 5 minutes, with a two-sided quote, spread <= 10c, mid
3-97c. Quotes are carried forward from the last candle (Kalshi omits minutes with no change). Signals use trades up to the
end of the minute: ret1, ret5, tfi1, tfi5 (signed / total contracts), run, big, absorbed (tfi5 when the mid moved < 0.5c in 5 min), accel.
Label: mid change after 1, 5, 15, 60 minutes (the result once settled). Split by event close: first 60% train, last 40% test.
A signal PREDICTS if at 15 min (primary) the TEST slope has the TRAIN sign with |t| >= 3.5 (by event), alone and after ret1,
ret5, level and spread. Tradable check: buy the signalled side in its 5% tails (train cut-offs) at the NEXT minute's ask, fee
0.07 x p(1-p), one entry a side, market and hour, valued at the mid 60 minutes later; a category or the pool passes with
return > 0, t >= 3.0 on >= 30 events. Categories are reported separately. Survivorship: only settled markets, volume >= 1,000.
END RULE
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow as F  # noqa: E402
import study as S  # noqa: E402

SIG = ["ret1", "ret5", "tfi1", "tfi5", "run", "big", "absorbed", "accel"]
BASE = ["ret1", "ret5", "level", "spread"]
HS = (1, 5, 15, 60)


def one(out, r):
    c, x = pd.read_parquet(out / "cat" / f"{r.ticker}.c.parquet"), pd.read_parquet(out / "cat" / f"{r.ticker}.t.parquet")
    if len(c) < 5 or len(x) < 5:
        return None
    ct, bid, ask = (c[k].to_numpy(float) for k in ("ts", "bid", "ask"))
    two = (bid > 0) & (ask < 1) & (ask > bid)
    mid = np.where(two, (bid + ask) / 2, np.nan)
    ok = ~np.isnan(mid)
    tp = F.Tape(*(x[k].to_numpy(float) for k in ("ts", "sign", "qty", "price")))
    t = np.arange(ct[0] + 300, r.close, 60.0)
    t = np.ceil(t / 60) * 60
    t = t[tp.win(tp.cn, t, 300) > 0]
    if not len(t) or not ok.any():
        return None
    res = float(r.result == "yes")
    val = lambda s: np.where(s >= r.close, res, F.at(ct[ok], mid[ok], s))
    m = F.at(ct, mid, t)
    d = {"t": t, "mid": m, "spread": F.at(ct, np.where(two, ask - bid, np.nan), t), "level": m - 0.5, "ret1": m - val(t - 60), "ret5": m - val(t - 300)}
    for w, k in ((60, "tfi1"), (300, "tfi5")):
        v = tp.win(tp.cv, t, w)
        d[k] = np.where(v > 0, tp.win(tp.csv, t, w) / np.maximum(v, 1e-9), 0)
    d["run"] = F.at(tp.ts, tp.runlen, t, 0.0)
    d["big"] = np.clip(tp.win(tp.cbig, t, 300), -5, 5)
    d["absorbed"] = np.where(np.abs(d["ret5"]) < 0.005, d["tfi5"], 0)
    d["accel"] = d["tfi5"] * np.log1p(tp.win(tp.cn, t, 60) / np.maximum(tp.win(tp.cn, t, 300) / 5, 0.2))
    for h in HS:
        d[f"y{h}"] = val(t + 60 * h) - m
    nxt = t + 60
    live = nxt < r.close
    d["ask1"], d["bid1"] = np.where(live, F.at(ct, np.where(two, ask, np.nan), nxt), np.nan), np.where(live, F.at(ct, np.where(two, bid, np.nan), nxt), np.nan)
    d = pd.DataFrame(d)
    for k in ("cat", "event", "ticker", "close"):
        d[k] = getattr(r, k)
    return d[(d["spread"] <= 0.10 + 1e-9) & (d["mid"].between(0.03, 0.97))].dropna(subset=[f"y{h}" for h in HS] + ["ret1", "ret5"])


def trades(d, z, s, lo, hi):
    """Buy the signalled side in the tails; one entry a side, market and hour."""
    out = []
    for side in (1, -1):
        m = (s * z >= hi) if side > 0 else (s * z <= lo)
        i = S.cooldown(d, np.flatnonzero(m), 3600)
        if not len(i):
            continue
        px = d["ask1"].to_numpy()[i] if side > 0 else 1 - d["bid1"].to_numpy()[i]
        v = d["mid"].to_numpy()[i] + d["y60"].to_numpy()[i]
        out.append(pd.DataFrame(dict(n=1.0, price=px, fee=0.07 * px * (1 - px), v=v if side > 0 else 1 - v, g=d["g"].to_numpy()[i], cat=d["cat"].astype(str).to_numpy()[i])))
    f = pd.concat(out) if out else pd.DataFrame(columns=["n", "price", "fee", "v", "g", "cat"])
    return f[f["price"].between(0.01, 0.99)]


def main():
    out = Path(sys.argv[1])
    C = pd.read_parquet(out / "cats.parquet")
    d = [one(out, r) for r in C.itertuples() if (out / "cat" / f"{r.ticker}.t.parquet").exists()]
    d = pd.concat([x for x in d if x is not None and len(x)]).sort_values(["ticker", "t"], kind="stable").reset_index(drop=True)
    d["market"], d["g"] = d["ticker"].astype("category"), pd.factorize(d["event"])[0]
    ev = d.groupby("event")["close"].first().sort_values()
    cut = ev.iloc[int(0.6 * len(ev))]
    tr, te = d[d["close"] < cut].reset_index(drop=True), d[d["close"] >= cut].reset_index(drop=True)
    S.say(f"{len(d):,} market-minutes, {d['ticker'].nunique()} markets, {d['event'].nunique()} events (sampled {C['event'].nunique()}); "
          f"train {tr['event'].nunique()} / test {te['event'].nunique()} events")
    P, B = S.Prep(tr, SIG), S.Prep(tr, BASE)
    X, E = P(tr), P(te)
    gt, ge = tr["g"].to_numpy(), te["g"].to_numpy()
    b1, b2 = (np.column_stack([np.ones(len(x)), B(x)]) for x in (tr, te))
    res = lambda b, z: z - b @ np.linalg.lstsq(b, z, rcond=None)[0]
    S.say(f"\n{'signal':10}" + "".join(f"{str(h) + 'm: c/SD':>14}{'t':>6}" for h in HS) + f"{'15m after BASE t':>18}  predicts?   tail trades (next ask, fee, 60m value)")
    sg = {}
    for i, c in enumerate(P.cols):
        s, cells = "", []
        for h in HS:
            b, t = S.slope(E[:, i], te[f"y{h}"].to_numpy() * 100, ge)
            s += f"{b:+14.3f}{t:6.1f}"
            cells.append((b, t))
        a = S.slope(X[:, i], tr["y15"].to_numpy() * 100, gt)[0]
        ai = S.slope(res(b1, X[:, i]), res(b1, tr["y15"].to_numpy()), gt)[0]
        bi, ti = S.slope(res(b2, E[:, i]), res(b2, te["y15"].to_numpy()), ge)
        ok = cells[2][0] * a > 0 and abs(cells[2][1]) >= 3.5 and ai * bi > 0 and abs(ti) >= 3.5
        sg[c] = np.sign(a)
        z = sg[c] * X[:, i]
        lo, hi = np.percentile(z, [5, 95])
        f = trades(te, E[:, i], sg[c], lo, hi)
        sg[c] = (sg[c], lo, hi)
        S.say(f"{c:10}{s}{ti:18.1f}  {'YES' if ok else 'no ':9}   {S.line(S.pnl(f)) if len(f) else 'none'}")
    S.say("\nBy category on TEST: tfi5 slope at 15 min (cents per SD), and its tail trades")
    i = P.cols.index("tfi5")
    f = trades(te, E[:, i], *sg["tfi5"])
    for c in sorted(te["cat"].astype(str).unique()):
        m = (te["cat"].astype(str) == c).to_numpy()
        b, t = S.slope(E[m, i], te["y15"].to_numpy()[m] * 100, ge[m])
        x = f[f["cat"] == c]
        S.say(f"  {c:24}{m.sum():8,} rows {len(np.unique(ge[m])):4} events  {b:+7.3f} (t {t:+5.1f})   {S.line(S.pnl(x)) if len(x) else 'no trades'}")
    (out / "report_cats.txt").write_text("\n".join(S.OUT_LINES) + "\n")


if __name__ == "__main__":
    main()
