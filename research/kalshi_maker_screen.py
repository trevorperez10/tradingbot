"""Where is resting-order (maker) flow safe on Kalshi? A category screen from the public trade tape (Dec 3 2026).
Research only: reads data on disk, no orders.

    .venv/bin/python research/kalshi_maker_screen.py fetch /var/tmp/kalshi_maker     # trade tapes (resumable)
    .venv/bin/python research/kalshi_maker_screen.py run   /var/tmp/kalshi_maker     # report.txt there

Motivation: Polymarket (Akey et al. 2026) and Kalshi (Burgi, Deng & Whelan 2026) both find that makers do better than
takers, but our maker tests were all in esports, where fast informed money picks resting orders off. This asks which
Kalshi categories, price bands and times before resolution give a maker positive returns.

RULE (fixed Dec 3 2026 before any trade tape was fetched; sha256 of the text between the RULE and END RULE lines is
printed in report.txt):

Sample: the favourite-longshot study's frame (/var/tmp/kalshi_longshot/sample.parquet: settled markets closing Aug 1 -
Nov 30 2026, 12 categories x up to 300 random events). Per category, events are taken in a random order (seed 0) and
every market of an event is fetched in full (/markets/trades, or /historical/trades for markets that closed before
Oct 1 2026); a category stops after the event that brings it to 150 events or 300,000 prints, whichever comes first.
Whole events only, order random, so the stop can't depend on outcomes. Any HTTP failure after retries is recorded and
must be zero before analysis. Results other than yes / no (voids, scalar) are dropped.

Maker fills: every print (block trades excluded) is a fill for the resting side: taker_side yes -> the maker bought NO
at no_price; taker_side no -> the maker bought YES at yes_price. Our size per fill = min(count, 25) contracts. Fills
where the maker's price is < 0.02 or > 0.98 are dropped. Maker fee: 0.0175 x fee_multiplier x p(1-p) per contract for
series with fee_type quadratic_with_maker_fees, else 0. Held to the result.

Cells: category (12) x maker price band (0.02-0.15, 0.15-0.35, 0.35-0.65, 0.65-0.85, 0.85-0.98) x time to the market's
expected expiration (> 7 days, 1-7 days, 6-24 h, < 6 h) = 240. ROI = sum P&L / sum cost, pooled; standard error
clustered by event (never one vote per event or per fill).

Split: events ordered by expected expiration; first 60% train, last 40% test (one global cutoff time).
Pick: among cells with >= 30 train events, the highest train t. PASS needs the pick's test ROI > 0 with t >= 2.5 on
>= 30 test events, and both halves of the test period (by expiration) positive. Also reported: the five best train cells
and their test results, every category's pooled maker ROI (all bands and times) with a 1h and 24h markout (price of the
first print at or after fill + 1h / + 24h, on the maker's side, minus the fill price; held value if none), and the
capped contracts a day in the picked cell. Otherwise NOT SUPPORTED.

Caveats stated in the report: every print is assumed to be our fill at that price (no queue: real fills would be a
subset, plausibly the more toxic ones); a PASS only earns a forward resting-order paper log in that cell.
END RULE
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

B = "https://api.elections.kalshi.com/trade-api/v2"
FRAME = Path("/var/tmp/kalshi_longshot")
CUTOFF = datetime(2026, 10, 1, tzinfo=timezone.utc).timestamp()
MAX_EVENTS, MAX_PRINTS, CAP = 150, 300_000, 25
BANDS = [0.02, 0.15, 0.35, 0.65, 0.85, 0.98]
TBANDS = [(7 * 86400, 1e12, ">7d"), (86400, 7 * 86400, "1-7d"), (6 * 3600, 86400, "6-24h"), (-1e12, 6 * 3600, "<6h")]


def rule_hash() -> str:
    d = __doc__
    return hashlib.sha256(d[d.index("RULE (fixed"):d.index("END RULE")].encode()).hexdigest()[:8]


# ------------------------------------------------------------------------------------------------ fetch
S = requests.Session()
S.headers["User-Agent"] = "research-client"


def get(path, params, tries=10):
    for i in range(tries):
        try:
            r = S.get(B + path, params=params, timeout=30)
        except requests.RequestException:
            time.sleep(2 + i)
            continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(min(30, 2 + 2 * i))
            continue
        if r.status_code == 404:
            return {"trades": []}
        r.raise_for_status()
        rem = r.headers.get("x-ratelimit-remaining")
        if rem is not None and float(rem) < 150:
            time.sleep(0.5)
        return r.json()
    raise RuntimeError(f"failed {path} {params}")


def tape(ticker: str, hist: bool) -> list[dict]:
    path, pause = ("/historical/trades", 0.06) if hist else ("/markets/trades", 0.26)
    rows, cur = [], None
    while True:
        j = get(path, dict(ticker=ticker, limit=1000, cursor=cur))
        for t in j.get("trades", []):
            rows.append(dict(ticker=t["ticker"], ts=t["created_time"], yes=float(t["yes_price_dollars"]),
                             count=float(t["count_fp"]), taker=t["taker_side"], block=bool(t.get("is_block_trade"))))
        cur = j.get("cursor")
        time.sleep(pause)
        if not cur or not j.get("trades"):
            return rows


def fetch(out: Path):
    (out / "trades").mkdir(parents=True, exist_ok=True)
    F = pd.read_parquet(FRAME / "sample.parquet")
    F = F[F.result.isin(["yes", "no"])]
    fail_path = out / "failures.json"
    failures = json.loads(fail_path.read_text()) if fail_path.exists() else []
    plan = []
    for cat, g in F.groupby("cat"):
        ev = g.event_ticker.drop_duplicates().sample(frac=1, random_state=0).tolist()
        plan.append((cat, ev))
    for cat, evs in plan:
        n_ev = n_pr = 0
        for e in evs:
            if n_ev >= MAX_EVENTS or n_pr >= MAX_PRINTS:
                break
            p = out / "trades" / f"{e}.parquet"
            if p.exists():
                n_pr += len(pd.read_parquet(p, columns=["ticker"]))
                n_ev += 1
                continue
            rows = []
            try:
                for m in F[F.event_ticker == e].itertuples():
                    hist = m.close_ts < CUTOFF
                    r = tape(m.ticker, hist)
                    if not r:
                        r = tape(m.ticker, not hist)
                    rows += r
            except Exception as ex:  # noqa: BLE001
                failures.append(dict(event=e, error=str(ex)))
                fail_path.write_text(json.dumps(failures))
                print("FAIL", e, ex, flush=True)
                continue
            pd.DataFrame(rows, columns=["ticker", "ts", "yes", "count", "taker", "block"]).to_parquet(p)
            n_ev += 1
            n_pr += len(rows)
            print(f"{cat}: {n_ev} events, {n_pr:,} prints ({e}: {len(rows):,})", flush=True)
        print(f"DONE {cat}: {n_ev} events, {n_pr:,} prints", flush=True)
    fail_path.write_text(json.dumps(failures))
    print(f"ALL DONE, failures {len(failures)}", flush=True)


# ------------------------------------------------------------------------------------------------ analysis
def stat(d: pd.DataFrame) -> dict:
    if d.empty:
        return dict(fills=0, events=0, roi=np.nan, se=np.nan, t=np.nan)
    g = d.groupby("event").agg(pnl=("pnl", "sum"), cost=("cost", "sum"))
    n = len(g)
    r = g.pnl.sum() / g.cost.sum()
    se = math.sqrt(n / (n - 1) * ((g.pnl - r * g.cost) ** 2).sum()) / g.cost.sum() if n > 1 else np.nan
    return dict(fills=len(d), events=n, roi=100 * r, se=100 * se, t=r / se if se and se > 0 else np.nan)


def load(out: Path) -> pd.DataFrame:
    F = pd.read_parquet(FRAME / "sample.parquet")
    se = pd.read_parquet(FRAME / "series.parquet")[["series", "fee_type"]]
    F = F[F.result.isin(["yes", "no"])].merge(se, on="series", how="left")
    parts = [pd.read_parquet(p) for p in sorted((out / "trades").glob("*.parquet"))]
    T = pd.concat(parts, ignore_index=True)
    T = T.astype({"yes": float, "count": float})
    T = T[~T.block.fillna(False).astype(bool)]
    T["t"] = (pd.to_datetime(T.ts, format="ISO8601", utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    T = T.merge(F[["ticker", "event_ticker", "cat", "result", "expected_expiration_ts", "fee_type", "fee_multiplier"]],
                on="ticker").rename(columns={"event_ticker": "event"})
    side_yes = T.taker == "no"  # maker bought YES
    T["mside"] = np.where(side_yes, "yes", "no")
    T["price"] = np.where(side_yes, T.yes, 1 - T.yes).round(4)
    T = T[(T.price >= 0.02) & (T.price <= 0.98)].copy()
    T["n"] = np.minimum(T["count"], CAP)
    mf = np.where(T.fee_type == "quadratic_with_maker_fees", 0.0175 * T.fee_multiplier.fillna(1), 0.0)
    T["fee"] = mf * T.price * (1 - T.price)
    T["win"] = (T.mside == T.result).astype(float)
    T["cost"] = T.n * (T.price + T.fee)
    T["pnl"] = T.n * T.win - T.cost
    T["band"] = pd.cut(T.price, BANDS, include_lowest=True).astype(str)
    dt = T.expected_expiration_ts - T.t
    T["tb"] = ""
    for lo, hi, lab in TBANDS:
        T.loc[(dt > lo) & (dt <= hi), "tb"] = lab
    return T


def markouts(T: pd.DataFrame) -> pd.DataFrame:
    """Price on the maker's side of the first print at or after fill + h; held value (win) if none."""
    T = T.sort_values(["ticker", "t"], kind="stable").reset_index(drop=True)
    for h, col in ((3600, "m1h"), (86400, "m24h")):
        out = np.full(len(T), np.nan)
        for tk, idx in T.groupby("ticker", sort=False).indices.items():
            ts = T.t.values[idx]
            y = T.yes.values[idx]
            j = np.searchsorted(ts, ts + h, side="left")
            later = np.where(j < len(idx), y[np.minimum(j, len(idx) - 1)], np.nan)
            out[idx] = later
        val = np.where(T.mside == "yes", out, 1 - out)
        val = np.where(np.isnan(val), T.win, val)
        T[col] = (val - T.price) * T.n
    return T


def run(out: Path):
    fails = json.loads((out / "failures.json").read_text()) if (out / "failures.json").exists() else []
    lines = [f"Kalshi maker screen; rule hash {rule_hash()}; download failures: {len(fails)}"]
    if fails:
        lines.append("FAILURES NOT ZERO: analysis is not valid until they are refetched.")
    T = load(out)
    T = markouts(T)
    ev = T.groupby("event").expected_expiration_ts.max().sort_values()
    cut = ev.iloc[int(len(ev) * 0.6)]
    T["split"] = np.where(T.expected_expiration_ts < cut, "train", "test")
    lines.append(f"{len(T):,} maker fills (capped {CAP}) on {T.ticker.nunique():,} markets / {T.event.nunique():,} events; "
                 f"split at {pd.to_datetime(cut, unit='s')}")
    rows = []
    for cat, g in T.groupby("cat"):
        s = stat(g)
        rows.append(dict(cat=cat, **s, m1h=100 * g.m1h.sum() / g.cost.sum(), m24h=100 * g.m24h.sum() / g.cost.sum(),
                         train=stat(g[g.split == "train"])["roi"], test=stat(g[g.split == "test"])["roi"]))
    lines.append("\nBy category, all bands and times (maker ROI held to the result; markouts in % of cost):")
    lines.append(pd.DataFrame(rows).round(2).to_string(index=False))
    for by in ("band", "tb"):
        r = [dict(**{by: k}, **stat(g)) for k, g in T.groupby(by)]
        lines.append(f"\nPooled by {by}:")
        lines.append(pd.DataFrame(r).round(2).to_string(index=False))
    cells = []
    for (cat, band, tb), g in T.groupby(["cat", "band", "tb"]):
        a, b = stat(g[g.split == "train"]), stat(g[g.split == "test"])
        cells.append(dict(cat=cat, band=band, tb=tb, tr_events=a["events"], tr_roi=a["roi"], tr_t=a["t"],
                          te_events=b["events"], te_roi=b["roi"], te_se=b["se"], te_t=b["t"]))
    C = pd.DataFrame(cells)
    E = C[C.tr_events >= 30].sort_values("tr_t", ascending=False)
    lines.append(f"\nCells: {len(C)} with fills, {len(E)} with >= 30 train events; test ROI > 0 in "
                 f"{(E.te_roi > 0).sum()} of {E.te_roi.notna().sum()} of those")
    lines.append("Five best train cells:")
    lines.append(E.head(5).round(2).to_string(index=False))
    if E.empty:
        lines.append("VERDICT: NOT SUPPORTED (no eligible cell)")
    else:
        pk = E.iloc[0]
        g = T[(T["cat"] == pk["cat"]) & (T.band == pk.band) & (T.tb == pk.tb) & (T.split == "test")]
        evs = g.groupby("event").expected_expiration_ts.max().sort_values()
        mid = evs.iloc[len(evs) // 2] if len(evs) else cut
        h1, h2 = stat(g[g.expected_expiration_ts < mid]), stat(g[g.expected_expiration_ts >= mid])
        ok = (pk.te_events >= 30 and pk.te_roi > 0 and pk.te_t >= 2.5 and h1["roi"] > 0 and h2["roi"] > 0)
        days = max(1.0, (g.t.max() - g.t.min()) / 86400) if len(g) else 1.0
        lines.append(f"\nPick: {pk['cat']} / {pk.band} / {pk.tb}: train {pk.tr_roi:+.2f}% (t {pk.tr_t:.2f}, {pk.tr_events} events)"
                     f" -> test {pk.te_roi:+.2f}% +/- {pk.te_se:.2f} (t {pk.te_t:.2f}, {pk.te_events} events); test halves "
                     f"{h1['roi']:+.2f}% / {h2['roi']:+.2f}%; capped contracts a day in the sample {g.n.sum() / days:,.0f}")
        lines.append("VERDICT: " + ("PASS (worth a forward resting-order paper log)" if ok else "NOT SUPPORTED"))
    lines.append("\nCaveat: every print is counted as our fill (no queue); real fills would be a subset, plausibly the "
                 "more toxic ones.")
    C.to_csv(out / "cells.csv", index=False)
    txt = "\n".join(lines)
    (out / "report.txt").write_text(txt + "\n")
    print(txt)


if __name__ == "__main__":
    {"fetch": fetch, "run": run}[sys.argv[1]](Path(sys.argv[2] if len(sys.argv) > 2 else "/var/tmp/kalshi_maker"))
