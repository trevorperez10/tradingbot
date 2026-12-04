"""Polymarket US vs global, soccer: download linked full-time-result markets and 1-minute price histories on both
venues. Free, read-only. Nov 30 2026.

    .venv/bin/python research/pmus_soccer_fetch.py /var/tmp/pmus_soccer [--days 90]

Soccer is three-way: each match has three yes/no markets (home win, draw, away win). On Polymarket US the event lists
them as sportsMarketType "soccer_team_full_time_winner" with market slugs atc-<league>-<home>-<away>-<date>-<code>;
global Polymarket (Gamma) has the same event slug without any prefix and market slugs <league>-...-<code> (checked
live Nov 30 2026: atc-epl-liv-ars-2026-11-01-liv <-> epl-liv-ars-2026-11-01-liv). Pass 1 links by that slug. Some
matches use other team codes on global (US uel-tsg-ssg-2026-11-26 = global uel-hof-stu1-2026-11-26), so pass 2 looks in
the league's global Gamma series (SERIES, else the series of the league's slug-linked events) for the one event within 6h
whose two team markets match the US team names by tokens, plus its draw market. Linking never looks at prices or
results. Seven leagues use another code on global (GPREFIX: lg1 -> fl1, eflch -> elc, ...). Each market is its own binary: US long = YES = global outcome 0 ("Yes").

Leagues: the main ones listed on both venues (LEAGUES). At most CAP matches a league, a random sample (seed 0) when there
are more, so no league is cut by download order. A market is kept only when both venues show one winner and agree
(voids / disagreements drop out); a match is kept only if all three of its markets link (so the draw is never missing
selectively). Histories: US /v1/price-history (lp, sp; labels are the start of the minute) and global CLOB
/prices-history for the Yes token (t, p), start - 15 min to start + 3h.

Writes links.parquet (cid = US market slug, match = US event slug, kind = home / draw / away, side0 = 0, poly_winner =
0 if YES won else 1, start_ts, game = league), hist.parquet (cid, t, lp, sp) and glob.parquet (cid, t, p0), plus
fails.parquet (every match whose download failed; must be empty or tiny before analysis). Resumable per league.
"""
import json, random, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd, requests
sys.path.insert(0, "research")
import pmus_sports_fetch as F

LEAGUES = ["epl", "ucl", "uel", "lal", "sea", "bun", "lg1", "mls", "ere", "ligpor", "lmx", "bra", "eflch", "tsl", "uecl", "scp"]
TYPES = {"soccer_team_full_time_winner"}
CAP = 300
GPREFIX = {"lg1": "fl1", "ligpor": "por", "lmx": "mex", "eflch": "elc", "tsl": "tur", "uecl": "col", "scp": "scop"}   # global league code
SERIES = {"epl": ["10188"], "ucl": ["10204"], "uel": ["10209"], "lal": ["10193"], "sea": ["10203"], "bun": ["10194"], "mls": ["10189"],
          "ere": ["10286"], "bra": ["10359"]}   # Gamma /sports; other leagues take the series of their slug-linked events


STOP = {"club", "the", "del", "and", "fc", "afc", "cf"}


def toks(n):
    return {w for w in re.split(r"[^a-z0-9]+", (n or "").lower()) if len(w) >= 3 and w not in STOP}


def team_of(m):
    z = [z for z in m.get("marketSides") or [] if z.get("long")]
    t = (z[0].get("team") or {}) if z else {}
    return toks(t.get("name")) | toks(t.get("safeName"))


def by_names(x, ms, cands):
    """Fallback: the one global event of the league's series within 6h whose two team markets match the US teams by
    name tokens (each US team overlaps exactly one global team market, and not the other). {US slug: global market}."""
    st = pd.Timestamp(ms[0].get("gameStartTime") or x.get("startTime")).timestamp()
    us = {m["slug"]: team_of(m) for m in ms if not m["slug"].endswith("-draw")}
    if len(us) != 2 or not all(us.values()): return None
    hit = []
    for t0, gms in cands:
        if abs(t0 - st) > 6 * 3600: continue
        dr = [k for k in gms if k["slug"].endswith("-draw")]; tm = [k for k in gms if not k["slug"].endswith("-draw")]
        if len(dr) != 1 or len(tm) != 2: continue
        gt = [toks(k.get("groupItemTitle")) for k in tm]; mp = {}
        for u, ut in us.items():
            o = [i for i in (0, 1) if ut & gt[i]]
            if len(o) != 1: break
            mp[u] = tm[o[0]]
        if len(mp) == 2 and mp[list(us)[0]] is not mp[list(us)[1]]:
            mp[[m["slug"] for m in ms if m["slug"].endswith("-draw")][0]] = dr[0]; hit.append(mp)
    return hit[0] if len(hit) == 1 else None


def link_match(x, ms, cands=None):
    """One US event -> list of linked market dicts (all three or none); "fail" if a download failed."""
    s = requests.Session()
    gp = lambda z: (lambda a, b: GPREFIX.get(a, a) + "-" + b)(*z.split("-", 1))
    g = F.get(s, f"{F.GAMMA}/events", {"slug": gp(x["slug"])})
    if g is None: return "fail"
    gm = {k["slug"]: k for k in (g[0].get("markets") or [])} if g else {}
    mp = {m["slug"]: gm.get(gp(m["slug"].removeprefix("atc-"))) for m in ms}
    how, sid = "slug", ((g[0].get("series") or [{}])[0].get("id") if g else None)
    if not all(mp.values()):
        mp = by_names(x, ms, cands or []) if cands is not None else None; how = "names"
        if not mp: return []
    out = []
    for m in ms:
        k = mp[m["slug"]]; gs = k["slug"]
        o = json.loads(k.get("outcomes") or "[]"); pr = json.loads(k.get("outcomePrices") or "[]"); tok = json.loads(k.get("clobTokenIds") or "[]")
        if o != ["Yes", "No"] or len(tok) != 2 or sorted(pr) != ["0", "1"]: return []
        sd = sorted(m.get("marketSides") or [], key=lambda z: not z.get("long"))
        if len(sd) != 2: return []
        uw = [i for i, z in enumerate(sd) if str(z.get("price")) in ("1", "1.0", "1.000")]
        gw = pr.index("1")
        if len(uw) != 1 or uw[0] != gw: return []
        code = m["slug"].rsplit("-", 1)[-1]; p = x["slug"].split("-")
        kind = "draw" if code == "draw" else "home" if p[1:2] == [code] else "away" if p[2:3] == [code] else "team"
        st = pd.Timestamp(m.get("gameStartTime") or x.get("startTime")).timestamp()
        out.append(dict(cid=m["slug"], match=x["slug"], kind=kind, gslug=gs, how=how, side0=0, poly_winner=gw, start_ts=st,
                        sid=sid if how == "slug" else None, tok0=tok[0], title=x.get("title")))
    if len(out) != 3 or sum(r["poly_winner"] == 0 for r in out) != 1: return []   # exactly one YES wins
    return out


def series_index(s, sids, lo, hi):
    """Global events of the given Gamma series -> [(start_ts, [moneyline markets])]."""
    ev = {}
    for sid in sids:
        for gs, k in F.global_index(s, sid, lo, hi):
            ev.setdefault(gs, {})[k["slug"]] = k
    return [(pd.Timestamp(next(iter(v.values()))["gameStartTime"]).timestamp(), list(v.values())) for v in ev.values() if len(v) == 3]


def hists(r):
    s = requests.Session(); a, b = int(r.start_ts - 900), int(r.start_ts + 3 * 3600)
    u = F.get(s, f"{F.G}/v1/price-history", {"symbol": r.cid, "fidelity": 1, "timestamp.startTimestamp": a, "timestamp.endTimestamp": b})
    g = F.get(s, f"{F.CLOB}/prices-history", {"market": r.tok0, "startTs": a, "endTs": b, "fidelity": 1})
    time.sleep(.15)
    if u is None or g is None: return None
    return ([(r.cid, p["timestamp"], p["longPrice"], p["shortPrice"]) for p in u.get("history") or []],
            [(r.cid, p["t"], p["p"]) for p in g.get("history") or []])


def main(O, days=90):
    O = Path(O); O.mkdir(parents=True, exist_ok=True); s = requests.Session()
    lo = pd.Timestamp.now(tz="UTC").floor("D") - pd.Timedelta(days=days); hi = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=8)
    for lg in LEAGUES:
        if (O / f"glob_{lg}.parquet").exists(): continue
        ev, off = {}, 0
        while True:
            e = (F.get(s, f"{F.G}/v1/events", {"closed": "true", "limit": 100, "tagSlug": lg, "offset": off}) or {}).get("events", [])
            ev.update({x["slug"]: x for x in e}); off += 100
            if len(e) < 100: break
            time.sleep(.1)
        cand = []
        for x in ev.values():
            ms = [m for m in x.get("markets") or [] if m.get("sportsMarketType") in TYPES]
            if len(ms) == 3 and lo <= pd.Timestamp(ms[0].get("gameStartTime") or x.get("startTime") or "1970-01-01") <= hi:
                cand.append((x, ms))
        cand.sort(key=lambda a: a[0]["slug"])
        if len(cand) > CAP: cand = random.Random(0).sample(cand, CAP)
        with ThreadPoolExecutor(3) as ex:
            res = list(ex.map(lambda a: link_match(*a), cand))           # pass 1: exact slug
        sids = set(SERIES.get(lg, [])) | {sid for r in res if r and r != "fail" for sid in [r[0].get("sid")] if sid}
        if any(r == [] for r in res) and sids:                            # pass 2: names, in the league's global series
            cands = series_index(s, sids, lo, hi)
            idx = [i for i, r in enumerate(res) if r == []]
            with ThreadPoolExecutor(3) as ex:
                for i, r in zip(idx, ex.map(lambda i: link_match(*cand[i], cands), idx)): res[i] = r
        fails = [c[0]["slug"] for c, r in zip(cand, res) if r == "fail"]
        L = [z for r in res if r != "fail" for z in r]
        K = pd.DataFrame(L) if L else pd.DataFrame(columns=["cid", "match"])
        K["game"] = lg
        H, P = [], []
        with ThreadPoolExecutor(2) as ex:
            for r, hp in zip(K.itertuples(), ex.map(hists, list(K.itertuples()))):
                if hp is None: fails.append(r.match); continue
                H += hp[0]; P += hp[1]
        K = K[~K["match"].isin(fails)]                                   # never keep a match with a failed piece
        K.to_parquet(O / f"links_{lg}.parquet")
        pd.DataFrame({"match": sorted(set(fails)), "game": lg}).to_parquet(O / f"fails_{lg}.parquet")
        H = [h for h in H if h[0] in set(K.cid)]; P = [p for p in P if p[0] in set(K.cid)]
        pd.DataFrame(H, columns=["cid", "t", "lp", "sp"]).to_parquet(O / f"hist_{lg}.parquet")
        pd.DataFrame(P, columns=["cid", "t", "p0"]).to_parquet(O / f"glob_{lg}.parquet")
        print(f"{lg}: events {len(ev)}, matches in window {len(cand)}, linked matches {K['match'].nunique()}, failed {len(set(fails))}, "
              f"US points {len(H)}, global points {len(P)}", flush=True)
    for n in ("links", "hist", "glob", "fails"):
        pd.concat([pd.read_parquet(f) for f in sorted(O.glob(f"{n}_*.parquet"))]).to_parquet(O / f"{n}.parquet")
    print("DONE", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[2] == "--days" else 90)
