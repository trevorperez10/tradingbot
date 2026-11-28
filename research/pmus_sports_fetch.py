"""Polymarket US vs global, every two-way sport: download linked match-winner markets and 1-minute price histories on
both venues. Free, read-only. Nov 26 2026.

    .venv/bin/python research/pmus_sports_fetch.py /var/tmp/pmus_sports [--days 90]

US events by league tag (closed), match-winner market (sportsMarketType moneyline / esports_match_winner). Global event
by the same slug without the "aec-" prefix (Gamma), its moneyline market. US sides are mapped to global outcomes by name
(side description / team name / safe name vs the global outcome labels); unmapped or voided markets are dropped, and
the winners must agree. Histories: US /v1/price-history (lp, sp; labels are the start of the minute) and global CLOB
/prices-history for outcome 0's token (t, p), both from start - 15 min to start + 6h.
Writes links.parquet (cid = US slug, gslug, side0, poly_winner, start_ts, game = league), hist.parquet (cid, t, lp, sp)
and glob.parquet (cid, t, p0). Resumable per league.
"""
import json, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd, requests

G, GAMMA, CLOB = "https://gateway.polymarket.us", "https://gamma-api.polymarket.com", "https://clob.polymarket.com"
LEAGUES = ["cs2", "lol", "dota2", "valorant", "nba", "nhl", "nfl", "cfb", "cbb", "wcbb", "mlb", "atp", "wta", "ufc"]
MW = {"moneyline", "esports_match_winner", "tennis_match_winner", "ufc_fight_winner", "basketball_team_full_game_winner",
      "hockey_team_full_game_winner", "football_team_full_game_winner", "baseball_team_full_game_winner"}
TAGS = {"nfl": ["nfl"] + [f"nfl-week-{i}" for i in range(1, 19)]}   # this season's NFL games sit under weekly tags
SERIES = {"wcbb": 10471, "atp": 10365, "wta": 10366, "ufc": 38, "valorant": 10369, "cbb": 10470, "lol": 10311, "cs2": 10310, "dota2": 10309}


def get(s, url, q):
    for _ in range(8):
        try:
            r = s.get(url, params=q, timeout=30)
            if r.status_code == 429: time.sleep(float(r.headers.get("Retry-After") or 10)); continue
            if r.status_code >= 500: time.sleep(3); continue
            r.raise_for_status(); return r.json()
        except requests.RequestException:
            time.sleep(3)
    return None


N = lambda x: re.sub(r"[^a-z0-9]", "", (x or "").lower())


def side_names(z):
    t = z.get("team") or {}
    return {N(v) for v in (z.get("description"), t.get("name"), t.get("safeName"), t.get("alias")) if v}


def global_index(s, sid, lo, hi):
    """Global moneyline markets of a Gamma series created in [lo - 4d, hi], by week (offset caps at 2000)."""
    out, a = {}, lo - pd.Timedelta(days=4)
    while a < hi:
        b, off = a + pd.Timedelta(days=7), 0
        while off <= 1900:
            e = get(s, f"{GAMMA}/events", {"series_id": sid, "limit": 100, "offset": off, "start_date_min": a.isoformat(), "start_date_max": b.isoformat()}) or []
            for x in e:
                for k in x.get("markets") or []:
                    if k.get("sportsMarketType") == "moneyline" and k.get("gameStartTime"):
                        out[k["conditionId"]] = (x["slug"], k)
            off += 100
            if len(e) < 100: break
        a = b
    return list(out.values())


def toks(n):
    return {w for w in re.split(r"[^a-z0-9]+", (n or "").lower()) if len(w) >= 3}


def by_names(cands, m, t):
    sd = sorted(m.get("marketSides") or [], key=lambda z: not z.get("long"))
    us = [set().union(*[toks(v) for v in ((z.get("description"), (z.get("team") or {}).get("name")))]) for z in sd]
    hit = []
    for gs, k in cands:
        if abs(pd.Timestamp(k["gameStartTime"]).timestamp() - t) > 36 * 3600: continue
        o = [toks(v) for v in json.loads(k.get("outcomes") or "[]")]
        if len(o) == 2 and all(us[0] & o[i] and us[1] & o[1 - i] and not us[0] & o[1 - i] and not us[1] & o[i] for i in [0]) or \
           len(o) == 2 and us[0] & o[1] and us[1] & o[0] and not us[0] & o[0] and not us[1] & o[1]:
            hit.append((gs, k))
    return hit[0] if len(hit) == 1 else None


def link(s, x, m, cands=None):
    gs = x["slug"].removeprefix("aec-")
    if gs.startswith("wcbb-"): gs = "cwbb-" + gs[5:]                 # global spells women's college basketball cwbb
    g = get(s, f"{GAMMA}/events", {"slug": gs})
    gm = [k for k in g[0].get("markets") or [] if k.get("sportsMarketType") == "moneyline"] if g else []
    if len(gm) != 1 and cands:
        t = pd.Timestamp(m.get("gameStartTime") or x.get("startTime")).timestamp(); h = by_names(cands, m, t)
        if h: gs, gm = h[0], [h[1]]
    if len(gm) != 1: return None
    gm = gm[0]; o = json.loads(gm.get("outcomes") or "[]"); pr = json.loads(gm.get("outcomePrices") or "[]"); tok = json.loads(gm.get("clobTokenIds") or "[]")
    if len(o) != 2 or len(tok) != 2 or sorted(pr) != ["0", "1"]: return None
    sd = sorted(m.get("marketSides") or [], key=lambda z: not z.get("long"))
    if len(sd) != 2: return None
    on = [N(v) for v in o]
    def idx(z):
        ns = side_names(z); hit = [i for i, v in enumerate(on) if v in ns or any(v and (v in n or n in v) for n in ns if len(n) >= 4)]
        return hit[0] if len(hit) == 1 else None
    i0, i1 = idx(sd[0]), idx(sd[1])
    if i0 is None or i1 is None:
        ot = [toks(v) for v in o]; ut = [set().union(*[toks(v) for v in (z.get("description"), (z.get("team") or {}).get("name"))]) for z in sd]
        i0 = 0 if ut[0] & ot[0] and not ut[0] & ot[1] else 1 if ut[0] & ot[1] and not ut[0] & ot[0] else None
        i1 = 0 if ut[1] & ot[0] and not ut[1] & ot[1] else 1 if ut[1] & ot[1] and not ut[1] & ot[0] else None
    if i0 is None or i1 is None or i0 == i1: return None
    gw = pr.index("1"); uw = [k for k, z in enumerate(sd) if str(z.get("price")) in ("1", "1.0", "1.000")]
    if len(uw) != 1 or (i0 if uw[0] == 0 else i1) != gw: return None
    st = pd.Timestamp(m.get("gameStartTime") or x.get("startTime")).timestamp()
    return dict(cid=m["slug"], gslug=gs, side0=i0, poly_winner=gw, start_ts=st, tok0=tok[0], title=x.get("title"))


def hists(r):
    s = requests.Session(); a, b = int(r.start_ts - 900), int(r.start_ts + 6 * 3600)
    u = get(s, f"{G}/v1/price-history", {"symbol": r.cid, "fidelity": 1, "timestamp.startTimestamp": a, "timestamp.endTimestamp": b}) or {}
    g = get(s, f"{CLOB}/prices-history", {"market": r.tok0, "startTs": a, "endTs": b, "fidelity": 1}) or {}
    time.sleep(.2)
    return ([(r.cid, p["timestamp"], p["longPrice"], p["shortPrice"]) for p in u.get("history") or []],
            [(r.cid, p["t"], p["p"]) for p in g.get("history") or []])


def main(O, days=90):
    O = Path(O); O.mkdir(parents=True, exist_ok=True); s = requests.Session()
    lo = pd.Timestamp.now(tz="UTC").floor("D") - pd.Timedelta(days=days); hi = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=8)
    for lg in LEAGUES:
        if (O / f"glob_{lg}.parquet").exists(): continue
        ev = {}
        for tag in TAGS.get(lg, [lg]):
            off = 0
            while True:
                e = (get(s, f"{G}/v1/events", {"closed": "true", "limit": 100, "tagSlug": tag, "offset": off}) or {}).get("events", [])
                ev.update({x["slug"]: x for x in e}); off += 100
                if len(e) < 100: break
                time.sleep(.1)
        cand = []
        for x in ev.values():
            for m in x.get("markets") or []:
                t = pd.Timestamp(m.get("gameStartTime") or x.get("startTime") or "1970-01-01")
                if m.get("sportsMarketType") in MW and lo <= t <= hi: cand.append((x, m))
        cands = global_index(s, SERIES[lg], lo, hi) if lg in SERIES else None
        with ThreadPoolExecutor(3) as ex:
            L = [r for r in ex.map(lambda a: link(requests.Session(), *a, cands), cand) if r]
        K = pd.DataFrame(L).drop_duplicates("cid", keep=False) if L else pd.DataFrame(columns=["cid"])
        K["game"] = lg; K.to_parquet(O / f"links_{lg}.parquet")
        print(lg, "events", len(ev), "in window", len(cand), "linked", len(K), flush=True)
        H, P = [], []
        with ThreadPoolExecutor(2) as ex:
            for i, (h, p) in enumerate(ex.map(hists, list(K.itertuples())), 1):
                H += h; P += p
                if i % 500 == 0: print(" ", lg, i, len(K), flush=True)
        pd.DataFrame(H, columns=["cid", "t", "lp", "sp"]).to_parquet(O / f"hist_{lg}.parquet")
        pd.DataFrame(P, columns=["cid", "t", "p0"]).to_parquet(O / f"glob_{lg}.parquet")
        print(" ", lg, "US points", len(H), "global points", len(P), flush=True)
    pd.concat([pd.read_parquet(f) for f in sorted(O.glob("links_*.parquet"))]).to_parquet(O / "links.parquet")
    pd.concat([pd.read_parquet(f) for f in sorted(O.glob("hist_*.parquet"))]).to_parquet(O / "hist.parquet")
    pd.concat([pd.read_parquet(f) for f in sorted(O.glob("glob_*.parquet"))]).to_parquet(O / "glob.parquet")
    print("DONE", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[2] == "--days" else 90)
