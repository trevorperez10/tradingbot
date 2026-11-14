"""Lag backtest prep for any sport: link settled Kalshi match-winner events to a Polymarket copytrade DB.

    python research/sport_links.py SCRATCH DB SERIES [SERIES ...]
    e.g. research/sport_links.py /var/tmp/tennis copytrade_tennis.db KXATPMATCH KXWTAMATCH ...

Writes SCRATCH/links.parquet (same shape as kevents.py) and SCRATCH/fills2.parquet (taker-flagged Polymarket fills,
only the columns lag.py reads). Then run ktrades.py, lag.py and bands.py on SCRATCH unchanged.
"""
from pathlib import Path
import json, sqlite3, sys, time
from datetime import datetime, timezone
ROOT = Path(__file__).resolve().parent.parent   # the project folder
sys.path.insert(0, str(ROOT))
import pandas as pd
from kalshi_client import KalshiRestClient, KalshiEvent, KalshiOutcome, _parse_ts
from matcher import EventResolver, SharpEvent

S, DB, SERIES = sys.argv[1], sys.argv[2], sys.argv[3:]
Path(S).mkdir(parents=True, exist_ok=True)
con = sqlite3.connect(str(ROOT / DB) if not Path(DB).is_absolute() else DB)
pm = pd.read_sql("select condition_id, game, league, start_ts, winner, outcome0, outcome1 from poly_matches "
                 "where closed=1 and winner is not null", con)
lo = pm.start_ts.min() - 86400
print("polymarket matches", len(pm), "from", datetime.fromtimestamp(pm.start_ts.min(), timezone.utc), flush=True)

rest = KalshiRestClient()
raw = []
cached = Path(f"{S}/kalshi_settled.json")
if cached.exists():                                  # rerun: reuse the fetched events
    raw, SERIES = json.load(open(cached)), []
for series in SERIES:
    ev = rest._paginate("/events", "events", series_ticker=series, status="settled", with_nested_markets="true",
                        limit=200, min_close_ts=int(lo))
    print(series, len(ev), flush=True)
    raw += ev
if SERIES:
    json.dump(raw, open(cached, "w"))
events, results = [], {}
for e in raw:
    ms = e.get("markets") or []
    if len(ms) != 2:
        continue
    times = [t for t in (_parse_ts(m.get("occurrence_datetime") or m.get("expected_expiration_time")) for m in ms) if t]
    for m in ms:
        results[m["ticker"]] = m.get("result")
    events.append(KalshiEvent(e["event_ticker"], e.get("title", ""),
                              tuple(KalshiOutcome(m["ticker"], m.get("yes_sub_title") or m.get("title", "")) for m in ms),
                              min(times) if times else None, None, e.get("series_ticker", "")))
sharp = [SharpEvent(f"poly:{r.condition_id}", (r.outcome0, r.outcome1),
                    datetime.fromtimestamp(r.start_ts, timezone.utc) if r.start_ts else None, r.league, None)
         for r in pm.itertuples()]
t0 = time.time()
# Compare each Polymarket match only with Kalshi events within the resolver's time window (the time filter would
# reject the rest anyway); comparing every pair is 100M+ fuzzy scores. Contested claims handled as in resolve().
import bisect
from matcher import Rejection
resolver = EventResolver()
events = sorted((k for k in events if k.start_time), key=lambda k: k.start_time)
etimes = [k.start_time for k in events]
proposed, rejections = [], []
for sh in sharp:
    if sh.start_time is None:
        continue
    lo_i = bisect.bisect_left(etimes, sh.start_time - resolver.max_time_diff)
    hi_i = bisect.bisect_right(etimes, sh.start_time + resolver.max_time_diff)
    out = resolver._resolve_one(sh, events[lo_i:hi_i])
    (proposed if not isinstance(out, Rejection) else rejections).append(out)
claims = {}
for m in proposed:
    claims.setdefault(m.event_ticker, []).append(m)
class res:                                           # same fields resolve() returns
    matches = [g[0] for g in claims.values() if len(g) == 1]
    rejections = rejections + [Rejection(m.sharp_event_id, "kalshi_event_contested", m.score, t)
                               for t, g in claims.items() if len(g) > 1 for m in g]
print("resolved in", round(time.time() - t0), "s; links", len(res.matches), "of", len(sharp), "poly /",
      len(events), "kalshi events", flush=True)
win = dict(zip("poly:" + pm.condition_id, pm.winner))
L = pd.DataFrame([{"condition_id": m.sharp_event_id[5:], "event_ticker": m.event_ticker, "score": m.score,
                   "ticker0": m.tickers[0], "ticker1": m.tickers[1], "label0": m.labels[0], "label1": m.labels[1],
                   "poly_winner": win[m.sharp_event_id], "k_res0": results.get(m.tickers[0]),
                   "k_res1": results.get(m.tickers[1])} for m in res.matches])
L["agree"] = ((L.poly_winner == 0) & (L.k_res0 == "yes")) | ((L.poly_winner == 1) & (L.k_res1 == "yes"))
print("winner agreement", round(L.agree.mean(), 4), "n", len(L))
print(L[~L.agree][["label0", "label1", "poly_winner", "k_res0", "k_res1"]].head())
print(L.event_ticker.str.split("-").str[0].value_counts())
L.to_parquet(f"{S}/links.parquet")
print(pd.Series([r.reason for r in res.rejections]).value_counts().head(8))

# taker-flagged fills for the linked matches only (taker = largest row in each tx, as in pnl.py)
ids = set(L.condition_id)
t = pd.read_sql("select substr(trade_key,1,66) tx, condition_id, outcome_index, price, size, ts from poly_trades", con)
t = t[t.condition_id.isin(ids)]
r = t.groupby(["tx", "condition_id"])["size"].rank(method="first", ascending=False)
t["taker"] = r == 1
t = t.merge(pm[["condition_id", "start_ts"]], on="condition_id")
t.drop(columns=["tx"]).to_parquet(f"{S}/fills2.parquet")
print("fills", len(t), "taker", int(t.taker.sum()))
