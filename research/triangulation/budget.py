"""The frozen rule under one shared request budget: every match of a day is simulated together. Written after study.py's verdict.

    arch -x86_64 .venv/bin/python research/triangulation/budget.py test|first OUT ESPORTS_DIR

A changed target waits in a queue until the budget (RATE a second, burst RATE) has room; quotes that must come down or be pulled go first, and
a newer target replaces an older one still waiting. Each request lands LAT after it is sent. Strict fills, trades at the exchange's time."""

from __future__ import annotations

import bisect
import heapq
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net as N  # noqa: E402
import study as S  # noqa: E402

M = N.M
CELLS = {"no limit, 3c": dict(rate=1e9), "15 a second, 3c": {}, "15 a second, 3c, within 1c": dict(band=.01), "8 a second, 3c, within 1c": dict(rate=8, band=.01), "15 a second, 4c, within 1c": dict(k=.04, band=.01),
         "15 a second, 3c, within 1c, 0.5s": dict(band=.01, lat=.5), "15 a second, 4c, within 1c, 0.5s": dict(k=.04, band=.01, lat=.5),
         "same as line 3, 25 a quote, 50 net": dict(band=.01, size=25, max_net=50), "same as line 3, 50 a quote, 100 net": dict(band=.01, size=50, max_net=100)}


def simulate_day(ms, k=0.03, lat=0.25, rate=15, band=0.0, lean=0.01, max_net=20, size=N.SIZE):
    T = [N.Fast(m, j) for m in ms for j in (0, 1)]                    # quote q belongs to match q // 2, team q % 2
    ev = [(g, 1, q, 0.0, 0.0) for q, t in enumerate(T) for g in t.g_ts]
    for i, m in enumerate(ms):
        for r in m.trades.itertuples():
            for j in (0, 1):
                t = T[2 * i + j]
                if (r.taker_side == "ORDER_SIDE_SELL") if t.long else (r.taker_side == "ORDER_SIDE_BUY"):
                    ev.append((r.ts, 2, 2 * i + j, r.price if t.long else round(1 - r.price, 4), r.qty))
    ev.sort()
    n = len(T)
    ups = [a for a, _ in ms[0].up]
    quote, queue, left, held, intent = [None] * n, [0.0] * n, [0.0] * n, [0.0] * n, [None] * n
    wait, land, fills, seq, sent = {}, [], [], 0, 0                   # wait: quote -> (since, target); land: requests on their way
    tokens, last = float(min(rate, 1e6)), 0.0
    room = lambda q: max(0.0, max_net - (held[q] - held[q ^ 1]))

    def arrive(now):
        while land and land[0][0] <= now:
            when, _, q, target = heapq.heappop(land)
            if target is None:
                quote[q] = None
                continue
            state, levels, ask = T[q].book(when)
            if state != "MARKET_STATE_OPEN" or ask is None or target >= ask - M.EPS or room(q) <= 0:
                quote[q] = intent[q] = None
            else:
                quote[q], queue[q], left[q] = target, M.queue_at(levels, target), min(size, room(q))

    for when, kind, q, x, qty in ev:
        arrive(when)
        if kind == 1:
            m, t = ms[q // 2], T[q]
            fair = t.fair(when)
            i = bisect.bisect_right(ups, when) - 1
            target = None
            if fair is not None and N.MIN_FAIR <= fair <= 1 - N.MIN_FAIR and room(q) > 0 and i >= 0 and when < m.up[i][1]:
                target = M.floor_cent(fair - k - lean * max(0.0, held[q] - held[q ^ 1]) / max_net)
                target = None if target < 0.02 else target
            cur = intent[q]
            same = target == cur or (target is not None and cur is not None and abs(target - cur) <= band + M.EPS)
            if same and not (target is not None and left[q] <= 0 and quote[q] is not None):
                wait.pop(q, None)
            else:
                wait[q] = (wait[q][0] if q in wait else when, target)
            tokens, last = min(rate, tokens + (when - last) * rate), when
            while wait and tokens >= 1:
                down = lambda z: intent[z] is not None and (wait[z][1] is None or wait[z][1] < intent[z])
                z = min(wait, key=lambda z: (not down(z), wait[z][0]))
                target = wait.pop(z)[1]
                tokens, sent, seq = tokens - 1, sent + 1, seq + 1
                intent[z] = target
                heapq.heappush(land, (when + lat, seq, z, target))
        else:
            p = quote[q]
            if p is None or left[q] <= 0 or x > p + M.EPS:
                continue
            if x < p - M.EPS:
                got = min(left[q], qty)
            else:
                queue[q] -= qty
                got = 0 if queue[q] >= 0 else min(left[q], -queue[q])
                queue[q] = max(queue[q], 0.0)
            got = min(got, room(q))
            if got > 1e-6:
                left[q] -= got
                held[q] += got
                fills.append((q // 2, dict(cid=ms[q // 2].cid, team=q % 2, ts=when, price=p, contracts=got)))
    out = []
    for i, m in enumerate(ms):
        out += N.value(m, [f for a, f in fills if a == i])
    return out, sent


def work(a):
    ms, name = a
    f, sent = simulate_day(ms, **CELLS[name])
    return [dict(r, run=name) for r in f], name, sent


def daily(f):
    p = (f["contracts"] * (f["payout"] - f["price"])).groupby((f["start_ts"] // 86400).astype(int)).sum()
    c = (f.assign(p=f["contracts"] * (f["payout"] - f["price"])).sort_values("ts")["p"]).cumsum()
    by = (f["contracts"] * (f["payout"] - f["price"])).groupby(f["cid"]).sum()
    return f"{(p > 0).sum()} of {len(p)} days up, worst day ${p.min():+.0f}, worst match ${by.min():+.0f}, drawdown ${(c.cummax().clip(lower=0) - c).max():.0f}, total ${p.sum():+.0f}"


def main():
    part, out = sys.argv[1], Path(sys.argv[2])
    ms = N.load(Path(sys.argv[3]), "all" if part == "first" else part, exchange_time=True)
    days = (max(m.start_ts for m in ms) - min(m.start_ts for m in ms)) / 86400
    by = {}
    for m in ms:
        by.setdefault(int((m.start_ts - 6 * 3600) // 86400), []).append(m)
    jobs = sorted(((v, n) for v in by.values() for n in CELLS), key=lambda j: -sum(len(m.g[0]) for m in j[0]))
    with ProcessPoolExecutor(8) as ex:
        r = list(ex.map(work, jobs))
    d = pd.DataFrame([x for a, _, _ in r for x in a])
    d.to_parquet(out / f"budget_{part}.parquet")
    S.say(f"{part}: {len(ms)} matches\n{'':36}{'held to the result':34}{'30 min later':34}matches contracts $ a day  requests")
    for n in CELLS:
        f = d[d["run"] == n]
        S.say(f"  {n:34}{S.pct(S.q(f, 'payout')):34}{S.pct(S.q(f, 'm1800')):34}{f['cid'].nunique():4} {f['contracts'].sum():9,.0f} {(f['contracts'] * (f['payout'] - f['price'])).sum() / days:+6.1f} {sum(s for _, k, s in r if k == n):10,}   {daily(f)}")
    (out / f"report_budget_{part}.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    main()
