"""Adversarial audit of hedged quoting: the fill simulator with every assumption explicit.

RULE (fixed Dec 28 2026, before any audit result was computed)
The strategy is study.py's frozen rule and is never changed: 3c under global's mid, 10 a quote, 20 net, lean 1c, 0.25s, global mid 15-85c, spread <= 4c.
Data: the test matches (Dec 13-26, 373) and the second check (Dec 2-6, 320), pooled (693) and apart. The exploration days (Dec 7-12) are left out.
BASE = that rule with fills capped at the size traded, trades at the exchange's time, crossing quotes refused on arrival (attack.py's "the rule").
Fill ladder, each step harsher:
  F0 as reported (study.py's looser fills)
  F1 BASE: behind everything shown at our price when we arrive; later arrivals are behind us (price-time priority); cancellations ahead ignored
  F2 always last in line: whatever is shown at our price at the moment of the trade is ahead of us, whenever it arrived
  F3 touching never fills: only trades at a price beyond ours
  F4 always undercut: only trades 1c or more beyond F3 (someone sits at our price AND 1c better all the time)
  F5 F3, and others take half of what we would get
  F6 F4 with a 1s reaction
Reading, on the pooled matches, return held to the result, errors by match:
  "artifact" if F2 or F3 is <= 0; "depends on fills" if both are > 0 but F4 <= 0 or either has t < 2; "robust to the fill model" if F2, F3 and F4 are all > 0 with t >= 2.
The audit can't prove a real order would be filled: queue position and others' reactions to our quotes aren't in any data we have.
END RULE"""

from __future__ import annotations

import bisect
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "research" / "triangulation"), str(ROOT)]
import net as N  # noqa: E402

M = N.M
EPS = M.EPS
K, LEAN, SIZE, MAX_NET, MIN_FAIR = 0.03, 0.01, N.SIZE, 20, 0.15


def simulate(m, teams=None, lat=0.25, lat_down=None, past=0, last=False, share=1.0, max_net=MAX_NET, miss=0.0, freeze=(), premium_cut=0.0, quotes=None):
    """One match. past: 0 = trades at our price fill us after the queue, 1 = only beyond it, 2 = only 1c+ further. last: everyone at our price is
    always ahead. share: part of each fill we get. lat_down: a delay of their own for pulls and price cuts. miss: chance that such a request is
    lost. freeze: (from, to, kind) with kind "api" (nothing we send arrives) or "feed" (global's updates stop; quotes pulled after 20s of
    silence). premium_cut: sellers get this much more than they did. quotes: list that receives every resting quote's life."""
    teams = teams or [N.Fast(m, 0), N.Fast(m, 1)]
    rng = np.random.default_rng(int(m.cid[2:10], 16) if m.cid.startswith("0x") else 0)
    ev = [(g + lat, 0, t.j, g, 0.0) for t in teams for g in t.g_ts]
    if lat_down is not None:
        ev += [(g + lat_down, 0, t.j, g, 1.0) for t in teams for g in t.g_ts]
    for a, b, kind in freeze:
        ev += [(b + lat, 0, j, b, 0.0) for j in (0, 1)]                        # catch up when it is over
        if kind == "feed":
            ev += [(a + 20 + lat, 3, j, a, 0.0) for j in (0, 1) if a + 20 < b]
    for r in m.trades.itertuples():
        for t in teams:
            if (r.taker_side == "ORDER_SIDE_SELL") if t.long else (r.taker_side == "ORDER_SIDE_BUY"):
                ev.append((r.ts, 1, t.j, (r.price if t.long else round(1 - r.price, 4)) + premium_cut, r.qty))
    ev.sort(key=lambda e: (e[0], e[1]))
    quote, queue, left, held, info = [None, None], [0.0, 0.0], [0, 0], [0, 0], [None, None]
    ups, fills = [a for a, _ in m.up], []
    room = lambda j: max(0, max_net - (held[j] - held[1 - j]))
    frozen = lambda t: any(a <= t < b for a, b, _ in freeze)

    def end(j, when):
        if quotes is not None and info[j] is not None:
            quotes.append((m.cid, j, info[j]["t0"], when, info[j]["price"], info[j]["got"]))
        info[j] = None

    for when, kind, j, x, qty in ev:
        t = teams[j]
        if kind == 3:                                                          # the feed has been silent for 20s: pull
            end(j, when)
            quote[j] = None
        elif kind == 0:
            if freeze and frozen(x if x + lat == when else when):
                continue
            fair = t.fair(x)
            ok = fair is not None and MIN_FAIR <= fair <= 1 - MIN_FAIR and room(j) > 0
            if ok:
                i = bisect.bisect_right(ups, when) - 1
                target = M.floor_cent(fair - K - LEAN * max(0, held[j] - held[1 - j]) / max_net)
                ok = i >= 0 and when < m.up[i][1] and target >= 0.02
            if ok:
                state, _, ask = t.book(x)
                ok = state == "MARKET_STATE_OPEN" and ask is not None and target < ask - EPS
            down = quote[j] is not None and (not ok or target < quote[j] - EPS)
            if lat_down is not None and down != bool(qty):                     # one event for pulls and cuts, the other for the rest
                continue
            if down and miss and rng.random() < miss:
                continue
            if ok:
                ask = t.book(when)[2]
                ok = ask is not None and target < ask - EPS
            if not ok:
                end(j, when)
                quote[j] = None
                continue
            if quote[j] is None or abs(target - quote[j]) > EPS or left[j] == 0:
                end(j, when)
                levels = t.book(when)[1]
                quote[j], queue[j], left[j] = target, M.queue_at(levels, target), min(SIZE, room(j))
                best = levels[0][0] if levels else 0.0
                info[j] = dict(t0=when, price=target, got=0.0, rank="best alone" if target > best + EPS else "at the best" if target > best - EPS else "behind the best",
                               best=best, ahead=float(sum(q for p, q in levels if p > target - EPS)), levels=sum(p > target - EPS for p, _ in levels))
        else:
            q = quote[j]
            if q is None or left[j] <= 0 or x > q + EPS:
                continue
            if x < q - EPS:
                got = min(left[j], qty) if past < 2 or x < q - 0.01 - EPS else 0
            elif past:
                got = 0
            elif last:
                got = min(left[j], max(0.0, qty - max(queue[j], M.queue_at(t.book(when)[1], q))))
                queue[j] = max(queue[j] - qty, 0.0)
            else:
                queue[j] -= qty
                got = 0 if queue[j] >= 0 else min(left[j], -queue[j])
                queue[j] = max(queue[j], 0.0)
            got = min(got * share, room(j))
            if got > 1e-6:
                left[j] -= got
                held[j] += got
                z = info[j]
                z["got"] += got
                fills.append(dict(cid=m.cid, team=j, ts=when, price=q, contracts=got, rank=z["rank"], age=when - z["t0"], ahead=z["ahead"], levels=z["levels"], through=x < q - EPS))
    for j in (0, 1):
        end(j, m.g[0]["ts"].iloc[-1])
    return fills
