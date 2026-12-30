"""Buying "player X to score" after he has scored, while it still trades under $1. The one test on matches not looked at before.

    arch -x86_64 .venv/bin/python research/soccer_deep/scored_study.py fetch OUT       # every goalscorer market's trades since June 2026 (resumable)
    arch -x86_64 .venv/bin/python research/soccer_deep/scored_study.py run OUT

RULE (fixed Dec 29 2026 UTC, before any of the test markets' trades were fetched.)
Markets: every Kalshi "player: 1+ goals" soccer market (series ending GOAL except FIRSTGOAL) with 100+ contracts traded, matches Jun 1 - Nov 20 2026, World Cup included,
   without the 70 matches of trades.py's exploration sample. (Nov 21 - Dec 10 was explored through quotes; Dec 11 on is not used here.)
Decided: the market's first in-play trade at 95c or more. (Nobody is a 95% chance to score beforehand, so this means he has scored.)
Entry: from 60 seconds after that trade until the market closes, every purchase by a taker at 95c to 99c counts as one we could have made (same price, taker fee 0.07 P (1 - P)), at most
   200 contracts a market, in time order. Held to the result. A market whose last trade before an entry was under 95c is skipped until it trades at 95c+ again.
PASS needs all of: profit > 0 with t >= 3 (errors by match); both halves by date > 0; 300+ matches with an entry; the exact 95% upper limit of the share of entered markets that lose
   below the break-even share at the average price paid; and profit still > 0 with entries from 5 minutes after. Anything else is a FAIL.
Counted: one design, one run. Seen before: 133 markets on 55 matches (none lost at 95c+ after 60 seconds, about +0.9c a contract at 99c and +1.9 to +2.9c at 96-98c) and 125 on 92 matches.
Whether we would have been the one to get those contracts is not tested: these are trades someone else made. A PASS earns a small forward check of what is really on offer, never money.
END RULE
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from math import comb
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "soccer")]
import kalshi_fetch as F  # noqa: E402
from fetch import tm  # noqa: E402

A, Z, CAP = tm("2026-06-01T00:00Z"), tm("2026-11-21T00:00Z"), 200.0


def listing(o):
    s = [x["ticker"] for x in F.get("series", category="Sports", include_volume="true")["series"]
         if "Soccer" in (x.get("tags") or []) and x["ticker"].endswith("GOAL") and not x["ticker"].endswith("FIRSTGOAL") and float(x.get("volume_fp") or 0) > 0]
    out = []
    for q in s:
        c = None
        while True:
            d = F.get("historical/markets", free=True, series_ticker=q, limit=1000, **({"cursor": c} if c else {}))
            out += [dict(series=q, ev=m["event_ticker"], ticker=m["ticker"], label=m.get("yes_sub_title"), result=m["result"], close=tm(m["close_time"]), exp=tm(m["expected_expiration_time"]), volume=float(m["volume_fp"])) for m in d["markets"]]
            c = d.get("cursor")
            if not c or not d["markets"]:
                break
            time.sleep(.1)
    d = pd.DataFrame(out).drop_duplicates("ticker")
    seen = pd.read_parquet(o / "tape_markets_explore.parquet")
    d = d[(d["close"] >= A) & (d["close"] < Z) & (d["volume"] >= 100) & d["label"].str.contains(r"1\+") & d["result"].isin(["yes", "no"]) & ~d["ev"].isin(seen["ev"])]
    d.sample(frac=1, random_state=0).to_parquet(o / "scored_markets.parquet")
    print(len(d), "markets on", d.ev.nunique(), "matches", d.groupby("series").ev.nunique().to_dict(), flush=True)


def fetch(o):
    if not (o / "scored_markets.parquet").exists():
        listing(o)
    d, f, t0, bad = pd.read_parquet(o / "scored_markets.parquet"), o / "scored_tape", time.time(), []
    f.mkdir(exist_ok=True)
    F.PACE = .055

    def one(r):
        p = f / f"{r.ticker}.json"
        try:
            if not p.exists():
                x, c = [], None
                while True:
                    q = F.get("historical/trades", ticker=r.ticker, limit=1000, **({"cursor": c} if c else {}))
                    x += [(y["created_time"], float(y["yes_price_dollars"]), float(y["count_fp"]), y["taker_side"] == "yes") for y in q["trades"] if not y.get("is_block_trade")]
                    c = q.get("cursor")
                    if not c or not q["trades"]:
                        break
                p.write_text(json.dumps(x))
        except Exception as e:  # noqa: BLE001
            bad.append((r.ticker, str(e)))

    with ThreadPoolExecutor(10) as ex:
        for i, _ in enumerate(ex.map(one, list(d.itertuples())), 1):
            if i % 1000 == 0:
                print(i, "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:2], flush=True)


def entries(x, ko, wait):
    """x: ts, yes price, qty, taker bought yes (sorted). -> purchases we count, as (ts, price, qty)."""
    x = x[x[:, 0] >= ko]
    hit = np.flatnonzero(x[:, 1] >= .95 - 1e-9)
    if not len(hit):
        return np.empty((0, 3))
    before = np.r_[np.nan, x[:-1, 1]]
    k = (x[:, 0] >= x[hit[0], 0] + wait) & (x[:, 3] > .5) & (x[:, 1] >= .95 - 1e-9) & (x[:, 1] <= .99 + 1e-9) & (before >= .95 - 1e-9)
    y = x[k][:, :3].copy()
    room = np.maximum(CAP - np.r_[0, np.cumsum(y[:, 2])[:-1]], 0) if len(y) else np.empty(0)
    y[:, 2] = np.minimum(y[:, 2], room)
    return y[y[:, 2] > 0]


def upper(k, n):
    """Exact one-sided 97.5% upper limit of a share: k of n."""
    lo, hi = k / n, 1.0
    for _ in range(60):
        p = (lo + hi) / 2
        lo, hi = (p, hi) if sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1)) > .025 else (lo, p)
    return hi


def summary(e):
    e = e.assign(pnl=e["qty"] * (e["win"] - e["price"] - .07 * e["price"] * (1 - e["price"])), cost=e["qty"] * e["price"])
    r = e["pnl"].sum() / e["cost"].sum()
    s = np.sqrt((((e["pnl"] - r * e["cost"]).groupby(e["ev"]).sum()) ** 2).sum()) / e["cost"].sum()
    m = e.drop_duplicates("ticker")
    c = e["cost"].sum() / e["qty"].sum()
    return dict(ret=r, t=r / s if s else 0.0, matches=e["ev"].nunique(), markets=len(m), lost=int((m["win"] == 0).sum()), limit=upper(int((m["win"] == 0).sum()), len(m)), even=1 - c - .07 * c * (1 - c), price=c,
                contracts=e["qty"].sum(), dollars=e["pnl"].sum())


def verdict(e60, e300):
    a, b = summary(e60), summary(e300)
    st = e60.groupby("ev")["ts"].first().sort_values()
    half = [summary(e60[e60["ev"].isin(i)])["ret"] for i in (st.index[:len(st) // 2], st.index[len(st) // 2:])]
    ok = {"t >= 3": bool(a["ret"] > 0 and a["t"] >= 3), "halves": bool(min(half) > 0), "300 matches": a["matches"] >= 300, "loss limit": bool(a["limit"] < a["even"]), "5 min later": bool(b["ret"] > 0)}
    return "PASS" if all(ok.values()) else "FAIL", ok, a, b, half


def main(o):
    m, out = pd.read_parquet(o / "scored_markets.parquet"), {60: [], 300: []}
    for r in m.itertuples():
        x = json.loads((o / "scored_tape" / f"{r.ticker}.json").read_text())
        if not any(q[1] >= .95 for q in x):
            continue
        t = pd.DataFrame(x, columns=["time", "p", "q", "buy"])
        t["ts"] = (pd.to_datetime(t["time"], format="ISO8601", utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
        t = t.sort_values("ts", kind="stable")[["ts", "p", "q", "buy"]].to_numpy(float)
        for w in out:
            e = entries(t, r.exp - 3 * 3600, w)
            if len(e):
                out[w].append(pd.DataFrame(e, columns=["ts", "price", "qty"]).assign(ticker=r.ticker, ev=r.ev, series=r.series, win=float(r.result == "yes")))
    e = {w: pd.concat(v, ignore_index=True) for w, v in out.items()}
    e[60].to_parquet(o / "scored_entries.parquet")
    v, ok, a, b, half = verdict(e[60], e[300])
    L = [f"{len(m)} markets on {m.ev.nunique()} matches", f"{v}  checks {ok}"]
    for n, s in (("60 s after", a), ("5 min after", b)):
        L.append(f"{n:12} {100 * s['ret']:+.2f}% (t {s['t']:+.1f}) at {100 * s['price']:.1f}c, {s['markets']} markets on {s['matches']} matches, {s['lost']} lost; upper limit {100 * s['limit']:.2f}% vs break-even {100 * s['even']:.2f}%; {s['contracts']:,.0f} contracts, ${s['dollars']:+,.0f}")
    L.append(f"halves {100 * half[0]:+.2f}% / {100 * half[1]:+.2f}%; lost: {e[60][e[60].win == 0].groupby('ticker').qty.sum().to_dict()}")
    print("\n".join(L))
    (o / "scored_report.txt").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    dict(fetch=fetch, run=main)[sys.argv[1]](Path(sys.argv[2]))
