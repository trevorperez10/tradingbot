"""Kalshi soccer: every settled market of every match since Oct 1 2026, winner and side markets alike. Read-only, no key.

    arch -x86_64 .venv/bin/python research/soccer_deep/fetch.py list OUT           # OUT/markets.parquet
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "soccer"))
from kalshi_fetch import get, tm  # noqa: E402

KINDS = ["1HTOTAL", "1HSPREAD", "1HBTTS", "1HSCORE", "1H", "2HTOTAL", "2HSPREAD", "2HBTTS", "2H", "TEAMTOTAL", "TCORNERS", "CORNERS", "TOTAL", "SPREAD", "BTTS", "SCORE", "FIRSTGOAL", "GOAL", "FTTS",
         "MOV", "ADVANCE", "SOA", "AST", "GAME"]
ZERO = ["SCORE", "1HSCORE", "FIRSTGOAL", "GOAL", "TEAMTOTAL", "FTTS"]                # kinds whose never-traded markets are fetched too
START = tm("2026-10-01T00:00Z")


def kind(t):
    return next((k for k in KINDS if t.endswith(k)), None)


def series():
    s = [x for x in get("series", category="Sports", include_volume="true")["series"] if "Soccer" in (x.get("tags") or [])]
    return pd.DataFrame([dict(series=x["ticker"], kind=kind(x["ticker"]), fee=.0175 * x["fee_multiplier"] if "maker" in x["fee_type"] else 0.0, mult=x["fee_multiplier"]) for x in s
                         if kind(x["ticker"]) and float(x.get("volume_fp") or 0) > 0 and not x["ticker"].startswith("KXWC")])


def one(a):
    r, o = a
    f, out = o / "list" / f"{r.series}.parquet", []
    if f.exists():
        return
    for path, extra in (("historical/markets", {}), ("markets", dict(status="settled"))):
        c = None
        while True:
            d = get(path, free=True, series_ticker=r.series, limit=1000, **extra, **({"cursor": c} if c else {}))
            m = d["markets"]
            out += [dict(series=r.series, kind=r.kind, fee=r.fee, mult=r.mult, ev=x["event_ticker"], ticker=x["ticker"], label=x.get("yes_sub_title"), strike=x.get("floor_strike"), result=x["result"],
                         open=tm(x["open_time"]), close=tm(x["close_time"]), exp=x.get("expected_expiration_time"), occ=x.get("occurrence_datetime"), volume=float(x["volume_fp"])) for x in m if tm(x["close_time"]) >= START]
            c = d.get("cursor")
            if not c or not m or max(tm(x["close_time"]) for x in m) < START - 20 * 86400:
                break
            time.sleep(.1)
    pd.DataFrame(out).to_parquet(f)


def listing(o):
    t0, s = time.time(), series()
    (o / "list").mkdir(exist_ok=True)
    with ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(one, [(r, o) for r in s.itertuples()]), 1):
            if i % 100 == 0:
                print(i, "of", len(s), f"{time.time() - t0:.0f}s", flush=True)
    d = pd.concat([x for x in (pd.read_parquet(f) for f in sorted((o / "list").glob("*"))) if len(x)]).drop_duplicates("ticker")
    d["match"] = d["ev"].str.split("-", n=1).str[1]
    d.to_parquet(o / "markets.parquet")
    print(f"{len(s)} series, {len(d):,} markets, {d.match.nunique():,} match codes, {time.time() - t0:.0f}s")
    print(d.groupby("kind").agg(events=("ev", "nunique"), markets=("ticker", "size"), contracts_m=("volume", lambda v: round(v.sum() / 1e6, 1)), voids=("result", lambda r: (~r.isin(["yes", "no"])).sum())).sort_values("contracts_m", ascending=False).to_string())


def table(o):
    """markets with a kick-off: 3 hours before Kalshi's expected expiration, checked against the winner market's close."""
    d = pd.read_parquet(o / "markets.parquet")
    g = d[d["kind"] == "GAME"]
    k = g.assign(ko=pd.to_datetime(g["exp"], utc=True, format="ISO8601").map(lambda x: x.timestamp()) - 3 * 3600).groupby("match").agg(ko=("ko", "first"), end=("close", "max"), n=("ticker", "size"), yes=("result", lambda r: (r == "yes").sum()), league=("series", "first"), ns=("series", "nunique"))
    k["len"] = (k["end"] - k["ko"]) / 60
    k = k[(k["n"] == 3) & (k["yes"] == 1) & (k["ns"] == 1) & k["len"].between(100, 135)]
    return d.merge(k[["ko", "end", "league"]], left_on="match", right_index=True)


def candles(o, a, z, never=""):
    """OUT/c/<match>.parquet: 1-minute closes from 90 min before kick-off to the end, hourly ones for the two days before. With `never`, the markets that never traded, into OUT/c0:
    leaving them out favours winners (a scorer's market trades after he scores), so build.py adds them back for the kinds where that matters."""
    d, t0, bad = table(o), time.time(), []
    d = d[(d["ko"] >= tm(a + "T00:00Z")) & (d["ko"] < tm(z + "T00:00Z")) & ((d["volume"] == 0) & d["kind"].isin(ZERO) if never else d["volume"] > 0)]
    out = o / ("c0" if never else "c")
    out.mkdir(exist_ok=True)

    def one(x):
        m, g = x
        f = out / f"{m}.parquet"
        if f.exists():
            return
        ko, end, t, rows = int(g["ko"].iloc[0]), int(g["end"].iloc[0]), sorted(g["ticker"]), []
        try:
            for per, s, e, n in ((60, ko - 48 * 3600, ko - 3600, 100), (1, ko - 5400, end + 60, min(100, 9900 // ((end + 60 - ko + 5400) // 60 + 1)))):
                for i in range(0, len(t), n):
                    for y in get("markets/candlesticks", market_tickers=",".join(t[i:i + n]), start_ts=s, end_ts=e, period_interval=per)["markets"]:
                        rows += [(y["market_ticker"], per, c["end_period_ts"], c["yes_bid"].get("close_dollars"), c["yes_ask"].get("close_dollars"), c["volume_fp"]) for c in y["candlesticks"]]
            r = pd.DataFrame(rows, columns=["ticker", "per", "t", "bid", "ask", "vol"])
            r[["bid", "ask", "vol"]] = r[["bid", "ask", "vol"]].apply(pd.to_numeric).astype("float32")
            r.to_parquet(f)
        except Exception as ex:  # noqa: BLE001
            bad.append((m, str(ex)))

    L = [(m, g) for m, g in d.groupby("match")]
    print(len(L), "matches", d.ticker.nunique(), "markets", flush=True)
    with ThreadPoolExecutor(6) as ex:
        for i, _ in enumerate(ex.map(one, sorted(L, key=lambda x: hash(x[0]) % 9973)), 1):
            if i % 100 == 0:
                print(i, "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:3], flush=True)


if __name__ == "__main__":
    dict(list=listing, candles=candles)[sys.argv[1]](Path(sys.argv[2]), *sys.argv[3:])
