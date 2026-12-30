"""Forward test of the deep goal-safe dip on Kalshi soccer. Public prices only, no key, no orders, nothing running in between.

    arch -x86_64 .venv/bin/python -W ignore research/soccer_alpha/dip_forward.py update [OUT]     # new matches' prices (a few minutes; every two weeks or so is enough), then the count
    arch -x86_64 .venv/bin/python -W ignore research/soccer_alpha/dip_forward.py [OUT]            # the count, or the look once it is due

RULE (fixed Dec 29 2026, 22:45 PST, before any of these matches had kicked off. Seen before fixing: the same order on 172 matches it wasn't found on, Oct 1 - Nov 20 and Dec 11 - 28: +3.5c a contract sold after 5 minutes
(t 3.2), +8.6c held (t 2.5). The depth was chosen after seeing those, and the 5c version of the same idea failed its test, so +3.5c is probably too high):
- Matches: every Kalshi soccer match soccer_deep/fetch.py's `table` accepts (winner market with three outcomes, one of them yes, 100 - 135 minutes from kick-off to close) with kick-off from 2026-12-30 19:15 UTC on.
  (Until Dec 30 2026, 10:46 PST, the start was 2026-12-31 00:00 UTC. Moved earlier to take in that evening's games, before any of them had kicked off and without looking at a price.)
- Order: rule B of study.py with one number changed, 8c instead of 5c behind the best price. In play; the goals model fits within 2.5c; no 5c jump in the winner market in the last 5 minutes; on the side no single goal can hurt by
  more than half a cent; at least 2c better than the model's fair price; 10 contracts; a new order every minute, standing for the whole next minute. Filled if somebody traded past its price or the other side's best price reached it.
- Main measure, "sold": cents a contract when the fill is closed at the quote 5 minutes after the fill minute, whatever the spread (a YES at the bid, a NO at the ask), taker fee paid; at the result if the match's markets have closed by
  then. Second measure, "held": cents a contract at the result. Errors by match, contracts pooled.
- One look, at the first 200 matches with a fill in order of kick-off, counting only matches that kicked off at least 48 hours before the market list was read. If there are fewer by the end of February 2027 (UTC), the look is taken on
  what there is by then, with at least 120; below that there is no verdict. No look while any match's prices are missing.
- PASS: sold t >= 2.0, held above 0, sold above 0 in both halves by kick-off, and sold above 0 without the five best matches. Otherwise FAIL.
- Before the look only the count is shown. After it the result is saved and never recomputed.
- What to expect: a true +3.5c passes about nine times in ten, a true +2c about half the time. A FAIL doesn't prove there is nothing; it ends this idea unless a new reason turns up. A PASS is still simulated fills: it earns a discussion about
  recording order book sizes, not an order.
END RULE
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402
import fair as M  # noqa: E402
import quote as Q  # noqa: E402
import study as U  # noqa: E402

P = B.load("alpha_fetch", Path(__file__).resolve().parent / "fetch.py")
OUT = B.R.parent / "archive" / "soccer" / "forward"                             # /var/tmp is cleaned by macOS
FROM, LAST = 1798658100.0, 1803859200.0                                         # 2026-12-30 19:15 and 2027-03-01 00:00 UTC
LOOK, LEAST, WAIT = 200, 120, 48 * 3600
DEPTH, MINUTES, BAR = .08, 5, 2.0


def closed(o, f, ends, k=MINUTES):
    """dollars a contract kept when each fill is closed at the last quote k minutes after its fill minute"""
    f = f.reset_index(drop=True)
    q, over = f["pay"].to_numpy(float).copy(), np.ones(len(f), bool)
    for m, x in f.groupby(f["match"].astype(str)):
        c = pd.read_parquet(o / "m" / f"{m}.parquet", columns=["ticker", "t", "bc", "ac"]).dropna()
        g = {a: b.sort_values("t") for a, b in c[c["ticker"].isin(x["ticker"].astype(str).unique())].groupby("ticker")}
        for i, r in x.iterrows():
            t = r["ko"] + 60 * (r["minute"] + 1 + k)
            if t <= ends[m]:
                b = g[str(r["ticker"])]
                b = b[b["t"] <= t].iloc[-1]
                q[i], over[i] = b["bc"] if r["side"] > 0 else b["ac"], False
    return f["side"].to_numpy() * (q - f["px"].to_numpy(float)) - np.where(over, 0, .07 * q * (1 - q)) - f["mf"].to_numpy(float)


def verdict(f, now):
    """(status, numbers) from every fill so far: match, ko, qty, sold, held. `now` = when the market list was read. Nothing but the count comes out before the look is due."""
    f = f[(f["ko"] >= FROM) & (f["ko"] < LAST) & (f["ko"] <= now - WAIT)]
    order = f.drop_duplicates("match").sort_values(["ko", "match"])["match"].tolist()
    if len(order) < LOOK and now < LAST + WAIT:
        return f"collecting: {len(order)} of {LOOK} matches with a fill", {}
    if len(order) < LEAST:
        return f"no verdict: only {len(order)} matches with a fill, {LEAST} needed", {}
    x = f[f["match"].isin(order[:LOOK])].copy()
    x["m"] = pd.factorize(x["match"])[0]
    (s, t), (h, th) = Q.stat(x, "sold", "qty"), Q.stat(x, "held", "qty")
    a, b = U.halves(x, "sold")
    rest = float((x["qty"] * x["sold"]).groupby(x["m"]).sum().sort_values()[:-5].sum())
    n = dict(matches=int(x["m"].nunique()), fills=len(x), contracts=float(x["qty"].sum()), sold=s, t=t, held=h, t_held=th, first_half=a, second_half=b, without_best5=rest, last_kickoff=float(x["ko"].max()))
    return "PASS" if t >= BAR and h > 0 and min(a, b) > 0 and rest > 0 else "FAIL", {k: float(v) if isinstance(v, np.floating) else v for k, v in n.items()}


def window(o):
    d = B.deep.table(o)
    return d[(d["ko"] >= FROM) & (d["ko"] < LAST) & (d["volume"] > 0) & d["result"].isin(["yes", "no"]) & d["kind"].isin(P.PRICED)]


def markets(series, cut):
    """soccer_deep/fetch.py's list, only markets closed since FROM; Kalshi's archive is read only once it holds any of them. Winner markets first, then the other kinds of the leagues that had a match."""
    tm, speed = P.tm, P.get.__globals__

    def one(r):
        out = []
        for path, extra in (("markets", dict(status="settled", min_close_ts=int(FROM))), *((("historical/markets", {}),) if cut > FROM else ())):
            c = None
            while True:
                d = P.get(path, series_ticker=r.series, limit=1000, **extra, **({"cursor": c} if c else {}))
                m, c = d["markets"], d.get("cursor")
                out += [dict(series=r.series, kind=r.kind, fee=r.fee, mult=r.mult, ev=x["event_ticker"], ticker=x["ticker"], label=x.get("yes_sub_title"), strike=x.get("floor_strike"), result=x["result"], open=tm(x["open_time"]),
                             close=tm(x["close_time"]), exp=x.get("expected_expiration_time"), occ=x.get("occurrence_datetime"), volume=float(x["volume_fp"])) for x in m if tm(x["close_time"]) >= FROM]
                if not c or not m or max(tm(x["close_time"]) for x in m) < FROM - 20 * 86400:
                    break
        return out

    s = series[series["kind"].isin(P.PRICED)]
    league = pd.Series([a[:-len(b)] for a, b in zip(s["series"], s["kind"])], s.index)
    keep, speed["PACE"] = speed["PACE"], .5                                      # these calls cost 100 of about 200 tokens a second
    try:
        with ThreadPoolExecutor(4) as ex:
            rows = [y for x in ex.map(one, s[s["kind"] == "GAME"].itertuples()) for y in x]
            on = {x["series"][:-4] for x in rows}
            rows += [y for x in ex.map(one, s[(s["kind"] != "GAME") & league.isin(on)].itertuples()) for y in x]
    finally:
        speed["PACE"] = keep
    d = pd.DataFrame(rows, columns=["series", "kind", "fee", "mult", "ev", "ticker", "label", "strike", "result", "open", "close", "exp", "occ", "volume"]).drop_duplicates("ticker")
    return d.assign(match=d["ev"].astype(str).str.split("-", n=1).str[1])


def update(o):
    """the market list again from scratch, then the one-minute bars of matches we don't have yet"""
    (o / "m").mkdir(exist_ok=True, parents=True)
    now, bad = time.time(), []
    cut = P.tm(P.get("historical/cutoff", free=True)["market_settled_ts"])
    d = markets(B.deep.series(), cut)
    d.to_parquet(o / "markets.parquet")
    (o / "listed.json").write_text(json.dumps(now))
    print(f"{len(d):,} settled markets on {d['match'].nunique()} matches, {time.time() - now:.0f}s", flush=True)
    if not len(d):
        return
    L = [(m, g) for m, g in window(o).groupby("match") if not (o / "m" / f"{m}.parquet").exists()]

    def one(x):
        m, g = x
        ko, end = int(g["ko"].iloc[0]), int(g["end"].iloc[0])
        try:
            rows = [r for old, y in g.groupby(g["close"] < cut + 86400) for r in (P.single if old else P.batch)(sorted(y["ticker"]), ko - 3600, end + 60, 1)]
            P.frame(rows).to_parquet(o / "m" / f"{m}.parquet")
        except Exception as e:  # noqa: BLE001
            bad.append((m, str(e)))

    with ThreadPoolExecutor(8) as ex:
        list(ex.map(one, L))
    print(f"{len(L)} new matches, {len(bad)} failed {bad[:2]}, {time.time() - now:.0f}s")


def fills(o):
    B.LIST = o
    B.main(o, "forward", *(time.strftime("%Y-%m-%d", time.gmtime(t)) for t in (FROM, LAST)))
    M.main(o, "forward")
    f = U.dip(Q.panel(o, "forward"), k=DEPTH)
    f = f.astype({c: str for c in ("match", "ticker", "league", "g")}).reset_index(drop=True)
    ends = B.deep.table(o).drop_duplicates("match").set_index("match")["end"]
    return f.assign(sold=closed(o, f, ends), held=f["p_pay"])


def main(o):
    done = o / "look.json"
    if done.exists():
        return print("the look was taken:", done.read_text())
    if not (o / "markets.parquet").exists() or not len(pd.read_parquet(o / "markets.parquet")):
        return print("no matches yet: run update first")
    w = window(o)
    missing = [m for m in w["match"].unique() if not (o / "m" / f"{m}.parquet").exists()]
    if missing:
        return print(f"no look: prices of {len(missing)} matches are missing, run update again")
    if not len(w):
        return print(f"collecting: 0 of {LOOK} matches with a fill (nothing has settled since the start)")
    s, n = verdict(fills(o), json.loads((o / "listed.json").read_text()))
    print(f"\n{w['match'].nunique()} matches so far; {s}")
    if n:
        done.write_text(json.dumps(dict(verdict=s, **n), indent=1))
        print(done.read_text())


if __name__ == "__main__":
    a = sys.argv[1:]
    out = Path(a[-1]) if a and a[-1] != "update" else OUT
    if a and a[0] == "update":
        update(out)
    main(out)
