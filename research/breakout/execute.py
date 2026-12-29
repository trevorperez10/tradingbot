"""What a signal would have earned: marketable entry, time / stop / target exits, resting entries. Looks ahead by design.

Marketable: 10 contracts, limit one cent above the quote seen, filled at the arrival quote for at most the size shown there (size
unknown on Kalshi candles). Exits sell at the arrival bid with a second taker fee; contracts beyond the size shown go 1c worse;
no bid = held to the result. Values: mk_H = mid H after the signal, or the result once settled (what holding on is worth);
rt_H = cash from selling at H, after the exit fee; res = the result."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "orderflow"))
import flow as F  # noqa: E402

SIZE, SLIP = 10.0, 0.01
HK, HB = (15, 60, 360, 1440), (1, 5, 15, 60)                      # minutes
REST = {60.0: (2, 12), 10.0: None}


def marks(b):
    """Mid, or the middle of what is left when one side is empty; carried forward."""
    one = np.isfinite(b.bid) ^ np.isfinite(b.ask)
    x = np.where(np.isfinite(b.mid), b.mid, np.where(one, (np.nan_to_num(b.bid, nan=0.0) + np.where(np.isfinite(b.ask), b.ask, 1.0)) / 2, np.nan))
    ok = np.isfinite(x)
    return b.t[ok], x[ok]


def outcomes(b, sig: list[dict]) -> dict[str, np.ndarray]:
    i, d = np.array([s["i"] for s in sig]), np.array([s["d"] for s in sig])
    up, t, n = d > 0, b.t[i], len(b.t)
    mt, mx = marks(b)
    res = np.nan if np.isnan(b.result) else b.result
    done = np.inf if np.isnan(res) else b.end
    val = lambda s: np.where(s >= done, res, F.at(mt, mx, s))
    side = lambda v: np.where(up, v, 1 - v)
    seen = np.where(up, b.ask[i], 1 - b.bid[i])
    px = np.where(up, b.x_ask[i], 1 - b.x_bid[i])
    q = np.where(up, b.x_qa[i], b.x_qb[i])
    with np.errstate(invalid="ignore"):
        got = np.where((px <= seen + SLIP + 1e-9) & (px < 1) & (px > 0) & (d != 0), np.minimum(q, SIZE), 0.0)
    fee = lambda p: b.fee * p * (1 - p)

    def sell(j, cnt):
        """Cash per contract from selling at bar j, else the result."""
        late = j >= n
        j = np.minimum(j, n - 1)
        p = np.where(up, b.x_bid[j], 1 - b.x_ask[j])
        qq = np.where(up, b.x_qb[j], b.x_qa[j])
        none = late | ~np.isfinite(p) | (p <= 0) | (p >= 1)
        thin = np.clip(cnt - np.nan_to_num(qq), 0, None) / np.maximum(cnt, 1e-9)
        c = p - SLIP * np.where(cnt > 0, thin, 0) - fee(np.where(none, 0.5, p))
        return np.where(none, side(np.full(len(i), res if not np.isnan(res) else (mx[-1] if len(mx) else np.nan))), np.maximum(c, 0)), none

    out = dict(t=t, mid=b.mid[i], spread=b.spread[i], n=got, price=px, fee=fee(px), res=side(np.full(len(i), res)), qshown=q,
               cumvol=b.cum[i], left=b.end - t, since=t - (b.meta["open"] if b.dt == 60 else b.start))
    per = int(60 / b.dt)
    for h in (HK if b.dt == 60 else HB):
        out[f"mk{h}"] = side(val(t + 60 * h))
        out[f"rt{h}"], _ = sell(i + h * per, got)
    # stop: back through the far side of the range (breaks) or 2c beyond the broken edge again (failures). target: 1.5 widths, 3c+
    H = (HK if b.dt == 60 else HB)[-1] * per
    ex = np.zeros(len(i), int)
    for k, s in enumerate(sig):
        w = b.m[s["i"] + 1:s["i"] + 1 + H]
        if s["kind"] in ("break", "fail"):
            far = (s["lo"] if s["d"] > 0 else s["hi"]) if s["kind"] == "break" else (s["lo"] - 0.02 if s["d"] > 0 else s["hi"] + 0.02)
            with np.errstate(invalid="ignore"):
                x = np.flatnonzero((s["d"] * (w - far) <= 1e-9) | (s["d"] * (w - b.mid[s["i"]]) >= max(1.5 * s["width"], 0.03) - 1e-9))
            ex[k] = s["i"] + 1 + (x[0] if len(x) else H - 1)
        else:
            ex[k] = s["i"] + H
    out["st"], _ = sell(ex, got)
    out["st_min"] = (ex - i) * b.dt / 60
    out.update(rest(b, sig, i, d, up, t, val, side))
    return out


def rest(b, sig, i, d, up, t, val, side):
    """Resting entries: `j` joins the best bid of the side bought; `r` waits at the broken edge for a retest. Kalshi: live for 10
    minutes, filled only by a trade strictly through the price. Polymarket US: queue model of flow.resting (30s and 5 min)."""
    edge = np.array([(s["hi"] if s["d"] > 0 else s["lo"]) if s["kind"] == "break" else np.nan for s in sig], float)
    cent = np.where(up, np.floor(edge * 100 + 1e-6) / 100, np.ceil(edge * 100 - 1e-6) / 100)
    join = np.where(up, b.bid[i], b.ask[i])
    H, out, m = (360 if b.dt == 60 else 15), {}, len(i)
    for name, lim, ttl in (("j", join, 30.0), ("r", cent, 300.0)):
        cnt, tf = np.zeros(m), np.full(m, np.nan)
        if b.dt == 60:
            for k in np.flatnonzero(np.isfinite(lim) & (d != 0)):
                w = slice(i[k] + 2, i[k] + 12)
                with np.errstate(invalid="ignore"):
                    hit = np.flatnonzero(b.px_lo[w] < lim[k] - 1e-6 if up[k] else b.px_hi[w] > lim[k] + 1e-6)
                if len(hit):
                    cnt[k], tf[k] = SIZE, b.t[i[k] + 2 + hit[0]]
        else:
            F.TTL = ttl
            r = F.resting(b.book, b.tape, t, np.where(up, lim, np.nan), np.where(up, np.nan, lim))
            F.TTL = 30.0
            cnt, tf = np.where(up, r["p_buy_n"], r["p_sell_n"]), t + np.where(up, r["p_buy_t"], r["p_sell_t"])
        out[f"{name}_n"], out[f"{name}_px"] = cnt, np.where(up, lim, 1 - lim)
        out[f"{name}_fee"] = b.maker_fee * lim * (1 - lim)
        out[f"{name}_mk"] = np.where(cnt > 0, side(val(np.nan_to_num(tf) + 60 * H)), np.nan)
    return out
