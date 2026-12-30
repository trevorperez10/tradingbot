"""One row per printed trade on Polymarket US, seen from the resting order it hit, with who was on each side. Read-only on the logs.

    arch -x86_64 .venv/bin/python research/alpha_discovery/panel.py sports|esports OUT      # -> OUT/{sports,esports}_{dev,hold}.parquet, OUT/bbo/*.parquet

Labels (`taker_intent` / `maker_intent` in the trade feed). Decoded with 1,365 of our own API fills: an order placed through the retail API or app carries an intent;
UNDEFINED never appears on ours, and never on both sides of one trade, so it is read as a member connected directly to the exchange ("pro"). That reading is an inference.
Classes: pro; open (BUY_LONG, BUY_SHORT); close (SELL_LONG, SELL_SHORT) - an API ask is always printed SELL_LONG, so `close` includes some API openings.

Split, fixed before any label was tabulated against a price: DEV = sports events starting before Dec 9 2026 UTC and esports matches starting before Dec 15; HOLD = the
rest up to Dec 27. Esports matches from Dec 28 belong to the frozen forward tests and are never read here."""

from __future__ import annotations

import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
DB = "/var/tmp/orderflow/mmk/mmk.db"
ESPORTS = [Path("/var/tmp/tri/first"), Path("/var/tmp/orderflow/esports")]
ts_of = lambda s: pd.Timestamp(s, tz="UTC").timestamp()
CUT = {"sports": ts_of("2026-12-09"), "esports": ts_of("2026-12-15")}
END = ts_of("2026-12-28")
HS = (5, 60, 300, 1800)
SHORT = {"ORDER_INTENT_BUY_LONG": "BL", "ORDER_INTENT_BUY_SHORT": "BS", "ORDER_INTENT_SELL_LONG": "SL", "ORDER_INTENT_SELL_SHORT": "SS"}


def top(s: pd.Series) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(best price, its size, size within the five levels) from '[[0.78,4.38],[0.77,3.0]]' strings."""
    p, q, d = np.full(len(s), np.nan), np.zeros(len(s)), np.zeros(len(s))
    memo: dict = {}
    for i, x in enumerate(s.to_numpy()):
        if not isinstance(x, str) or len(x) < 5:
            continue
        v = memo.get(x)
        if v is None:
            z = x.strip("[]").replace(" ", "").split("],[")
            a = z[0].split(",")
            v = float(a[0]), float(a[1]), sum(float(k.split(",")[1]) for k in z)
            memo[x] = v
        p[i], q[i], d[i] = v
    return p, q, d


def asof(ts, x, t, side="right"):
    i = np.searchsorted(ts, t, side=side) - 1
    return np.where(i >= 0, x[np.maximum(i, 0)], np.nan)


def view(tr: pd.DataFrame, bk: pd.DataFrame, lead: dict, long_team: int, pay: dict) -> pd.DataFrame:
    """tr: t, price (long book), qty, buy (taker bought long), ti, mi. bk: t, bid, bq, bd, ask, aq, ad, open. lead[team]: t, bid, ask of that team's own contract."""
    t, buy = tr["t"].to_numpy(float), tr["buy"].to_numpy()
    o = pd.DataFrame(dict(t=t, team=np.where(buy, 1 - long_team, long_team), px=np.where(buy, 1 - tr["price"], tr["price"]).astype(float), qty=tr["qty"].to_numpy(float),
                          ti=tr["ti"].to_numpy(), mi=tr["mi"].to_numpy()))
    key = [tr["t"], tr["buy"], tr["ti"]]
    o["order"], o["prices"] = tr.groupby(key)["qty"].transform("sum").to_numpy(), tr.groupby(key)["price"].transform("nunique").to_numpy()
    b = {c: bk[c].to_numpy(float) for c in ("t", "bid", "bq", "bd", "ask", "aq", "ad", "open")}
    z = {c: asof(b["t"], b[c], t, "left") for c in b}                                      # the book before the trade
    # maker's own side: it bought `team`. If the taker sold long, the maker is on the bid; otherwise it is on the ask, i.e. a bid of 1 - ask for the short team.
    o["best"], o["other"] = np.where(buy, 1 - z["ask"], z["bid"]), np.where(buy, 1 - z["bid"], z["ask"])
    o["q_own"], o["q_opp"], o["d_own"], o["d_opp"] = np.where(buy, z["aq"], z["bq"]), np.where(buy, z["bq"], z["aq"]), np.where(buy, z["ad"], z["bd"]), np.where(buy, z["bd"], z["ad"])
    o["book_age"], o["open"] = t - z["t"], z["open"]
    mid = (np.nan_to_num(b["bid"], nan=0.0) + np.nan_to_num(b["ask"], nan=1.0)) / 2
    last = b["t"][-1]
    pl = pay[long_team]
    for h in HS:
        v = np.where(t + h <= last, asof(b["t"], mid, t + h), pl)
        o[f"u{h}"] = np.where(buy, 1 - v, v)
    o["lb"], o["la"], o["lead10"] = np.nan, np.nan, np.nan
    for h in HS:
        o[f"l{h}"] = np.nan
    for j in (0, 1):
        k, g = (o["team"] == j).to_numpy(), lead.get(j)
        if g is None or g.empty or not k.any():
            continue
        gt, gb, ga = (g[c].to_numpy(float) for c in ("ts", "bid", "ask"))
        gm = (np.nan_to_num(gb, nan=0.0) + np.nan_to_num(ga, nan=1.0)) / 2
        o.loc[k, "lb"], o.loc[k, "la"], o.loc[k, "lead10"] = asof(gt, gb, t[k]), asof(gt, ga, t[k]), asof(gt, gm, t[k] - 10)
        for h in HS:
            o.loc[k, f"l{h}"] = np.where(t[k] + h <= gt[-1] + 5, asof(gt, gm, t[k] + h), pay[j])
    o["payout"] = np.where(o["team"] == 0, pay[0], pay[1])
    return o


def labels(tr: pd.DataFrame) -> pd.DataFrame:
    return tr.assign(buy=tr["taker_side"].eq("ORDER_SIDE_BUY"), ti=tr["taker_intent"].map(SHORT).fillna("PRO"), mi=tr["maker_intent"].map(SHORT).fillna("PRO"))


def finish(tr, us, lead, long_team, pay, slug, out, meta):
    (bp, bq, bd), (ap, aq, ad) = top(us["bids"]), top(us["asks"])
    bk = pd.DataFrame(dict(t=us["t"].to_numpy(float), bid=bp, bq=bq, bd=bd, ask=ap, aq=aq, ad=ad, open=us["state"].eq("MARKET_STATE_OPEN").to_numpy()))
    f = out / "bbo" / f"{slug}.parquet"
    c = ["bid", "bq", "bd", "ask", "aq", "ad", "open"]
    x = bk[c].astype({k: np.float32 for k in c[:-1]}).assign(t=bk["t"])
    x[(x[c].fillna(-1) != x[c].shift().fillna(-1)).any(axis=1)].to_parquet(f)
    if tr.empty:
        return None
    return view(labels(tr), bk, lead, long_team, pay).assign(slug=slug, **meta)


def one_sport(a):
    r, out = a
    sys.path[:0] = [str(ROOT)]
    import mmk_sim as K
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    q = lambda s, *p: pd.read_sql_query(s, con, params=p)
    us = q("SELECT COALESCE(ex_ts, ts) AS t, state, bids, asks FROM mm_us WHERE slug = ? ORDER BY ts", r["slug"])
    tr = q("SELECT COALESCE(ex_ts, ts) AS t, price, qty, taker_side, taker_intent, maker_intent FROM mm_us_trades WHERE slug = ? ORDER BY 1", r["slug"])
    kl = q("SELECT ts, bid, ask FROM mk_k WHERE ticker = ? ORDER BY ts", r["k_long"])
    ks = q("SELECT ts, bid, ask FROM mk_k WHERE ticker = ? ORDER BY ts", r["k_short"]) if r["k_short"] else None
    con.close()
    if us.empty:
        return None
    us["t"] = np.maximum.accumulate(us["t"].to_numpy(float))
    lead = {0: K.kalshi_frame(kl), 1: K.kalshi_frame(ks) if ks is not None and len(ks) else K.kalshi_frame(kl, complement=True)} if len(kl) else {}
    p = float(r["settlement"])
    return finish(tr, us, lead, 0, {0: p, 1: 1 - p}, r["slug"], out, dict(ev=r["us_event"], grp=r["grp"], start_ts=r["start_ts"]))


def one_esport(a):
    r, us, tr, lead, out = a
    pay = {j: 0.5 if r["result"] == -1 else float(r["result"] == j) for j in (0, 1)}
    us = us.rename(columns={"ts": "t"}).sort_values("t", kind="stable")                      # receive time: the esports slice kept no exchange time for books
    tr = tr.assign(t=tr["ex_ts"].fillna(tr["ts"])).sort_values("t", kind="stable")
    return finish(tr, us, lead, 0 if r["side0"] == 0 else 1, pay, r["slug"], out, dict(ev=r["cid"], grp=r["game"], start_ts=r["start_ts"]))


def esport_jobs(out):
    T = {k: v for k, v in pd.read_csv(out / "es_trades.csv.gz").groupby("slug")}
    for d in ESPORTS:
        cut = lambda x: x[~x.iloc[:, 0].astype(str).str.startswith("#done")]
        L = cut(pd.read_csv(d / "links.csv.gz")).astype({"start_ts": float})
        L = L[L["result"].notna() & (L["start_ts"] < END)]
        g = cut(pd.read_csv(d / "g.csv.gz", dtype={"cid": str})).astype({"ts": float})
        u = cut(pd.read_csv(d / "us.csv.gz")).astype({"ts": float})
        G, U = {k: v for k, v in g.sort_values("ts", kind="stable").groupby("cid")}, dict(list(u.groupby("slug")))
        for r in L.to_dict("records"):
            if r["slug"] in U and r["slug"] in T and r["cid"] in G:
                x, t = G[r["cid"]], T[r["slug"]]
                t = t[(t["ts"] >= U[r["slug"]]["ts"].iloc[0]) & (t["ts"] <= U[r["slug"]]["ts"].iloc[-1] + 5)]
                yield r, U[r["slug"]], t, {j: x[x["j"] == j][["ts", "bid", "ask"]] for j in (0, 1)}, out


def main():
    kind, out = sys.argv[1], Path(sys.argv[2])
    (out / "bbo").mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    if kind == "sports":
        con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        L = pd.read_sql_query("SELECT l.*, r.settlement FROM mk_links l JOIN mk_results r USING (slug) WHERE l.grp != 'esports'", con)
        n = dict(con.execute("SELECT slug, COUNT(*) FROM mm_us_trades GROUP BY slug").fetchall())
        con.close()
        L = L.assign(n=L["slug"].map(n).fillna(0)).sort_values("n", ascending=False)
        jobs, fn = [(r, out) for r in L.to_dict("records")], one_sport
    else:
        jobs, fn = esport_jobs(out), one_esport
    with ProcessPoolExecutor(8) as ex:
        r = [x for x in ex.map(fn, jobs, chunksize=2) if x is not None and len(x)]
    d = pd.concat(r, ignore_index=True)
    for c in ("ti", "mi", "slug", "ev", "grp"):
        d[c] = d[c].astype("category")
    dev = d["start_ts"] < CUT[kind]
    d[dev].to_parquet(out / f"{kind}_dev.parquet")
    d[~dev].to_parquet(out / f"{kind}_hold.parquet")
    print(f"{kind}: {len(d):,} trades, {d['ev'].nunique()} events; dev {dev.sum():,} / {d[dev]['ev'].nunique()}; {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
