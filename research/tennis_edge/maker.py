"""Tennis: resting bids on both players on Polymarket US, many designs on the DEV matches. Simulated fills (engine.c = net.py's strict model).

    arch -x86_64 .venv/bin/python research/tennis_edge/maker.py OUT dev [check]
"""
import ctypes
import pickle
import platform
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "triangulation"), str(HERE.parents[1])]
from look import at, kalshi  # noqa: E402
import mm_sim as M  # noqa: E402

LIB = "/var/tmp/tennis_edge/engine.dylib"
P = ctypes.POINTER(ctypes.c_double)


def lib():
    if not hasattr(lib, "l"):
        lib.l = ctypes.CDLL(LIB)
    return lib.l


def engine(e, b, t, band=0.01, skew=0.01, net=20.0, size=10.0, through=0):
    e, b, t = (np.ascontiguousarray(x, dtype=np.float64) for x in (e, b, t))
    cap, sent = 20000, ctypes.c_long(0)
    o = np.empty((cap, 4))
    p = lambda x: x.ctypes.data_as(P)
    n = lib().run(p(e), len(e), p(b), len(b), p(t), len(t), *(ctypes.c_double(x) for x in (band, skew, net, size)), through, p(o), cap, ctypes.byref(sent))
    return o[:n].copy(), sent.value


class Book:
    """A match's signals at every moment either venue changes (receive times), player 0's side."""

    def __init__(self, d, ups):
        self.d, u, k = d, d["us"], kalshi(d)
        ts = self.ts = np.union1d(k["ts"], u[:, 0])
        g = lambda t, x: at(t, x, ts)
        self.kb, self.ka = g(k["ts"], k["bid"]), g(k["ts"], k["ask"])
        self.ub, self.ua, self.uqb, self.uqa = (g(u[:, 0], u[:, c]) for c in (2, 12, 7, 17))
        self.K = np.where((self.ka - self.kb <= .04 + 1e-9) & (self.ka > self.kb), (self.ka + self.kb) / 2, np.nan)
        self.U = np.where((self.ua - self.ub <= .04 + 1e-9) & (self.ua > self.ub), (self.ua + self.ub) / 2, np.nan)
        self.imb = (self.uqb - self.uqa) / (self.uqb + self.uqa)
        self.live = ts >= d["start"]
        i = np.searchsorted([a for a, _ in ups], ts, side="right") - 1
        self.up = (i >= 0) & (ts < np.array([b for _, b in ups])[np.maximum(i, 0)])
        self.k = k
        self.mid = (np.nan_to_num(self.ub) + np.nan_to_num(self.ua, nan=1)) / 2
        j = ts[np.abs(self.mid - at(ts, self.mid, ts - 1.0)) >= .02 - 1e-9]          # jumps: 2c+ within a second on Polymarket US
        self.jt = j[np.r_[True, np.diff(j) > 3]] if len(j) else j
        i = np.searchsorted(self.jt, ts, side="right") - 1
        self.since = np.where(i >= 0, ts - self.jt[np.maximum(i, 0)], 1e3) if len(j) else np.full(len(ts), 1e3)
        D = g(u[:, 0], np.nansum(u[:, 7:12], 1) + np.nansum(u[:, 17:22], 1))         # contracts on the five best levels of both sides
        s = np.arange(ts[0], ts[-1] + 1, 5.0)
        self.dep = D / np.maximum(at(s, pd.Series(at(ts, D, s)).rolling(24, min_periods=6).median().to_numpy(), ts), 1)

    def past(self, x, h):
        return at(self.ts, np.nan_to_num(x, nan=np.nan), self.ts - h)

    def marks(self, f):
        k, u, d = self.k, self.d["us"], self.d
        end = min(k["ts"][-1], u[-1, 0])
        out = pd.DataFrame(f, columns=["ts", "j", "price", "contracts"])
        for h in (5, 60, 300, 1800):
            m = (at(self.ts, (self.kb + self.ka) / 2, out.ts + h) + at(self.ts, (np.nan_to_num(self.ub) + np.nan_to_num(self.ua, nan=1)) / 2, out.ts + h)) / 2
            m = np.where(out.ts + h <= end + 5, m, d["pay"])
            out[f"m{h}"] = np.where(out.j == 0, m, 1 - m)
        out["payout"] = np.where(out.j == 0, d["pay"], 1 - d["pay"])
        out["since"], out["dep"] = at(self.ts, self.since, out.ts - 1e-3), at(self.ts, self.dep, out.ts - .3)
        return out.assign(ev=d["ev"], tour=d["tour"], start=d["start"])


def roi(f, col="payout"):
    c = f.contracts * f.price
    p = f.contracts * f[col] - c
    r = p.sum() / c.sum()
    e = (p - r * c).groupby(f.ev).sum()
    se = np.sqrt((e ** 2).sum()) / c.sum()
    return r, se


def line(f, days):
    s = f"{f.ev.nunique():4}m {f.contracts.sum() / days:7,.0f}/day "
    for c in ("m5", "m300", "m1800", "payout"):
        r, se = roi(f, c)
        s += f" {c} {100 * r:+5.2f}% ({r / se:+4.1f})"
    return s


def ups(o):
    c = pd.read_parquet(o / "conn.parquet")
    return M.up_intervals(c.assign(feed=c["feed"].replace({"kalshi": "global"})))


def build_lib():
    Path(LIB).parent.mkdir(parents=True, exist_ok=True)                          # /var/tmp is emptied by a restart
    subprocess.run(["clang", "-O2", "-arch", platform.machine(), "-shared", "-o", LIB, str(HERE / "engine.c"), "-lm"], check=True)


def quotes(x: Book, c: dict):
    """(event array) for one design: fair by `anchor`, `k` under it, optional rules."""
    K, U = x.K, x.U
    A = dict(K=(K, K), U=(U, U), avg=((K + U) / 2,) * 2, low=(np.fmin(K, U), np.fmax(K, U)))[c["anchor"]]
    if c["anchor"] == "low":
        A = (np.where(np.isnan(K) | np.isnan(U), np.nan, A[0]), np.where(np.isnan(K) | np.isnan(U), np.nan, A[1]))
    lean = c.get("imb", 0) * np.nan_to_num(x.imb)
    r0, r1 = A[0] + lean - c["k"], 1 - A[1] - lean - c["k"]
    ok = x.up & (A[0] >= .15 - 1e-9) & (A[0] <= .85 + 1e-9)
    if c.get("live", 1) == 2:
        ok &= ~x.live
    elif c.get("live", 1):
        ok &= x.live
    if c.get("best"):                                             # never better than joining the best bid
        r0, r1 = np.fmin(r0, x.ub), np.fmin(r1, 1 - x.ua)
    if c.get("calm"):                                             # no quote for a while after a move
        mid = (K + U) / 2
        ok &= ~(np.abs(mid - x.past(mid, c["calm"])) >= .02 - 1e-9)
    if c.get("agree"):                                            # both venues within this of each other
        ok &= np.abs(K - U) <= c["agree"] + 1e-9
    ts = x.ts
    if c.get("window"):                                           # only this long after a jump; the clock runs out between updates too
        lo, hi = c["window"]
        extra = np.concatenate([x.jt + lo, x.jt + hi])
        ts = np.union1d(x.ts, extra)
        i = np.searchsorted(x.ts, ts, side="right") - 1
        r0, r1, ok, dep = (np.where(i >= 0, v[np.maximum(i, 0)], np.nan) for v in (r0, r1, ok.astype(float), x.dep))
        n = np.searchsorted(x.jt, ts, side="right") - 1
        since = np.where(n >= 0, ts - x.jt[np.maximum(n, 0)], 1e3) if len(x.jt) else np.full(len(ts), 1e3)
        ok = (ok == 1) & (since >= lo) & (since < hi)
    else:
        dep = x.dep
    if c.get("deep"):                                             # the book still holds this share of its usual size
        ok = ok & (dep >= c["deep"])
    r0, r1 = np.where(ok, r0, np.nan), np.where(ok, r1, np.nan)
    e = np.column_stack([ts + c.get("lat", .25), r0, r1])
    same = np.r_[False, np.all((e[1:, 1:] == e[:-1, 1:]) | (np.isnan(e[1:, 1:]) & np.isnan(e[:-1, 1:])), axis=1)]
    return e if c.get("every") else e[~same]


def work(a):
    f, cells, up = a
    d = pickle.loads(Path(f).read_bytes())
    if not len(d["tr"]):
        return []
    x, out = Book(d, up), []
    for name, c in cells.items():
        r, sent = engine(quotes(x, c), d["us"], d["tr"], **{k: c[k] for k in ("band", "skew", "net", "size", "through") if k in c})
        if len(r):
            out.append(x.marks(r).assign(cell=name, sent=sent))
    return out


def grid(o, part, cells, n=None):
    build_lib()
    up, fs = ups(o), sorted((o / part).glob("*.pkl"))[:n]
    with ProcessPoolExecutor(8) as ex:
        return pd.concat([y for x in ex.map(work, [(f, cells, up) for f in fs], chunksize=4) for y in x], ignore_index=True)


def check(o, part):
    """The C engine against net.simulate on the frozen rule (Kalshi's own market as the leader)."""
    import json
    import net as N
    build_lib()
    up, a, b, n = ups(o), 0.0, 0.0, 0
    for f in sorted((o / part).glob("*.pkl"))[::60]:
        d = pickle.loads(f.read_bytes())
        u, lv = d["us"], lambda r, i: json.dumps([[p, q] for p, q in zip(r[i:i + 5], r[i + 5:i + 10]) if p == p])
        us = pd.DataFrame(dict(ts=u[:, 0], state=np.where(u[:, 1] == 1, "MARKET_STATE_OPEN", "X"), bids=[lv(r, 2) for r in u], asks=[lv(r, 12) for r in u]))
        tr = pd.DataFrame(d["tr"], columns=["ts", "price", "qty", "s"]).assign(taker_side=lambda t: np.where(t.s == 1, "ORDER_SIDE_BUY", "ORDER_SIDE_SELL"))
        k = d["k0"]
        fr = pd.DataFrame(dict(ts=k[:, 0], bid=k[:, 1], ask=k[:, 3]))
        m = M.Match(d["slug"], 0, int(d["pay"] < .5), d["start"], {0: fr, 1: pd.DataFrame(dict(ts=fr.ts, bid=1 - fr.ask, ask=1 - fr.bid))}, us, tr, up)
        s = pd.DataFrame(N.simulate(m, .03, .25, band=.01, max_net=20, skew=.01, strict=True))
        x = Book(d, up)
        x.K, x.live = np.where((k[:, 3] - k[:, 1] <= .04 + 1e-9), (k[:, 1] + k[:, 3]) / 2, np.nan), None
        x.K = at(k[:, 0], x.K, x.ts)
        keep = np.isin(x.ts, k[:, 0])
        e = quotes(x, dict(anchor="K", k=.03, live=0, every=1))[keep]
        r, _ = engine(e, u, d["tr"])
        n += 1
        ca, cb = (s.contracts.sum(), (s.contracts * s.price).sum()) if len(s) else (0, 0), (r[:, 3].sum(), (r[:, 3] * r[:, 2]).sum())
        a, b = a + ca[0], b + cb[0]
        print(d["slug"][:44], "net.py %.1f $%.2f | C %.1f $%.2f" % (*ca, *cb))
    print(f"{n} markets: {a:.0f} vs {b:.0f} contracts")


if __name__ == "__main__":
    o, part = Path(sys.argv[1]), sys.argv[2]
    check(o, part)
