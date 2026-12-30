"""After-goal resting bids on Kalshi's own soccer markets, from its public trades alone. Simulated fills.
DON'T TRUST THE RESULTS: prices rebuilt from trades go stale just as a goal moves the market, so bids look far worse than off real books (kalshi_books.py). kalshi_study.py is the test.

    arch -x86_64 .venv/bin/python research/soccer/kalshi_goals.py explore OUT        # OUT from kalshi_fetch.py

Kalshi's best prices are read from the trades: the last price a taker sold YES at = bid, bought YES at = ask, both traded in the last 10 seconds, 0-4c apart (0 or crossed right after a move = no
price). Goal = any of the three mids moved 6c+ in 10 seconds, 90 seconds after the last such move. A bid 1c+ under the best has an unknown queue, so only trades PAST its price fill it
(up to the trade's size); trades happen at Kalshi's own times. Marks: mid of the 1-minute candle that ends 5 / 30 minutes later, then the result. Maker fee taken off each contract."""
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "tennis_edge")]
import maker as Q  # noqa: E402
from look import at  # noqa: E402

FRESH, WIDE = 10.0, .04


def best(t):
    """t: ts, price, qty, buy. -> ts, bid, ask, mid (nan while either side is older than FRESH or the prices are crossed or wide) at every trade."""
    ts, p, buy = t[:, 0], t[:, 1], t[:, 3] > .5
    a, b = np.where(buy, p, np.nan), np.where(buy, np.nan, p)
    ff = lambda v: pd.Series(v).ffill().to_numpy()
    age = lambda m: ts - ff(np.where(m, ts, np.nan))
    ask, bid = ff(a), ff(b)
    ok = (age(buy) <= FRESH) & (age(~buy) <= FRESH) & (ask - bid <= WIDE + 1e-9) & (ask - bid > 1e-9)
    return ts, bid, ask, np.where(ok, (bid + ask) / 2, np.nan)


def goal_times(books):
    """Each market's price is its mid, or the last trade while there is no clean mid; three markets together."""
    t = []
    for ts, bid, ask, mid, last in books:
        m = np.where(np.isnan(mid), last, mid)
        old = at(ts, m, ts - 10.0)
        t.append(ts[np.abs(m - old) >= .06 - 1e-9])
    t, out, prev = np.sort(np.concatenate(t)) if t else [], [], -1e18
    for x in t:
        if x - prev > 90:
            out.append(x)
        prev = x
    return np.array(out)


def events(ts, mid, g, c):
    """Wanted prices for both sides of one market: only `window` seconds after a goal; the price goes stale FRESH seconds after its last update (never with `hold`: recorded books)."""
    lo, hi = c["window"]
    lat, k = c.get("lat", .25), c["k"]
    s = np.unique(np.concatenate([ts, ts + FRESH, g + lo, g + hi]))
    i = np.searchsorted(ts, s, side="right") - 1
    m = np.where((i >= 0) & ((s - ts[np.maximum(i, 0)] < FRESH - 1e-9) | bool(c.get("hold"))), mid[np.maximum(i, 0)], np.nan)
    n = np.searchsorted(g, s, side="right") - 1
    since = np.where(n >= 0, s - g[np.maximum(n, 0)], 1e9)
    ok = (since >= lo - 1e-9) & (since < hi - 1e-9) & (m >= .15 - 1e-9) & (m <= .85 + 1e-9)
    e = np.column_stack([s + lat, np.where(ok, m - k, np.nan), np.where(ok, 1 - m - k, np.nan)])
    same = np.r_[False, np.all((e[1:, 1:] == e[:-1, 1:]) | (np.isnan(e[1:, 1:]) & np.isnan(e[:-1, 1:])), axis=1)]
    return e[~same]


def pseudo(ts, bid, ask):
    """The engine's book from trades: best prices only, endless size shown, always open."""
    b = np.full((len(ts), 22), np.nan)
    b[:, 0], b[:, 1], b[:, 2], b[:, 7], b[:, 12], b[:, 17] = ts, 1, bid, 1e12, ask, 1e12
    return b


def work(a):
    o, ev, rows, cells = a
    f = o / "raw" / f"{ev}.parquet"
    if not f.exists():
        return pd.DataFrame(), None
    d, c = pd.read_parquet(f), pd.read_parquet(o / "candles" / f"{ev}.parquet")
    d = d.drop_duplicates().sort_values("ts", kind="stable")
    T, books = {}, []
    for r in rows:
        x = d[d["ticker"] == r["ticker"]]
        t = x[["ts", "price", "qty"]].assign(b=x["buy"].astype(float)).to_numpy(float).reshape(-1, 4)
        if len(t):
            T[r["ticker"]] = t
            books.append((*best(t), t[:, 1]))
    g = goal_times(books)
    main = d.loc[d["kind"] == "main", "ts"].to_numpy()                       # only goals whose own span was fetched
    g = g[[bool(len(main)) and np.abs(main - x).min() < 1 for x in g]] if len(g) else g
    out = []
    for r, b in zip([r for r in rows if r["ticker"] in T], books):
        ts, bid, ask, mid, _ = b
        k = c[c["ticker"] == r["ticker"]].sort_values("t")
        cm, ct, pay = ((k["bid"].fillna(0) + k["ask"].fillna(1)) / 2).to_numpy(), k["t"].to_numpy(float), float(r["result"] == "yes")
        for name, v in cells.items():
            if not len(g):
                continue
            z, sent = Q.engine(events(ts, mid, g, v), pseudo(ts, bid, ask), T[r["ticker"]], through=1, **{q: v[q] for q in ("size", "net") if q in v})
            if not len(z):
                continue
            z = pd.DataFrame(z, columns=["ts", "j", "price", "contracts"])
            fee = r["fee"] * z.price * (1 - z.price)
            z["m5"] = at(ts, np.where(np.isnan(mid), T[r["ticker"]][:, 1], mid), z.ts.to_numpy() + 5)
            for h in (300, 1800):
                i = np.searchsorted(ct, z.ts.to_numpy() + h)
                z[f"m{h}"] = np.where(i < len(ct), cm[np.minimum(i, len(ct) - 1)], pay)
            z["payout"] = pay
            for q in ("m5", "m300", "m1800", "payout"):
                z[q] = np.where(z.j == 0, z[q], 1 - z[q]) - fee
            out.append(z.assign(fee=fee, ev=ev, start=r["close"], cell=name, sent=sent, ticker=r["ticker"], tour=r["series"]))
    return pd.concat(out) if out else pd.DataFrame(), len(g)


def run(o, cells):
    Q.build_lib()
    m = pd.read_parquet(o / "matches.parquet")
    with ProcessPoolExecutor(8) as ex:
        a, n = zip(*ex.map(work, [(o, e, g.to_dict("records"), cells) for e, g in m.groupby("ev")], chunksize=2))
    days = (m["close"].max() - m["close"].min()) / 86400
    print(f"{sum(x is not None for x in n)} of {len(n)} matches read, {sum(x or 0 for x in n)} goals or other big moves")
    return pd.concat(a, ignore_index=True), max(days, 1)


W = (5, 60)
DESIGNS = {f"{k}c, {lo}-{hi}s after a goal": dict(k=k / 100, window=(lo, hi)) for k in (1, 2, 3, 4, 6) for lo, hi in (W, (15, 60))}
DESIGNS |= {f"{k}c, 1s delay": dict(k=k / 100, window=W, lat=1.0) for k in (2, 4)} | {f"{k}c, placebo 5 min later": dict(k=k / 100, window=(305, 360)) for k in (2, 4)} | {"4c, 100 a quote, 200 net": dict(k=.04, window=W, size=100.0, net=200.0)}

if __name__ == "__main__":
    o, t0 = Path(sys.argv[2]), time.time()
    f, days = run(o, DESIGNS)
    f.to_parquet(o / "explore.parquet")
    for n in DESIGNS:
        x = f[f.cell == n]
        if x.ev.nunique() > 5:
            print(f"{n:28}{Q.line(x, days)}  ${(x.contracts * (x.m300 - x.price)).sum() / days:+.0f}/day at 5 min, ${(x.contracts * (x.payout - x.price)).sum() / days:+.0f} held")
    print(f"{time.time() - t0:.0f}s")
