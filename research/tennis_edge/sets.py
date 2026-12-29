"""A second price on the same match: Kalshi's set-1 winner market against its match winner, 10 minutes before the listed start. DEV only. sets.py OUT"""
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratings import L, logit, prices  # noqa: E402

o, S, B = Path(sys.argv[1]), requests.Session(), "https://api.elections.kalshi.com/trade-api/v2"


def get(path, **p):
    for i in range(8):
        r = S.get(B + path, params=p, timeout=20)
        if r.status_code != 429 and r.status_code < 500:
            break
        time.sleep(1.5 * (i + 1))
    r.raise_for_status()
    time.sleep(.25)
    return r.json()


f = o / "set_markets.parquet"
if not f.exists():
    rows = []
    for s in ("KXITFSETWINNER", "KXITFWSETWINNER", "KXATPCHALLENGERSETWINNER", "KXWTACHALLENGERSETWINNER"):
        c = None
        while True:
            j = get("/markets", series_ticker=s, status="settled", limit=1000, min_close_ts=int(pd.Timestamp("2026-12-03", tz="UTC").timestamp()), max_close_ts=int(pd.Timestamp("2026-12-10", tz="UTC").timestamp()), **({"cursor": c} if c else {}))
            rows += [(s, m["event_ticker"], m["ticker"], m.get("yes_sub_title"), m.get("title"), m.get("result"), float(m.get("volume_fp") or 0)) for m in j["markets"]]
            c = j.get("cursor")
            if not c or not j["markets"]:
                break
    pd.DataFrame(rows, columns=["series", "event", "ticker", "player", "title", "result", "volume"]).to_parquet(f)
d = pd.read_parquet(f)
print(d.groupby("series").agg(markets=("ticker", "size"), median_volume=("volume", "median")), "\n", d[["event", "ticker", "player", "title"]].head(3).to_string())
one = d[d.event.str.endswith("-1")]
p = prices(o, "dev")
p = p[p.lead == 600]
key = {}
for r in one.itertuples():
    key.setdefault((r.player or "").strip().lower(), []).append(r)
J = []
for r in p.itertuples():
    for x in key.get(r.p0, []):
        J.append((r.slug, r.start, r.bid, r.ask, x.ticker, x.result, x.volume, x.event))
J = pd.DataFrame(J, columns=["slug", "start", "bid", "ask", "ticker", "s1", "vol", "event"])
c = []
tk = J.ticker.unique()
for i in range(0, len(tk), 60):
    j = get("/markets/candlesticks", market_tickers=",".join(tk[i:i + 60]), start_ts=int(J.start.min()) - 7200, end_ts=int(J.start.max()) + 3600, period_interval=60)
    for m in j["markets"]:
        for k in m["candlesticks"]:
            b, a = (k.get("yes_bid") or {}).get("close_dollars"), (k.get("yes_ask") or {}).get("close_dollars")
            c.append((m.get("market_ticker") or m.get("ticker"), float(k["end_period_ts"]), float(b or np.nan), float(a or np.nan)))
c = pd.DataFrame(c, columns=["ticker", "ts", "sb", "sa"]).sort_values("ts")
J = pd.merge_asof(J.sort_values("start"), c, left_on="start", right_on="ts", by="ticker", tolerance=6 * 3600, direction="backward").dropna(subset=["sb", "sa"])
won = pd.read_parquet(o / "panel_dev.parquet", columns=["ev", "pay"]).groupby("ev").pay.first()
J["y"] = J.slug.str.replace("aec-", "", n=1).map(won)
J = J[(J.y.isin([0, 1])) & (J.s1.isin(["yes", "no"]))]
J["m"], J["s"], J["w1"] = (J.bid + J.ask) / 2, (J.sb + J.sa) / 2, (J.s1 == "yes").astype(float)
J = J.drop_duplicates("slug")
print(f"\n{len(J)} matches with both prices; set-1 spread median {100 * (J.sa - J.sb).median():.0f}c, match spread {100 * (J.ask - J.bid).median():.0f}c")
J = J[(J.sa - J.sb <= .10) & (J.ask - J.bid <= .06)]
q = J.s ** 2 * (3 - 2 * J.s)
print(f"{len(J)} usable; match price minus what set 1 implies (independent sets): mean {100 * (J.m - q).mean():+.1f}c, sd {100 * (J.m - q).std():.1f}c")
for nm, y in (("match", J.y), ("set 1", J.w1)):
    b, se = logit(y.to_numpy(float), [L(J.m), L(J.s)])
    print(f"  {nm} result on both prices: match price {b[1]:+.2f} (t {b[1] / se[1]:+.1f}), set-1 price {b[2]:+.2f} (t {b[2] / se[2]:+.1f})")
