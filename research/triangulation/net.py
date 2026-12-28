"""Resting orders far below global's price on Polymarket US esports: simulated fills on the sub-second log.

    arch -x86_64 .venv/bin/python research/triangulation/net.py sim dev OUT ESPORTS_DIR depth|net     # -> net_dev_*.parquet

Events, queue, post-only check and fills are mm_sim.py's (join behind the size shown; below the five levels kept only trades through our
price fill; cancellations ahead of us ignored). `strict` corrects two flattering points of that model: a trade past our price fills us only up
to its own size, and a quote that would cross the book on arrival is rejected. Differences from mm_sim / mmk_sim: deeper levels, both teams bid at once (a buy of the
other team nets down on Polymarket US, so at most MAX_NET contracts are ever held), and a quote stays put while it is within BAND of
its target, which keeps its place in the queue and saves requests. `dev` = matches starting before Dec 13 2026."""

from __future__ import annotations

import bisect
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(Path(__file__).resolve().parent), str(ROOT)]
import mm_sim as M  # noqa: E402
from explore import SPLIT  # noqa: E402

KS = (0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.10, 0.12)
SIZE, MAX_NET, MIN_FAIR = 10, 20, 0.15
MARKS = (300, 1800)


class Fast(M.Team):
    """mm_sim.Team, but its book lookup is cached for the many quotes that need only the best ask."""


def simulate(m: M.Match, k: float, lat: float, band: float = 0.0, max_net: int = MAX_NET, min_fair: float = MIN_FAIR, skew: float = 0.0, through: bool = False, strict: bool = False, teams=None, stats: dict | None = None) -> list[dict]:
    teams = teams or [Fast(m, 0), Fast(m, 1)]
    ev = [(g + lat, 0, t.j, g, 0.0) for t in teams for g in t.g_ts]
    for r in m.trades.itertuples():
        for t in teams:
            if (r.taker_side == "ORDER_SIDE_SELL") if t.long else (r.taker_side == "ORDER_SIDE_BUY"):
                ev.append((r.ts, 1, t.j, r.price if t.long else round(1 - r.price, 4), r.qty))
    ev.sort(key=lambda e: (e[0], e[1]))
    quote, queue, left, held = [None, None], [0.0, 0.0], [0, 0], [0, 0]
    ups, sent, fills = [a for a, _ in m.up], [], []               # sent: when each request goes out
    room = lambda j: max(0, max_net - (held[j] - held[1 - j]))
    for when, kind, j, x, qty in ev:
        t = teams[j]
        if kind == 0:
            fair = t.fair(x)
            ok = fair is not None and min_fair <= fair <= 1 - min_fair and room(j) > 0
            if ok:
                i = bisect.bisect_right(ups, when) - 1
                target = M.floor_cent(fair - k - skew * max(0, held[j] - held[1 - j]) / max_net)      # lean away from what we already hold
                ok = i >= 0 and when < m.up[i][1] and target >= 0.02
            if ok:
                state, _, ask = t.book(x)
                ok = state == "MARKET_STATE_OPEN" and ask is not None and target < ask - M.EPS
            if not ok:
                sent += [when] * (quote[j] is not None)
                quote[j] = None
                continue
            if strict:                                            # post-only is judged when the order arrives
                ask = t.book(when)[2]
                if ask is None or target >= ask - M.EPS:
                    sent.append(when)
                    quote[j] = None
                    continue
            if quote[j] is None or abs(target - quote[j]) > band + M.EPS or left[j] == 0:
                sent.append(when)
                quote[j], queue[j], left[j] = target, M.queue_at(t.book(when)[1], target), min(SIZE, room(j))
        else:
            q = quote[j]
            if q is None or left[j] <= 0 or x > q + M.EPS:
                continue
            if x < q - M.EPS:
                got = min(left[j], qty) if strict else left[j]    # mm_sim fills everything left even when the trade past us was smaller
            else:
                queue[j] -= qty
                got = 0 if queue[j] >= 0 or through else min(left[j], -queue[j])      # through: only trades past our price fill us
                queue[j] = max(queue[j], 0.0)
            got = min(got, room(j)) if strict else int(math.floor(min(got, room(j))))      # fills are fractional on this exchange
            if got > 1e-6:
                left[j] -= got
                held[j] += got
                fills.append(dict(cid=m.cid, team=j, ts=when, price=q, contracts=got))
    if stats is not None:
        stats["sent"], stats["times"] = len(sent), sent
    return fills


def value(m: M.Match, f: list[dict]) -> list[dict]:
    """Adds the result and global's mid 5 / 30 minutes later (any spread or level; a missing bid is 0, a missing ask 1; the result once the
    log has ended), so decided matches are never dropped."""
    out = []
    for r in f:
        j = r["team"]
        g = m.g[j]
        pay = 0.5 if m.result == -1 else float(m.result == j)
        d = dict(r, payout=pay, start_ts=m.start_ts)
        ts = g["ts"].to_numpy(float)
        for h in MARKS:
            i = np.searchsorted(ts, r["ts"] + h, side="right") - 1
            b, a = g["bid"].iloc[i], g["ask"].iloc[i]
            d[f"m{h}"] = pay if r["ts"] + h > ts[-1] + 5 else ((0 if b != b else b) + (1 if a != a else a)) / 2
        out.append(d)
    return out


def load(es: Path, part: str, exchange_time: bool = False) -> list[M.Match]:
    L = pd.read_csv(es / "links.csv.gz")
    L = L[L["result"].notna() & {"dev": L["start_ts"] < SPLIT, "test": L["start_ts"] >= SPLIT, "all": True}[part]]
    rd = lambda f, key, keep: dict(list(pd.concat(c[c[key].isin(keep)] for c in pd.read_csv(es / f, chunksize=2_000_000)).sort_values("ts", kind="stable").groupby(key)))
    G, U, T = rd("g.csv.gz", "cid", set(L["cid"])), rd("us.csv.gz", "slug", set(L["slug"])), rd("ustr.csv.gz", "slug", set(L["slug"]))
    c = pd.read_csv(es / "conn.csv.gz")
    if exchange_time:                                              # when the trade happened, not when we heard of it: a pull has less time to land
        T = {k: x.assign(ts=x["ex_ts"].fillna(x["ts"])).sort_values("ts", kind="stable") for k, x in T.items()}
    up = M.up_intervals(c[c["feed"].notna()].astype({"ts": float}))      # the export ends with a "#done" line
    none = pd.DataFrame(columns=["ts", "price", "qty", "taker_side"])
    return [M.Match(r.cid, int(r.side0), int(r.result), float(r.start_ts), {j: G[r.cid][G[r.cid]["j"] == j].reset_index(drop=True) for j in (0, 1)}, U[r.slug], T.get(r.slug, none), up)
            for r in L.itertuples() if r.cid in G and r.slug in U]


def work(a):
    m, cells = a
    teams, out = [Fast(m, 0), Fast(m, 1)], []
    for k, lat, band, net, skew in cells:
        st, key = {}, dict(k=k, lat=lat, band=band, net=net, skew=skew)
        f = value(m, simulate(m, k, lat, band, net, skew=skew, teams=teams, stats=st))
        out += [dict(r, **key) for r in f] + [dict(cid=m.cid, start_ts=m.start_ts, contracts=0, sent=st["sent"], **key)]
    return out


def main():
    part, out, es = sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4])
    cells = {"depth": [(k, 0.25, 0.0, 20, 0.0) for k in KS] + [(k, 0.25, 0.01, 20, 0.0) for k in (0.04, 0.06, 0.08, 0.10)] + [(k, 1.0, 0.0, 20, 0.0) for k in (0.04, 0.06, 0.08, 0.10)],
             "net": [(k, 0.25, 0.0, n, s) for k in (0.02, 0.03, 0.04, 0.05) for n in (10, 20, 50) for s in (0.0, 0.01, 0.02)]}[sys.argv[5]]
    ms = load(es, part)
    print(len(ms), "matches", flush=True)
    with ProcessPoolExecutor(8) as ex:
        d = pd.DataFrame([r for x in ex.map(work, [(m, cells) for m in ms], chunksize=2) for r in x])
    d.to_parquet(out / f"net_{part}_{sys.argv[5]}.parquet")


if __name__ == "__main__":
    main()
