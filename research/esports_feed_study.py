"""Can a live game-state feed get ahead of Polymarket's in-play esports prices? (Nov 30 2026, research only.)

    python research/esports_feed_study.py fetch SCRATCH          # OpenDota pro Dota 2 games, Aug 9 - Nov 8 2026 (free)
    python research/esports_feed_study.py ends SCRATCH           # game end (OpenDota) vs Polymarket's price jump
    python research/esports_feed_study.py value SCRATCH          # what an N-second lead on global Polymarket is worth
    python research/esports_feed_study.py live --seconds 3600    # Steam GetLiveLeagueGames vs Polymarket, needs STEAM_API_KEY

Data: `/var/tmp/lag_esports/{links,fills2}.parquet` (the 90-day Polymarket esports fills, see CLAUDE.md) and OpenDota's
documented, keyless `/api/proMatches` + `/api/matches/{id}` (60 calls a minute, 2,000 a day).

1. `ends`: the cleanest event a game-state feed reports is "game over". For every Dota 2 game OpenDota lists that links
   to a Polymarket match (names via matcher.NameMatcher, score >= 85 both teams, one orientation, start within the
   match window), the in-game end is start_time + pre_game_duration (90s) + duration (horn to ancient), on Valve's own
   clock. Polymarket's reaction is the first taker print after which the winner's price never trades below 0.97 again
   (series-deciding games only: the match resolves) or, for earlier games, the time of the biggest 30s move toward the
   game's winner within -10 / +10 min. reaction - end = how far behind the real game Polymarket's crowd is. Public
   spectator data (Steam API, DotaTV, Twitch) is delayed by the league's `stream_delay_s` (120-300s by design), so if
   the crowd's lag is about that delay plus a few seconds, everybody (us included, with a public feed) sees the same
   delayed picture, and a public feed is at most the stream's transport latency (~2-10s) ahead.
   RESULT (Nov 30 2026, 721 games on 303 matches, 98% winner agreement): unusable for timing. Series-deciding games
   lock at >= 0.97 a median 737s after start_time + 90 + duration (IQR 422-897s, mode 12-16 min), and earlier games'
   biggest move is spread evenly over +/-10 min. Valve's start_time is evidently not horn - 90s (looks like draft
   start), so OpenDota can't place an in-game event on the wall clock to the second. Only a live feed with wall-clock
   timestamps (`live`) can measure the lead.
2. `value`: from the 90-day global taker prints, the move of the winning side's price over the next N seconds (in-play,
   0.10-0.90), i.e. what perfectly knowing the next N seconds is worth before costs, and how much of it is larger than a
   round trip of costs (US: rebated taker fee + half spread; Kalshi: fee + spread).
   RESULT (2,582 matches, 198k in-play minutes, last taker print): mean |move| 0.28c / 0.52c / 0.84c / 1.7c / 2.7c
   at N = 2 / 5 / 10 / 30 / 60s; share >= 2c 4% / 8% / 13% / 27% / 40%; perfect-foresight gain beyond 2c per sampled
   minute 0.08c / 0.18c / 0.33c / 0.85c / 1.5c a contract. A few seconds' lead is worth fractions of a cent.
3. `live`: one row per poll: every league game Steam lists (scores, towers, game time, stream delay) and the linked
   Polymarket global mid + Polymarket US best quotes. Kept tiny (gzip CSV). Never run without the user's key.
"""
from __future__ import annotations

import argparse
import gzip
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np
import pandas as pd
import requests

from matcher import NameMatcher

pd.set_option("display.width", 220); pd.set_option("display.max_rows", 200)
OD = "https://api.opendota.com/api"
LAG = Path("/var/tmp/lag_esports")
T0, T1 = datetime(2026, 8, 9, tzinfo=timezone.utc).timestamp(), datetime(2026, 11, 8, tzinfo=timezone.utc).timestamp()


def get(url: str, **params) -> object:
    for i in range(5):
        r = requests.get(url, params=params, timeout=30)
        if r.status_code == 429:
            time.sleep(10 * (i + 1)); continue
        r.raise_for_status()
        time.sleep(1.1)                      # stay under 60 calls a minute
        return r.json()
    raise RuntimeError(f"rate limited: {url}")


def fetch(scratch: Path) -> None:
    rows, lt = [], None
    while True:
        page = get(f"{OD}/proMatches", **({"less_than_match_id": lt} if lt else {}))
        if not page:
            break
        rows += page
        lt = min(m["match_id"] for m in page)
        oldest = min(m["start_time"] for m in page)
        print(f"{len(rows):,} games, back to {datetime.fromtimestamp(oldest, timezone.utc):%Y-%m-%d %H:%M}", flush=True)
        if oldest < T0:
            break
    g = pd.DataFrame(rows).drop_duplicates("match_id")
    g = g[(g.start_time >= T0 - 86400) & (g.start_time <= T1 + 86400)]
    g.to_parquet(scratch / "od_games.parquet")
    print(f"saved {len(g):,} games")


def dota_matches() -> pd.DataFrame:
    L = pd.read_parquet(LAG / "links.parquet")
    L = L[L.agree & L.event_ticker.str.startswith("KXDOTA2GAME")]
    st = pd.read_parquet(LAG / "fills2.parquet", columns=["condition_id", "start_ts"]).drop_duplicates("condition_id")
    return L.merge(st, on="condition_id")[["condition_id", "label0", "label1", "poly_winner", "start_ts"]]


def link_games(scratch: Path) -> pd.DataFrame:
    """Each OpenDota game -> the Polymarket match it belongs to, with which team is outcome 0."""
    g = pd.read_parquet(scratch / "od_games.parquet").dropna(subset=["radiant_name", "dire_name"])
    nm, out = NameMatcher(), []
    for m in dota_matches().itertuples():
        c = g[(g.start_time >= m.start_ts - 3600) & (g.start_time <= m.start_ts + 8 * 3600)]
        hits = []
        for x in c.itertuples():
            s_rd = min(nm.score(m.label0, x.radiant_name), nm.score(m.label1, x.dire_name))
            s_dr = min(nm.score(m.label0, x.dire_name), nm.score(m.label1, x.radiant_name))
            if max(s_rd, s_dr) >= 85 and min(s_rd, s_dr) < 85:
                hits.append((x.match_id, x.start_time, x.duration, bool(x.radiant_win), s_rd >= 85, x.series_id))
        if not hits:
            continue
        # one series only: games of a best-of-N sit within ~6h and share series_id when OpenDota has one
        h = pd.DataFrame(hits, columns=["match_id", "start_time", "duration", "radiant_win", "radiant_is0", "series_id"])
        h = h[h.series_id == h.series_id.mode()[0]] if (h.series_id > 0).any() else h
        h = h.sort_values("start_time")
        h["winner0"] = h.radiant_win == h.radiant_is0     # outcome 0 won this game
        h["condition_id"], h["poly_winner"], h["start_ts"] = m.condition_id, m.poly_winner, m.start_ts
        h["game_no"] = range(1, len(h) + 1)
        h["final"] = h.game_no == len(h)
        out.append(h)
    return pd.concat(out, ignore_index=True)


def ends(scratch: Path) -> None:
    G = link_games(scratch)
    G = G[(G.start_time >= T0) & (G.start_time <= T1)]
    ok = G.groupby("condition_id").apply(lambda h: h.winner0.iloc[-1] == (h.poly_winner.iloc[0] == 0), include_groups=False)
    print(f"{len(G):,} games on {G.condition_id.nunique()} linked Polymarket Dota 2 matches; last game's winner agrees with "
          f"Polymarket's result on {ok.mean():.1%}")
    G = G[G.condition_id.isin(ok[ok].index)]
    # pre_game_duration: 90s on every game we sampled; read it for the finals (one call each) to be sure
    pg_path = scratch / "od_pregame.json"
    pg = json.loads(pg_path.read_text()) if pg_path.exists() else {}
    for mid in G.match_id[G.final]:
        if str(mid) not in pg:
            try:
                pg[str(mid)] = get(f"{OD}/matches/{mid}").get("pre_game_duration")
            except Exception as e:                       # noqa: BLE001 - one missing game is fine
                print("skip", mid, e)
            pg_path.write_text(json.dumps(pg))
    G["pre"] = G.match_id.astype(str).map(pg).astype(float).fillna(90.0)
    G["end_ts"] = G.start_time + G.pre + G.duration
    print("pre_game_duration values:", pd.Series(list(pg.values())).value_counts().to_dict())

    p = pd.read_parquet(LAG / "fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker"],
                        filters=[("condition_id", "in", list(G.condition_id.unique()))])
    p = p[p.taker]
    p["p0"] = np.where(p.outcome_index == 0, p.price, 1 - p.price)
    p = p.sort_values("ts")
    rows = []
    for x in G.itertuples():
        q = p[p.condition_id == x.condition_id]
        ts, v = q.ts.to_numpy(float), q.p0.to_numpy()
        w = v if x.winner0 else 1 - v                    # the game winner's price
        if x.final:
            below = np.flatnonzero((w < 0.97) & (ts < x.end_ts + 1800))
            i = below[-1] + 1 if len(below) else 0
            if i >= len(ts) or ts[i] < x.end_ts - 1800:
                continue
            pre = w[max(below[-1] - 20, 0): below[-1] + 1] if len(below) else w[:1]
            rows.append((x.condition_id, x.match_id, x.game_no, True, ts[i] - x.end_ts, float(np.median(pre)), w[i]))
        else:
            m = (ts >= x.end_ts - 600) & (ts <= x.end_ts + 600)
            if m.sum() < 20:
                continue
            t2, w2 = ts[m], w[m]
            j = np.searchsorted(t2, t2 - 30)
            d = w2 - w2[np.clip(j, 0, len(w2) - 1)]
            k = int(np.argmax(d))
            rows.append((x.condition_id, x.match_id, x.game_no, False, t2[k] - x.end_ts, float(w2[j[k]]), float(w2[k])))
    R = pd.DataFrame(rows, columns=["condition_id", "match_id", "game_no", "final", "lag_s", "w_before", "w_after"])
    R.to_csv(scratch / "end_lags.csv", index=False)
    for final, r in R.groupby("final"):
        name = "series-deciding games: winner's price >= 0.97 for good" if final else "earlier games: biggest 30s move toward the game winner, +/-10 min"
        q = r.lag_s.quantile([0.1, 0.25, 0.5, 0.75, 0.9])
        print(f"\n{name}: {len(r)} games on {r.condition_id.nunique()} matches")
        print("  Polymarket reaction minus in-game end (s): p10 {:.0f}  p25 {:.0f}  median {:.0f}  p75 {:.0f}  p90 {:.0f}".format(*q))
        print("  share inside 0-60s {:.0%}, 60-150s {:.0%}, 150-330s {:.0%}, before end {:.0%}".format(
            r.lag_s.between(0, 60).mean(), r.lag_s.between(60, 150).mean(), r.lag_s.between(150, 330).mean(), (r.lag_s < 0).mean()))
        print("  histogram (30s bins):", np.histogram(r.lag_s.clip(-300, 600), bins=range(-300, 630, 30))[0].tolist())
        print(f"  winner's price before {r.w_before.median():.3f}, after {r.w_after.median():.3f} (medians)")


def value(scratch: Path) -> None:
    """Move of the price over the next N seconds, in-play, from global taker prints (10s median, one sample a minute)."""
    L = pd.read_parquet(LAG / "links.parquet"); L = L[L.agree]
    p = pd.read_parquet(LAG / "fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker", "start_ts"])
    p = p[p.taker & p.condition_id.isin(L.condition_id) & (p.ts >= p.start_ts) & (p.ts <= p.start_ts + 4 * 3600)]
    p["p0"] = np.where(p.outcome_index == 0, p.price, 1 - p.price)
    p["game"] = p.condition_id.map(L.set_index("condition_id").event_ticker.str.extract(r"^KX([A-Z0-9]+?)GAME")[0])
    out = []
    for cid, g in p.sort_values("ts").groupby("condition_id"):
        ts, v = g.ts.to_numpy(float), g.p0.to_numpy()
        # one sample a minute, at the first print of the minute
        idx = np.unique(np.searchsorted(ts, np.arange(ts[0], ts[-1], 60.0)))
        idx = idx[(v[idx] > 0.10) & (v[idx] < 0.90)]
        for n in (2, 5, 10, 30, 60):
            j = np.searchsorted(ts, ts[idx] + n, side="right") - 1    # last print at or before t + n
            out.append(pd.DataFrame({"cid": cid, "game": g.game.iloc[0], "n": n, "move": v[j] - v[idx]}))
    M = pd.concat(out)
    M["abs"] = M.move.abs()
    print(f"{M.cid.nunique():,} matches, {len(M[M.n == 2]):,} in-play minutes (price 0.10-0.90)")
    t = M.groupby("n").agg(mean_abs=("abs", "mean"), p75=("abs", lambda s: s.quantile(.75)), p90=("abs", lambda s: s.quantile(.9)),
                           over_2c=("abs", lambda s: (s >= .02).mean()), over_5c=("abs", lambda s: (s >= .05).mean()),
                           gain_over_2c=("abs", lambda s: (s - .02).clip(lower=0).mean()), gain_over_4c=("abs", lambda s: (s - .04).clip(lower=0).mean()))
    print("\nIf you knew the global price N seconds ahead (one sample a minute, before costs, per contract):")
    print(t.round(4).to_string())
    print("\nBy game, N = 10s (mean |move|, share >= 2c):")
    print(M[M.n == 10].groupby("game").agg(minutes=("abs", "size"), mean_abs=("abs", "mean"),
                                           over_2c=("abs", lambda s: (s >= .02).mean())).round(4).to_string())
    M.groupby(["n", "game"]).abs.describe().to_csv(scratch / "lead_value.csv")


def live(seconds: float, out: Path) -> None:
    """Record Steam's live league games next to both Polymarket venues once a poll. Needs the user's free Steam key."""
    key = os.environ.get("STEAM_API_KEY")
    if not key:
        sys.exit("STEAM_API_KEY is not set (free from https://steamcommunity.com/dev/apikey; the user's own account)")
    from lagtrader import ClobBooks
    from pmus_logger import PmusDB, PmusLogger
    from polymarket_client import PolymarketClient
    db = PmusDB(str(out.with_suffix(".db")))          # its own small DB, never pmus.db
    lg = PmusLogger(db, PolymarketClient(), ClobBooks())
    end, last_refresh = time.time() + seconds, 0.0
    with gzip.open(out, "at") as f:
        while time.time() < end:
            if time.time() - last_refresh > 300:
                lg.refresh(); last_refresh = time.time()
            t = time.time()
            try:
                games = requests.get("https://api.steampowered.com/IDOTA2Match_570/GetLiveLeagueGames/v1/",
                                     params={"key": key}, timeout=10).json()["result"]["games"]
            except Exception as e:                       # noqa: BLE001
                games = []; print("steam error", e)
            for gm in games:
                sb = gm.get("scoreboard") or {}
                f.write(json.dumps({"ts": t, "src": "steam", "match_id": gm.get("match_id"), "league": gm.get("league_id"),
                                    "rad": (gm.get("radiant_team") or {}).get("team_name"), "dire": (gm.get("dire_team") or {}).get("team_name"),
                                    "delay": gm.get("stream_delay_s"), "clock": sb.get("duration"),
                                    "rs": (sb.get("radiant") or {}).get("score"), "ds": (sb.get("dire") or {}).get("score"),
                                    "rt": (sb.get("radiant") or {}).get("tower_state"), "dt": (sb.get("dire") or {}).get("tower_state")}) + "\n")
            n = lg._try(lg.poll, "poll") or 0             # writes both venues' quotes into the small DB
            f.write(json.dumps({"ts": t, "src": "poly", "rows": n}) + "\n")
            time.sleep(max(0.0, 1.5 - (time.time() - t)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "ends", "value", "live"])
    ap.add_argument("scratch", nargs="?", default="/var/tmp/esports_feed")
    ap.add_argument("--seconds", type=float, default=3600)
    a = ap.parse_args()
    s = Path(a.scratch); s.mkdir(parents=True, exist_ok=True)
    {"fetch": lambda: fetch(s), "ends": lambda: ends(s), "value": lambda: value(s),
     "live": lambda: live(a.seconds, s / f"live_{int(time.time())}.jsonl.gz")}[a.cmd]()


if __name__ == "__main__":
    main()
