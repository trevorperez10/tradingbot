"""Settled Kalshi esports match-winner events -> json, then link to stored Polymarket matches."""
from pathlib import Path
import json, sys, time
from datetime import datetime, timezone
ROOT = Path(__file__).resolve().parent.parent   # the project folder
sys.path.insert(0, str(ROOT))
import pandas as pd
from kalshi_client import KalshiRestClient, KalshiEvent, KalshiOutcome, _parse_ts
from games import KALSHI_SERIES_GAMES, detect_game
from matcher import EventResolver, SharpEvent
S = sys.argv[1]
rest = KalshiRestClient()
raw = []
for series in KALSHI_SERIES_GAMES:
    ev = rest._paginate("/events", "events", series_ticker=series, status="settled", with_nested_markets="true", limit=200)
    print(series, len(ev), flush=True)
    raw += ev
json.dump(raw, open(f"{S}/kalshi_settled.json", "w"))
events, results = [], {}
for e in raw:
    ms = e.get("markets") or []
    times = [t for t in (_parse_ts(m.get("occurrence_datetime") or m.get("expected_expiration_time")) for m in ms) if t]
    for m in ms:
        results[m["ticker"]] = m.get("result")
    events.append(KalshiEvent(e["event_ticker"], e.get("title", ""),
                              tuple(KalshiOutcome(m["ticker"], m.get("yes_sub_title") or m.get("title", "")) for m in ms),
                              min(times) if times else None, detect_game(e.get("series_ticker", ""), e["event_ticker"], e.get("title")),
                              e.get("series_ticker", "")))
pm = pd.read_sql("select * from poly_matches where closed=1 and winner is not null", __import__("sqlite3").connect(str(ROOT / "copytrade.db")))
sharp = [SharpEvent(f"poly:{r.condition_id}", (r.outcome0, r.outcome1),
                    datetime.fromtimestamp(r.start_ts, timezone.utc) if r.start_ts else None, r.league, r.game)
         for r in pm.itertuples()]
t0 = time.time()
res = EventResolver().resolve(sharp, events)
print("resolved in", round(time.time() - t0), "s; links", len(res.matches), "of", len(sharp), "poly /", len(events), "kalshi events")
rows = []
win = dict(zip("poly:" + pm.condition_id, pm.winner))
for m in res.matches:
    rows.append({"condition_id": m.sharp_event_id[5:], "event_ticker": m.event_ticker, "score": m.score,
                 "ticker0": m.tickers[0], "ticker1": m.tickers[1], "label0": m.labels[0], "label1": m.labels[1],
                 "poly_winner": win[m.sharp_event_id], "k_res0": results.get(m.tickers[0]), "k_res1": results.get(m.tickers[1])})
L = pd.DataFrame(rows)
L["agree"] = ((L.poly_winner == 0) & (L.k_res0 == "yes")) | ((L.poly_winner == 1) & (L.k_res1 == "yes"))
print("winner agreement", L.agree.mean(), "n", len(L)); print(L[~L.agree].head())
L.to_parquet(f"{S}/links.parquet")
print(pd.Series([r.reason for r in res.rejections]).value_counts().head(8))
