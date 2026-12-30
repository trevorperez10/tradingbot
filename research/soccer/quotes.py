"""Soccer on Polymarket US: resting bids on both sides of each winner market (team A / draw / team B are three yes-no markets), many designs on the EARLIER matches.
Simulated fills (tennis_edge/engine.c = net.py's strict model, imported unchanged). Every design is counted in DESIGNS.

    arch -x86_64 .venv/bin/python research/soccer/quotes.py build OUT        # OUT/dev = kick-off before Dec 9 2026 UTC, OUT/test = after
    arch -x86_64 .venv/bin/python research/soccer/quotes.py explore OUT
"""
import pickle
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "tennis_edge")]
import data as D  # noqa: E402
import maker as Q  # noqa: E402
from look import at  # noqa: E402


def one(a):
    """The three markets of a match, one pickle each, with the other two outcomes' Kalshi books alongside."""
    rows, out = a
    con = sqlite3.connect(f"file:{D.DB}?mode=ro", uri=True)
    q = lambda s, x: con.execute(s, (x,)).fetchall()
    K = {r["slug"]: np.array(q("SELECT ts, bid, bid_size, ask, ask_size FROM mk_k WHERE ticker = ? ORDER BY ts", r["k_long"]), float).reshape(-1, 5) for r in rows}
    n = 0
    for r in rows:
        k = K[r["slug"]]
        us = q("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? ORDER BY ts", r["slug"])
        tr = q("SELECT COALESCE(ex_ts, ts) t, price, qty, taker_side = 'ORDER_SIDE_BUY' FROM mm_us_trades WHERE slug = ? ORDER BY 1", r["slug"])
        if not len(k) or not us or not tr:
            continue
        u = np.array([np.concatenate([[t, s == "MARKET_STATE_OPEN"], D.levels(b), D.levels(x)]) for t, s, b, x in us])
        d = dict(slug=r["slug"], ev=r["us_event"], tour=r["us_event"].split("-")[0], draw=r["slug"].endswith("-draw"), start=r["start_ts"], pay=r["settlement"], k0=k,
                 k1=np.column_stack([k[:, 0], 1 - k[:, 3], k[:, 4], 1 - k[:, 1], k[:, 2]]), others=[K[s["slug"]][:, [0, 1, 3]] for s in rows if s is not r], us=u, tr=np.array(tr, float).reshape(-1, 4))
        (Path(out) / ("dev" if r["start_ts"] < D.CUT else "test") / f"{r['slug']}.pkl").write_bytes(pickle.dumps(d))
        n += 1
    con.close()
    return n


def build(o):
    t0 = time.time()
    [(o / d).mkdir(parents=True, exist_ok=True) for d in ("dev", "test")]
    con = sqlite3.connect(f"file:{D.DB}?mode=ro", uri=True)
    L = pd.read_sql_query("SELECT l.*, r.settlement FROM mk_links l JOIN mk_results r USING (slug) WHERE grp = 'soccer' AND start_ts IS NOT NULL", con)
    pd.read_sql_query("SELECT ts, feed, up FROM mm_conn ORDER BY ts", con).to_parquet(o / "conn.parquet")
    con.close()
    with ProcessPoolExecutor(8) as ex:
        n = sum(ex.map(one, [(g.to_dict("records"), str(o)) for _, g in L.groupby("us_event")]))
    print(f"{n} of {len(L)} markets on {L.us_event.nunique()} matches, {time.time() - t0:.0f}s")


class Book(Q.Book):
    """tennis's Book plus: Kalshi's three prices scaled to add up to 1, and the minute since kick-off."""

    def __init__(self, d, ups):
        super().__init__(d, ups)
        m = [at(z[:, 0], np.where((z[:, 2] - z[:, 1] <= .04 + 1e-9) & (z[:, 2] > z[:, 1]), (z[:, 1] + z[:, 2]) / 2, np.nan), self.ts) for z in d["others"]]
        s = self.K + sum(m) if len(m) == 2 else np.full(len(self.ts), np.nan)
        self.S = np.where((s > .9) & (s < 1.1), self.K / s, np.nan)
        self.minute = (self.ts - d["start"]) / 60


def work(a):
    f, cells, up = a
    d = pickle.loads(Path(f).read_bytes())
    x, out, K, live = Book(d, up), [], None, None
    K, live = x.K, x.live
    for name, c in cells.items():
        x.K = x.S if c.get("sum1") else K
        x.live = live
        if "minutes" in c:
            x.live = live & (x.minute >= c["minutes"][0]) & (x.minute < c["minutes"][1])
        if c.get("lo"):
            x.live = x.live & (K >= c["lo"]) & (K <= c["hi"])
        r, sent = Q.engine(Q.quotes(x, c), d["us"], d["tr"], **{k: c[k] for k in ("band", "skew", "net", "size", "through") if k in c})
        if len(r):
            x.K = K
            out.append(x.marks(r).assign(cell=name, sent=sent, slug=d["slug"], draw=d["draw"]))
    return out


def grid(o, part, cells):
    Q.build_lib()
    up, fs = Q.ups(o), sorted((o / part).glob("*.pkl"))
    with ProcessPoolExecutor(8) as ex:
        return pd.concat([y for x in ex.map(work, [(f, cells, up) for f in fs], chunksize=4) for y in x], ignore_index=True)


R = lambda **k: dict(anchor="K", k=.03) | k
DESIGNS = {f"{a} {round(100 * k)}c": dict(anchor=a, k=k) for a in ("K", "low", "avg", "U") for k in (.01, .02, .03, .04, .06, .08)}
DESIGNS |= {f"low {round(100 * k)}c agree 1c": dict(anchor="low", k=k, agree=.01) for k in (.02, .03, .04, .06)}
DESIGNS |= {f"sum to 1, {round(100 * k)}c": dict(anchor="K", k=k, sum1=1) for k in (.01, .02, .03, .04, .06)}
DESIGNS |= {f"low {round(100 * k)}c calm {h}s": dict(anchor="low", k=k, calm=h) for k in (.02, .04) for h in (5, 30, 120)}
DESIGNS |= {f"low {round(100 * k)}c, {w}s+ after a jump": dict(anchor="low", k=k, window=(w, 1e9)) for k in (.02, .04) for w in (10, 60, 300)}
DESIGNS |= {f"low {round(100 * k)}c, within {w}s of a jump": dict(anchor="low", k=k, window=(2, w)) for k in (.02, .04) for w in (30, 120)}
DESIGNS |= {f"low {round(100 * k)}c full book {round(100 * q)}%": dict(anchor="low", k=k, deep=q) for k in (.02, .04) for q in (.5, .8)}
DESIGNS |= {f"join best, fair-{k}c": dict(anchor="low", k=k / 100, best=1, band=0) for k in (0, .5, 1)}
DESIGNS |= {f"low 3c, {n}": dict(anchor="low", k=.03, minutes=w) for n, w in (("first half", (0, 48)), ("half time", (48, 62)), ("second half to 80", (62, 98)), ("after 80", (98, 200)))}
DESIGNS |= {f"low 3c, priced {lo}-{hi}": dict(anchor="low", k=.03, lo=lo, hi=hi) for lo, hi in ((.15, .35), (.35, .65), (.65, .85))}
DESIGNS |= {"low 3c instant": dict(anchor="low", k=.03, lat=.05)}
DAYS = {"dev": 5.7, "test": 6.5}

if __name__ == "__main__":
    what, o, t0 = sys.argv[1], Path(sys.argv[2]), time.time()
    if what == "build":
        build(o)
    else:
        f = grid(o, "dev", DESIGNS)
        f.to_parquet(o / "explore.parquet")
        print(f"{len(DESIGNS)} designs, {f.ev.nunique()} matches, {time.time() - t0:.0f}s")
        for n in DESIGNS:
            x = f[f.cell == n]
            if x.ev.nunique() > 10:
                print(f"{n:34}", Q.line(x, DAYS["dev"]))
