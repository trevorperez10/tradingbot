"""Why do resting bids 3c under the leading venue's price make money on Polymarket US esports, and does it work anywhere else?

    arch -x86_64 .venv/bin/python research/mechanism/why.py build OUT        # per-trade panel and simulated fills, all sports (~minutes)
    arch -x86_64 .venv/bin/python research/mechanism/why.py run OUT          # both parts below, once

RULE (fixed Dec 28 2026 UTC, before any per-sport result of these trades or fills was looked at.)
Explanation being tested: Polymarket US takers trade on a local, thin venue without looking at the venue where the price is set. Their orders push the US price past
   fair value, and a maker who prices off the leading venue earns part of that push. If so it needs three things: a leader, takers who aren't informed, and few rivals.
Part 1, REAL TRADES, no fill model. Every Polymarket US trade seen from the resting order it hit. Discount = leader's mid for the team the maker bought, at the trade,
   minus the price. Kept = leader's mid 5 minutes later minus the price, in cents. DEEP = discount 3-15c with the leader's spread <= 4c and mid 15-85c. Contracts capped
   at 10 a trade, errors by match. Esports against global Polymarket, Dec 2-26. Predictions, each SUPPORTED if the difference has the stated sign with t >= 2:
   M1 local push, not news: DEEP trades keep more when the leader has not fallen 1c+ in the 10s before than when it has.
   M2 impatience: DEEP trades keep more when the taker's order swept 2+ prices than when it traded at one.
   M3 few rivals: DEEP trades keep more in matches with below-median US volume.
   M4 the venue's takers, not the sport: DEEP trades keep more on Polymarket US than on Kalshi for the same esports matches (Dec 3-15).
Part 2, TRANSFER. The frozen two-sided rule (net.py strict: 3c, 0.25s, band 1c, lean 1c, 10 a quote, 20 net, 15-85c, leader's spread <= 4c, trades at the exchange's
   time, held to Polymarket US's settlement, no fee) with KALSHI's mid as the leader, Dec 3-15, no request limit (flattering). One test per group: tennis, soccer, NBA, NHL,
   NFL, college football, men's and women's college basketball. A group PASSES with 40+ events with a fill, held return > 0 and Holm-adjusted p < 0.05 over the groups
   tested (one-sided), 30-minute value > 0 with t >= 2, both halves positive, and still > 0 with a 1s delay. Esports with Kalshi's mid is the control, not a test.
   Expected beforehand: tennis is the best candidate (US follows Kalshi there); US sports about zero (both venues move together).
Known before: pooled over these sports, mmk_sim.py's two-sided bids off Kalshi held -0.1% (4c), one-sided 3c -2.5%; bids off the US book's own price lose 2-3%.
   So a pass would be a surprise, and it would earn a forward recording, not money. The other splits are descriptive.
END RULE
"""

from __future__ import annotations

import sqlite3
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from math import erfc, sqrt
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "research" / "triangulation"), str(ROOT)]
import mmk_sim as K  # noqa: E402
import net as N  # noqa: E402
from explore import cl  # noqa: E402

M = N.M
DB = "/var/tmp/orderflow/mmk/mmk.db"
GLOBAL = [Path("/var/tmp/tri/first"), Path("/var/tmp/orderflow/esports")]
KALSHI = Path("/var/tmp/kalshi_hedged")
RULE = dict(k=0.03, lat=0.25, band=0.01, max_net=20, skew=0.01, strict=True)
HS = (5, 60, 300, 1800)
LINES: list[str] = []


def say(s=""):
    print(s, flush=True)
    LINES.append(s)


def asof(ts, x, t):
    """Last value at or before t; NaN before the first."""
    i = np.searchsorted(ts, t, side="right") - 1
    return np.where(i >= 0, x[np.maximum(i, 0)], np.nan)


def panel(tr: pd.DataFrame, g: dict[int, pd.DataFrame], long_team: int, pay: dict[int, float]) -> pd.DataFrame:
    """One row per trade from the maker's side. tr: ts, price (long book), qty, taker_side. Rows with the same time and side are one taker order."""
    if tr.empty:
        return pd.DataFrame()
    t = tr["ts"].to_numpy(float)
    sell = tr["taker_side"].eq("ORDER_SIDE_SELL").to_numpy()
    team = np.where(sell, long_team, 1 - long_team)
    px = np.where(sell, tr["price"], 1 - tr["price"]).astype(float)
    out = pd.DataFrame(dict(ts=t, team=team, px=px, qty=tr["qty"].to_numpy(float)))
    o = tr.groupby([tr["ts"], tr["taker_side"]])["price"]
    out["prices"], out["order"] = o.transform("nunique").to_numpy(), tr.groupby([tr["ts"], tr["taker_side"]])["qty"].transform("sum").to_numpy()
    cols = ["lead", "spread", "before"] + [f"m{h}" for h in HS] + ["payout"]
    for c in cols:
        out[c] = np.nan
    for j in (0, 1):
        k, q = team == j, g[j]
        if not k.any() or q.empty:
            continue
        ts, b, a = (q[c].to_numpy(float) for c in ("ts", "bid", "ask"))
        mid = (np.nan_to_num(b, nan=0.0) + np.nan_to_num(a, nan=1.0)) / 2
        out.loc[k, "lead"], out.loc[k, "spread"], out.loc[k, "before"] = asof(ts, mid, t[k]), asof(ts, a - b, t[k]), asof(ts, mid, t[k] - 10)
        for h in HS:
            out.loc[k, f"m{h}"] = np.where(t[k] + h <= ts[-1] + 5, asof(ts, mid, t[k] + h), pay[j])
        out.loc[k, "payout"] = pay[j]
    return out


def one_us(a):
    """A market of the Kalshi-anchored log: (panel, simulated fills)."""
    r, up = a
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    q = lambda s, *p: pd.read_sql_query(s, con, params=p)
    kl = q("SELECT ts, bid, ask FROM mk_k WHERE ticker = ? ORDER BY ts", r["k_long"])
    ks = q("SELECT ts, bid, ask FROM mk_k WHERE ticker = ? ORDER BY ts", r["k_short"]) if r["k_short"] else None
    us = q("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? ORDER BY ts", r["slug"])
    tr = q("SELECT COALESCE(ex_ts, ts) AS ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY 1", r["slug"])
    con.close()
    if kl.empty or us.empty:
        return None
    g = {0: K.kalshi_frame(kl), 1: K.kalshi_frame(ks) if ks is not None and len(ks) else K.kalshi_frame(kl, complement=True)}
    pay = {0: r["settlement"], 1: 1 - r["settlement"]}
    meta = dict(ev=r["us_event"], slug=r["slug"], grp=r["grp"], start_ts=r["start_ts"])
    m = M.Match(r["slug"], 0, 0 if pay[0] > 0.5 else 1, float(r["start_ts"] or 0), g, us, tr, up)
    teams, f = [N.Fast(m, 0), N.Fast(m, 1)], []
    for name, lat in (("the rule", 0.25), ("1s delay", 1.0)):
        for x in N.value(m, N.simulate(m, **(RULE | dict(lat=lat)), teams=teams)):
            f.append(dict(x, payout=pay[x["team"]], run=name, **{k: v for k, v in meta.items() if k != "start_ts"}))
    p = panel(tr, g, 0, pay)
    return p.assign(**meta), pd.DataFrame(f)


def one_global(a):
    m, game = a
    pay = {j: 0.5 if m.result == -1 else float(m.result == j) for j in (0, 1)}
    return panel(m.trades, m.g, 0 if m.side0 == 0 else 1, pay).assign(ev=m.cid, slug=m.cid, grp=game, start_ts=m.start_ts)


def build(out: Path) -> None:
    t0 = time.time()
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    L = pd.read_sql_query("SELECT l.slug, l.us_event, l.grp, l.start_ts, l.k_long, l.k_short, r.settlement FROM mk_links l JOIN mk_results r USING (slug)", con)
    c = pd.read_sql_query("SELECT ts, feed, up FROM mm_conn", con)
    up = M.up_intervals(c.assign(feed=c["feed"].replace({"kalshi": "global"})))
    n = dict(con.execute("SELECT slug, COUNT(*) FROM mm_us_trades GROUP BY slug").fetchall())
    con.close()
    L = L.assign(n=L["slug"].map(n).fillna(0)).sort_values("n", ascending=False)
    with ProcessPoolExecutor(8) as ex:
        r = [x for x in ex.map(one_us, [(d, up) for d in L.to_dict("records")], chunksize=2) if x is not None]
        pd.concat([a for a, _ in r]).to_parquet(out / "panel_kalshi_lead.parquet")
        pd.concat([b for _, b in r if len(b)]).to_parquet(out / "fills.parquet")
        print(f"{len(r)} of {len(L)} settled markets, {time.time() - t0:.0f}s", flush=True)
        ps = []
        for d in GLOBAL:
            game = pd.read_csv(d / "links.csv.gz").set_index("cid")["game"]
            ps += list(ex.map(one_global, [(m, game[m.cid]) for m in N.load(d, "all", exchange_time=True)], chunksize=4))
    pd.concat(ps).to_parquet(out / "panel_global_lead.parquet")
    kalshi_side(out)
    print(f"done, {time.time() - t0:.0f}s", flush=True)


def kalshi_side(out: Path) -> None:
    """Kalshi's own esports trades against global, for M4 (kalshi.py's matches)."""
    import kalshi as H
    ms, info, _ = H.load(KALSHI, DB, GLOBAL)
    pd.concat([panel(m.trades, m.g, 0, dict(enumerate(info["pay"][m.cid]))).assign(ev=m.cid, slug=m.cid, grp=info["game"][m.cid], start_ts=m.start_ts) for m in ms]).to_parquet(out / "panel_kalshi_esports.parquet")


def deep(p: pd.DataFrame, lo=0.03, hi=0.15) -> pd.DataFrame:
    d = p["lead"] - p["px"]
    return p[(d >= lo - 1e-9) & (d <= hi) & (p["spread"] <= 0.04 + 1e-9) & p["lead"].between(0.15, 0.85) & p["m300"].notna()].assign(n=lambda x: x["qty"].clip(upper=10))


def kept(x: pd.DataFrame, col="m300") -> dict:
    """Cents a contract kept by the maker, errors by match."""
    return cl(100 * x["n"] * (x[col] - x["px"]), x["n"], x["ev"])


def diff(x: pd.DataFrame, flag: pd.Series) -> tuple[dict, dict, float, float]:
    """kept(flag) minus kept(not flag), with the two groups' errors joined by match."""
    a, b = kept(x[flag]), kept(x[~flag])
    e = 100 * (x["m300"] - x["px"])
    infl = np.where(flag, x["n"] * (e - a["r"]) / x.loc[flag, "n"].sum(), -x["n"] * (e - b["r"]) / x.loc[~flag, "n"].sum())
    s = pd.Series(infl).groupby(x["ev"].to_numpy()).sum()
    se = sqrt((s ** 2).sum() * len(s) / (len(s) - 1))
    return a, b, a["r"] - b["r"], se


def cents(z: dict) -> str:
    return f"{z['r']:+.2f}c +/- {z['se']:.2f} (t {z['t']:+.1f})"


def pct(z: dict) -> str:
    return f"{100 * z['r']:+.2f}% +/- {100 * z['se']:.2f} (t {z['t']:+.2f})"


def roi(f: pd.DataFrame, col="payout") -> dict:
    c = f["contracts"] * f["price"]
    return cl(f["contracts"] * f[col] - c, c, f["ev"])


def part1(out: Path) -> None:
    g, ke = pd.read_parquet(out / "panel_global_lead.parquet"), pd.read_parquet(out / "panel_kalshi_esports.parquet")
    x = deep(g).reset_index(drop=True)
    say(f"PART 1. Polymarket US esports trades 3-15c under global: {len(x):,} trades on {x['ev'].nunique()} matches; maker kept after 5 min {cents(kept(x))}, 30 min {cents(kept(x, 'm1800'))}, result {cents(kept(x, 'payout'))}")
    vol = g.groupby("ev")["qty"].sum()
    flags = {"M1 leader had not just fallen / had": ~((x["before"] - x["lead"]) >= 0.01 - 1e-9), "M2 swept 2+ prices / one price": x["prices"] >= 2,
             "M3 quiet match / busy match": x["ev"].map(vol) < vol.median()}
    for name, fl in flags.items():
        a, b, d, se = diff(x, fl)
        say(f"  {name:38}{cents(a):28}{cents(b):28}difference {d:+.2f}c +/- {se:.2f} (t {d / se:+.1f}): {'SUPPORTED' if d > 0 and d / se >= 2 else 'not supported'}   share {x.loc[fl, 'n'].sum() / x['n'].sum():.0%}")
    y = pd.concat([x[x["ev"].isin(set(ke["ev"]))].assign(us=True), deep(ke).assign(us=False)]).reset_index(drop=True)
    a, b, d, se = diff(y, y["us"])
    say(f"  {'M4 Polymarket US / Kalshi, same matches':38}{cents(a):28}{cents(b):28}difference {d:+.2f}c +/- {se:.2f} (t {d / se:+.1f}): {'SUPPORTED' if d > 0 and d / se >= 2 else 'not supported'}")


def part2(out: Path) -> None:
    f, p = pd.read_parquet(out / "fills.parquet"), pd.read_parquet(out / "panel_kalshi_lead.parquet")
    say("\nPART 2. The frozen two-sided rule priced off Kalshi, Dec 3-15, by sport")
    rows = []
    for grp, x in f.groupby("grp"):
        r, s = x[x["run"] == "the rule"], x[x["run"] == "1s delay"]
        h, m = roi(r), roi(r, "m1800")
        st = r.groupby("ev")["start_ts"].first().sort_values(kind="stable")
        half = [roi(r[r["ev"].isin(z.index)])["r"] for z in (st.iloc[:len(st) // 2], st.iloc[len(st) // 2:])]
        rows.append(dict(grp=grp, n=len(st), h=h, m=m, half=half, slow=roi(s)["r"] if len(s) else np.nan, p=0.5 * erfc(h["t"] / sqrt(2)), usd=(r["contracts"] * (r["payout"] - r["price"])).sum() / 12.2))
    test = sorted((r for r in rows if r["grp"] != "esports" and r["n"] >= 40), key=lambda r: r["p"])
    run = 0.0
    for i, r in enumerate(test):
        run = max(run, min(1.0, r["p"] * (len(test) - i)))
        r["holm"] = run
    for r in sorted(rows, key=lambda r: -r["h"]["t"]):
        ok = r.get("holm", 1) < 0.05 and r["h"]["r"] > 0 and r["m"]["r"] > 0 and r["m"]["t"] >= 2 and min(r["half"]) > 0 and r["slow"] > 0
        say(f"  {r['grp']:8}{r['n']:5} events  held {pct(r['h']):32}30 min {pct(r['m']):32}halves {100 * r['half'][0]:+.1f} / {100 * r['half'][1]:+.1f}%  1s {100 * r['slow']:+.1f}%  ${r['usd']:+.0f}/day  "
            + ("control" if r["grp"] == "esports" else "too few events" if "holm" not in r else f"Holm p {r['holm']:.2f}  {'PASS' if ok else 'FAIL'}"))
    say("\nReal trades 3-15c under Kalshi, by sport (descriptive): what the maker kept, and how much there is")
    for grp, x in deep(p).groupby("grp"):
        tot = p.loc[p["grp"] == grp, "qty"].sum()
        say(f"  {grp:8}{x['ev'].nunique():5} events  5 min {cents(kept(x)):28}30 min {cents(kept(x, 'm1800')):28}result {cents(kept(x, 'payout')):28}{x['qty'].sum() / 12.2:10,.0f} contracts a day, {x['qty'].sum() / tot:.1%} of volume")


if __name__ == "__main__":
    o = Path(sys.argv[2])
    o.mkdir(parents=True, exist_ok=True)
    if sys.argv[1] == "build":
        build(o)
    else:
        part1(o)
        part2(o)
        (o / "report.txt").write_text("\n".join(LINES) + "\n")
