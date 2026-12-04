"""Polymarket US vs global, niche leagues (darts, table tennis, cricket, non-US basketball / hockey / baseball, minor
esports, lower tennis, other combat sports, rugby, lacrosse, e-sports football / basketball, pickleball). Free,
read-only. Nov 26 2026.

    .venv/bin/python research/pmus_niche_fetch.py /var/tmp/pmus_niche

Same as research/pmus_sports_fetch.py, except: every US league outside the big ones (and outside soccer, golf and
motorsport); any two-way match-winner market (moneyline or *_winner, not futures or soccer full-time); global twin by
slug, else by date + names in the global Gamma series whose sport code matches the league (candidates below). At most
1,500 markets a league, a random sample (seed 0) when there are more. Draws / voids drop out (both venues must show one
winner, the same one). Writes the same files as pmus_sports_fetch (links.parquet etc.), with game = league and grp.
"""
import json, random, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import pandas as pd, requests
sys.path.insert(0, "research")
import pmus_sports_fetch as F

BIG = {"cs2", "lol", "dota2", "valorant", "nba", "nhl", "nfl", "cfb", "cbb", "wcbb", "mlb", "atp", "wta", "ufc"}
SKIP_SPORTS = {"soccer", "golf", "motorsports", "misc", "cycling", "espnocho"}
MANUAL = {"eurolg": ["euroleague"], "r6": ["r6siege"], "cod": ["codmw"], "itfm": ["itf"], "itfme": ["itf"], "itfw": ["itf"], "itfwo": ["itf"],
          "atpdb": ["atp-doubles"], "wtadb": ["wta-doubles"], "atpcq": ["atp"], "nrl": ["rlnrl"], "superleague": ["rlsuper"], "urc": ["ruurc"],
          "prem": ["ruprem"], "top14": ["rutopft"], "pdcdarts": ["pdcdarts", "darts"], "ppa": ["ppa-singles", "ppa-doubles"], "wtt": ["wtt", "wttmen", "wttwom"]}
GRP = {"darts": "darts", "table-tennis": "table tennis", "cricket": "cricket", "ice-hockey": "hockey (non-NHL)", "lacrosse": "lacrosse",
       "rugby": "rugby", "boxing": "boxing", "mma": "MMA (non-UFC)", "bkfc": "MMA (non-UFC)", "powerslap": "other combat", "raf": "other combat",
       "bkb": "other combat", "efootball": "e-sports football / basketball", "ebasketball": "e-sports football / basketball",
       "pickleball": "pickleball", "esports": "minor esports", "tennis": "tennis (lower tiers)", "beach-volleyball": "other"}
CAP = 1500


def winner_market(m):
    t = m.get("sportsMarketType") or ""
    return (t == "moneyline" or t.endswith("_winner")) and "full_time" not in t and t != "futures"


def grp(sport, lg):
    if sport == "basketball": return "WNBA" if lg == "wnba" else "basketball (non-US)"
    if sport == "baseball": return "baseball (Asia)" if lg in ("kbo", "npb", "cpbl") else "baseball (other)"
    return GRP.get(sport, sport)


def main(O):
    O = Path(O); O.mkdir(parents=True, exist_ok=True); s = requests.Session()
    lo = pd.Timestamp.now(tz="UTC").floor("D") - pd.Timedelta(days=90); hi = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=8)
    sp = F.get(s, f"{F.G}/v2/sports", {})["sports"]
    gs = {z["sport"]: str(z.get("series") or "").split(",")[0] for z in F.get(s, f"{F.GAMMA}/sports", {}) if z.get("series")}
    leagues = [(x["slug"], l["slug"]) for x in sp if x["slug"] not in SKIP_SPORTS for l in x.get("leagues") or [] if l["slug"] not in BIG]
    for sport, lg in leagues:
        if (O / f"glob_{lg}.parquet").exists(): continue
        ev, off = {}, 0
        while True:
            e = (F.get(s, f"{F.G}/v1/events", {"closed": "true", "limit": 100, "tagSlug": lg, "offset": off}) or {}).get("events", [])
            ev.update({x["slug"]: x for x in e}); off += 100
            if len(e) < 100: break
            time.sleep(.1)
        cand = [(x, m) for x in ev.values() for m in x.get("markets") or [] if winner_market(m)
                and lo <= pd.Timestamp(m.get("gameStartTime") or x.get("startTime") or "1970-01-01") <= hi]
        if len(cand) > CAP: cand = random.Random(0).sample(cand, CAP)
        K = pd.DataFrame(columns=["cid"])
        if cand:
            codes = [c for c in MANUAL.get(lg, []) + [lg, "bk" + lg, "cric" + lg, "cric" + lg.removesuffix("cr"), lg.removesuffix("cr")] if c in gs]
            cands = {}
            for sid in dict.fromkeys(gs[c] for c in codes):                     # several codes can share one series
                cands.update({k["conditionId"]: (g, k) for g, k in F.global_index(s, sid, lo, hi)})
            cands = list(cands.values())
            with ThreadPoolExecutor(3) as ex:
                L = [r for r in ex.map(lambda a: F.link(requests.Session(), *a, cands), cand) if r]
            if L: K = pd.DataFrame(L).drop_duplicates("cid", keep=False)
        K["game"] = lg; K["grp"] = grp(sport, lg); K.to_parquet(O / f"links_{lg}.parquet")
        H, P = [], []
        if len(K):
            with ThreadPoolExecutor(2) as ex:
                for h, p in ex.map(F.hists, list(K.itertuples())): H += h; P += p
        pd.DataFrame(H, columns=["cid", "t", "lp", "sp"]).to_parquet(O / f"hist_{lg}.parquet")
        pd.DataFrame(P, columns=["cid", "t", "p0"]).to_parquet(O / f"glob_{lg}.parquet")
        if cand or len(ev): print(f"{sport}/{lg}: events {len(ev)}, in window {len(cand)}, linked {len(K)}, US points {len(H)}, global points {len(P)}", flush=True)
    for n in ("links", "hist", "glob"):
        pd.concat([pd.read_parquet(f) for f in sorted(O.glob(f"{n}_*.parquet"))]).to_parquet(O / f"{n}.parquet")
    print("DONE", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
