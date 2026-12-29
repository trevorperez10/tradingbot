"""Hedged quoting on Kalshi esports: the frozen two-sided rule with Kalshi's books and trades instead of Polymarket US's.

    python research/triangulation/kalshi.py fetch OUT MMK_DB                                   # Kalshi's public trades and results
    arch -x86_64 .venv/bin/python research/triangulation/kalshi.py check OUT MMK_DB DIR DIR    # counts only, no fills
    arch -x86_64 .venv/bin/python research/triangulation/kalshi.py run OUT MMK_DB DIR DIR      # the test, once

DIR DIR = the global price logs of Dec 2-6 (/var/tmp/tri/first) and from Dec 7 (/var/tmp/orderflow/esports).

RULE (fixed Dec 28 2026 UTC, before any two-sided or global-anchored quote was simulated on these Kalshi books.)
Matches: every CS2 / Dota 2 / LoL / Valorant match in both logs with books for both teams' Kalshi markets, listed start Dec 3 08:10 - Dec 15 09:00
   2026 UTC, settled by Kalshi. Quotes and fills from 2 hours before the listed start until 6 hours after it.
Strategy: hedged quoting unchanged (budget.py): a YES bid of 10 contracts on each team's own Kalshi market at floor_cent(global mid - 3c - lean), lean 1c x
   net held / 20, left alone while within 1c of the target, at most 20 net a match, global mid 15-85c with a spread <= 4c, both feeds up, post-only
   against Kalshi's best ask, landing 0.25s after sending, held to Kalshi's result. One budget for all matches: 8 requests a second, burst 8.
   No maker fee (Kalshi lists these series as fee_type quadratic).
Fills: strict (net.py), on Kalshi's public trades at Kalshi's own times. A taker selling YES at our price fills us after the size shown there; past our price, up to the
   trade's size. Only the best level was logged (about once a second), so a bid under it counts as last in line: only trades past its price fill it.
PASS needs all of: held return > 0 with t >= 2.5 (errors by match); value at global's price 30 minutes later > 0 with t >= 2; both halves of the matches
   positive (held); $10+ a day; 150+ matches with a fill; and held return still > 0 with a 1s delay and with only trades past our price.
   Anything else is a FAIL. One run. The other lines are descriptive.
Known before: one-sided bids on Kalshi esports lost 1-6% on 90 days of trades and 8-13% live; the same two-sided rule made +2 to +3% on Polymarket US on these
   dates, so the matches and global's prices aren't new, only Kalshi's books and trades are.
A PASS earns better recording (faster books, more levels) and a forward test, not real money.
END RULE
"""

from __future__ import annotations

import json
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "orderflow")]
import budget as B  # noqa: E402
import net as N  # noqa: E402
import study as S  # noqa: E402

M = N.M
A, Z = 1796285400.0, 1797325200.0                                    # Dec 3 08:10, Dec 15 09:00 2026 UTC
BEFORE, AFTER = 7200.0, 6 * 3600.0
BASE = dict(k=0.03, lat=0.25, rate=8, band=0.01)
RUNS = {"the rule": {}, "1s delay": dict(lat=1.0), "only trades past our price": dict(through=True), "depth 2c": dict(k=0.02), "depth 4c": dict(k=0.04)}


def links(db: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    x = pd.read_sql_query("SELECT slug, start_ts, k_long, k_short FROM mk_links WHERE grp = 'esports' AND k_short IS NOT NULL ORDER BY start_ts, slug", con)
    return x[(x["start_ts"] >= A) & (x["start_ts"] <= Z)].reset_index(drop=True)


def fetch(out: Path, db: str) -> None:
    import fetch_kalshi as K
    d = out / "tape"
    d.mkdir(parents=True, exist_ok=True)
    jobs, fail = [(t, r.start_ts) for r in links(db).itertuples() for t in (r.k_long, r.k_short)], []
    old = Path("/var/tmp/orderflow/tape")                             # same function, same window

    def one(job):
        t, start = job
        p = d / f"{t}.parquet"
        try:
            if not p.exists():
                (pd.read_parquet(old / p.name) if (old / p.name).exists() else K.tape(t, start - BEFORE, start + AFTER)).to_parquet(p)
        except Exception as ex:  # noqa: BLE001
            fail.append([t, str(ex)])

    with ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(one, jobs), 1):
            if i % 100 == 0:
                print(i, "of", len(jobs), "failed", len(fail), "429s", K.N_429, flush=True)
    res, ts = {}, [t for t, _ in jobs]
    for i in range(0, len(ts), 50):
        for m in K.get("/markets", dict(tickers=",".join(ts[i:i + 50]), limit=100))["markets"]:
            res[m["ticker"]] = [m.get("status"), m.get("result"), m.get("settlement_value_dollars")]
    (out / "results.json").write_text(json.dumps(res))
    (out / "failures.json").write_text(json.dumps(fail))
    print("DONE", len(jobs), "markets, failed", len(fail), "results", len(res), flush=True)


def payout(r: list | None) -> float | None:
    """Dollars a YES contract paid, or None while open."""
    if not r or r[1] in (None, ""):
        return None
    return {"yes": 1.0, "no": 0.0}.get(r[1], float(r[2]) if r[2] not in (None, "") else None)


class KTeam(M.Team):
    """Team j's own Kalshi market (best level only) behind mm_sim.Team's interface."""
    past_only = False

    def __init__(self, m, j):
        self.j, self.long = j, j == 0                                 # trades below are written as if team 0 were the long side
        g, b = m.g[j], m.us[j]
        self.g_ts, self.g_bid, self.g_ask = g["ts"].tolist(), g["bid"].tolist(), g["ask"].tolist()
        self.b_ts, self.b = b["ts"].tolist(), list(zip(b["bid"], b["bid_size"], b["ask"]))

    def book(self, t):
        i = M.bisect.bisect_right(self.b_ts, t) - 1
        if i < 0:
            return None, [], None
        bid, size, ask = self.b[i]
        lv = [(1.0, 0.0)] if self.past_only else [] if bid != bid else [(bid, size)]      # a level at $1 above ours: size unknown, only trades past us fill
        return "MARKET_STATE_OPEN", lv, None if ask != ask else ask


def tapes(a: pd.DataFrame, b: pd.DataFrame) -> pd.DataFrame:
    """Sales of YES in each team's market, as mm_sim trades on one long book (team 0 long)."""
    a, b = a[a["sign"] < 0], b[b["sign"] < 0]
    return pd.concat([pd.DataFrame(dict(ts=a["ts"], price=a["price"], qty=a["qty"], taker_side="ORDER_SIDE_SELL")),
                      pd.DataFrame(dict(ts=b["ts"], price=(1 - b["price"]).round(4), qty=b["qty"], taker_side="ORDER_SIDE_BUY"))]).sort_values("ts", kind="stable")


def load(out: Path, db: str, dirs: list[Path]) -> tuple[list, dict, dict]:
    res = json.loads((out / "results.json").read_text())
    assert json.loads((out / "failures.json").read_text()) == [], "unfinished download"
    G = pd.concat([pd.read_csv(d / "links.csv.gz").assign(d=str(d)) for d in dirs]).dropna(subset=["slug", "side0"]).drop_duplicates("slug")
    L = links(db).merge(G.drop(columns="start_ts"), on="slug")
    n = {"Kalshi links in the window": len(links(db)), "also in the global log": len(L)}
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn = pd.concat([pd.read_csv(d / "conn.csv.gz") for d in dirs])
    conn = conn[conn["feed"] == "global"].astype({"ts": float})[["ts", "feed", "up"]].drop_duplicates()
    k = pd.read_sql_query("SELECT ts, 'us' AS feed, up FROM mm_conn WHERE feed = 'kalshi'", con)      # up_intervals calls the second feed "us"
    up = M.up_intervals(pd.concat([conn, k]))
    g = {}
    for d, x in L.groupby("d"):
        keep = set(x["cid"])
        g |= dict(list(pd.concat(c[c["cid"].isin(keep)] for c in pd.read_csv(Path(d) / "g.csv.gz", chunksize=2_000_000)).sort_values("ts", kind="stable").groupby("cid")))
    ms, pay, game, agree = [], {}, {}, []
    for r in L.itertuples():
        t = [r.k_long, r.k_short] if int(r.side0) == 0 else [r.k_short, r.k_long]
        p = [payout(res.get(x)) for x in t]
        a, z = r.start_ts - BEFORE, r.start_ts + AFTER
        books = [pd.read_sql_query("SELECT ts, bid, bid_size, ask FROM mk_k WHERE ticker = ? AND ts <= ? ORDER BY ts", con, params=(x, z)) for x in t]
        if r.cid not in g or None in p or min(map(len, books)) < 20:
            continue
        q = g[r.cid]
        gj = {j: q[(q["j"] == j) & (q["ts"] >= a) & (q["ts"] <= z)].reset_index(drop=True) for j in (0, 1)}
        if min(len(x) for x in gj.values()) < 20:
            continue
        clean = sorted(p) == [0.0, 1.0]
        if clean and r.result in (0, 1):
            agree.append(p[int(r.result)] == 1.0)
        pay[r.cid], game[r.cid] = p, r.game
        ms.append(M.Match(r.cid, 0, p.index(1.0) if clean else -1, float(r.start_ts), gj, books, tapes(*(pd.read_parquet(out / "tape" / f"{x}.parquet") for x in t)), up))
    n |= {"with books, prices and a result": len(ms), "voided on Kalshi": sum(m.result == -1 for m in ms), "winners compared with the log's": len(agree), "of them equal": int(sum(agree))}
    return ms, dict(pay=pay, game=game), n


def work(a):
    ms, name = a
    kw = dict(BASE | RUNS[name])
    KTeam.past_only, N.Fast, usual = kw.pop("through", False), KTeam, N.Fast      # budget.simulate_day builds its teams from N.Fast
    try:
        f, sent = B.simulate_day(ms, **kw)
    finally:
        N.Fast = usual
    return [dict(r, run=name) for r in f], name, sent


def verdict(d: pd.DataFrame, days: float) -> dict[str, bool]:
    f = d[d["run"] == "the rule"]
    h, m = S.q(f, "payout"), S.q(f, "m1800")
    st = f.groupby("cid")["start_ts"].first().sort_values(kind="stable")
    half = [S.q(f[f["cid"].isin(z.index)], "payout")["r"] for z in (st.iloc[:len(st) // 2], st.iloc[len(st) // 2:])]
    day = (f["contracts"] * (f["payout"] - f["price"])).sum() / days
    out = {f"held {S.pct(h)}": h["r"] > 0 and h["t"] >= 2.5, f"30 min {S.pct(m)}": m["r"] > 0 and m["t"] >= 2, f"halves {100 * half[0]:+.1f}% / {100 * half[1]:+.1f}%": min(half) > 0,
           f"${day:+.1f} a day": day >= 10, f"{len(st)} matches with a fill": len(st) >= 150}
    for s in ("1s delay", "only trades past our price"):
        z = S.q(d[d["run"] == s], "payout")
        out[f"{s}: held {S.pct(z)}"] = z["r"] > 0
    return out


def run(out: Path, db: str, dirs: list[Path]) -> None:
    ms, info, n = load(out, db, dirs)
    S.say("Kalshi esports, two-sided bids 3c under global. " + "; ".join(f"{k} {v}" for k, v in n.items()))
    by = {}
    for m in ms:
        by.setdefault(int((m.start_ts - 6 * 3600) // 86400), []).append(m)
    jobs = sorted(((v, r) for v in by.values() for r in RUNS), key=lambda j: -sum(len(m.g[0]) for m in j[0]))
    with ProcessPoolExecutor(8) as ex:
        r = list(ex.map(work, jobs))
    d = pd.DataFrame([x for a, _, _ in r for x in a])
    d["payout"] = [info["pay"][c][t] for c, t in zip(d["cid"], d["team"])]                     # Kalshi's own value, voids included
    d["game"] = d["cid"].map(info["game"])
    d.to_parquet(out / "fills.parquet")
    days = (Z - A) / 86400
    line = lambda name, f: S.say(f"  {name:32}held {S.pct(S.q(f, 'payout')):32}5 min {S.pct(S.q(f, 'm300')):32}30 min {S.pct(S.q(f, 'm1800')):32}{f['cid'].nunique():4} matches {f['contracts'].sum():9,.0f} contracts")
    for name in RUNS:
        f = d[d["run"] == name]
        line(name, f)
        S.say(f"{'':34}{sum(s for _, k, s in r if k == name):,} requests, {B.daily(f)}")
    f = d[d["run"] == "the rule"]
    S.say("\nThe rule, split (descriptive)")
    for name, x in [("before the listed start", f[f["ts"] < f["start_ts"]]), ("after it", f[f["ts"] >= f["start_ts"]])] + [(str(g), x) for g, x in f.groupby("game")]:
        if x["cid"].nunique() > 5:
            line(name, x)
    S.say("  pairs: " + str(S.pairs(f)))
    v = verdict(d, days)
    S.say("\n" + ("PASS" if all(v.values()) else "FAIL"))
    for k, ok in v.items():
        S.say(f"   {k}: {'yes' if ok else 'NO'}")
    (out / "report.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    o = Path(sys.argv[2])
    if sys.argv[1] == "fetch":
        fetch(o, sys.argv[3])
    elif sys.argv[1] == "check":
        print(load(o, sys.argv[3], [Path(x) for x in sys.argv[4:]])[2])
    else:
        run(o, sys.argv[3], [Path(x) for x in sys.argv[4:]])
