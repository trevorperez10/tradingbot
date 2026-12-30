"""The after-goal bids of goal_study.py, resting on Kalshi instead of Polymarket US.

    arch -x86_64 .venv/bin/python research/soccer/kalshi_study.py plan OUT      # which trades are needed (no trades read)
    arch -x86_64 .venv/bin/python research/soccer/kalshi_study.py fetch OUT     # Kalshi's public trades for those moments (resumable)
    arch -x86_64 .venv/bin/python research/soccer/kalshi_study.py run OUT       # the test, once

RULE (fixed Dec 29 2026 UTC, before Kalshi's trades were fetched for these matches, except the 17 below.)
Matches: every soccer match of quotes.py (Dec 3-15 2026) with recorded Kalshi and Polymarket US books. Both of goal_study.py's designs, unchanged: goals (6c+ in 10 seconds in any of the three
   Kalshi mids), 5 to 60 seconds after, D1 = 4c under the average of the two venues' mids, D2 = 2c under the lower one, 10 a quote, 20 net a market, 0.25s to act, held to the result.
   The only change is where the bids rest: Kalshi's yes-no market, post-only against its recorded ask, filled by its public trades at its own times.
Fills: only trades PAST our price, up to their size (we never know the queue at a price under the best). Kalshi's maker fee is taken off: 0.0175 x P x (1 - P) a contract in the
   series that charge it, else 0. Values are the average of both venues' mids later, then the result.
A design PASSES with all of: 5-minute value > 0 with a Holm-adjusted one-sided p < 0.05 over the two (errors by match); 30-minute value and result > 0; both halves by kick-off > 0 at
   5 minutes; > 0 at 5 minutes with a 1-second delay. Under 25 matches with a fill = no verdict. Anything else is a FAIL. One run.
Known before: the same designs on Polymarket US in the same matches (5 min about +9% / +4%, result unclear); and bids 1 / 2 / 4c under Kalshi's own mid in 17 of these matches, read from
   the same books: between -3% and +0.4% after 5 minutes. A PASS earns a new recording and a forward test, never money.
END RULE
"""
import json
import pickle
import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from math import erfc, sqrt
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import goals as G  # noqa: E402
import kalshi_fetch as F  # noqa: E402
import quotes as S  # noqa: E402
from goal_study import MAIN  # noqa: E402
from quotes import D, Q  # noqa: E402

CELLS = MAIN | {f"{n}, 1s delay": c | dict(lat=1.0) for n, c in MAIN.items()}


def files(o):
    return sorted((o / "dev").glob("*.pkl")) + sorted((o / "test").glob("*.pkl"))


def setup(f, up):
    d = pickle.loads(Path(f).read_bytes())
    x, g = S.Book(d, up), G.goals(d)
    x.jt = np.sort(g)
    return d, x, g


def need(a):
    """Seconds in which any cell has a bid resting, one span per goal."""
    d, x, g = setup(*a)
    if not len(g):
        return []
    out = []
    for t in g:
        on = []
        for c in CELLS.values():
            e = Q.quotes(x, c)
            hot = e[(e[:, 0] >= t) & (e[:, 0] < t + 62) & (np.isfinite(e[:, 1]) | np.isfinite(e[:, 2]))]
            on += [hot[0, 0], t + 61.5] if len(hot) else []
        if on:
            out.append((d["slug"], min(on) - 1, max(on)))
    return out


def plan(o):
    up = Q.ups(o)
    with ProcessPoolExecutor(8) as ex:
        p = pd.DataFrame([y for x in ex.map(need, [(f, up) for f in files(o)], chunksize=4) for y in x], columns=["slug", "a", "b"])
    con = sqlite3.connect(f"file:{D.DB}?mode=ro", uri=True)
    p = p.merge(pd.read_sql_query("SELECT slug, k_long AS ticker FROM mk_links WHERE grp = 'soccer'", con).drop_duplicates("slug"), on="slug")
    p["series"] = p["ticker"].str.split("-").str[0]
    fee = {s: F.get(f"series/{s}")["series"] for s in p["series"].unique()}
    p["fee"] = p["series"].map({s: .0175 * x["fee_multiplier"] if "maker" in x["fee_type"] else 0.0 for s, x in fee.items()})
    p.sample(frac=1, random_state=0).reset_index(drop=True).to_parquet(o / "k_plan.parquet")
    print(f"{len(p)} spans on {p.slug.nunique()} markets, {p.series.nunique()} series, {(p.fee > 0).mean():.0%} of spans charge makers")


def fetch(o):
    p, d, t0, bad = pd.read_parquet(o / "k_plan.parquet"), o / "k_tape", time.time(), []
    d.mkdir(exist_ok=True)

    def one(r):
        f = d / f"{r.Index}.json"
        try:
            if not f.exists():
                f.write_text(json.dumps(F.tape(r.ticker, r.a, r.b + 1)))
        except Exception as e:  # noqa: BLE001
            bad.append([r.Index, str(e)])

    with ThreadPoolExecutor(6) as ex:
        for i, _ in enumerate(ex.map(one, list(p.itertuples())), 1):
            if i % 250 == 0:
                print(i, "of", len(p), "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), bad[:3], flush=True)


def ladder(k):
    """Recorded Kalshi book (best prices only) as the engine's book."""
    b = np.full((len(k), 22), np.nan)
    b[:, 0], b[:, 1], b[:, 2], b[:, 7], b[:, 12], b[:, 17] = k[:, 0], 1, k[:, 1], 1e12, k[:, 3], 1e12
    return b


def work(a):
    f, up, t, fee = a
    d, x, _ = setup(f, up)
    out = []
    for n, c in CELLS.items():
        r, sent = Q.engine(Q.quotes(x, c), ladder(d["k0"]), t, through=1)
        if len(r):
            m = x.marks(r)
            cost = fee * m["price"] * (1 - m["price"])
            for h in ("m5", "m60", "m300", "m1800", "payout"):
                m[h] -= cost
            out.append(m.assign(cell=n, sent=sent, slug=d["slug"], fee=fee))
    return pd.concat(out) if out else pd.DataFrame()


def verdict(f):
    r = {n: Q.roi(f[f.cell == n], "m300") for n in MAIN}
    p = {n: .5 * erfc(a / s / sqrt(2)) for n, (a, s) in r.items()}
    out, run = {}, 0.0
    for i, n in enumerate(sorted(p, key=p.get)):
        run, x = max(run, min(1.0, p[n] * (len(p) - i))), f[f.cell == n]
        st = x.groupby("ev").start.first().sort_values(kind="stable")
        half = [Q.roi(x[x.ev.isin(h.index)], "m300")[0] for h in (st.iloc[:len(st) // 2], st.iloc[len(st) // 2:])]
        ok = {"5 min p": bool(run < .05 and r[n][0] > 0), "30 min": bool(Q.roi(x, "m1800")[0] > 0), "result": bool(Q.roi(x)[0] > 0), "halves": bool(min(half) > 0),
              "1s delay": bool(Q.roi(f[f.cell == f"{n}, 1s delay"], "m300")[0] > 0)}
        out[n] = (run, "NO VERDICT" if len(st) < 25 else "PASS" if all(ok.values()) else "FAIL", ok, half)
    return out


def main(o):
    p, up = pd.read_parquet(o / "k_plan.parquet"), Q.ups(o)
    assert len(list((o / "k_tape").glob("*.json"))) == len(p), "unfinished download"
    rows = [(r.slug, r.fee, *x) for r in p.itertuples() for x in json.loads((o / "k_tape" / f"{r.Index}.json").read_text())]
    t = pd.DataFrame(rows, columns=["slug", "fee", "time", "price", "qty", "buy"])
    t["ts"] = (pd.to_datetime(t["time"], format="ISO8601", utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    t = t.sort_values("ts", kind="stable")
    T = {s: (g[["ts", "price", "qty"]].assign(b=g["buy"].astype(float)).to_numpy(float), g["fee"].iloc[0]) for s, g in t.groupby("slug")}
    Q.build_lib()
    with ProcessPoolExecutor(8) as ex:
        f = pd.concat(ex.map(work, [(x, up, *T[x.stem]) for x in files(o) if x.stem in T], chunksize=4), ignore_index=True)
    f.to_parquet(o / "k_fills.parquet")
    days = sum(S.DAYS.values())
    L = [f"{len(t):,} Kalshi trades in {len(p)} spans on {t.slug.nunique()} markets"] + [f"{n:16}{Q.line(f[f.cell == n], days)}" for n in CELLS]
    for n, (h, s, ok, half) in verdict(f).items():
        x = f[f.cell == n]
        w = lambda c: (x.contracts * (x[c] - x.price)).sum() / days
        L.append(f"{n}: {s}  Holm p {h:.3f}, halves {100 * half[0]:+.1f} / {100 * half[1]:+.1f}%, ${w('m300'):+.0f} a day at 5 min, ${w('payout'):+.0f} held, checks {ok}")
    for n in MAIN:
        for k, m in (("charges makers", f.fee > 0), ("no maker fee", f.fee == 0)):
            x = f[(f.cell == n) & m]
            if x.ev.nunique() > 5:
                L.append(f"  (descriptive) {n} {k:16}{Q.line(x, days)}")
    print("\n".join(L))
    (o / "k_report.txt").write_text("\n".join(L) + "\n")


if __name__ == "__main__":
    dict(plan=plan, fetch=fetch, run=main)[sys.argv[1]](Path(sys.argv[2]))
