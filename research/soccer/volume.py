"""How much do the three venues trade on the same soccer matches (and on other sports), Dec 3-15 2026? Descriptive; public data, read-only.

    arch -x86_64 .venv/bin/python research/soccer/volume.py OUT
US = contracts on our recorded tape (it omits some trades: the exchange's counter is a median 1.46x higher). Kalshi = the winner markets' own volume, contracts.
Global = Gamma's volume of the match-winner markets, dollars, by league (matches not linked one by one)."""
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

DB, OUT = "/var/tmp/orderflow/mmk/mmk.db", Path(sys.argv[1])
K, G = "https://external-api.kalshi.com/trade-api/v2/markets", "https://gamma-api.polymarket.com/"
SAME = {"lg1": "fl1", "ligpor": "por", "lmx": "mex", "eflch": "elc", "tsl": "tur", "uecl": "col", "scp": "scop"}


def get(u, **p):
    for i in range(6):
        r = requests.get(u, params=p, timeout=30)
        if r.status_code == 200:
            return r.json()
        time.sleep(1.5 * (i + 1))
    raise SystemExit(f"{u}: HTTP {r.status_code}")


def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    L = pd.read_sql("SELECT l.slug, l.us_event, l.grp, l.start_ts, l.k_long, l.k_short FROM mk_links l JOIN mk_results r USING (slug)", con)
    L["us"] = L["slug"].map(pd.read_sql("SELECT slug, SUM(qty) q FROM mm_us_trades GROUP BY slug", con).set_index("slug")["q"]).fillna(0)
    tk = sorted(set(L["k_long"]) | set(L["k_short"].dropna()))
    vol = {}
    for i in range(0, len(tk), 100):
        for m in get(K, tickers=",".join(tk[i:i + 100]), limit=1000)["markets"]:
            vol[m["ticker"]] = float(m.get("volume_fp") or m.get("volume") or 0)
        time.sleep(0.3)
    print(f"Kalshi volume found for {len(vol)} of {len(tk)} markets")
    L["kalshi"] = L["k_long"].map(vol).fillna(0) + L["k_short"].map(vol).fillna(0)
    e = L.groupby(["grp", "us_event"])[["us", "kalshi"]].sum().reset_index()
    e.to_parquet(OUT / "volume.parquet")
    print("\nContracts a match, median and mean (thousands), and US share of the two")
    t = e.groupby("grp").agg(matches=("us", "size"), us_median=("us", "median"), us_mean=("us", "mean"), k_median=("kalshi", "median"), k_mean=("kalshi", "mean"), us=("us", "sum"), k=("kalshi", "sum"))
    t["us_share"] = t["us"] / (t["us"] + t["k"])
    print((t.drop(columns=["us", "k"]) / [1, 1e3, 1e3, 1e3, 1e3, 1]).round(2).to_string())
    ser = {s["sport"]: s["series"] for s in get(G + "sports")}
    s = e[e["grp"] == "soccer"].assign(lg=lambda x: x["us_event"].str.split("-").str[0])

    def glob(lg):
        g, off, v = SAME.get(lg, lg), 0, []
        if g not in ser:
            return lg, []
        while True:
            d = get(G + "events", series_id=ser[g], limit=100, offset=off, start_time_min="2026-12-03T00:00:00Z", start_time_max="2026-12-16T00:00:00Z")
            v += [sum(float(m.get("volumeNum") or 0) for m in x["markets"] if m.get("sportsMarketType") == "moneyline") for x in d if any(m.get("sportsMarketType") == "moneyline" for m in x["markets"]) and "more-markets" not in x["slug"]]
            off += 100
            if len(d) < 100:
                return lg, v
    with ThreadPoolExecutor(4) as ex:
        gl = dict(ex.map(glob, sorted(s["lg"].unique())))
    t = s.groupby("lg").agg(matches=("us", "size"), us=("us", "mean"), kalshi=("kalshi", "mean")) / [1, 1e3, 1e3]
    t["global_usd"], t["global_n"] = [pd.Series(gl[i], dtype=float).mean() / 1e3 for i in t.index], [len(gl[i]) for i in t.index]
    t["us_vs_kalshi"] = t["us"] / t["kalshi"]
    print("\nSoccer by league, thousands a match")
    print(t.sort_values("kalshi", ascending=False).round(2).to_string())


if __name__ == "__main__":
    main()
