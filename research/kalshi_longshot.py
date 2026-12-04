"""Kalshi favourite-longshot study: does selling cheap YES (buying NO) or buying heavy favourites pay after costs?

    .venv/bin/python research/kalshi_longshot_fetch.py sample  /var/tmp/kalshi_longshot   # listings + sample
    .venv/bin/python research/kalshi_longshot.py check         /var/tmp/kalshi_longshot   # C1, listings only
    .venv/bin/python research/kalshi_longshot_fetch.py candles /var/tmp/kalshi_longshot
    .venv/bin/python research/kalshi_longshot.py run           /var/tmp/kalshi_longshot   # -> report.txt

RULE (fixed Nov 30 2026 before any price was fetched; the docstring hash is printed in the report).

Data. Window = markets closing 2026-08-01 .. 2026-11-30 00:00 UTC. Combo (KXMVE*) markets are excluded. Category = the
series' `category` from `/series`; categories with fewer than 20 series of non-zero lifetime volume
(`/series?include_volume=true`) are merged into "Other". Only markets that settled `yes` or `no` are scored (voids /
scalar are counted, then dropped).
(Amended before any price fetch: neither `/historical/markets` nor `/events` honours min/max_close_ts, and market
listings of ladder series run to hundreds of 2 MB pages, so the sample is drawn series-first by events.)

Sample (fixed, seed 20261130). Within each category, series with non-zero lifetime volume are taken in random order.
For each series, all its events (`/events?series_ticker`, any status, all history: a status=settled list would drop
events with any market still open, e.g. deadline ladders where the thing hasn't happened yet) are shuffled and taken in
that order: each candidate's markets are fetched (`/markets?event_ticker` and `/historical/markets?event_ticker`)
and it is accepted if it is eligible: >= 1 settled non-combo market closing in the window, total volume of those >= 1
contract. Candidates whose ticker carries a date code (-YYMMMDD) before 2026-05-01 are skipped unfetched (they
can't close in the window), and they don't count as tries. Up to 15 accepted events per series (at most 60
candidates tried per series), until the category has 300
events or runs out of series. This is a uniform draw over a series' eligible events. Within an accepted event at most
10 of its window markets are drawn uniformly at random. Every sampled market's candles are fetched; failures.json
must be empty before analysis. A market with no candles at all simply has no quote.

Anchor A (time a decision is measured back from):
- "Deadline" markets (Type E): `early_close_condition` contains "early if the event occurs" (they close as soon as the
  thing happens). Their close time depends on the outcome, so A = `expected_expiration_time` (the scheduled deadline),
  and a decision at t counts only if the market was still open (close > t). E markets without an expected expiration
  time are dropped (counted).
- Every other market: A = close time.
- Check C1 (on every fetched candidate event's markets, before candles): among Type E markets, the share with |expected_expiration - close| < 5 min
  must not differ between YES and NO results by more than 10 points (i.e. the expected time is not rewritten on an
  early close). If it fails, Type E uses `latest_expiration_time` instead, and C1 is reported for that too.

Decision times t = A - h, h in {24h, 6h, 1h} (primary) and {168h, 72h} (deadline slice and calibration only).
Quote at t = the latest hourly candle ending at or before t: its closing best YES bid and ask (Kalshi writes no
candle for an hour in which nothing changed; checked before any analysis: every gap's next open equals the prior
close). Candles are fetched from A - 21d. Needs open < t < close and a candle at or before t.

Trades (1 contract each, per market and decision time, held to settlement):
- R1  NO  when YES ask <= 0.05          (bought at 1 - YES bid; needs a YES bid >= 0.01)
- R2  NO  when 0.05 < YES ask <= 0.15
- R3  NO  when 0.15 < YES ask <= 0.30
- R4  YES when 0.85 <= YES ask <= 0.97  (bought at the YES ask)
Taker fee 0.07 x fee_multiplier (series) x P x (1 - P) per contract at the price paid, rounded up to $0.0001.
P&L = payout - price - fee. Return = sum(P&L) / sum(price + fee), pooled over dollars, never one vote per market.
Standard error clustered by EVENT (ratio linearisation: residual_e = P&L_e - ROI x cost_e).

Split. Event time = the latest A among the event's sampled markets. Train = events before the 60th percentile of event
times in the sample, test = the rest; test halves split at the test median.

Candidates: R1-R4 x {24h, 6h, 1h} x {pooled, each category}, plus the deadline slice R1-R4 x {168h, 72h, 24h, 6h,
1h} on Type E markets pooled. A candidate needs >= 30 train events with a trade and train t >= 3. It survives only with
test t >= 2 and a positive return in both test halves. PASS = at least one survivor; otherwise NOT SUPPORTED.

Also reported (descriptive, no verdict): calibration by mid bucket (mid = (bid + ask) / 2, both quoted, spread <= 0.10;
buckets 0-2-5-10-20-30-50-70-80-90-95-98-100c): mean mid vs realised YES rate with clustered SE, by decision time and
category, and for the deadline slice at 168h / 72h / 24h / 6h / 1h (does YES decay faster than the hit rate?).
Capacity: contracts traded on the market in the 6h after t (candle volume), median per trade and total per day.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

DOC_HASH = hashlib.sha256(__doc__.encode()).hexdigest()[:8]
SEED = 20261130
N_EVENTS, PER_SERIES, PER_EVENT, MIN_SERIES, MAX_TRIES = 300, 15, 10, 20, 60
E_TEXT = "early if the event occurs"
H_PRIMARY = (24, 6, 1)
H_ALL = (168, 72, 24, 6, 1)
RULES = {"R1 NO ask<=5c": ("no", 0.0, 0.05), "R2 NO ask 5-15c": ("no", 0.05, 0.15),
         "R3 NO ask 15-30c": ("no", 0.15, 0.30), "R4 YES ask 85-97c": ("yes", 0.85, 0.97)}
BUCKETS = [0, .02, .05, .10, .20, .30, .50, .70, .80, .90, .95, .98, 1.0001]


def categories(se: pd.DataFrame) -> pd.Series:
    """series -> study category (categories with < MIN_SERIES active series merged into Other)."""
    act = se[se.series_volume > 0]
    n = act.category.value_counts()
    small = set(n[n < MIN_SERIES].index)
    return se.set_index("series").category.map(lambda c: "Other" if c in small else c)


def load_frame(out: Path) -> pd.DataFrame:
    """Every window market of every candidate event fetched by the sampler."""
    fr = pd.concat([pd.read_parquet(p) for p in sorted((out / "markets2").glob("*.parquet"))], ignore_index=True)
    se = pd.read_parquet(out / "series.parquet")
    fr = fr.merge(se[["series", "fee_multiplier"]], on="series", how="left")
    fr["cat"] = fr.series.map(categories(se)).fillna("Other")
    fr["fee_multiplier"] = fr["fee_multiplier"].fillna(1.0)
    fr["type_e"] = fr["early_close_condition"].fillna("").str.contains(E_TEXT)
    return fr


FLOOR_DATE = pd.Timestamp("2026-05-01").date()
HIST_DATE = pd.Timestamp("2026-09-28").date()


def ticker_date(event: str):
    import re
    from datetime import datetime
    m = re.search(r"-(\d{2}[A-Z]{3}\d{2})", event)
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1), "%y%b%d").date()
    except ValueError:
        return None


def with_anchor(df: pd.DataFrame, out: Path) -> pd.DataFrame:
    col = json.loads((out / "c1.json").read_text())["anchor_col"]
    df = df.copy()
    df["anchor_ts"] = np.where(df.type_e, df[col], df.close_ts)
    return df


def c1(fr: pd.DataFrame, col: str) -> dict:
    e = fr[fr.type_e & fr.result.isin(["yes", "no"]) & fr[col].notna()]
    same = (e[col] - e.close_ts).abs() < 300
    r = {res: float(same[e.result == res].mean()) for res in ("yes", "no")}
    r["n_yes"], r["n_no"] = int((e.result == "yes").sum()), int((e.result == "no").sum())
    r["pass"] = bool(abs(r["yes"] - r["no"]) <= 0.10)
    return r


def check(out: Path) -> None:
    fr = load_frame(out)
    res = {"expected": c1(fr, "expected_expiration_ts")}
    col = "expected_expiration_ts"
    if not res["expected"]["pass"]:
        res["latest"] = c1(fr, "latest_expiration_ts")
        col = "latest_expiration_ts"
    res["anchor_col"] = col
    (out / "c1.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))


def sample_events(out: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from kalshi_longshot_fetch import event_markets, list_events, series_table
    se = series_table(out)
    cat_of = categories(se)
    act = se[se.series_volume > 0].copy()
    act["cat"] = act.series.map(cat_of)
    cats = sorted(act.cat.unique())
    log = []

    def one(i_cat):
        i, cat = i_cat
        rng = np.random.default_rng([SEED, i])
        ser = act[act.cat == cat].series.sort_values().to_numpy()
        ser = ser[rng.permutation(len(ser))]
        picked, visited, n_ev = [], 0, 0
        for s in ser:
            evs = np.array(sorted(list_events(s, out)))
            visited += 1
            if len(evs) == 0:
                continue
            evs = evs[rng.permutation(len(evs))]
            acc, tried = 0, 0
            for e in evs:
                if tried >= MAX_TRIES or acc >= PER_SERIES or n_ev >= N_EVENTS:
                    break
                d = ticker_date(e)
                if d is not None and d < FLOOR_DATE:
                    continue
                tried += 1
                m = event_markets(e, out, hist_first=d is not None and d < HIST_DATE)
                if m.empty or m.volume.sum() < 1:
                    continue
                g = m.sort_values("ticker")
                idx = np.sort(rng.permutation(len(g))[:PER_EVENT])
                picked.append(g.iloc[idx].assign(cat=cat))
                acc += 1
                n_ev += 1
            log.append({"cat": cat, "series": s, "events": len(evs), "tried": tried, "accepted": acc})
            if len(log) % 25 == 0:
                import kalshi_longshot_fetch as kf
                print(f"    {len(log)} series visited, 429s so far {kf.N429[0]}", flush=True)
            if n_ev >= N_EVENTS:
                break
        print(f"  {cat}: {n_ev} events from {visited} of {len(ser)} series", flush=True)
        return pd.concat(picked, ignore_index=True) if picked else pd.DataFrame()

    with ThreadPoolExecutor(16) as ex:
        parts = list(ex.map(one, enumerate(cats)))
    pd.DataFrame(log).to_csv(out / "sample_log.csv", index=False)
    sm = pd.concat(parts, ignore_index=True)
    sm = sm.merge(se[["series", "fee_multiplier"]], on="series", how="left")
    sm["fee_multiplier"] = sm["fee_multiplier"].fillna(1.0)
    sm["type_e"] = sm["early_close_condition"].fillna("").str.contains(E_TEXT)
    sm.to_parquet(out / "sample.parquet", index=False)
    print(f"sampled {sm.event_ticker.nunique()} events, {len(sm)} markets; by category:")
    print(sm.groupby("cat").agg(events=("event_ticker", "nunique"), markets=("ticker", "size")).to_string())


# ---------------------------------------------------------------- analysis

def fee(p, mult):
    return np.ceil(0.07 * mult * p * (1 - p) * 10000 - 1e-9) / 10000


CORRECTED = False  # post-hoc mode, see run(): every market anchored on expected expiration, quotes need bid and ask


def build(out: Path) -> pd.DataFrame:
    sm = with_anchor(pd.read_parquet(out / "sample.parquet"), out)
    if CORRECTED:
        sm["anchor_ts"] = sm["expected_expiration_ts"]
    sm = sm[sm.anchor_ts.notna()]
    cd = pd.concat([pd.read_parquet(p) for p in (out / "candles").glob("*.parquet")], ignore_index=True)
    cd = cd.sort_values(["ticker", "ts"])
    rows = []
    by = {t: g for t, g in cd.groupby("ticker")}
    for m in sm.itertuples():
        g = by.get(m.ticker)
        if g is None:
            continue
        cts, ask, bid, vol = g.ts.to_numpy(), g.ask.to_numpy(), g.bid.to_numpy(), g.volume.to_numpy()
        for h in H_ALL:
            t = m.anchor_ts - h * 3600
            if not (m.open_ts < t < m.close_ts):
                continue
            i = np.searchsorted(cts, t, side="right") - 1
            if i < 0:
                continue
            j = np.searchsorted(cts, t + 6 * 3600, side="right")
            rows.append({"ticker": m.ticker, "event": m.event_ticker, "cat": m.cat, "series": m.series,
                         "type_e": m.type_e, "result": m.result, "mult": m.fee_multiplier, "h": h, "t": t,
                         "anchor": m.anchor_ts, "ask": ask[i], "bid": bid[i],
                         "vol6h": float(vol[i + 1:j].sum())})
    d = pd.DataFrame(rows)
    ev_t = sm.groupby("event_ticker").anchor_ts.max()
    q60 = ev_t.quantile(0.6)
    test_t = ev_t[ev_t >= q60]
    qmed = test_t.median()
    d["split"] = np.where(d.event.map(ev_t) < q60, "train", np.where(d.event.map(ev_t) < qmed, "test1", "test2"))
    d.attrs.update(q60=q60, qmed=qmed, n_events=len(ev_t))
    return d


def trades(d: pd.DataFrame) -> pd.DataFrame:
    d = d[d.result.isin(["yes", "no"])]
    out = []
    for name, (side, lo, hi) in RULES.items():
        a = d.ask
        sel = (a > lo) & (a <= hi) if side == "no" else (a >= lo) & (a <= hi)
        sel &= a.between(0.01, 0.99)
        if CORRECTED:
            sel &= d.bid.between(0.01, 0.99) & (d.ask > d.bid) & (d.ask - d.bid <= 0.10)
        x = d[sel].copy()
        if side == "no":
            x = x[x.bid.between(0.01, 0.99) & (x.bid < x.ask)]
            x["price"] = 1 - x.bid
            x["win"] = x.result == "no"
        else:
            x["price"] = x.ask
            x["win"] = x.result == "yes"
        x["fee"] = fee(x.price, x.mult)
        x["cost"] = x.price + x.fee
        x["pnl"] = x.win.astype(float) - x.cost
        x["rule"] = name
        out.append(x)
    return pd.concat(out, ignore_index=True)


def roi(x: pd.DataFrame) -> dict:
    if x.empty:
        return {"n": 0, "ev": 0, "roi": np.nan, "se": np.nan, "t": np.nan}
    g = x.groupby("event").agg(p=("pnl", "sum"), c=("cost", "sum"))
    r = g.p.sum() / g.c.sum()
    n = len(g)
    res = g.p - r * g.c
    se = np.sqrt(n / max(n - 1, 1) * (res ** 2).sum()) / g.c.sum() if n > 1 else np.nan
    return {"n": len(x), "ev": n, "roi": r, "se": se, "t": r / se if se and se > 0 else np.nan}


def upper95(k: int, n: int) -> float:
    """One-sided 95% Clopper-Pearson upper bound for k events with a loss out of n."""
    from math import comb
    if k >= n:
        return 1.0
    lo, hi = k / n, 1.0
    for _ in range(60):
        p = (lo + hi) / 2
        cdf = sum(comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))
        lo, hi = (p, hi) if cdf > 0.05 else (lo, p)
    return hi


def fmt(r: dict) -> str:
    if not r["n"]:
        return "  -"
    return f"{r['roi'] * 100:+6.1f}% +/- {r['se'] * 100:4.1f} (t {r['t']:+5.2f}, {r['n']} tr, {r['ev']} ev)"


def calib(d: pd.DataFrame) -> pd.DataFrame:
    x = d[d.result.isin(["yes", "no"]) & d.ask.notna() & d.bid.notna() & (d.bid > 0) & (d.ask - d.bid <= 0.10)
          & (d.ask > d.bid)].copy()
    x["mid"] = (x.ask + x.bid) / 2
    x["y"] = (x.result == "yes").astype(float)
    x["b"] = pd.cut(x.mid, BUCKETS, right=False)
    rows = []
    for b, g in x.groupby("b", observed=True):
        e = g.groupby("event").agg(y=("y", "sum"), m=("mid", "sum"), k=("y", "size"))
        n = len(e)
        diff = (e.y.sum() - e.m.sum()) / e.k.sum()
        res = e.y - e.m - diff * e.k
        se = np.sqrt(n / max(n - 1, 1) * (res ** 2).sum()) / e.k.sum() if n > 1 else np.nan
        rows.append({"bucket": str(b), "n": len(g), "events": n, "mid": g.mid.mean(), "yes_rate": g.y.mean(),
                     "diff": diff, "se": se})
    return pd.DataFrame(rows)


def run(out: Path) -> None:
    fails = json.loads((out / "failures.json").read_text())
    assert not fails, f"{len(fails)} failed downloads: not analysed"
    lines = [f"Kalshi favourite-longshot study. Rule hash {DOC_HASH}." + (
        " CORRECTED (post-hoc) run: every market anchored on expected_expiration_time; trades and calibration need a"
        " YES bid >= 1c and ask - bid <= 10c. Not a test of record." if CORRECTED else ""), ""]
    P = lines.append
    sm = pd.read_parquet(out / "sample.parquet")
    fr = load_frame(out)
    c1r = json.loads((out / "c1.json").read_text())
    P(f"Frame: {len(fr)} settled non-combo markets, {fr.event_ticker.nunique()} events; results "
      f"{fr.result.value_counts().to_dict()}. C1: {json.dumps(c1r)}")
    P(f"Sample: {sm.event_ticker.nunique()} events, {len(sm)} markets; results {sm.result.value_counts().to_dict()}; "
      f"no-candle markets {len(json.loads((out / 'nocandles.json').read_text()))}")
    d = build(out)
    sfx = "_corrected" if CORRECTED else ""
    d.to_parquet(out / f"decisions{sfx}.parquet", index=False)
    q60, qmed = pd.Timestamp(d.attrs["q60"], unit="s"), pd.Timestamp(d.attrs["qmed"], unit="s")
    P(f"Decisions with a quote: {len(d)} on {d.event.nunique()} events. Train before {q60}, test halves split {qmed}.")
    P("")
    tr = trades(d)
    tr.to_parquet(out / f"trades{sfx}.parquet", index=False)
    cats = sorted(d.cat.unique())

    cand = []
    def evaluate(label, x):
        rt, r1, r2 = roi(x[x.split == "train"]), roi(x[x.split == "test1"]), roi(x[x.split == "test2"])
        rte = roi(x[x.split != "train"])
        cand_ok = rt["ev"] >= 30 and rt["t"] >= 3
        surv = cand_ok and rte["t"] >= 2 and r1["roi"] > 0 and r2["roi"] > 0
        ev = x.groupby("event").agg(lost=("win", lambda w: (~w).any()))
        nev, lev = len(ev), int(ev.lost.sum()) if len(ev) else 0
        ub = upper95(lev, nev) if nev else np.nan
        be = float(1 - x.cost.mean()) if len(x) else np.nan  # loss rate that wipes out the average margin
        cand.append({"label": label, "train": rt, "test": rte, "t1": r1, "t2": r2, "cand": cand_ok, "surv": surv,
                     "all": roi(x), "losses": int((~x.win).sum()) if len(x) else 0, "ntr": len(x), "loss_ev": lev,
                     "nev": nev, "ub": ub, "be": be})

    prim = tr[tr.h.isin(H_PRIMARY)]
    for rule in RULES:
        for h in H_PRIMARY:
            x = prim[(prim.rule == rule) & (prim.h == h)]
            evaluate(f"{rule} @{h}h pooled", x)
            for c in cats:
                evaluate(f"{rule} @{h}h {c}", x[x.cat == c])
    de = tr[tr.type_e]
    for rule in RULES:
        for h in H_ALL:
            evaluate(f"{rule} @{h}h DEADLINE", de[(de.rule == rule) & (de.h == h)])

    P("=== VERDICT ===")
    cands = [c for c in cand if c["cand"]]
    survs = [c for c in cand if c["surv"]]
    P(f"{len(cand)} cells; {len(cands)} candidates (train t >= 3, >= 30 events); {len(survs)} survivors.")
    for c in cands:
        P(f"  {'SURVIVES' if c['surv'] else 'fails   '} {c['label']:<40} train {fmt(c['train'])}")
        P(f"           test {fmt(c['test'])}  halves {c['t1']['roi'] * 100:+.1f}% / {c['t2']['roi'] * 100:+.1f}%")
        P(f"           losing trades {c['losses']} of {c['ntr']}, events with a loss {c['loss_ev']} of {c['nev']};"
          f" break-even loss rate {c['be'] * 100:.1f}%, 95% upper bound of the event loss rate {c['ub'] * 100:.1f}%")
    P("PASS" if survs else "NOT SUPPORTED")
    P("")

    P("=== Trade results, whole period (train + test), pooled and by category ===")
    for h in H_PRIMARY:
        P(f"-- {h}h before anchor")
        for rule in RULES:
            x = prim[(prim.rule == rule) & (prim.h == h)]
            P(f"  {rule:<20} pooled {fmt(roi(x))}")
            for c in cats:
                P(f"      {c:<24} {fmt(roi(x[x.cat == c]))}")
    P("")
    P("=== Category ranking: all four rules, all three times, whole period ===")
    rk = []
    for c in cats:
        for rule in RULES:
            x = prim[(prim.rule == rule) & (prim.cat == c)]
            r = roi(x)
            if r["ev"] >= 20:
                rk.append((r["roi"], c, rule, r))
    for v, c, rule, r in sorted(rk, key=lambda z: -z[0]):
        P(f"  {c:<24} {rule:<20} {fmt(r)}")
    P("")
    P("=== Deadline slice (Type E), trades by horizon, whole period ===")
    for rule in RULES:
        for h in H_ALL:
            P(f"  {rule:<20} @{h:>3}h {fmt(roi(de[(de.rule == rule) & (de.h == h)]))}")
    P("")

    P("=== Calibration (mid, spread <= 10c): realised YES rate - mean mid, clustered SE ===")
    for h in H_ALL:
        P(f"-- all categories, {h}h")
        P(calib(d[d.h == h]).to_string(index=False, float_format=lambda v: f"{v:.4f}"))
    P("")
    P("-- by category, 24h / 6h / 1h pooled (low end <= 30c and high end >= 70c)")
    for c in cats:
        cb = calib(d[(d.cat == c) & d.h.isin(H_PRIMARY)])
        if cb.empty:
            continue
        P(f"  {c}")
        P("    " + cb.to_string(index=False, float_format=lambda v: f"{v:.4f}").replace("\n", "\n    "))
    P("")
    P("-- deadline slice (Type E) by horizon")
    for h in H_ALL:
        cb = calib(d[d.type_e & (d.h == h)])
        P(f"  {h}h")
        P("    " + cb.to_string(index=False, float_format=lambda v: f"{v:.4f}").replace("\n", "\n    "))
    P("")

    P("=== Capacity: contracts traded on the market in the 6h after the decision ===")
    days = (d.t.max() - d.t.min()) / 86400
    for rule in RULES:
        x = prim[prim.rule == rule]
        if x.empty:
            continue
        P(f"  {rule:<20} trades {len(x)}, median {x.vol6h.median():.0f} contracts (p75 {x.vol6h.quantile(.75):.0f}),"
          f" ~${(x.vol6h * x.price).sum() / days:,.0f}/day traded in the sample over {days:.0f} days")
        for c in cats:
            y = x[x.cat == c]
            if len(y) >= 20:
                P(f"      {c:<24} median {y.vol6h.median():.0f}, sum ${(y.vol6h * y.price).sum():,.0f}")
    txt = "\n".join(lines)
    (out / ("report_corrected.txt" if CORRECTED else "report.txt")).write_text(txt)
    print(txt)


if __name__ == "__main__":
    cmd, out = sys.argv[1], Path(sys.argv[2])
    CORRECTED = "--corrected" in sys.argv
    {"check": check, "run": run}[cmd](out)
