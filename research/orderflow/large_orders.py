"""What happens to large displayed orders on Polymarket US? Descriptive (questions fixed Dec 26 2026 before running).

    arch -x86_64 .venv/bin/python research/orderflow/large_orders.py OUT [markets]

A large add = the size shown at one of the best 2 price levels rises between two consecutive book updates by >= 5x the
market's trailing median best size and >= 100 contracts, in play, spread <= 10c. Followed for 60s: pulled (the added size gone
with too few trades at that price to explain it), traded (trades at that price explain at least half of the drop), or still
there. Reported: how it ends, how long it lasts, the mid move 60s later toward the order's side (a bid counts up), and the same
for orders pulled within 2s. Random markets, seed 0, train + validation period only."""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402
import flow as F  # noqa: E402
import study as S  # noqa: E402


def one(l):
    u = B.rows("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? AND ts BETWEEN ? AND ? ORDER BY ts", l.slug, l.start_ts, l.start_ts + 6 * 3600)
    bk = B.us_book(u, None)
    if bk is None:
        return []
    tp = B.tape(B.rows("SELECT ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY ts", l.slug))
    out = []
    for side, p, q, s in (("bid", bk.bp, bk.bq, 1), ("ask", bk.ap, bk.aq, -1)):
        med = pd.Series(q[:, 0]).rolling(500, min_periods=50).median().shift().to_numpy()
        last = -np.inf
        for lv in (0, 1):
            prev = np.where(np.abs(p[:-1] - p[1:, lv][:, None]) < 1e-6, q[:-1], 0).sum(1)
            worst = np.where(q[:-1, 4] > 0, p[:-1, 4], np.nan)          # price must have been inside the stored levels
            seen = np.isnan(worst) | (s * (p[1:, lv] - worst) >= -1e-6)
            add = q[1:, lv] - prev
            with np.errstate(invalid="ignore"):
                hits = np.flatnonzero((add >= 100) & (add >= 5 * med[1:]) & seen & (bk.spread[1:] <= 0.1 + 1e-6)) + 1
            for i in hits:
                t0 = bk.ts[i]
                if t0 < last + 5 or t0 + 60 > bk.ts[-1]:
                    continue
                last = t0
                j = np.arange(i, np.searchsorted(bk.ts, t0 + 60, side="right"))
                now = np.where(np.abs(p[j] - p[i, lv]) < 1e-6, q[j], 0).sum(1)
                low = np.flatnonzero(now <= prev[i - 1] + 0.5 * add[i - 1])
                row = dict(g=l.us_event, grp=l.grp, side=side, size=add[i - 1], move=100 * s * (bk.value(np.array([t0 + 60.0]))[0] - bk.mid[i]))
                if len(low):
                    t1 = bk.ts[j[low[0]]]
                    a, b = np.searchsorted(tp.ts, [t0 - 0.05, t1 + 0.3])
                    x = np.abs(tp.price[a:b] - p[i, lv]) < 1e-6
                    traded = tp.qty[a:b][x & (tp.sign[a:b] == -s)].sum()
                    row.update(life=t1 - t0, end="traded" if traded >= 0.5 * (now[0] - now[low[0]]) else "pulled")
                else:
                    row.update(life=60.0, end="still there")
                out.append(row)
    return out


def main():
    out, n = Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 600
    db = str(out / "mmk" / "mmk.db")
    B.init(db)
    L = pd.read_sql_query("SELECT slug, us_event, grp, start_ts FROM mk_links", B.DB)
    L = L[(L["start_ts"] > 1796285200) & (L["start_ts"] < S.TEST0)].sample(n, random_state=0)
    with ProcessPoolExecutor(10, initializer=B.init, initargs=(db,)) as ex:
        r = [x for y in ex.map(one, (SimpleNamespace(**l) for l in L.to_dict("records")), chunksize=4) for x in y]
    d = pd.DataFrame(r)
    d["c"] = pd.factorize(d["g"])[0]
    m = lambda x: "{r:+.2f}c +/- {se:.2f} (t {t:+.1f})".format(**S.cl(x["move"].to_numpy(), np.ones(len(x)), x["c"].to_numpy()))
    S.say(f"{len(d):,} large adds on {d['g'].nunique()} events, median size {d['size'].median():,.0f}")
    pu = d[d["end"] == "pulled"]
    S.say("ends: " + ", ".join(f"{k} {v:.0%}" for k, v in d["end"].value_counts(normalize=True).items())
          + f"; pulled within 1s {(pu['life'] < 1).sum() / len(d):.0%}, 2s {(pu['life'] < 2).sum() / len(d):.0%}, 10s {(pu['life'] < 10).sum() / len(d):.0%} of all")
    S.say(f"mid 60s later toward the order's side: all {m(d)}")
    for k, x in d.groupby("end"):
        S.say(f"  {k:12} {len(x):8,}  {m(x)}")
    S.say(f"  pulled < 2s  {(pu['life'] < 2).sum():8,}  {m(pu[pu['life'] < 2])}")
    for k, x in d.groupby("grp"):
        S.say(f"  {k:12} {len(x):8,}  pulled {(x['end'] == 'pulled').mean():.0%}, traded {(x['end'] == 'traded').mean():.0%}; {m(x)}")
    (out / "report_large.txt").write_text("\n".join(S.OUT_LINES) + "\n")


if __name__ == "__main__":
    main()
