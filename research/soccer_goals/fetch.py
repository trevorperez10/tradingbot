"""Kalshi soccer around goals: market list, one-minute bars, play-by-play. Read-only, no key. Everything goes to archive/soccer/goals (kept; /var/tmp is not).

    arch -x86_64 .venv/bin/python -W ignore research/soccer_goals/fetch.py list PART | bars PART [N] | events PART | handicaps held | more held N | enlarge held N        # PART: explore | held"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

R = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(R / "soccer_alpha")]
import build as B  # noqa: E402

P = B.load("alpha_fetch", R / "soccer_alpha" / "fetch.py")
_keep = sys.modules.get("fetch")
sys.modules["fetch"] = B.deep                                                    # events.py imports soccer_deep's fetch by that name
V = B.load("stats_events", R / "soccer_stats" / "events.py")
sys.modules.pop("fetch") if _keep is None else sys.modules.__setitem__("fetch", _keep)
OUT = R.parent / "archive" / "soccer" / "goals"
PART = dict(explore=("2026-11-26T00:00Z", "2026-12-29T00:00Z"), held=("2026-01-01T00:00Z", "2026-10-01T00:00Z"))
KINDS = ["GAME", "TOTAL", "SPREAD", "BTTS", "TEAMTOTAL", "SCORE"]
MAIN = dict(GAME=3, TOTAL=5, BTTS=1)                                             # held-back part: one call a market, so the busiest ones only
tm = P.tm


def again(f, *a, **k):
    """Kalshi's limit is shared by everything on this machine: wait and try again instead of giving up"""
    for i in range(8):
        try:
            return f(*a, **k)
        except RuntimeError:
            time.sleep(10)
    return f(*a, **k)


def handicaps(o):
    """the held part's handicap markets, which the first listing left out"""
    a, z = (tm(x) for x in PART["held"])
    s, on = B.deep.series(), {x[:-4] for x in window(o, "held")["league"].unique()}
    s = s[(s["kind"] == "SPREAD") & s["series"].map(lambda x: x[:-6] in on)]
    d = pd.DataFrame([y for x in map(lambda r: page(r, a, z), s.itertuples()) for y in x]).drop_duplicates("ticker")
    d["match"] = d["ev"].str.split("-", n=1).str[1]
    pd.concat([pd.read_parquet(o / "markets.parquet"), d]).drop_duplicates("ticker").to_parquet(o / "markets.parquet")
    print(len(s), "series,", len(d), "handicap markets")


def page(r, a, z):
    out, c = [], None
    while True:
        d = again(P.get, "historical/markets", series_ticker=r.series, limit=1000, **({"cursor": c} if c else {}))
        m, c = d["markets"], d.get("cursor")
        out += [dict(series=r.series, kind=r.kind, fee=r.fee, mult=r.mult, ev=x["event_ticker"], ticker=x["ticker"], label=x.get("yes_sub_title"), strike=x.get("floor_strike"), result=x["result"], open=tm(x["open_time"]),
                     close=tm(x["close_time"]), exp=x.get("expected_expiration_time"), occ=x.get("occurrence_datetime"), volume=float(x["volume_fp"])) for x in m if a <= tm(x["close_time"]) < z + 86400]
        if not c or not m or max(tm(x["close_time"]) for x in m) < a - 20 * 86400:
            return out


def listing(o, part):
    a, z = (tm(x) for x in PART[part])
    s = B.deep.series()
    s = s[s["kind"].isin(KINDS)].assign(league=lambda d: [x[:-len(k)] for x, k in zip(d["series"], d["kind"])])
    old = part == "held"

    def one(r):
        out, c = [], None
        while True:
            d = again(P.get, "historical/markets" if old else "markets", series_ticker=r.series, limit=1000, **({} if old else dict(status="settled", min_close_ts=int(a), max_close_ts=int(z) + 86400)), **({"cursor": c} if c else {}))
            m, c = d["markets"], d.get("cursor")
            out += [dict(series=r.series, kind=r.kind, fee=r.fee, mult=r.mult, ev=x["event_ticker"], ticker=x["ticker"], label=x.get("yes_sub_title"), strike=x.get("floor_strike"), result=x["result"], open=tm(x["open_time"]),
                         close=tm(x["close_time"]), exp=x.get("expected_expiration_time"), occ=x.get("occurrence_datetime"), volume=float(x["volume_fp"])) for x in m if a <= tm(x["close_time"]) < z + 86400]
            if not c or not m or max(tm(x["close_time"]) for x in m) < a - 20 * 86400:
                return out

    keep, g = P.get.__globals__, None
    keep["PACE"] = .3 if old else .5
    with ThreadPoolExecutor(6 if old else 4) as ex:
        rows = [y for x in ex.map(one, s[s["kind"] == "GAME"].itertuples()) for y in x]
        on = {x["series"][:-4] for x in rows}
        rows += [y for x in ex.map(one, s[(s["kind"] != "GAME") & s["league"].isin(on) & (s["kind"].isin(MAIN) if old else True)].itertuples()) for y in x]
    d = pd.DataFrame(rows).drop_duplicates("ticker")
    d["match"] = d["ev"].str.split("-", n=1).str[1]
    d.to_parquet(o / "markets.parquet")
    g = window(o, part)
    print(f"{len(d):,} markets; usable matches {g.match.nunique():,} in {g.league.nunique()} leagues; by month {pd.to_datetime(g.drop_duplicates('match').ko, unit='s').dt.strftime('%m').value_counts().sort_index().to_dict()}")


def window(o, part):
    a, z = (tm(x) for x in PART[part])
    d = B.deep.table(o)
    return d[(d["ko"] >= a) & (d["ko"] < z) & (d["volume"] > 0) & d["result"].isin(["yes", "no"])]


def bars(o, part, n=0, extra=()):
    d, t0, bad = window(o, part), time.time(), []
    if part == "held":                                                           # the busiest markets of random matches
        d = d.sort_values("volume", ascending=False)
        d = d[d["kind"].isin(extra)] if extra else d[d.groupby(["match", "kind"]).cumcount() < d["kind"].map(MAIN).fillna(0)]
    L = dict(list(d.groupby("match")))
    order = np.random.default_rng(7).permutation(sorted(window(o, part)["match"].unique()))[: n or None]
    order, sub = [m for m in order if m in L], "x" if extra else "m"
    (o / sub).mkdir(exist_ok=True)
    cut = tm(P.get("historical/cutoff", free=True)["market_settled_ts"])

    def one(m):
        f, g = o / sub / f"{m}.parquet", L[m]
        if f.exists():
            return
        ko, end = int(g["ko"].iloc[0]), int(g["end"].iloc[0])
        try:
            rows = [r for old, y in g.groupby(g["close"] < cut + 86400) for r in again(P.single if old else P.batch, sorted(y["ticker"]), ko - 900, end + 60, 1)]
            P.frame(rows).to_parquet(f)
        except Exception as e:  # noqa: BLE001
            bad.append((m, str(e)))

    print(len(order), "matches", flush=True)
    with ThreadPoolExecutor(8) as ex:
        for i, _ in enumerate(ex.map(one, order), 1):
            if i % 100 == 0:
                print(i, "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:3], f"{time.time() - t0:.0f}s", flush=True)


def enlarge(o, total):
    """study.py's added matches: the next ones of the same random order with a handicap market, until `total` have one. The first 1,500 are written down."""
    w, t0, bad = window(o, "held"), time.time(), []
    order, has = np.random.default_rng(7).permutation(sorted(w["match"].unique())), set(w.loc[w["kind"] == "SPREAD", "match"])
    (o / "first.txt").write_text("\n".join(order[:1500]))
    new = [m for m in order[1500:] if m in has][:total - sum(m in has for m in order[:1500])]
    w = w[w["match"].isin(new)].sort_values("volume", ascending=False)
    w = w[(w["kind"].isin(["GAME", "SPREAD"])) | ((w["kind"] == "TOTAL") & (w.groupby(["match", "kind"]).cumcount() < MAIN["TOTAL"]))]
    L = dict(list(w.groupby("match")))

    def one(m):
        f, g = o / "m" / f"{m}.parquet", L[m]
        if not f.exists():
            try:
                P.frame(again(P.single, sorted(g["ticker"]), int(g["ko"].iloc[0]) - 900, int(g["end"].iloc[0]) + 60, 1)).to_parquet(f)
            except Exception as e:  # noqa: BLE001
                bad.append((m, str(e)))

    print(len(new), "matches,", len(w), "markets", flush=True)
    with ThreadPoolExecutor(8) as ex:
        for i, _ in enumerate(ex.map(one, new), 1):
            if i % 100 == 0:
                print(i, "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:2], f"{time.time() - t0:.0f}s", flush=True)


def timed(f):
    """does the play-by-play carry goals (or anything) in both halves?"""
    p = (json.loads(Path(f).read_text()).get("pbp") or {}).get("periods", [])
    return len({x.get("period_number") for x in p if len(x["events"]) >= 3} & {1, 2}) == 2


def events(o, part):
    (o / "ev").mkdir(exist_ok=True)
    a, z = PART[part]
    w, t0, bad = window(o, part)["match"].unique(), time.time(), []
    months = pd.date_range(a[:10], z[:10], freq="7D").strftime("%Y-%m-%dT%H:%MZ").tolist() + [z]

    def week(i):
        return V.milestones(months[i], months[i + 1])

    with ThreadPoolExecutor(4) as ex:
        ms = {k: v for x in ex.map(week, range(len(months) - 1)) for k, v in x.items()}
    todo = [m for m in w if m in ms and not (o / "ev" / f"{m}.json").exists()]
    print(len(w), "matches,", sum(m in ms for m in w), "with a milestone, to fetch", len(todo), f"{time.time() - t0:.0f}s", flush=True)

    def one(m):
        try:
            i = ms[m]["id"]
            (o / "ev" / f"{m}.json").write_text(json.dumps(dict(ms[m], live=V.get(f"live_data/milestone/{i}").get("live_data", {}).get("details", {}), pbp=V.get(f"live_data/milestone/{i}/game_stats").get("pbp", {}))))
        except Exception as e:  # noqa: BLE001
            bad.append((m, str(e)))

    with ThreadPoolExecutor(6) as ex:
        list(ex.map(one, todo))
    F = list((o / "ev").glob("*.json"))
    print("DONE failed", len(bad), bad[:2], "files", len(F), "with both halves", sum(map(timed, F)), f"{time.time() - t0:.0f}s")


if __name__ == "__main__":
    c, part, *n = sys.argv[1:]
    out = OUT / part
    out.mkdir(exist_ok=True, parents=True)
    dict(list=listing, enlarge=lambda o, p: enlarge(o, int(n[0])), handicaps=lambda o, p: handicaps(o), more=lambda o, p: bars(o, p, int(n[0]), ("SPREAD",)), events=events, bars=lambda o, p: bars(o, p, int(n[0]) if n else 0))[c](out, part)
