"""What build.py and stress.py left open: harsh fills together with the request limit, long outages, and who moves first by the venues' own clocks.

    arch -x86_64 .venv/bin/python research/hedge_audit/extra.py limits|outages AUDIT_DIR TEST_DIR FIRST_DIR
    arch -x86_64 .venv/bin/python research/hedge_audit/extra.py fetch HOST AUDIT_DIR          # 100 random matches with exchange times (read-only)
    arch -x86_64 .venv/bin/python research/hedge_audit/extra.py clocks AUDIT_DIR
    arch -x86_64 .venv/bin/python research/hedge_audit/extra.py volume AUDIT_DIR TEST_DIR FIRST_DIR   # global's trading before each fill

Harsher fills in budget.py's simulator are made by moving the trades, not the code: 0.5c worse = only trades beyond our price (F3), 1.5c worse =
only trades 2c+ past it (F4). stress.py's identical "F3" and "premium 0.5c smaller" rows show that this is the same thing."""

from __future__ import annotations

import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build as B  # noqa: E402
import sim as A  # noqa: E402
from report import c_, cl  # noqa: E402

import budget  # noqa: E402

N, S = A.N, budget.S
BAND = dict(band=.01)
LIMITS = {"15 a second": (0, {}), "15 a second, F3": (.005, {}), "15 a second, F4": (.015, {}), "15 a second, F3, 1s": (.005, dict(lat=1.0)), "15 a second, F4, 1s": (.015, dict(lat=1.0)),
          "5 a second, F3": (.005, dict(rate=5)), "2 a second, F3": (.005, dict(rate=2))}


def worse(m, s):
    t = m.trades
    return N.M.Match(m.cid, m.side0, m.result, m.start_ts, m.g, m.us, t.assign(price=t["price"] + np.where(t["taker_side"].eq("ORDER_SIDE_SELL"), s, -s)), m.up)


def limited(a):
    ms, name, part = a
    s, kw = LIMITS[name]
    f, sent = budget.simulate_day([worse(m, s) for m in ms], **(BAND | kw))
    return [dict(r, run=name, part=part) for r in f], name, sent


def outage(a):
    m, part = a
    teams, out = [N.Fast(m, 0), N.Fast(m, 1)], []
    g = np.arange(m.us["ts"].iloc[0], m.us["ts"].iloc[-1], 1.0)
    if len(g) < 200:
        return out
    x = m.g[0]
    mid = np.interp(g, x["ts"], ((x["bid"] + x["ask"]) / 2).ffill().bfill())
    worst = g[int(np.abs(mid[60:] - mid[:-60]).argmax())] - 1
    for mins in (10, 30):
        for name, t0 in (("worst", worst), ("random", g[np.random.default_rng(int(m.cid[2:10], 16)).integers(len(g))])):
            f = N.value(m, A.simulate(m, teams=teams, freeze=[(t0, t0 + 60 * mins, "api")]))
            out += [dict(r, run=f"{mins} min {name} moment, no cancel lands", part=part) for r in f]
    return out


def show(d):
    for name, x in d.groupby("run", sort=False):
        pnl = x["contracts"] * (x["payout"] - x["price"])
        S.say(f"  {name:42}{S.pct(S.q(x, 'payout')):34}30 min {S.pct(S.q(x, 'm1800')):34}test {S.pct(S.q(x[x['part'] == 'test'], 'payout')):34}first {S.pct(S.q(x[x['part'] == 'first'], 'payout')):34}{x['contracts'].sum():8,.0f} contracts ${pnl.sum():+.0f}, worst match ${pnl.groupby(x['cid']).sum().min():+.0f}")


def fetch(host, out):
    c = pd.read_parquet(out / "match.parquet")["cid"].sample(100, random_state=0)
    ids = ",".join(f"'{x}'" for x in c)
    for name, q in (("clock_g", f"SELECT cid, ts, ex_ts, bid, ask FROM mm_g WHERE j=0 AND cid IN ({ids})"),
                    ("clock_us", f"SELECT l.cid, u.ts, u.ex_ts, json_extract(u.bids,'\\$[0][0]') bid, json_extract(u.asks,'\\$[0][0]') ask, l.side0 FROM mm_links l JOIN mm_us u USING(slug) WHERE l.cid IN ({ids})")):
        with (out / f"{name}.csv.gz").open("wb") as f:
            subprocess.run(["ssh", host, f'cd /var/lib/tradingbot && nice -n 19 sqlite3 -readonly -csv -header mm.db "{q}" | nice -n 19 gzip -1'], stdout=f, check=True)


def clocks(out):
    g, u = pd.read_csv(out / "clock_g.csv.gz"), pd.read_csv(out / "clock_us.csv.gz")
    for k, x in (("global", g), ("US", u)):
        d = x["ts"] - x["ex_ts"]
        S.say(f"  {k}: {len(x):,} updates; late by more than 0.25s {np.mean(d > .25):.1%}, 1s {np.mean(d > 1):.1%}, 5s {np.mean(d > 5):.1%}; median {d.median() * 1000:.0f} ms")
    for clock in ("ts", "ex_ts"):
        rows, jumps = [], []
        for cid, a in g.dropna(subset=[clock]).groupby("cid"):
            b = u[(u["cid"] == cid)].dropna(subset=[clock]).sort_values(clock, kind="stable")
            a = a.sort_values(clock, kind="stable")
            if len(b) < 50 or len(a) < 50:
                continue
            t = np.arange(b["ts"].iloc[0], b["ts"].iloc[-1], 1.0)
            gb, ga = (B.asof(t, a[clock].to_numpy(), a[c].to_numpy(float)) for c in ("bid", "ask"))
            ub, ua = (B.asof(t, b[clock].to_numpy(), b[c].to_numpy(float)) for c in ("bid", "ask"))
            G = np.where((ga - gb <= .0401) & (ga + gb > .1) & (ga + gb < 1.9), (ga + gb) / 2, np.nan)
            U = np.where(ua - ub <= .0601, (ua + ub) / 2, np.nan)
            U = U if b["side0"].iloc[0] == 0 else 1 - U
            dG, dU = np.diff(G), np.diff(U)
            r = dict(vg=np.nansum(dG ** 2), vu=np.nansum(dU ** 2), n=min((~np.isnan(dG)).sum(), (~np.isnan(dU)).sum()))
            for k in range(-5, 6):
                r[k] = np.nansum(dG[:len(dG) - k] * dU[k:]) if k >= 0 else np.nansum(dG[-k:] * dU[:k])
            rows.append(r)
            for name, p, o in (("US", U, G), ("global", G, U)):
                last = -1e9
                for z in np.flatnonzero((np.abs(p[5:] - p[:-5]) >= .0199) & (np.abs(o[5:] - o[:-5]) < .005)) + 5:
                    if z - last >= 60 and z + 60 < len(t):
                        last, s = z, np.sign(p[z] - p[z - 5])
                        jumps.append(dict(cid=cid, first=name, **{f"o{h}": s * (o[z + h] - o[z]) for h in (5, 60)}))
        r, j = pd.DataFrame(rows), pd.DataFrame(jumps)
        S.say(f"  by {'our clock' if clock == 'ts' else 'the exchanges own clocks'}, {len(r)} matches: correlation of 1s changes " + ", ".join(f"{k:+d}s {r[k].sum() / np.sqrt(r['vg'].sum() * r['vu'].sum()):+.3f}" for k in range(-5, 6)))
        for name, x in j.groupby("first"):
            S.say(f"    {name} jumps 2c+ first {len(x):,} times; the other follows 5s {c_(cl(x['o5'], np.ones(len(x)), x['cid']))}, 60s {c_(cl(x['o60'], np.ones(len(x)), x['cid']))}")


def volume(out, dirs):
    """Global's book depth was never logged, only its best prices, so its traded contracts in the 5 minutes before a fill stand in for it."""
    f = pd.read_parquet(out / "fills.parquet")
    t = pd.concat([pd.read_csv(Path(d) / "gtr.csv.gz", usecols=["cid", "ts", "size"]) for d in dirs if (Path(d) / "gtr.csv.gz").exists()])
    t = {k: x.sort_values("ts") for k, x in t[t["cid"].isin(set(f["cid"]))].dropna().groupby("cid")}
    rows = []
    for cid, x in f.groupby("cid"):
        if cid in t:
            ts, cs = t[cid]["ts"].to_numpy(float), np.r_[0, t[cid]["size"].to_numpy(float).cumsum()]
            rows.append(x.assign(g5=cs[np.searchsorted(ts, x["ts"])] - cs[np.searchsorted(ts, x["ts"] - 300)]))
    f = pd.concat(rows)
    S.say(f"  {f['cid'].nunique()} matches with global's trades logged; median contracts traded on global in the 5 min before a fill {f['g5'].median():,.0f}")
    for k, x in f.groupby(pd.cut(f["g5"], [-1, 500, 5000, 20000, 1e12], labels=["< 500", "500-5,000", "5,000-20,000", "20,000+"]), observed=True):
        w = x["contracts"]
        S.say(f"    {k:14}{w.sum() / f['contracts'].sum():4.0%} of contracts  60s move {c_(cl(w * x['d60'], w, x['cid']))}  held {S.pct(cl(w * (x['payout'] - x['price']), w * x['price'], x['cid']))}")


def main():
    what = sys.argv[1]
    if what == "fetch":
        return fetch(sys.argv[2], Path(sys.argv[3]))
    out = Path(sys.argv[2])
    if what == "clocks":
        clocks(out)
    elif what == "volume":
        volume(out, sys.argv[3:])
    else:
        ms = [(m, p) for d, p, w in ((sys.argv[3], "test", "test"), (sys.argv[4], "first", "all")) for m in N.load(Path(d), w, exchange_time=True)]
        with ProcessPoolExecutor(5) as ex:
            if what == "limits":
                by = {}
                for m, p in ms:
                    by.setdefault((p, int((m.start_ts - 6 * 3600) // 86400)), []).append(m)
                jobs = sorted(((v, n, p) for (p, _), v in by.items() for n in LIMITS), key=lambda j: -sum(len(m.g[0]) for m in j[0]))
                r = list(ex.map(limited, jobs))
                show(pd.DataFrame([x for a, _, _ in r for x in a]).assign(o=lambda d: d["run"].map(list(LIMITS).index)).sort_values("o", kind="stable"))
            else:
                show(pd.DataFrame([x for a in ex.map(outage, ms, chunksize=2) for x in a]))
    (out / f"report_{what}.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    main()
