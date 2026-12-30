"""Check on kalshi_goals.py: the same fills (Kalshi's trades) but goals and quotes read from the Kalshi order books we recorded Dec 3-15, about one read a second. Descriptive.

    arch -x86_64 .venv/bin/python research/soccer/kalshi_books.py OUT MMK_DB"""
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kalshi_goals as K  # noqa: E402

CELLS = {f"{k}c{n}": dict(k=k / 100, window=K.W) | v for k in (1, 2, 4) for n, v in (("", {}), (", 1s delay", dict(lat=1.0)))}


def main(o, db):
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    m, out, used, ng = pd.read_parquet(o / "matches.parquet"), [], 0, 0
    for ev, g in m.groupby("ev"):
        f = o / "raw" / f"{ev}.parquet"
        if not f.exists():
            continue
        d, bk = pd.read_parquet(f).drop_duplicates().sort_values("ts", kind="stable"), {}
        for t in g["ticker"]:
            x = np.array(con.execute("SELECT ts, bid, bid_size, ask, ask_size FROM mk_k WHERE ticker = ? AND ts > ? ORDER BY ts", (t, g["close"].max() - 9900)).fetchall(), float)
            if len(x) > 50:
                bk[t] = x
        if len(bk) < 3:
            continue
        used += 1
        mid = {t: np.where(x[:, 3] - x[:, 1] <= .04 + 1e-9, (x[:, 1] + x[:, 3]) / 2, np.nan) for t, x in bk.items()}
        goals = K.goal_times([(x[:, 0], None, None, mid[t], np.full(len(x), np.nan)) for t, x in bk.items()])
        main_ts = d.loc[d["kind"] == "main", "ts"].to_numpy()
        goals = goals[[bool(len(main_ts)) and np.abs(main_ts - x).min() < 2 for x in goals]] if len(goals) else goals
        ng += len(goals)
        for r in g.to_dict("records"):
            x, q = bk[r["ticker"]], d[d["ticker"] == r["ticker"]]
            if not len(goals) or q.empty:
                continue
            t = q[["ts", "price", "qty"]].assign(b=q["buy"].astype(float)).to_numpy(float)
            pay, lvl = float(r["result"] == "yes"), np.full((len(x), 22), np.nan)
            lvl[:, 0], lvl[:, 1], lvl[:, 2], lvl[:, 7], lvl[:, 12], lvl[:, 17] = x[:, 0], 1, x[:, 1], 1e12, x[:, 3], 1e12
            for n, c in CELLS.items():
                e = K.events(x[:, 0], mid[r["ticker"]], goals, c | dict(hold=1))
                z, _ = K.Q.engine(e, lvl, t, through=1)
                if len(z):
                    z = pd.DataFrame(z, columns=["ts", "j", "price", "contracts"])
                    fee = r["fee"] * z.price * (1 - z.price)
                    for h, a in (("m5", 5), ("m300", 300), ("m1800", 1800)):
                        z[h] = np.where(z.ts + a <= x[-1, 0], K.at(x[:, 0], (np.nan_to_num(x[:, 1]) + np.nan_to_num(x[:, 3], nan=1)) / 2, z.ts.to_numpy() + a), pay)
                    z["payout"] = pay
                    for h in ("m5", "m300", "m1800", "payout"):
                        z[h] = np.where(z.j == 0, z[h], 1 - z[h]) - fee
                    out.append(z.assign(ev=ev, start=r["close"], cell=n))
    f = pd.concat(out)
    print(f"{used} matches with recorded books, {ng} goals or other big moves")
    for n in CELLS:
        print(f"{n:16}{K.Q.line(f[f.cell == n], 6)}")


if __name__ == "__main__":
    K.Q.build_lib()
    main(Path(sys.argv[1]), sys.argv[2])
