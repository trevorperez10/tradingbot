"""Kalshi side of the triangulation study: link every logged Polymarket US esports match to its Kalshi match-winner event and fetch
both teams' 1-minute bid / ask candles. Read-only, no keys, resumable.

    arch -x86_64 .venv/bin/python research/triangulation/fetch.py OUT      # OUT holds matches.csv.gz from the server's pmus.db
"""

from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "research" / "breakout")]
import fetch as BF  # noqa: E402  (research/breakout/fetch.py: paced public GET)
from kalshi_client import KalshiEvent, KalshiOutcome  # noqa: E402
from matcher import EventMatch, EventResolver, SharpEvent  # noqa: E402

SERIES = {"cs2": "KXCS2GAME", "lol": "KXLOLGAME", "dota2": "KXDOTA2GAME", "valorant": "KXVALORANTGAME"}
BEFORE, AFTER = 49 * 3600, 12 * 3600


def f(x):
    return float(x) if x not in (None, "") else float("nan")


def main():
    out = Path(sys.argv[1])
    (out / "candles").mkdir(exist_ok=True)
    m = pd.read_csv(out / "matches.csv.gz")
    m = m[m["game"].isin(SERIES) & m["start_ts"].notna()]
    rows = []
    for game, s in SERIES.items():
        cur = None
        while True:
            j = BF.get("/markets", dict(series_ticker=s, limit=1000, cursor=cur, min_close_ts=int(m["start_ts"].min()) - 86400)) or {}
            rows += [dict(ticker=x["ticker"], event=x["event_ticker"], game=game, team=x["yes_sub_title"], occ=BF.ts(x["occurrence_datetime"]) if x.get("occurrence_datetime") else None,
                          open=BF.ts(x["open_time"]), close=BF.ts(x["close_time"]), result=x.get("result"), volume=f(x.get("volume_fp"))) for x in j.get("markets", [])]
            cur = j.get("cursor")
            if not cur or not j.get("markets"):
                break
    k = pd.DataFrame(rows)
    k.to_parquet(out / "kalshi_markets.parquet")
    print("kalshi markets", len(k), "events", k["event"].nunique(), flush=True)
    link(out, m, k)
    L = pd.read_parquet(out / "links.parquet")
    fail, t0 = [], time.time()

    def one(r):
        p = out / "candles" / f"{r.ticker}.parquet"
        if p.exists():
            return
        try:
            j = BF.get(f"/series/{r.ticker.split('-')[0]}/markets/{r.ticker}/candlesticks", dict(start_ts=int(r.start_ts - BEFORE), end_ts=int(r.start_ts + AFTER), period_interval=1))
            c = pd.DataFrame([dict(ts=x["end_period_ts"], bid=f(x["yes_bid"].get("close_dollars")), ask=f(x["yes_ask"].get("close_dollars")), vol=f(x.get("volume_fp"))) for x in (j or {}).get("candlesticks", [])],
                             columns=["ts", "bid", "ask", "vol"])
            c.to_parquet(p)
        except Exception as e:  # noqa: BLE001
            fail.append([r.ticker, repr(e)[:120]])
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(one, L.itertuples()))
    (out / "failures.json").write_text(json.dumps(fail))
    print(f"CANDLES DONE {len(L)} markets, failed {len(fail)}, 429s {BF.N429[0]}, {time.time() - t0:.0f}s", flush=True)


def link(out, m, k):
    """links.parquet: cid, side (global outcome), ticker."""
    ev = []
    for e, x in k.groupby("event"):
        if len(x) == 2:
            ev.append((e, x))
    use = m.to_dict("records")
    res = resolve(use, ev)
    L = pd.DataFrame(res)
    L.to_parquet(out / "links.parquet")
    print("matches", len(m), "linked", L["cid"].nunique(), "by game", L.groupby("game")["cid"].nunique().to_dict(), flush=True)


def resolve(use, ev):
    """matcher.py's rules through EventResolver; dates come from the ticker's day because Kalshi's event time runs hours off."""
    kal, info = [], {}
    for e, x in ev:
        a, b = x.iloc[0], x.iloc[1]
        info[e] = x
        t = re.search(r"-(\d\d)([A-Z]{3})(\d\d)(\d{4})?", e)
        when = datetime.strptime("".join(t.groups()[:3]) + (t.group(4) or "1700"), "%y%b%d%H%M").replace(tzinfo=timezone.utc).timestamp() + 5 * 3600 if t else a["occ"]
        kal.append(KalshiEvent(e, f"{a['team']} vs {b['team']}", (KalshiOutcome(a["ticker"], a["team"]), KalshiOutcome(b["ticker"], b["team"])),
                               start_time=datetime.fromtimestamp(when, timezone.utc), game=a["game"], series_ticker=e.split("-")[0]))
    rs, claims, out = EventResolver(), {}, []
    for r in use:                                                 # only events within the resolver's 12h window (same links, far fewer comparisons)
        s = SharpEvent(r["cid"], (r["name0"], r["name1"]), datetime.fromtimestamp(r["start_ts"], timezone.utc), game=r["game"])
        z = rs._resolve_one(s, [k for k in kal if k.game == r["game"] and abs((k.start_time - s.start_time).total_seconds()) <= 43200])
        if isinstance(z, EventMatch):
            claims.setdefault(z.event_ticker, []).append((r, z))
    for e, group in claims.items():
        if len(group) > 1:                                        # two matches claiming one Kalshi event: neither is linked
            continue
        r, z = group[0]
        for side, tk in enumerate(z.tickers):
            q = info[e].set_index("ticker").loc[tk]
            out.append(dict(cid=r["cid"], game=r["game"], side=side, ticker=tk, start_ts=r["start_ts"], result=r["result"], k_result=q["result"], k_volume=q["volume"], k_close=q["close"]))
    return out


if __name__ == "__main__":
    main()
