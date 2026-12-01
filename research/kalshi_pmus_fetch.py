"""Kalshi side of research/kalshi_pmus_us_sports.py: link Kalshi game-winner events to the Polymarket US US-sports
markets in links.parquet (research/pmus_sports_fetch.py), then download 1-minute candlesticks. Free, read-only.
Nov 30 2026.

    .venv/bin/python research/kalshi_pmus_fetch.py /var/tmp/pmus_sports

1. US team names: re-list closed US events by league tag and take each linked market's two sides (long first).
   Kalshi labels teams by location ("San Antonio", "Los Angeles C"), so the US label is the team name minus its
   nickname, plus the nickname's initial when two teams in that league share a location. Colleges use the school name.
2. Kalshi settled events per series, linked with matcher.EventResolver (default rules), each US market compared only
   with Kalshi events within the resolver's time window. Kalshi result must agree with the US winner.
3. Candlesticks (period 1 min) for the Kalshi YES market of the US long team, from start - 15 min to start + 6h.
Writes kalshi_links.parquet (cid, grp, event_ticker, ticker0, ticker1, labels, score, us_winner, start_ts) and
kalshi_candles.parquet (cid, end_ts, bid, ask, last, volume). Resumable (cached events / candles per league).
"""
import bisect, json, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pandas as pd, requests
from kalshi_client import KalshiRestClient, KalshiEvent, KalshiOutcome, _parse_ts
from matcher import EventResolver, SharpEvent, Rejection

G = "https://gateway.polymarket.us"
KB = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = {"nba": "KXNBAGAME", "nhl": "KXNHLGAME", "nfl": "KXNFLGAME", "cfb": "KXNCAAFGAME", "cbb": "KXNCAAMBGAME",
          "wcbb": "KXNCAAWBGAME", "mlb": "KXMLBGAME"}
PRO = {"nba", "nhl", "nfl", "mlb"}
TAGS = {"nfl": ["nfl"] + [f"nfl-week-{i}" for i in range(1, 19)]}


def get(s, url, q):
    for _ in range(8):
        try:
            r = s.get(url, params=q, timeout=30)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After") or 5)); continue
            if r.status_code == 404:
                return None
            if r.status_code >= 500:
                time.sleep(3); continue
            r.raise_for_status(); return r.json()
        except requests.RequestException:
            time.sleep(3)
    return None


def us_sides(s, lg, want):
    """{US market slug: [(name, safeName) long, (name, safeName) short], long_won}."""
    out = {}
    for tag in TAGS.get(lg, [lg]):
        off = 0
        while True:
            e = (get(s, f"{G}/v1/events", {"closed": "true", "limit": 100, "tagSlug": tag, "offset": off}) or {}).get("events", [])
            for x in e:
                for m in x.get("markets") or []:
                    if m.get("slug") in want:
                        sd = sorted(m.get("marketSides") or [], key=lambda z: not z.get("long"))
                        if len(sd) == 2:
                            out[m["slug"]] = ([((z.get("team") or {}).get("name") or z.get("description"),
                                                (z.get("team") or {}).get("safeName") or "") for z in sd],
                                              [str(z.get("price")) in ("1", "1.0", "1.000") for z in sd])
            off += 100
            if len(e) < 100:
                break
    return out


def location(name, safe):
    """Team name minus nickname. The two fields come in either order (NHL puts the full name in safeName)."""
    full, nick = (name, safe) if len(name or "") >= len(safe or "") else (safe, name)
    if nick and full.endswith(" " + nick):
        return full[: -len(nick)].strip()
    tail = " ".join((nick or "").split()[1:])                 # NFL safeName "NE Patriots": drop the abbreviation
    return full[: -len(tail)].strip() if tail and full.endswith(" " + tail) else full


def initial(name, safe):
    """First letter of what location() stripped (Kalshi's "Los Angeles C")."""
    full = max((name, safe), key=lambda v: len(v or ""))
    rest = full[len(location(name, safe)):].strip()
    return rest[:1].upper()


def candles(s, series, ticker, a, b):
    q = {"start_ts": a, "end_ts": b, "period_interval": 1}
    d = get(s, f"{KB}/series/{series}/markets/{ticker}/candlesticks", q)
    if d is None:                                          # settled before Kalshi's historical cutoff
        d = get(s, f"{KB}/historical/markets/{ticker}/candlesticks", q)
    if d is None:
        return None
    def f(o, k):
        v = (o or {}).get(k + "_dollars", (o or {}).get(k))
        return float(v) if v is not None else None
    rows = []
    for c in d.get("candlesticks") or []:
        v = c.get("volume_fp", c.get("volume"))
        rows.append((c["end_period_ts"], f(c.get("yes_bid"), "close"), f(c.get("yes_ask"), "close"),
                     f(c.get("price"), "close"), float(v) if v is not None else 0.0))
    return rows


def main(D):
    D = Path(D); s = requests.Session(); rest = KalshiRestClient()
    U = pd.read_parquet(D / "links.parquet")
    U = U[U.game.isin(SERIES)]
    allL, allC = [], []
    for lg, series in SERIES.items():
        Lp, Cp = D / f"klinks_{lg}.parquet", D / f"kcandles_{lg}.parquet"
        if Lp.exists() and Cp.exists():
            allL.append(pd.read_parquet(Lp)); allC.append(pd.read_parquet(Cp)); continue
        u = U[U.game == lg]
        sides = us_sides(s, lg, set(u.cid))
        if lg in PRO:
            teams = {t for v in sides.values() for t in v[0]}
            locs = pd.Series([location(n, sf) for n, sf in teams])
            dup = set(locs[locs.duplicated()])
        sharp, win = [], {}
        for r in u.itertuples():
            if r.cid not in sides:
                continue
            (t0, t1), won = sides[r.cid]
            if sum(won) != 1 or (0 if won[0] else 1) != (0 if r.poly_winner == r.side0 else 1):
                continue
            labs = []
            for n, sf in (t0, t1):
                if lg in PRO:
                    loc = location(n, sf)
                    ini = initial(n, sf)
                    labs.append(f"{loc} {ini}" if loc in dup and ini else loc)
                else:
                    labs.append(n)
            sharp.append(SharpEvent(r.cid, tuple(labs), datetime.fromtimestamp(r.start_ts, timezone.utc), lg, None))
            win[r.cid] = 0 if won[0] else 1
        cache = D / f"kalshi_events_{lg}.json"
        if cache.exists():
            raw = json.load(open(cache))
        else:
            raw = rest._paginate("/events", "events", series_ticker=series, status="settled", with_nested_markets="true",
                                 limit=200, min_close_ts=int(u.start_ts.min() - 2 * 86400))
            if any(not e.get("markets") for e in raw):      # settled before Kalshi's historical cutoff
                hm = {}
                for m in rest._paginate("/historical/markets", "markets", series_ticker=series, limit=1000):
                    hm.setdefault(m["event_ticker"], []).append(m)
                for e in raw:
                    if not e.get("markets"):
                        e["markets"] = hm.get(e["event_ticker"], [])
            json.dump(raw, open(cache, "w"))
        events, res = [], {}
        for e in raw:
            ms = e.get("markets") or []
            if len(ms) != 2:
                continue
            ts = [t for t in (_parse_ts(m.get("occurrence_datetime") or m.get("expected_expiration_time")) for m in ms) if t]
            for m in ms:
                res[m["ticker"]] = m.get("result")
            events.append(KalshiEvent(e["event_ticker"], e.get("title", ""),
                                      tuple(KalshiOutcome(m["ticker"], m.get("yes_sub_title") or "") for m in ms),
                                      min(ts) if ts else None, None, series))
        resolver = EventResolver()
        events = sorted((k for k in events if k.start_time), key=lambda k: k.start_time)
        et = [k.start_time for k in events]
        prop, rej = [], []
        for sh in sharp:
            i = bisect.bisect_left(et, sh.start_time - resolver.max_time_diff)
            j = bisect.bisect_right(et, sh.start_time + resolver.max_time_diff)
            o = resolver._resolve_one(sh, events[i:j])
            (rej if isinstance(o, Rejection) else prop).append(o)
        claims = {}
        for m in prop:
            claims.setdefault(m.event_ticker, []).append(m)
        ms = [g[0] for g in claims.values() if len(g) == 1]
        L = pd.DataFrame([dict(cid=m.sharp_event_id, grp=lg, event_ticker=m.event_ticker, score=m.score,
                               ticker0=m.tickers[0], ticker1=m.tickers[1], label0=m.labels[0], label1=m.labels[1],
                               us_winner=win[m.sharp_event_id], k0=res.get(m.tickers[0]), k1=res.get(m.tickers[1]))
                          for m in ms], columns=["cid", "grp", "event_ticker", "score", "ticker0", "ticker1", "label0",
                                             "label1", "us_winner", "k0", "k1"])
        L = L.merge(u[["cid", "start_ts", "title"]], on="cid")
        agree = ((L.us_winner == 0) & (L.k0 == "yes") & (L.k1 == "no")) | ((L.us_winner == 1) & (L.k1 == "yes") & (L.k0 == "no"))
        print(f"{lg}: US {len(u)}, with sides {len(sharp)}, Kalshi events {len(events)}, linked {len(L)}, "
              f"result agrees {int(agree.sum())}, disagrees {int((~agree).sum())} "
              f"(Kalshi results: {L[~agree][['k0', 'k1']].astype(str).agg('/'.join, axis=1).value_counts().to_dict()})", flush=True)
        print("   rejections:", pd.Series([r.reason for r in rej + [Rejection(m.sharp_event_id, 'contested', 0) for g in claims.values() if len(g) > 1 for m in g]]).value_counts().to_dict(), flush=True)
        L = L[agree].reset_index(drop=True)
        L.to_parquet(Lp)

        def one(r):
            ss = requests.Session(); rows = candles(ss, series, r.ticker0, int(r.start_ts - 900), int(r.start_ts + 6 * 3600))
            time.sleep(.15)
            return r.cid, rows
        C, fail = [], 0
        with ThreadPoolExecutor(3) as ex:
            for i, (cid, rows) in enumerate(ex.map(one, list(L.itertuples())), 1):
                if rows is None:
                    fail += 1; continue
                C += [(cid,) + x for x in rows]
                if i % 300 == 0:
                    print("  ", lg, i, len(L), flush=True)
        C = pd.DataFrame(C, columns=["cid", "end_ts", "bid", "ask", "last", "volume"])
        print(f"   candles {len(C)} on {C.cid.nunique()} of {len(L)} markets, failed {fail}", flush=True)
        C.to_parquet(Cp)
        allL.append(L); allC.append(C)
    pd.concat(allL).to_parquet(D / "kalshi_links.parquet")
    pd.concat(allC).to_parquet(D / "kalshi_candles.parquet")
    print("DONE", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
