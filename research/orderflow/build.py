"""Turn the logs into one feature table per venue: OUT/table_{us,kalshi,esports}.parquet. Read-only on the logs.

    arch -x86_64 .venv/bin/python research/orderflow/build.py OUT us|kalshi|esports [max_markets]"""

from __future__ import annotations

import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow as F  # noqa: E402

DB = None


def init(db):
    global DB
    DB = sqlite3.connect(f"file:{db}?mode=ro", uri=True) if db else None


def rows(q, *a):
    return DB.execute(q, a).fetchall()


def us_book(r, res):
    """(book, tape) of a Polymarket US market from (ts, state, bids, asks) and (ts, price, qty, taker_side) rows."""
    if len(r) < 20:
        return None
    ts, st, b, a = zip(*r)
    bp, bq = F.parse_levels(b)
    ap, aq = F.parse_levels(a)
    ts, op = np.array(ts, float), np.array([s == "MARKET_STATE_OPEN" for s in st])
    exp = ts[np.array([s == "MARKET_STATE_EXPIRED" for s in st])]
    return F.Book(ts, bp, bq, ap, aq, op, np.nan if res is None else float(res), exp[0] if len(exp) else ts[-1] + 1)


def tape(tr):
    if not len(tr):
        return F.Tape(*(np.zeros(0) for _ in range(4)))
    ts, p, q, s = (np.array(x) for x in zip(*tr))
    return F.Tape(ts.astype(float), np.where(s == "ORDER_SIDE_BUY", 1.0, -1.0), q.astype(float), p.astype(float))


def k_book(ticker, res, end):
    r = rows("SELECT ts, bid, bid_size, ask, ask_size FROM mk_k WHERE ticker = ? ORDER BY ts", ticker)
    if len(r) < 20:
        return None
    x = np.array(r, dtype=float)
    c = lambda i: x[:, i:i + 1]
    return F.Book(x[:, 0], c(1), np.nan_to_num(c(2)), c(3), np.nan_to_num(c(4)), np.ones(len(x), bool), res, end)


def quiet(t, downs, before=60, after=60):
    """Points with no feed drop around them."""
    if not len(downs):
        return np.ones(len(t), bool)
    i = np.searchsorted(downs[:, 1], t - before)          # first outage ending after t - before
    return ~((i < len(downs)) & (downs[np.minimum(i, len(downs) - 1), 0] < t + after))


def table(bk, tp, other, t, meta, passive=True):
    if not len(t):
        return None
    f = F.features(bk, tp, t, other)
    f.update(F.labels(bk, t, f["mid"]), **F.arrivals(bk, t))
    if passive:
        f.update(F.resting(bk, tp, t, f["bid"], f["ask"]))
    f = {k: v.astype(np.float32) for k, v in f.items()}
    d = pd.DataFrame(dict(t=t, **f))
    for k, v in meta.items():
        d[k] = v
    with np.errstate(invalid="ignore"):
        return d[(d["spread"] <= 0.10 + 1e-6) & (d["mid"] >= 0.03) & (d["mid"] <= 0.97)]


def one(a):
    kind, l, down_us, down_x, out, res = a
    try:
        if kind == "esports":
            g = pd.read_parquet(out / "tmp" / f"{l.slug}.us.parquet")
            bk = us_book(list(g.itertuples(index=False, name=None)), l.res)
            tr = pd.read_parquet(out / "tmp" / f"{l.slug}.tr.parquet")
            tp = tape(list(tr.itertuples(index=False, name=None)))
            gl = pd.read_parquet(out / "tmp" / f"{l.slug}.g.parquet")
            z = np.ones((len(gl), 1))
            other = F.Book(gl["ts"].to_numpy(float), gl[["bid"]].to_numpy(float), z, gl[["ask"]].to_numpy(float), z,
                           np.ones(len(gl), bool), l.res, np.inf) if len(gl) else None
        else:
            end_s = l.start_ts + 8 * 3600
            u = rows("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? AND ts BETWEEN ? AND ? ORDER BY ts", l.slug, l.start_ts - 10800, end_s)
            us = us_book(u, res)
            if us is None:
                return None
            end = us.end
            if kind == "us":
                bk, tp = us, tape(rows("SELECT ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY ts", l.slug))
                other = k_book(l.k_long, np.nan if res is None else res, end)
            else:
                p = out / "tape" / f"{l.k_long}.parquet"
                bk, other = k_book(l.k_long, np.nan if res is None else res, end), us
                if bk is None or not p.exists():
                    return None
                x = pd.read_parquet(p)
                tp = F.Tape(*(x[c].to_numpy(float) for c in ("ts", "sign", "qty", "price")))
        if bk is None:
            return None
        t = F.grid(l.start_ts, bk.ts[0], min(bk.end, bk.ts[-1]))
        t = t[quiet(t, down_us) & quiet(t, down_x)]
        return table(bk, tp, other, t, dict(market=l.slug, event=l.us_event, grp=l.grp, start_ts=l.start_ts,
                                            result=np.float32(np.nan if bk.result is None else bk.result)))
    except Exception as e:  # noqa: BLE001
        return f"{l.slug}: {type(e).__name__} {e}"


def outages(conn, feed, until):
    d, since = [], None
    for ts, f, up in conn:
        if f != feed:
            continue
        if not up and since is None:
            since = ts
        elif up and since is not None:
            d.append((since, ts))
            since = None
    if since is not None:
        d.append((since, until))
    return np.array(d).reshape(-1, 2)


def esports_files(out):
    """Per-market files from the server CSVs (matches from Dec 7)."""
    (out / "tmp").mkdir(exist_ok=True)
    e, cut = out / "esports", lambda d: d[~d.iloc[:, 0].astype(str).str.startswith("#done")]
    L = cut(pd.read_csv(e / "links.csv.gz"))
    L = L[L["result"].notna()].copy()
    L["long_j"] = np.where(L["side0"].astype(int) == 0, 0, 1)
    L["res"] = np.where(L["result"] == -1, 0.5, (L["result"] == L["long_j"]).astype(float))
    L["us_event"], L["grp"] = L["cid"], "esports"
    us, tr, g = (cut(pd.read_csv(e / f"{n}.csv.gz")) for n in ("us", "ustr", "g"))
    us, tr, g = dict(tuple(us.groupby("slug"))), dict(tuple(tr.groupby("slug"))), dict(tuple(g.groupby("cid")))
    keep = []
    for l in L.itertuples():
        if l.slug not in us or l.cid not in g:
            continue
        us[l.slug][["ts", "state", "bids", "asks"]].sort_values("ts", kind="stable").to_parquet(out / "tmp" / f"{l.slug}.us.parquet")
        x = tr.get(l.slug, next(iter(tr.values())).iloc[:0])
        x[["ts", "price", "qty", "taker_side"]].sort_values("ts", kind="stable").to_parquet(out / "tmp" / f"{l.slug}.tr.parquet")
        y = g[l.cid]
        y[y["j"] == l.long_j][["ts", "bid", "ask"]].sort_values("ts", kind="stable").to_parquet(out / "tmp" / f"{l.slug}.g.parquet")
        keep.append(l.slug)
    return L[L["slug"].isin(keep)]


def main():
    out, kind = Path(sys.argv[1]), sys.argv[2]
    cap = int(sys.argv[3]) if len(sys.argv) > 3 else None
    db = None if kind == "esports" else str(out / "mmk" / "mmk.db")
    if kind == "esports":
        L, res = esports_files(out), {}
        conn = pd.read_csv(out / "esports" / "conn.csv.gz")
        conn = list(conn[~conn["ts"].astype(str).str.startswith("#done")].astype({"ts": float}).itertuples(index=False, name=None))
        x = "global"
    else:
        init(db)
        L = pd.read_sql_query("SELECT slug, us_event, grp, start_ts, k_long FROM mk_links", DB)
        L = L[(L["start_ts"] >= 1796285200) & (L["start_ts"] < 1797339600)]
        res, conn, x = dict(rows("SELECT slug, settlement FROM mk_results")), rows("SELECT ts, feed, up FROM mm_conn ORDER BY ts"), "kalshi"
    if cap:
        L = L.sample(min(cap, len(L)), random_state=1)
    du, dx = outages(conn, "us", 2e9), outages(conn, x, 2e9)
    L = L.sample(frac=1, random_state=0)
    parts, errs, none = [], [], 0
    with ProcessPoolExecutor(10, initializer=init, initargs=(db,)) as ex:
        for r in ex.map(one, ((kind, SimpleNamespace(**l), du, dx, out, res.get(l["slug"])) for l in L.to_dict("records")), chunksize=8):
            if r is None:
                none += 1
            elif isinstance(r, str):
                errs.append(r)
            else:
                parts.append(r)
    d = pd.concat(parts, ignore_index=True)
    if kind != "esports":                                        # soccer: the three yes markets of one match should sum to 1
        s = d[d["grp"] == "soccer"]
        g = s.groupby(["event", "t"])["mid"].agg(["sum", "size"])
        dev = (1 - g["sum"]).where(g["size"] == 3)
        j = pd.MultiIndex.from_frame(s[["event", "t"]])
        d.loc[s.index, "sumdev"] = np.clip(np.nan_to_num(dev.reindex(j).to_numpy()), -0.1, 0.1).astype(np.float32)
    for c in ("market", "event", "grp"):
        d[c] = d[c].astype("category")
    d.to_parquet(out / f"table_{kind}{'_dev' if cap else ''}.parquet")
    print(kind, f"{len(d):,} rows, {d['market'].nunique()} markets, {d['event'].nunique()} events; no data {none}, errors {len(errs)}", errs[:5])
    print(d.groupby("grp", observed=True).agg(rows=("t", "size"), events=("event", "nunique"), spread=("spread", "median"), depth=("depth", "median"),
                                              qb=("qb", "median"), n60=("n60", "mean"), gap_ok=("gap", lambda x: x.notna().mean())).round(3).to_string())


if __name__ == "__main__":
    main()
