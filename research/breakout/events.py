"""Every signal with its outcomes -> OUT/events_{kalshi,us,esports}.parquet and OUT/ranges_*.parquet (markets scanned).

    arch -x86_64 .venv/bin/python research/breakout/events.py kalshi|us|esports OUT ORDERFLOW_DIR [max_markets]"""

from __future__ import annotations

import sys
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bars as B  # noqa: E402  (puts research/orderflow on the path)
import execute as X  # noqa: E402
import signals as G  # noqa: E402

OB = B.OB


def scan(b, seg):
    b.meta["first"] = seg == 0
    P = G.KALSHI if b.dt == 60 else G.BOOKS
    rng = np.random.default_rng(zlib.crc32(f"{b.meta['market']} {seg}".encode()))
    s = G.all_signals(b, P, rng)
    info = dict(b.meta, seg=seg, bars=len(b.t), good=float(b.ok.mean()), vol=float(b.cum[-1]), spread=float(np.nanmedian(b.spread)) if np.isfinite(b.spread).any() else np.nan)
    if not s:
        return None, info
    d = pd.DataFrame(s)
    for k, v in X.outcomes(b, s).items():
        d[k] = v
    for k in ("market", "event", "cat", "split_ts"):
        d[k] = b.meta[k]
    return d, info


def one(a):
    kind, r, downs, out, of, res = a
    try:
        if kind == "kalshi":
            bs = B.kalshi(r, out / "candles")
        elif kind == "esports":
            bs = [B.esports(r.slug, r.res, r.start_ts, dict(market=r.slug, event=r.cid, cat="esports", open=np.nan, close=np.nan, split_ts=r.start_ts), of, downs)]
        else:
            bs = [B.us_sport(r, res, downs)]
        return [scan(b, i) for i, b in enumerate(bs) if b is not None]
    except Exception as e:  # noqa: BLE001
        return f"{getattr(r, 'ticker', getattr(r, 'slug', '?'))}: {type(e).__name__} {e}"


def init(db, fn):
    global scan
    scan = fn
    OB.init(db)


def main_rows(kind, out, of, name, cap=None):
    """Run `scan` over every market of a book and save the rows."""
    downs, res, db = [], {}, None
    if kind == "kalshi":
        L = pd.read_parquet(out / "sample.parquet")
        L = L[[(out / "candles" / f"{t}.parquet").exists() for t in L["ticker"]]]
    elif kind == "esports":
        have = {p.name[:-len(".us.parquet")] for p in (of / "tmp").glob("*.us.parquet")}
        L = pd.read_csv(of / "esports" / "links.csv.gz")
        L = L[L["slug"].isin(have)].copy()
        long_j = np.where(L["side0"].astype(int) == 0, 0, 1)
        L["res"] = np.where(L["result"] == -1, 0.5, (L["result"] == long_j).astype(float))
        L["start_ts"] = L["start_ts"].astype(float)
        c = pd.read_csv(of / "esports" / "conn.csv.gz")
        c = list(c[~c["ts"].astype(str).str.startswith("#done")].astype({"ts": float}).itertuples(index=False, name=None))
        downs = [OB.outages(c, "us", 2e9), OB.outages(c, "global", 2e9)]
    else:
        db = str(of / "mmk" / "mmk.db")
        OB.init(db)
        L = pd.read_sql_query("SELECT slug, us_event, grp, start_ts, k_long FROM mk_links WHERE grp != 'esports'", OB.DB)
        L = L[(L["start_ts"] >= 1796285200) & (L["start_ts"] < 1797339600)]
        c, res = OB.rows("SELECT ts, feed, up FROM mm_conn ORDER BY ts"), dict(OB.rows("SELECT slug, settlement FROM mk_results"))
        downs = [OB.outages(c, "us", 2e9), OB.outages(c, "kalshi", 2e9)]
    L = L.sample(frac=1, random_state=0)
    L = L.head(cap) if cap else L
    ev, info, errs = [], [], []
    with ProcessPoolExecutor(10, initializer=init, initargs=(db, scan)) as ex:
        for r in ex.map(one, ((kind, SimpleNamespace(**l), downs, out, of, res.get(l.get("slug"))) for l in L.to_dict("records")), chunksize=8):
            if isinstance(r, str):
                errs.append(r)
                continue
            for d, m in r:
                info.append(m)
                if d is not None:
                    ev.append(d)
    d = pd.concat(ev, ignore_index=True)
    d.to_parquet(out / f"{name}.parquet")
    print(kind, len(L), "markets", f"{len(d):,} rows; errors {len(errs)}", errs[:5], flush=True)
    return d, info


def main():
    kind, out, of = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    cap = int(sys.argv[4]) if len(sys.argv) > 4 else None
    tag = f"{kind}_dev" if cap else kind
    d, info = main_rows(kind, out, of, f"events_{tag}", cap)
    pd.DataFrame(info).to_parquet(out / f"ranges_{tag}.parquet")
    print(d.groupby(["strat", "kind", "trig"]).agg(rows=("i", "size"), events=("event", "nunique")).to_string())       # counts only, no returns


if __name__ == "__main__":
    main()
