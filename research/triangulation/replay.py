"""Does the live two-sided code (mm_live.Engine with HEDGED limits) do what the tested simulation did? Replays the recorded data through it.

    arch -x86_64 .venv/bin/python research/triangulation/replay.py first|test OUT ESPORTS_DIR

Same matches, books, trades and delay as budget.py's "15 a second, 3c, within 1c" (the forward rule). Known differences of the live code: one
request at a time per side, a 1s pause after a refusal, whole contracts per quote, caps, and it also looks again when the US book changes."""

from __future__ import annotations

import dataclasses
import heapq
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import budget as B  # noqa: E402
import net as N  # noqa: E402
import study as S  # noqa: E402
import mm_live as L  # noqa: E402

CELL = B.CELLS["15 a second, 3c, within 1c"]


def replay(ms, delay=0.25):
    e = L.Engine(dataclasses.replace(L.HEDGED, stop_file="/nonexistent"))
    e.set_links([dict(cid=m.cid, slug=m.cid, side0=m.side0, start_ts=m.start_ts) for m in ms])
    lv = lambda x: [tuple(z) for z in json.loads(x or "[]")]
    nn = lambda x: None if x != x else x
    ev = []
    for m in ms:
        for j in (0, 1):
            ev += [(t, 1, (m.cid, j), nn(b), nn(a)) for t, b, a in zip(m.g[j]["ts"], m.g[j]["bid"], m.g[j]["ask"])]
        ev += [(r.ts, 0, m.cid, r, None) for r in m.us.itertuples()]
        ev += [(r.ts, 2, m.cid, r, None) for r in m.trades.itertuples()]
    ev += [(max(a, 0), 3, None, True, None) for a, _ in ms[0].up] + [(b, 3, None, False, None) for _, b in ms[0].up if b < 1e18]
    ev.sort(key=lambda x: (x[0], x[1]))
    since, land, fills, seq, sent, waits = {}, [], [], 0, 0, []

    def arrive(now):
        nonlocal seq
        while land and land[0][0] <= now:
            when, _, key, a = heapq.heappop(land)
            ok = e.lands(key, a)
            e.done(key, a, ok, "s", None if ok else 400, when)
            if ok and a["kind"] != "pull":
                e.join_queue(key)
            elif not ok:
                e.quotes.pop(key, None)
            since.setdefault(key, when)

    def send(now):
        nonlocal seq, sent
        for key, a, t0 in e.schedule(since, now):
            seq, sent = seq + 1, sent + 1
            waits.append(now - t0)
            heapq.heappush(land, (now + delay, seq, key, a))

    clock = 0.0
    for when, kind, ref, x, y in ev:
        while True:                                                  # between recorded events the live loop keeps waking up
            idle = [k for k in since if k not in e.busy]
            nxt = min([x[0] for x in land[:1]] + [clock + 0.05] * bool(idle), default=when)
            if nxt >= when or not (land or idle):
                break
            clock = nxt
            arrive(clock)
            send(clock)
        clock = when
        arrive(when)
        if kind == 0:
            e.us[ref] = {"state": x.state, "bids": lv(x.bids), "offers": lv(x.asks)}
            for j in (0, 1):
                since.setdefault((ref, j), when)
        elif kind == 1:
            if e.g.get(ref) != (x, y):
                e.g[ref] = (x, y)
                since.setdefault(ref, when)
        elif kind == 2:
            for key, got, price in e.shadow_trade(ref, x.price, x.qty, x.taker_side):
                e.fill(key, got, price)
                fills.append(dict(cid=key[0], team=key[1], ts=when, price=price, contracts=got))
                since.update({k: when for k in (key, (key[0], 1 - key[1])) if k not in since})
        else:
            e.feeds = {"global": x, "us": x}
            since.update({k: when for k in e.keys() if k not in since})
        send(when)
    by = {m.cid: m for m in ms}
    return [r for f in fills for r in N.value(by[f["cid"]], [f])], sent, waits


def work(a):
    ms, name = a
    if name == "tested simulation":
        f, sent = B.simulate_day(ms, **CELL)
        w = []
    else:
        f, sent, w = replay(ms)
    return [dict(r, run=name) for r in f], name, sent, w


def main():
    part, out = sys.argv[1], Path(sys.argv[2])
    ms, by = N.load(Path(sys.argv[3]), "all" if part == "first" else part, exchange_time=True), {}
    for m in ms:
        by.setdefault(int((m.start_ts - 6 * 3600) // 86400), []).append(m)
    with ProcessPoolExecutor(8) as ex:
        r = list(ex.map(work, [(v, n) for v in by.values() for n in ("live code", "tested simulation")]))
    d = pd.DataFrame([x for a, *_ in r for x in a])
    d.to_parquet(out / f"replay_{part}.parquet")
    for n in ("tested simulation", "live code"):
        f = d[d["run"] == n]
        s, a, b = S.pairs(f)
        S.say(f"{n:18} held {S.pct(S.q(f, 'payout'))}  30 min {S.pct(S.q(f, 'm1800'))}  {f['cid'].nunique()} matches, {f['contracts'].sum():,.0f} contracts, {s:.0%} paired, {sum(z[2] for z in r if z[1] == n):,} requests  {B.daily(f)}")
    w = pd.Series([x for z in r for x in z[3]])
    S.say(f"live code: wait before sending, 95% under {w.quantile(.95):.2f}s, 99% under {w.quantile(.99):.2f}s, over 1s {(w > 1).mean():.1%}")
    p = d.assign(pnl=d["contracts"] * (d["payout"] - d["price"])).pivot_table(index="cid", columns="run", values=["pnl", "contracts"], aggfunc="sum").fillna(0)
    S.say(f"by match: correlation of P&L {p['pnl'].corr().iloc[0, 1]:.2f}, of contracts {p['contracts'].corr().iloc[0, 1]:.2f}")
    (out / f"report_replay_{part}.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    main()
