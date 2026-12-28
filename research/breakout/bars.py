"""Regular price bars from the two kinds of data this study uses, in one shape. No decisions here.

- Kalshi: 1-minute bid / ask candles (fetch.py). No sizes, no taker side.
- Polymarket US: 10-second bars from the logged books and trades of research/orderflow (5 levels, taker side), with the other
  venue's price beside them (global Polymarket for esports, Kalshi for the other sports).

A bar holds what was known at its time t. `x_*` is the best quote an order decided at t would meet on arrival (next 1-minute close on
Kalshi, 0.7s later on Polymarket US) and is only for execution."""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "orderflow"))
import build as OB  # noqa: E402
import flow as F  # noqa: E402

LAT, MAX_SPREAD = 0.7, 0.10


@dataclass
class Bars:
    dt: float
    t: np.ndarray
    bid: np.ndarray                # best quotes at t; nan where missing
    ask: np.ndarray
    vol: np.ndarray                # contracts traded in (t - dt, t]
    x_bid: np.ndarray
    x_ask: np.ndarray
    x_qb: np.ndarray               # sizes at the arrival quotes; inf where unknown
    x_qa: np.ndarray
    end: float                     # trading ended
    result: float                  # YES payout, nan if unknown
    fee: float                     # taker fee rate
    maker_fee: float
    cum0: float = 0.0              # contracts traded before the first bar
    flow: np.ndarray | None = None  # taker buys minus sells in the bar
    om: np.ndarray | None = None   # the other venue's mid
    depth: np.ndarray | None = None
    px_lo: np.ndarray | None = None  # trade range in the bar (Kalshi), for resting orders
    px_hi: np.ndarray | None = None
    start: float = np.nan          # listed match start
    meta: dict = field(default_factory=dict)
    book: object = None
    tape: object = None

    def __post_init__(self):
        with np.errstate(invalid="ignore"):
            two = (self.bid > 0) & (self.ask < 1) & (self.ask > self.bid)
            self.mid = np.where(two, (self.bid + self.ask) / 2, np.nan)
            self.spread = np.where(two, self.ask - self.bid, np.nan)
            self.ok = two & (self.spread <= MAX_SPREAD + 1e-9) & (self.mid >= 0.03) & (self.mid <= 0.97)
        self.m = np.where(self.ok, self.mid, np.nan)             # what ranges are built from
        self.cum = self.cum0 + np.cumsum(self.vol)


def ffill(ts, x, t):
    return F.at(ts, x, t)


def kalshi(r, folder: Path) -> list[Bars]:
    """One Bars per downloaded segment (long-lived markets have two)."""
    c = pd.read_parquet(folder / f"{r.ticker}.parquet")
    if len(c) < 30:
        return []
    ts = c["ts"].to_numpy(float)
    cuts = [(ts[0], ts[-1])]
    if r.close - r.open > 14 * 86400:
        a = ts[ts <= r.open + 3 * 86400 + 60]
        b = ts[ts >= r.close - 11 * 86400]
        cuts = [(x[0], x[-1]) for x in (a, b) if len(x) >= 30]
    out = []
    for lo, hi in cuts:
        w = c[(ts >= lo) & (ts <= hi)]
        wt = w["ts"].to_numpy(float)
        t = np.arange(lo, min(hi, r.close) + 1, 60.0)
        bid, ask = (ffill(wt, w[k].to_numpy(float), t) for k in ("bid", "ask"))
        i = np.clip(np.round((wt - lo) / 60).astype(int), 0, len(t) - 1)
        vol, pl, ph = np.zeros(len(t)), np.full(len(t), np.nan), np.full(len(t), np.nan)
        np.add.at(vol, i, w["vol"].to_numpy(float))
        pl[i], ph[i] = w["px_lo"].to_numpy(float), w["px_hi"].to_numpy(float)
        nxt = lambda x: np.concatenate([x[1:], [np.nan]])
        inf = np.full(len(t), np.inf)
        before = max(r.volume - c["vol"][ts >= lo].sum(), 0.0) if lo > ts[0] else 0.0
        out.append(Bars(60.0, t, bid, ask, vol, nxt(bid), nxt(ask), inf, inf, r.close, float(r.result == "yes"), 0.07 * r.mult,
                        0.0175 * r.mult if "maker" in str(r.fee_type) else 0.0, before, px_lo=pl, px_hi=ph,
                        meta=dict(market=r.ticker, event=r.event, cat=r.cat, open=r.open, close=r.close, split_ts=r.close)))
    return out


def from_books(bk, tp, other, meta, start, downs) -> Bars | None:
    last = min(bk.end, bk.ts[-1])
    t = np.arange(max(start - 7200, bk.ts[0] + 10), last, 10.0)
    if len(t) < 60:
        return None
    t = t + 0.0
    look = lambda x, s: F.at(bk.ts, np.where(bk.open, x, np.nan), s)
    bid, ask = look(bk.bp[:, 0], t), look(bk.ap[:, 0], t)
    good = np.ones(len(t), bool)
    for d in downs:
        good &= OB.quiet(t, d)
    bid, ask = np.where(good, bid, np.nan), np.where(good, ask, np.nan)
    a = t + LAT
    om = None
    if other is not None and len(other.ts):
        om = np.where(F.at(other.ts, other.spread, t) <= 0.06 + 1e-9, F.at(other.ts, other.mid, t), np.nan)
    return Bars(10.0, t, bid, ask, tp.win(tp.cv, t, 10), look(bk.bp[:, 0], a), look(bk.ap[:, 0], a), look(bk.bq[:, 0], a), look(bk.aq[:, 0], a),
                bk.end, np.nan if bk.result is None else float(bk.result), 0.0695, 0.0, cum0=float(F.at(tp.ts, tp.cv, t[:1] - 10, 0.0)[0]), flow=tp.win(tp.csv, t, 10), om=om,
                depth=F.at(bk.ts, bk.bq.sum(1) + bk.aq.sum(1), t), start=start, meta=meta, book=bk, tape=tp)


def esports(slug, res, start, meta, out: Path, downs) -> Bars | None:
    g = pd.read_parquet(out / "tmp" / f"{slug}.us.parquet")
    bk = OB.us_book(list(g.itertuples(index=False, name=None)), res)
    if bk is None:
        return None
    tp = OB.tape(list(pd.read_parquet(out / "tmp" / f"{slug}.tr.parquet").itertuples(index=False, name=None)))
    gl = pd.read_parquet(out / "tmp" / f"{slug}.g.parquet")
    z = np.ones((len(gl), 1))
    other = F.Book(gl["ts"].to_numpy(float), gl[["bid"]].to_numpy(float), z, gl[["ask"]].to_numpy(float), z, np.ones(len(gl), bool), res, np.inf) if len(gl) else None
    return from_books(bk, tp, other, meta, start, downs)


def us_sport(l, res, downs) -> Bars | None:
    """Needs OB.init(mmk.db) in this process."""
    u = OB.rows("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? AND ts BETWEEN ? AND ? ORDER BY ts", l.slug, l.start_ts - 10800, l.start_ts + 8 * 3600)
    bk = OB.us_book(u, res)
    if bk is None:
        return None
    tp = OB.tape(OB.rows("SELECT ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY ts", l.slug))
    other = OB.k_book(l.k_long, np.nan if res is None else res, bk.end)
    return from_books(bk, tp, other, dict(market=l.slug, event=l.us_event, cat=l.grp, open=np.nan, close=bk.end, split_ts=l.start_ts), l.start_ts, downs)
