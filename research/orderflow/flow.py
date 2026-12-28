"""Order-flow features, forward labels and executable fills from the logged books. Pure numpy; no decisions here.

One row per market and grid time: every 10s from the listed start, every 60s in the 2 hours before it. Everything named in
SIGNALS uses data received at or before t. y* (labels), x_* (book at t + latency) and p_* (resting orders) look ahead by design
and are never signals. Signs: positive = pressure up on the market's YES / long side. Prices are in dollars.
"""

from __future__ import annotations

import json

import numpy as np

HORIZONS = (1, 5, 15, 60, 300, 900)
LATS = (0.7, 0.25, 2.0)
BASE = ["ret10", "ret60", "level", "spread"]
BOOK = ["imb1", "imb5", "imbw", "dimb", "imb_mean30", "micro"]
OFI = ["ofi10", "ofi60", "ofi_quote60"]
TRADE = ["tfi10", "tfi60", "run", "accel", "big", "absorbed", "moved"]
LIQ = ["withdraw", "withdraw_quote", "replenish"]
SPOOF = ["imb_aged", "imb_fleeting", "imb_far"]
CROSS = ["gap", "xret10", "xret60", "xofi60", "sumdev"]
SIGNALS = BOOK + OFI + TRADE + LIQ + SPOOF + CROSS
TTL, SIZE, EPS = 30.0, 10.0, 1e-9


def at(ts: np.ndarray, x: np.ndarray, t: np.ndarray, before: float = np.nan) -> np.ndarray:
    """Last x at or before t."""
    if not len(ts):
        return np.full(len(t), before)
    i = np.searchsorted(ts, t, side="right") - 1
    return np.where(i >= 0, x[np.maximum(i, 0)], before)


def parse_levels(col: list) -> tuple[np.ndarray, np.ndarray]:
    """JSON level lists -> (prices, sizes), each n x 5, nan / 0 where missing."""
    data = json.loads("[" + ",".join(c or "[]" for c in col) + "]")
    n = np.array([min(len(r), 5) for r in data])
    p, q = np.full((len(data), 5), np.nan), np.zeros((len(data), 5))
    if n.sum():
        flat = np.array([lv[:2] for r in data for lv in r[:5]], dtype=float)
        row = np.repeat(np.arange(len(data)), n)
        k = np.arange(len(row)) - np.repeat(np.concatenate([[0], np.cumsum(n)[:-1]]), n)
        p[row, k], q[row, k] = flat[:, 0], flat[:, 1]
    return p, q


class Book:
    """ts, bid / ask prices and sizes (n x L, best first), open flag; `result` marks it after `end`."""

    def __init__(self, ts, bp, bq, ap, aq, is_open, result, end):
        self.ts, self.bp, self.bq, self.ap, self.aq, self.open = ts, bp, bq, ap, aq, is_open
        b, a = bp[:, 0], ap[:, 0]
        two = is_open & ~np.isnan(b) & ~np.isnan(a) & (a > b)
        self.mid = np.where(two, (a + b) / 2, np.nan)
        self.spread = np.where(two, a - b, np.nan)
        one = is_open & (np.isnan(b) ^ np.isnan(a))                      # nearly decided: missing bid = 0, missing ask = 1
        mark = np.where(one, (np.nan_to_num(b, nan=0.0) + np.where(np.isnan(a), 1.0, a)) / 2, self.mid)
        ok = ~np.isnan(mark)
        self.mts, self.mark = ts[ok], mark[ok]
        self.result, self.end = result, end

    def value(self, t: np.ndarray) -> np.ndarray:
        v = at(self.mts, self.mark, t)
        return v if self.result is None or np.isnan(self.result) else np.where(t >= self.end, self.result, v)

    def ofi(self) -> np.ndarray:
        """Cont-Kukanov-Stoikov event contributions at the best quotes, cumulated."""
        if len(self.ts) < 2:
            return np.zeros(len(self.ts))
        b, a = np.nan_to_num(self.bp[:, 0], nan=0.0), np.nan_to_num(self.ap[:, 0], nan=1.0)
        qb, qa = self.bq[:, 0], self.aq[:, 0]
        e = (np.where(b[1:] >= b[:-1] - EPS, qb[1:], 0) - np.where(b[1:] <= b[:-1] + EPS, qb[:-1], 0)
             - np.where(a[1:] <= a[:-1] + EPS, qa[1:], 0) + np.where(a[1:] >= a[:-1] - EPS, qa[:-1], 0))
        return np.concatenate([[0.0], np.cumsum(e)])


class Tape:
    def __init__(self, ts, sign, qty, price):
        o = np.argsort(ts, kind="stable")
        self.ts, self.sign, self.qty, self.price = ts[o], sign[o].astype(float), qty[o], price[o]
        self.csv, self.cv = np.cumsum(self.sign * self.qty), np.cumsum(self.qty)
        self.cb, self.cn = np.cumsum(np.where(self.sign > 0, self.qty, 0)), np.arange(1.0, len(ts) + 1)
        n = len(ts)
        if n:
            brk = np.concatenate([[True], self.sign[1:] != self.sign[:-1]])
            start = np.maximum.accumulate(np.where(brk, np.arange(n), 0))
            self.runlen = self.sign * np.minimum(np.arange(n) - start + 1, 10)
            blocks = np.array([np.median(self.qty[max(0, i - 200):i]) if i >= 20 else np.inf for i in range(0, n, 20)])
            self.cbig = np.cumsum(self.sign * (self.qty >= 5 * np.repeat(blocks, 20)[:n]))   # vs the previous 200 trades
        else:
            self.runlen = self.cbig = np.zeros(0)

    def win(self, c, t, w):
        return at(self.ts, c, t, 0.0) - at(self.ts, c, t - w, 0.0)


def imb(b, a):
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(a + b > 0, (b - a) / (a + b), 0.0)


def size_at(book: Book, side: str, price: np.ndarray, t: np.ndarray) -> np.ndarray:
    p, q = (book.bp, book.bq) if side == "b" else (book.ap, book.aq)
    i = np.searchsorted(book.ts, t, side="right") - 1
    ok = i >= 0
    i = np.maximum(i, 0)
    return np.where(ok, np.where(np.abs(p[i] - price[:, None]) < 1e-6, q[i], 0).sum(1), 0.0)


def features(bk: Book, tp: Tape, t: np.ndarray, other: Book | None) -> dict[str, np.ndarray]:
    i = np.maximum(np.searchsorted(bk.ts, t, side="right") - 1, 0)
    j = np.maximum(np.searchsorted(bk.ts, t - 10, side="right") - 1, 0)
    k = np.maximum(np.searchsorted(bk.ts, t - 60, side="right") - 1, 0)
    mid, spr = bk.mid[i], bk.spread[i]
    b1, a1, qb, qa = bk.bp[i, 0], bk.ap[i, 0], bk.bq[i, 0], bk.aq[i, 0]
    b5, a5 = bk.bq.sum(1), bk.aq.sum(1)
    i1 = imb(bk.bq[:, 0], bk.aq[:, 0])
    f = {"mid": mid, "spread": spr, "level": mid - 0.5, "bid": b1, "ask": a1, "qb": qb, "qa": qa, "depth": b5[i] + a5[i]}
    f["ret10"], f["ret60"] = mid - at(bk.mts, bk.mark, t - 10), mid - at(bk.mts, bk.mark, t - 60)
    f["imb1"], f["imb5"] = i1[i], imb(b5[i], a5[i])
    wb = np.nansum(bk.bq[i] * np.exp(-np.abs(mid[:, None] - bk.bp[i]) / 0.01), 1)
    wa = np.nansum(bk.aq[i] * np.exp(-np.abs(bk.ap[i] - mid[:, None]) / 0.01), 1)
    f["imbw"], f["dimb"] = imb(wb, wa), i1[i] - i1[j]
    f["imb_mean30"] = np.mean([at(bk.ts, i1, t - s, 0.0) for s in range(0, 31, 3)], 0)
    f["micro"] = i1[i] * spr / 2
    ofi = bk.ofi()
    d1 = np.maximum((qb + qa + bk.bq[k, 0] + bk.aq[k, 0]) / 4, 1.0)
    o10, o60 = ofi[i] - ofi[j], ofi[i] - ofi[k]
    s10, s60, v60 = tp.win(tp.csv, t, 10), tp.win(tp.csv, t, 60), tp.win(tp.cv, t, 60)
    n60, n300 = tp.win(tp.cn, t, 60), tp.win(tp.cn, t, 300)
    f["ofi10"], f["ofi60"], f["ofi_quote60"] = (np.clip(x / d1, -5, 5) for x in (o10, o60, o60 - s60))
    f["tfi10"] = np.clip(s10 / d1, -5, 5)
    r60 = np.where(v60 > 0, s60 / np.maximum(v60, EPS), 0.0)
    f["tfi60"], f["n60"], f["v60"] = r60, n60, v60
    f["run"] = np.where(n60 > 0, at(tp.ts, tp.runlen, t, 0.0), 0.0)
    f["accel"] = r60 * np.log1p(n60 / np.maximum(n300 / 5, 0.2))
    f["big"] = np.clip(tp.win(tp.cbig, t, 60), -5, 5)
    still = np.abs(f["ret60"]) < 0.005
    f["absorbed"], f["moved"] = np.where(still, r60, 0), np.where(~still & (np.sign(f["ret60"]) == np.sign(r60)), r60, 0)
    buy10 = tp.win(tp.cb, t, 10)
    sell10, buy60 = tp.win(tp.cv, t, 10) - buy10, tp.win(tp.cb, t, 60)
    lr = lambda now, was: np.log((now + 5) / (np.maximum(was, 0) + 5))
    f["withdraw"] = np.clip(lr(b5[i], b5[j]) - lr(a5[i], a5[j]), -3, 3)
    f["withdraw_quote"] = np.clip(lr(b5[i], b5[j] - sell10) - lr(a5[i], a5[j] - buy10), -3, 3)
    sell60 = v60 - buy60
    ra, rb = (a5[i] - np.maximum(a5[k] - buy60, 0)) / (a5[k] + 5), (b5[i] - np.maximum(b5[k] - sell60, 0)) / (b5[k] + 5)
    f["replenish"] = np.clip(np.where(s60 > 0, -ra, np.where(s60 < 0, rb, 0.0)), -3, 3)
    back = [t - s for s in (0, 1, 2, 4, 7, 10)]
    old_b, old_a = (np.min([size_at(bk, s, p, x) for x in back], 0) for s, p in (("b", b1), ("a", a1)))
    f["imb_aged"] = imb(old_b, old_a)
    f["imb_fleeting"] = imb(qb - old_b, qa - old_a)
    f["imb_far"] = imb(b5[i] - qb, a5[i] - qa)
    f["fleet_share"] = np.where(qb + qa > 0, 1 - (old_b + old_a) / np.maximum(qb + qa, EPS), 0)
    for c in ("gap", "xret10", "xret60", "xofi60"):
        f[c] = np.full(len(t), np.nan)
    if other is not None and len(other.ts):
        om, osp = at(other.ts, other.mid, t), at(other.ts, other.spread, t)
        good = osp <= 0.06 + EPS
        f["gap"] = np.where(good, om - mid, np.nan)
        for w, c in ((10, "xret10"), (60, "xret60")):
            f[c] = np.where(good, om - at(other.mts, other.mark, t - w), np.nan)
        cum, dep = other.ofi(), at(other.ts, (other.bq[:, 0] + other.aq[:, 0]) / 2, t)
        f["xofi60"] = np.where(good, np.clip((at(other.ts, cum, t, 0.0) - at(other.ts, cum, t - 60, 0.0)) / np.maximum(dep, 1), -5, 5), np.nan)
    f["sumdev"] = np.zeros(len(t))
    return f


def labels(bk: Book, t: np.ndarray, mid: np.ndarray) -> dict[str, np.ndarray]:
    return {f"y{h}": bk.value(t + h) - mid for h in HORIZONS}


def arrivals(bk: Book, t: np.ndarray) -> dict[str, np.ndarray]:
    """Best quotes when an order sent at t reaches the exchange."""
    out = {}
    for lat in LATS:
        i = np.maximum(np.searchsorted(bk.ts, t + lat, side="right") - 1, 0)
        for n, x in (("bid", bk.bp[:, 0]), ("ask", bk.ap[:, 0]), ("qb", bk.bq[:, 0]), ("qa", bk.aq[:, 0])):
            out[f"x_{n}_{lat}"] = np.where(bk.open[i], x[i], np.nan)
    return out


def resting(bk: Book, tp: Tape, t: np.ndarray, bid: np.ndarray, ask: np.ndarray, lat: float = LATS[0]) -> dict[str, np.ndarray]:
    """SIZE contracts joined at the best bid (buy) or best ask (sell) seen at t, live from t + lat for TTL seconds. Queue = all
    size shown at that price on arrival, and only trades shorten it (cancellations ahead of us are ignored, conservative).
    Filled by takers' volume at our price beyond the queue, or in full by a trade through our price. Post-only: no order if
    it would cross on arrival. Gives contracts filled, the time of the last fill and the value 60 / 300 / 900s after it."""
    out = {}
    for side, px, sgn in (("buy", bid, 1), ("sell", ask, -1)):
        n, tf = np.zeros(len(t)), np.full(len(t), np.nan)
        s = t + lat
        opp = at(bk.ts, np.where(bk.open, (bk.ap if sgn > 0 else bk.bp)[:, 0], np.nan), s)
        with np.errstate(invalid="ignore"):
            ok = ~np.isnan(px) & (np.isnan(opp) | (sgn * (opp - px) > EPS))
        q = size_at(bk, "b" if sgn > 0 else "a", px, s)
        lo, hi = np.searchsorted(tp.ts, s, side="right"), np.searchsorted(tp.ts, s + TTL, side="right")
        for m in np.flatnonzero(ok & (hi > lo)):
            w = slice(lo[m], hi[m])
            hit = tp.sign[w] == -sgn
            d = sgn * (tp.price[w] - px[m])
            here = np.cumsum(np.where(hit & (np.abs(d) < 1e-6), tp.qty[w], 0)) - q[m]
            got = np.clip(here, 0, SIZE)
            got[np.maximum.accumulate(hit & (d < -1e-6))] = SIZE
            if got[-1] > 0:
                n[m], tf[m] = got[-1], tp.ts[w][np.argmax(got >= got[-1] - EPS)]
        out[f"p_{side}_n"], out[f"p_{side}_t"], out[f"p_{side}_ok"] = n, tf - t, ok.astype(float)
        for h in (60, 300, 900):
            out[f"p_{side}_v{h}"] = np.where(n > 0, bk.value(np.where(n > 0, tf, 0) + h), np.nan)
    return out


def grid(start: float, first: float, last: float) -> np.ndarray:
    pre = np.arange(max(start - 7200, first + 60), min(start, last), 60.0)
    return np.concatenate([pre, np.arange(max(start, first + 60), last, 10.0)])
