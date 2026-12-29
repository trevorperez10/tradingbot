"""Why do simulated resting orders lose when makers as a group don't? Diagnostic, train + validation period only.

    arch -x86_64 .venv/bin/python research/orderflow/maker_check.py OUT [markets]

For every real trade on Polymarket US: the maker's gain in cents = side x (price - mid N seconds after). Split by where the trade
printed relative to the book 1 second earlier, by size, by pre-match / in play, and by sport. Then our simulated fills split into queue fills and
trade-through fills. Contract-weighted and per trade; errors by event."""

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
    bk = B.us_book(B.rows("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? AND ts BETWEEN ? AND ? ORDER BY ts", l.slug, l.start_ts - 7200, l.start_ts + 6 * 3600), None)
    if bk is None:
        return None
    tp = B.tape(B.rows("SELECT ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY ts", l.slug))
    if not len(tp.ts):
        return None
    t, s, p = tp.ts, tp.sign, tp.price
    b, a = F.at(bk.ts, bk.bp[:, 0], t - 1), F.at(bk.ts, bk.ap[:, 0], t - 1)
    d = pd.DataFrame(dict(g=l.us_event, grp=l.grp, q=tp.qty, pre=t < l.start_ts, through=np.where(s > 0, p > a + 1e-6, p < b - 1e-6),
                          inside=np.where(s > 0, p < a - 1e-6, p > b + 1e-6)))
    d["qa"] = np.where(s > 0, F.at(bk.ts, bk.aq[:, 0], t - 1), F.at(bk.ts, bk.bq[:, 0], t - 1))
    for h in (5, 60, 300):
        d[f"m{h}"] = 100 * s * (p - bk.value(t + h))
    ok = np.isfinite(b) & np.isfinite(a) & (a - b <= 0.10 + 1e-6) & (t + 300 < bk.ts[-1])
    g = F.grid(l.start_ts, bk.ts[0], bk.ts[-1] - 400)
    f = None
    if len(g):
        x, y = F.at(bk.ts, bk.bp[:, 0], g), F.at(bk.ts, bk.ap[:, 0], g)
        r = F.resting(bk, tp, g, np.where(y - x <= .1, x, np.nan), np.where(y - x <= .1, y, np.nan))
        z = []
        for side, px, sg in (("buy", x, 1), ("sell", y, -1)):
            n = r[f"p_{side}_n"] > 0
            q = F.size_at(bk, "b" if sg > 0 else "a", px, g + .7)
            z.append(pd.DataFrame(dict(g=l.us_event, grp=l.grp, n=r[f"p_{side}_n"][n], m60=100 * sg * (r[f"p_{side}_v60"] - px)[n], m300=100 * sg * (r[f"p_{side}_v300"] - px)[n],
                                       wait=r[f"p_{side}_t"][n], queue=q[n], alone=q[n] < 1e-6)))
        f = pd.concat(z)
    return d[ok], f


def show(name, d, w, cols):
    if len(d) < 50:
        return
    g = pd.factorize(d["g"])[0]
    c = [S.cl((d[k] * w[d.index] if w is not None else d[k]).fillna(0).to_numpy(float), (w[d.index] * d[k].notna() if w is not None else d[k].notna()).to_numpy(float), g) for k in cols]
    print(f"  {name:34}{len(d):9,}" + "".join(f"{x['r']:+8.2f} ({x['t']:+5.1f})" for x in c))


def main():
    out, n = Path(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 400
    db = str(out / "mmk" / "mmk.db")
    B.init(db)
    L = pd.read_sql_query("SELECT slug, us_event, grp, start_ts FROM mk_links", B.DB)
    L = L[(L["start_ts"] > 1796285200) & (L["start_ts"] < S.TEST0)].sample(n, random_state=0)
    with ProcessPoolExecutor(8, initializer=B.init, initargs=(db,)) as ex:
        r = [x for x in ex.map(one, (SimpleNamespace(**l) for l in L.to_dict("records")), chunksize=4) if x is not None]
    d = pd.concat([x[0] for x in r], ignore_index=True)
    f = pd.concat([x[1] for x in r if x[1] is not None], ignore_index=True)
    M = ["m5", "m60", "m300"]
    for w, lab in ((d["q"], "contract-weighted"), (None, "per trade")):
        print(f"Real trades, maker's gain in cents after 5 / 60 / 300s, {lab}")
        show("all", d, w, M)
        for k, m in (("at the quote", ~d["through"] & ~d["inside"]), ("through the quote", d["through"]), ("inside the quote", d["inside"]), ("pre-match", d["pre"]), ("in play", ~d["pre"]),
                     ("in play, at the quote", ~d["pre"] & ~d["through"] & ~d["inside"]), ("takes < 10% of the level", d["q"] < .1 * d["qa"]), ("takes >= the whole level", d["q"] >= d["qa"])):
            show(k, d[m], w, M)
        for k, x in d.groupby("grp"):
            show(k, x, w, M)
    print("Our simulated resting fills (10 contracts at the best price, 30s), cents after 60 / 300s, contract-weighted")
    w = f["n"]
    show("all", f, w, ["m60", "m300"])
    for k, m in (("full fill", f["n"] >= 10), ("partial (queue only)", f["n"] < 10), ("no one ahead of us on arrival", f["alone"]), ("queue 1-100", ~f["alone"] & (f["queue"] <= 100)),
                 ("queue 100-1000", f["queue"].between(100, 1000)), ("queue > 1000", f["queue"] > 1000), ("filled within 5s", f["wait"] < 5), ("filled after 5s", f["wait"] >= 5)):
        show(k, f[m], w, ["m60", "m300"])
    for k, x in f.groupby("grp"):
        show(k, x, w, ["m60", "m300"])


if __name__ == "__main__":
    main()
