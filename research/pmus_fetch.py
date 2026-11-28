"""Download Polymarket US esports match-winner markets and their 1-minute price histories, linked to the 90-day
global history in HISTORY_DIR (research/lag.py data). Free, read-only, about 20 minutes.

    .venv/bin/python research/pmus_fetch.py /var/tmp/lag_esports /var/tmp/pmus_hist

Writes us_markets.parquet, links.parquet (cid, slug, side0 = which US side is global outcome 0, poly_winner, start_ts,
game) and hist.parquet (cid, t, lp, sp). Price-history labels are the START of the minute (real time ~label + 60-90s).
"""
import sqlite3, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd, requests
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kalshi_client import KalshiEvent, KalshiOutcome
from matcher import EventResolver, SharpEvent

G = "https://gateway.polymarket.us"


def get(s, p, q):
    for _ in range(8):
        try:
            r = s.get(G + p, params=q, timeout=30)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After") or 10)); continue
            if r.status_code >= 500:
                time.sleep(3); continue
            r.raise_for_status(); return r.json()
        except requests.RequestException:
            time.sleep(3)
    raise RuntimeError(f"{p} {q}")


def main(H, O):
    O = Path(O); O.mkdir(parents=True, exist_ok=True); s = requests.Session()
    if not (O / "us_markets.parquet").exists():
        ev, off = {}, 0
        while True:
            e = get(s, "/v1/events", {"closed": "true", "limit": 100, "tagSlug": "esports", "offset": off}).get("events", [])
            ev.update({x["slug"]: x for x in e}); off += 100
            if len(e) < 100: break
            time.sleep(.15)
        rows = []
        for x in ev.values():
            for m in x.get("markets") or []:
                if m.get("sportsMarketType") != "esports_match_winner": continue
                sd = sorted(m.get("marketSides") or [], key=lambda z: not z.get("long"))
                if len(sd) == 2:
                    n = [((z.get("team") or {}).get("name") or z.get("description") or "").strip() for z in sd]
                    rows.append(dict(slug=m["slug"], a=n[0], b=n[1], start=m.get("gameStartTime") or x.get("startTime"), title=x.get("title")))
        d = pd.DataFrame(rows).drop_duplicates("slug"); d["game"] = d.slug.str.split("-").str[1]; d["start"] = pd.to_datetime(d.start, utc=True, errors="coerce")
        d.to_parquet(O / "us_markets.parquet"); print("US markets", len(d), flush=True)
    U = pd.read_parquet(O / "us_markets.parquet"); U = U[U.game.isin(["cs2", "lol", "dota2"]) & U.start.notna()].reset_index(drop=True)
    U["ts"] = (U.start - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    h = pd.read_parquet(f"{H}/links.parquet"); h = h[h.agree]
    m = pd.read_sql("select condition_id cid, game, outcome0 o0, outcome1 o1, start_ts from poly_matches",
                    sqlite3.connect("file:/Users/nancyperez/tradingbot/copytrade.db?mode=ro", uri=True))
    A = h[["condition_id", "poly_winner"]].rename(columns={"condition_id": "cid"}).merge(m, on="cid"); A = A[A.game.isin(["cs2", "lol", "dota2"])]
    out, R = [], EventResolver(); T = lambda x: pd.Timestamp(x, unit="s", tz="UTC").to_pydatetime()
    for (gm, day), g in A.assign(day=(A.start_ts // 86400).astype(int)).groupby(["game", "day"]):
        u = U[(U.game == gm) & U.ts.between(g.start_ts.min() - 6 * 3600, g.start_ts.max() + 6 * 3600)]
        if u.empty: continue
        ev = [KalshiEvent(event_ticker=r.slug, title=r.title or "", outcomes=(KalshiOutcome(r.slug + ":0", r.a), KalshiOutcome(r.slug + ":1", r.b)), start_time=T(r.ts), game=gm) for r in u.itertuples()]
        sh = [SharpEvent(r.cid, (r.o0, r.o1), T(r.start_ts), "", gm) for r in g.itertuples()]
        for em in R.resolve(sh, ev).matches:
            k = {x.outcome_index: x.ticker for x in em.kalshi_markets()}
            out.append((em.sharp_event_id, k[0].rsplit(":", 1)[0], int(k[0].rsplit(":", 1)[1])))
    K = pd.DataFrame(out, columns=["cid", "slug", "side0"]).merge(A, on="cid").drop_duplicates("slug", keep=False)
    K.to_parquet(O / "links.parquet"); print("linked", len(K), K.game.value_counts().to_dict(), flush=True)

    def f(r):
        x = get(requests.Session(), "/v1/price-history", {"symbol": r.slug, "fidelity": 1, "timestamp.startTimestamp": int(r.start_ts - 900),
                                                          "timestamp.endTimestamp": int(r.start_ts + 6 * 3600)}); time.sleep(.2)
        return [(r.cid, p["timestamp"], p["longPrice"], p["shortPrice"]) for p in x.get("history") or []]
    P, t0 = [], time.time()
    with ThreadPoolExecutor(2) as ex:
        for i, x in enumerate(ex.map(f, list(K.itertuples())), 1):
            P += x
            if i % 300 == 0: print(i, len(K), len(P), round(time.time() - t0), "s", flush=True)
    pd.DataFrame(P, columns=["cid", "t", "lp", "sp"]).to_parquet(O / "hist.parquet")
    print("DONE", len(P), "points,", pd.DataFrame(P, columns=["cid", "t", "lp", "sp"]).cid.nunique(), "of", len(K), "matches", flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:3])
