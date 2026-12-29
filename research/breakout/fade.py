"""Follow-up: rest an order against breaks that the quotes don't support. POST HOC: the idea came from answers.py on all dates.

    arch -x86_64 .venv/bin/python research/breakout/fade.py fills us|esports OUT ORDERFLOW_DIR
    arch -x86_64 .venv/bin/python research/breakout/fade.py run OUT

RULE (fixed Dec 26 2026, after seeing that unsupported breaks on US sports move back 1.2c on average over all dates, and before any
resting order against them was simulated.)
Signal: a break of the last 5 / 15 / 30 minutes' range (study.py, plain, eligible bar) where the best bid (up-break) or ask (down-break)
is still inside the range: the mid moved because one side pulled its quotes. Order: against the break, post-only, 10 contracts, on
arrival 0.7s later, at the best quote of that side ("join") or 1c better ("improve"), live 30s or 120s, queue model of
research/orderflow/flow.resting. No maker fee. Filter: all, or only when the other venue moved < 0.5c the break's way in 5
minutes ("alone"). One entry per market, side and TTL. Value = mid 15 minutes after the fill, minus the price.
Books, splits, errors as study.py. Choice of the 8 variants: best VALIDATION t among those positive on TRAIN and VALIDATION with 50+ events
each. Gate on TEST: positive with t >= 3, both halves, without the best 5 events, held to the result > 0. Because the idea is post hoc, a
pass is only a lead for a forward test.
END RULE
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bars as B  # noqa: E402
import events as BL  # noqa: E402
import signals as G  # noqa: E402

F = B.F


def scan(b, seg):
    s = [x for x in G.rolling_ranges(b, G.BOOKS) if x["kind"] == "break" and x["trig"] == "plain" and not x["quotes"]]
    s = list({(x["i"], x["d"]): x for x in s}.values())
    if not s:
        return None, {}
    i, d = np.array([x["i"] for x in s]), np.array([x["d"] for x in s])
    t, parts, res = b.t[i], [], b.result
    up = d > 0                                                    # an up-break is sold: we rest on the ask
    side = lambda v: np.where(up, 1 - v, v)
    for ttl in (30.0, 120.0):
        for how, off in (("join", 0.0), ("improve", 0.01)):
            lim = np.where(up, b.ask[i] - off, b.bid[i] + off)
            F.TTL = ttl
            r = F.resting(b.book, b.tape, t, np.where(up, np.nan, lim), np.where(up, lim, np.nan))
            F.TTL = 30.0
            n, tf = (np.where(up, r[f"p_sell_{k}"], r[f"p_buy_{k}"]) for k in ("n", "t"))
            v = np.where(up, r["p_sell_v900"], r["p_buy_v900"])
            parts.append(pd.DataFrame(dict(t=t, how=how, ttl=ttl, n=n, price=side(lim), fee=0.0, wait=tf, v=side(v), res=side(np.full(len(i), res)), spread=b.spread[i],
                                           alone=[bool(x["against"]) for x in s])))
    p = pd.concat(parts)
    for k in ("market", "event", "cat", "split_ts"):
        p[k] = b.meta[k]
    return p, {}


def run(out):
    sys.path.insert(0, str(Path(__file__).resolve().parent))      # ahead of orderflow, which has a study.py too
    import study as S
    for kind in ("us", "esports"):
        d = pd.read_parquet(out / f"fade_{kind}.parquet")
        d["g"] = pd.factorize(d["event"])[0]
        d = d[d["n"] > 0]
        a, b = S.CUT[kind]
        part = np.where(d["split_ts"] < a, "train", np.where(d["split_ts"] < b, "val", "test"))
        V, best = {}, None
        S.say(f"\n{kind.upper()}: resting against breaks the quotes don't support")
        for how in ("join", "improve"):
            for ttl in (30, 120):
                for f in ("all", "alone"):
                    m = (d["how"] == how) & (d["ttl"] == ttl) & (d["alone"] | (f == "all"))
                    q = {p: S.pnl(d[m & (part == p)], "v") for p in ("train", "val", "test")}
                    V[how, ttl, f] = d[m & (part == "test")]
                    S.say(f"  {how:8}{ttl:4}s {f:6}" + "   ".join(f"{p} {100 * x['r']:+.2f}% (t {x['t']:+.1f}, {x['ev']})" for p, x in q.items()))
                    if min(q["train"]["r"], q["val"]["r"]) > 0 and min(q["train"]["ev"], q["val"]["ev"]) >= 50 and (best is None or q["val"]["t"] > best[1]):
                        best = ((how, ttl, f), q["val"]["t"])
        if best is None:
            S.say("  nothing positive on train and validation: FAIL")
            continue
        x = V[best[0]]
        q, h, st = S.pnl(x, "v"), S.pnl(x, "res"), x.groupby("g")["split_ts"].first()
        hv = [S.pnl(x[x["g"].isin(st[k].index)], "v")["r"] for k in (st < st.median(), st >= st.median())]
        rest = q["num"][np.argsort(q["num"])[::-1][5:]].sum()
        ok = q["r"] > 0 and q["t"] >= 3 and min(hv) > 0 and rest > 0 and h["r"] > 0
        S.say(f"  PICK {best[0]} on TEST: {'LEAD' if ok else 'FAIL'}  {S.line(q)}\n    held {S.line(h)}; halves {100 * hv[0]:+.2f}% / {100 * hv[1]:+.2f}%; without best 5 ${rest:+.1f} of ${q['pnl']:+.1f}")
    (out / "report_fade.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(Path(sys.argv[2]))
    else:
        BL.scan = scan
        BL.main_rows(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), f"fade_{sys.argv[2]}")
