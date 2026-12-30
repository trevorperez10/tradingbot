"""Does a stop-start match (many fouls) mean fewer goals than Kalshi's totals price says?

    arch -x86_64 .venv/bin/python research/soccer_stats/fouls_study.py OUT events|quotes|run

RULE (fixed Dec 29 2026, before any event or quote of these matches was fetched. Seen before fixing: kick-offs Nov 21 - Dec 10, where this was the best of about 110 feature x side cells: 986 buys on
141 matches, ROI +15.9% +/- 6.3, t 2.5, halves +20 / +13%, five matches 41% of the profit; so a large part of that number is selection):
- Data: Kalshi soccer matches with kick-off Oct 1 - Nov 20 2026 whose public play-by-play contains fouls and every shot (panel.read's third value). Quotes: Kalshi 1-minute candles, last close carried forward.
- Every 5 minutes from 10 minutes after the listed kick-off until 2 minutes before the winner market closes: fouls so far = foul events at least 2 minutes old (panel.one; half starts from the feed's stamp or the usual delay,
  never from prices). Signal: fouls so far >= USUAL[minute] + 4.2, the average and spread seen Nov 21 - Dec 10.
- Then, among the match's totals markets with 0 < bid < ask < 1, spread <= 6c and mid 5 - 95c, take the one with its mid nearest 50c and buy one contract of NO (under) at 1 - the YES bid one minute later, plus the
  taker fee 0.07 p (1 - p). Held to the result. One buy per snapshot.
- Measure: ROI = profit / cost, pooled, errors by match.
- SUPPORTED: t >= 2.0, both halves by kick-off > 0, at least 80 matches with a buy, and still > 0 without the five best matches. Then, and only then, kick-offs Dec 11 - 28 are opened with the same rule and the same bar;
  both must pass before it is called a lead. Otherwise NOT SUPPORTED and Dec 11 - 28 stays closed.
- Informational, never the verdict: buying over instead, 1c worse, a cut-off at half and one and a half spreads, by half and by league group.
END RULE
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "soccer_deep")]
import events as E  # noqa: E402
import panel as P  # noqa: E402
from press import fee, roi  # noqa: E402

USUAL = {10: 1.2, 15: 2.3, 20: 3.4, 25: 4.5, 30: 5.7, 35: 6.8, 40: 8.0, 45: 9.4, 50: 10.4, 55: 10.8, 60: 10.7, 65: 10.8, 70: 11.8, 75: 12.8, 80: 13.8, 85: 14.9, 90: 16.3, 95: 17.2, 100: 18.5, 105: 19.4, 110: 21.1,
         115: 21.4, 120: 21.8, 125: 22.0}
SPREAD = 4.2
WINDOW = ("2026-10-01T00:00Z", "2026-11-21T00:00Z")


def matches(deep=Path("/var/tmp/soccer2")):
    k = E.table(deep)
    return k[(k["ko"] >= E.tm(WINDOW[0])) & (k["ko"] < E.tm(WINDOW[1]))]


def fetch_events(out):
    (out / "ev_oct").mkdir(exist_ok=True)
    k, t0 = matches(), time.time()
    m0 = k.groupby("match")[["ko", "league"]].first()
    ms = E.milestones(*WINDOW)
    todo = [m for m in m0.index if m in ms and not (out / "ev_oct" / f"{m}.json").exists()]
    print(len(m0), "matches, with a milestone", sum(m in ms for m in m0.index), "to fetch", len(todo), f"{time.time() - t0:.0f}s", flush=True)
    bad = []

    def one(m):
        try:
            i = ms[m]["id"]
            x = dict(ms[m], pbp=E.get(f"live_data/milestone/{i}/game_stats").get("pbp", {}), live={})
            if any(e["event_type"] == "foul" for p in x["pbp"].get("periods", []) for e in p["events"]):
                x["live"] = E.get(f"live_data/milestone/{i}").get("live_data", {}).get("details", {})
            (out / "ev_oct" / f"{m}.json").write_text(json.dumps(x))
        except Exception as e:  # noqa: BLE001
            bad.append((m, str(e)))

    with ThreadPoolExecutor(10) as ex:
        for i, _ in enumerate(ex.map(one, todo), 1):
            if i % 500 == 0:
                print(i, len(bad), "429s", E.HIT[0], f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:3], f"{time.time() - t0:.0f}s")


def signals(out, extra=1.0):
    """[match, minute, fouls] where the rule fires; `extra` scales the spread (information only)."""
    k = matches().groupby("match")[["ko", "end", "league"]].first()
    rows, known = [], 0
    for m, r in k.iterrows():
        f = out / "ev_oct" / f"{m}.json"
        if not f.exists() or not P.read(f)[2] or not any(e[2] == "foul" for e in P.read(f)[0]):
            continue
        known += 1
        for x in P.one((m, f, r.ko, list(range(10, int((r.end - r.ko) // 60) - 1, 5)), [])):
            n = x["foul_h"] + x["foul_a"]
            if x["minute"] in USUAL and n >= USUAL[x["minute"]] + SPREAD * extra:
                rows.append(dict(match=m, league=r.league, ko=r.ko, minute=x["minute"], fouls=n))
    return pd.DataFrame(rows), known


def fetch_quotes(out):
    """matches where the rule fires first (fouls_quotes_rule.parquet), then those needed only for the looser cut-off; 0.27 s apart, the pace this endpoint allows"""
    E.PACE = .27
    s, known = signals(out, .5)
    first = signals(out, 1.0)[0]["match"].unique()
    k = matches()
    k = k[(k["kind"] == "TOTAL") & k["match"].isin(s["match"]) & (k["volume"] > 0)]
    print(f"{known} matches with fouls, {s.match.nunique()} with a signal at half the spread, {len(first)} with the rule's; {len(k)} totals markets", flush=True)
    f, t0, bad = lambda c, a: (c.get(a) or {}).get("close_dollars", (c.get(a) or {}).get("close")), time.time(), []

    def one(r):
        c = E.get(f"historical/markets/{r.ticker}/candlesticks", start_ts=int(r.ko) - 5400, end_ts=int(r.end) + 60, period_interval=1)["candlesticks"]
        return [(r.ticker, x["end_period_ts"], f(x, "yes_bid"), f(x, "yes_ask")) for x in c]

    done = []
    for name, part in (("fouls_quotes_rule", k[k["match"].isin(first)]), ("fouls_quotes", k[~k["match"].isin(first)])):
        rows = []
        with ThreadPoolExecutor(4) as ex:
            for i, (r, u) in enumerate([(r, ex.submit(one, r)) for r in part.itertuples()], 1):
                try:
                    rows += u.result()
                except Exception as e:  # noqa: BLE001
                    bad.append((r.ticker, str(e)))
                if i % 300 == 0:
                    print(name, i, "of", len(part), "failed", len(bad), "429s", E.HIT[0], f"{time.time() - t0:.0f}s", flush=True)
        d = pd.DataFrame(rows, columns=["ticker", "t", "bid", "ask"])
        d[["bid", "ask"]] = d[["bid", "ask"]].apply(pd.to_numeric)
        done.append(d)
        pd.concat(done).to_parquet(out / f"{name}.parquet")
        print("DONE", name, len(d), "candles, failed", len(bad), bad[:3], f"{time.time() - t0:.0f}s", flush=True)


def buys(s, k, c):
    """one row per signal: the totals market nearest 50c, its quote then and a minute later"""
    c = {t: g[["t", "bid", "ask"]].to_numpy(float) for t, g in c.sort_values("t").groupby("ticker")}
    by, out = {m: g for m, g in k[k["kind"] == "TOTAL"].groupby("match")}, []

    def at(t, x):
        g = c.get(t)
        j = -1 if g is None else np.searchsorted(g[:, 0], x, side="right") - 1
        return g[j, 1:] if j >= 0 else (np.nan, np.nan)

    for r in s.itertuples():
        best = None
        for m in by[r.match].itertuples() if r.match in by else ():
            b, a = at(m.ticker, r.ko + 60 * r.minute)
            if b > 0 and a < 1 and b < a and a - b <= .06 + 1e-9 and .05 <= (a + b) / 2 <= .95 and (best is None or abs((a + b) / 2 - .5) < best[0]):
                best = abs((a + b) / 2 - .5), m, (a + b) / 2
        if best:
            b1, a1 = at(best[1].ticker, r.ko + 60 * r.minute + 60)
            out.append(dict(match=r.match, league=r.league, ko=r.ko, minute=r.minute, mid=best[2], bid1=b1, ask1=a1, y=float(best[1].result == "yes")))
    d = pd.DataFrame(out)
    return d[(d.bid1 > 0) & (d.ask1 < 1)]


def score(d, worse=0.0):
    p = 1 - d.bid1 + worse
    cost, gain = p + fee(p), (1 - d.y) - p - fee(p)
    r = gain.sum() / cost.sum()
    e = (gain - r * cost).groupby(d.match).sum()
    return r, np.sqrt((e ** 2).sum()) / cost.sum(), gain, cost


def verdict(d):
    r, se, gain, cost = score(d)
    ko = d.groupby("match").ko.first().sort_values()
    first = d.match.isin(ko.index[:len(ko) // 2])
    h = [gain[z].sum() / cost[z].sum() for z in (first, ~first)]
    best = gain.groupby(d.match).sum().nlargest(5).index
    z = ~d.match.isin(best)
    ok = r / se >= 2 and min(h) > 0 and d.match.nunique() >= 80 and gain[z].sum() > 0
    return "SUPPORTED" if ok else "NOT SUPPORTED", dict(roi=r, se=se, t=r / se, halves=h, matches=d.match.nunique(), without5=gain[z].sum() / cost[z].sum())


def run(out):
    every = (out / "fouls_quotes.parquet").exists()                          # the looser cut-off needs matches the rule itself never touches
    c, k = pd.read_parquet(out / ("fouls_quotes.parquet" if every else "fouls_quotes_rule.parquet")), matches()
    o = []
    for lab, x in (("RULE", 1.0), ("one and a half", 1.5), *((("half the spread", .5),) if every else ())):
        s, known = signals(out, x)
        d = buys(s, k, c)
        if x == 1.0:
            v, i = verdict(d)
            o += [f"Fouls and unders, kick-offs Oct 1 - Nov 20. VERDICT: {v}  {({a: np.round(b, 3) for a, b in i.items()})}", f"{known} matches with a full feed; paid {(1 - d.bid1).mean():.3f}, under happened {1 - d.y.mean():.3f}",
                  f"  1c worse {score(d, .01)[0]:+.1%}; buying over instead {roi(d.ask1 + fee(d.ask1), d.y, d.match)}"]
            for a, b in (("first half", d.minute < 50), ("second half", d.minute >= 50)):
                o.append(f"  {a}: {roi((1 - d.bid1 + fee(d.bid1))[b], 1 - d.y[b], d.match[b])}")
        o.append(f"  {lab}: {roi(1 - d.bid1 + fee(d.bid1), 1 - d.y, d.match)}")
    return "\n".join(o)


if __name__ == "__main__":
    O = Path(sys.argv[1])
    if sys.argv[2] == "run":
        t = run(O)
        (O / "fouls_report.txt").write_text(t + "\n")
        print(t)
    else:
        dict(events=fetch_events, quotes=fetch_quotes)[sys.argv[2]](O)
