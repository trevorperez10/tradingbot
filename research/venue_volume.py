"""Which sports trade more on Polymarket than on Kalshi? 30-day match-winner volume on both venues.

    .venv/bin/python research/venue_volume.py SCRATCH_DIR [--days 30]

Kalshi: every Sports series whose ticker ends in GAME or MATCH, markets closing in the window, `volume_fp`
(contracts; dollars are approximated as contracts x $0.50). Polymarket: every series in Gamma `/sports`, events ending
in the window, summed `volumeNum` of their `moneyline` markets (dollars). Free, no keys, ~10 minutes. Writes
kalshi_markets.json, poly_events.json and ratios.csv to SCRATCH_DIR.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
GAMMA = "https://gamma-api.polymarket.com"

# label: (Polymarket sport codes, Kalshi series)
PAIRS = {
    "Dota 2": (["dota2"], ["KXDOTA2GAME"]), "LoL": (["lol"], ["KXLOLGAME"]), "CS2": (["cs2"], ["KXCS2GAME"]),
    "Valorant": (["val"], ["KXVALORANTGAME"]), "Overwatch": (["ow"], ["KXOWGAME"]),
    "Mobile Legends": (["mlbb"], ["KXMLBBGAME"]), "Rainbow Six": (["r6siege"], ["KXR6GAME"]),
    "Call of Duty": (["codmw"], ["KXCODGAME"]), "EPL": (["epl"], ["KXEPLGAME"]),
    "Champions League": (["ucl"], ["KXUCLGAME"]), "La Liga": (["lal"], ["KXLALIGAGAME"]),
    "Serie A": (["sea"], ["KXSERIEAGAME"]), "MLS": (["mls"], ["KXMLSGAME"]), "China CBA": (["bkcba"], ["KXCBAGAME"]),
    "Korea KBL": (["bkkbl"], ["KXKBLGAME"]), "Euroleague": (["euroleague"], ["KXEUROLEAGUEGAME"]),
    "Australia NBL": (["bknbl"], ["KXNBLGAME"]), "NBA": (["nba"], ["KXNBAGAME"]), "NHL": (["nhl"], ["KXNHLGAME"]),
    "KHL": (["khl"], ["KXKHLGAME"]), "AHL": (["ahl"], ["KXAHLGAME"]), "NFL": (["nfl"], ["KXNFLGAME"]),
    "College football": (["cfb"], ["KXNCAAFGAME"]), "UFC": (["ufc"], ["KXUFCFIGHT"]),
    "ATP (+Chall.)": (["atp"], ["KXATPMATCH", "KXATPCHALLENGERMATCH"]),
    "WTA (+Chall.)": (["wta"], ["KXWTAMATCH", "KXWTACHALLENGERMATCH"]), "ITF": (["itf"], ["KXITFMATCH", "KXITFWMATCH"]),
    "Men college bball": (["cbb"], ["KXNCAAMBGAME"]), "Women college bball": (["cwbb"], ["KXNCAAWBGAME"]),
    "Cricket (intl)": (["crint"], ["KXT20MATCH", "KXODIMATCH", "KXTESTMATCH"]),
    "Table tennis": (["wtt", "setkameua", "setkamecz", "setkamemd", "setkawoua"],
                     ["KXLIGAPROMATCH", "KXTTELITEMATCH", "KXTTMATCH", "KXWTTMATCH", "KXTABLETENNISMATCH",
                      "KXITTFMENMATCH", "KXITTFWOMENMATCH"]),
}


def _get(s: requests.Session, url: str, params: dict) -> requests.Response:
    for i in range(6):
        r = s.get(url, params=params, timeout=30)
        if r.status_code != 429:
            return r
        time.sleep(2 + 2 * i)
    return r


def kalshi_markets(days: int) -> list[dict]:
    s = requests.Session()
    series = _get(s, KALSHI + "/series", {"category": "Sports"}).json()["series"]
    tickers = {x["ticker"] for x in series if re.search(r"(GAME|MATCH)$", x["ticker"])}
    tickers |= {k for _, ks in PAIRS.values() for k in ks}
    now = int(time.time())

    def one(tk):
        rows, cur = [], None
        while True:
            p = {"series_ticker": tk, "min_close_ts": now - days * 86400, "max_close_ts": now, "limit": 1000}
            if cur:
                p["cursor"] = cur
            r = _get(s, KALSHI + "/markets", p)
            r.raise_for_status()
            d = r.json()
            rows += [{"series": tk, "event": m["event_ticker"], "ticker": m["ticker"],
                      "vol": float(m.get("volume_fp") or 0)} for m in d["markets"]]
            cur = d.get("cursor")
            if not cur or not d["markets"]:
                return rows

    with ThreadPoolExecutor(4) as ex:
        return [r for rs in ex.map(one, sorted(tickers)) for r in rs]


def poly_events(days: int) -> list[dict]:
    s = requests.Session()
    by_series: dict[str, list[str]] = {}
    for x in _get(s, GAMMA + "/sports", {}).json():
        by_series.setdefault(str(x["series"]), []).append(x["sport"])
    now = datetime.now(timezone.utc)

    def one(sid):
        rows, off = [], 0
        while off < 3000:
            r = _get(s, GAMMA + "/events", {"series_id": sid, "end_date_min": (now - timedelta(days=days)).isoformat(),
                                            "end_date_max": now.isoformat(), "limit": 100, "offset": off})
            if r.status_code != 200:
                break
            evs = r.json()
            for e in evs:
                ml = [m for m in e.get("markets") or [] if m.get("sportsMarketType") == "moneyline"]
                if ml:
                    rows.append({"sport": by_series[sid][0], "event": e["id"],
                                 "ml_vol": sum(float(m.get("volumeNum") or 0) for m in ml)})
            if len(evs) < 100:
                break
            off += 100
        return rows

    with ThreadPoolExecutor(4) as ex:
        return [r for rs in ex.map(one, list(by_series)) for r in rs]


def ratios(k: pd.DataFrame, p: pd.DataFrame) -> pd.DataFrame:
    kv = k.groupby("series").agg(ev=("event", "nunique"), c=("vol", "sum"))
    pv = p.drop_duplicates("event").groupby("sport").agg(ev=("event", "nunique"), d=("ml_vol", "sum"))
    rows = []
    for name, (ps, ks) in PAIRS.items():
        pp, kk = pv.reindex(ps).fillna(0), kv.reindex(ks).fillna(0)
        pdol, kdol = pp.d.sum(), kk.c.sum() * 0.5
        rows.append({"sport": name, "poly_matches": int(pp.ev.sum()), "poly_usd_m": pdol / 1e6,
                     "kalshi_matches": int(kk.ev.sum()), "kalshi_usd_m_approx": kdol / 1e6,
                     "poly_over_kalshi": pdol / kdol if kdol else float("nan")})
    return pd.DataFrame(rows).sort_values("poly_over_kalshi", ascending=False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("scratch")
    ap.add_argument("--days", type=int, default=30)
    a = ap.parse_args()
    out = Path(a.scratch)
    out.mkdir(parents=True, exist_ok=True)
    k, p = kalshi_markets(a.days), poly_events(a.days)
    json.dump(k, open(out / "kalshi_markets.json", "w"))
    json.dump(p, open(out / "poly_events.json", "w"))
    t = ratios(pd.DataFrame(k), pd.DataFrame(p))
    t.to_csv(out / "ratios.csv", index=False)
    print(t.round(2).to_string(index=False))


if __name__ == "__main__":
    main()
