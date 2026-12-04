"""Cross-venue esports arbitrage between Kalshi and Polymarket US (Nov 30 2026). Descriptive, no pass rule.

Buy team A YES on Kalshi and team B on Polymarket US (the long at the US ask, or the short at 1 - US long bid) when the
pair costs under $1 after both taker fees. How often, how big, how long, and how exposed to voids?

    .venv/bin/python research/kalshi_pmus_arb.py DATA_DIR [--refresh-settlements]

DATA_DIR holds query exports from the server (read-only sqlite3 -csv, see the bottom of this docstring):
  arb_kq.csv.gz      lag_quotes rows since Nov 25 for linked matches: ts, ticker, cid, outcome_index, in_play,
                     kalshi_ask, ask_size, kalshi_bid, start_ts
  arb_pq.csv.gz      pmus_quotes: ts, cid, live, us_bid, us_ask (US long side)
  arb_ps.csv.gz      pmus_sizes: ts, cid, bid, bid_size, ask, ask_size (one book read every ~30s, plus on gaps)
  arb_pmatches.csv   pmus_matches (cid, slug, game, names, side0, start_ts, result: winning global outcome, -1 void)
  arb_kres.csv       market_results for those Kalshi tickers (yes / no / scalar:<v>)
The script caches Polymarket US settlements (public `/v1/markets/{slug}/settlement`) in DATA_DIR/us_settle.json.

Linking: `lag_quotes.event_id` is `poly:<global condition id>` (the lag bot links Kalshi to global Polymarket with
matcher.EventResolver) and `pmus_matches.cid` is the same global condition id (the US logger links US to global with
the same matcher), so the venues join exactly on cid. `outcome_index` is the global outcome; the US long is global
outcome `side0`. The names are re-scored with matcher.NameMatcher as a check.

Rules, fixed before computing anything:
  * Tick = one Kalshi quote row of side i (logged every ~1.5s). The US quote is the latest pmus_quotes row for the
    match at or before it, at most STALE_S (3s) old.
  * Pair for orientation i: Kalshi YES on outcome i at kalshi_ask + Polymarket US on outcome 1 - i.
    Kalshi fee 0.07 x C x P x (1-P) rounded up to $0.0001 on the fill (engine.kalshi_taker_fee). US fee
    0.0695 x C x p x (1-p), unrounded (US fills are fractional); "rebated" = 30% of it (70% weekly rebate through
    Dec 31 2026), "full" = all of it. Both are reported; rebated is the headline (that is what a trade until Dec 31 pays).
  * Size: Kalshi ask_size; US size from the latest pmus_sizes read of that match within SIZE_MAX_AGE_S (30s) whose
    price on that side equals the quote's (ask for the long, bid for the short), else US_DEFAULT_SIZE (3). Contracts =
    floor(min(Kalshi, US, CAP)), CAP 100. A tick is profitable when that many contracts make > $0 after fees.
  * Episode = a run of profitable ticks of one orientation of one match with no gap between ticks over GAP_S (5s).
    It counts when it lasts 2+ ticks, and is taken on the 2nd tick: profit = that tick's contracts x margin.
    Duration = last tick minus first tick.
  * Phase from Kalshi's in_play flag. The US logger only writes rows for matches that are live or past their start,
    so pre-match is mostly not observable here.
  * Per day = divided by the days both logs overlap. Concentration = share of total episode profit in the top 3 / 5 /
    10 matches. Voids: linked matches settled scalar on Kalshi, -1 on global Polymarket, or with no 0/1 settlement on
    Polymarket US; and matches where the venues name different winners. Every episode is also settled with each
    venue's actual payout, which shows what a void did to "locked" pairs.

Server exports (pmus.db has every column needed; lag_trades.db is filtered to linked cids):
    sqlite3 -readonly -csv -header lag_trades.db "select ts, ticker, substr(event_id,6) cid, outcome_index, in_play,
        kalshi_ask, ask_size, kalshi_bid, start_ts from lag_quotes where ts>=1795632000 and event_id in (<poly:cids>)"
    sqlite3 -readonly -csv -header pmus.db "select ts, cid, live, us_bid, us_ask from pmus_quotes"
"""
import argparse, json, math, os, sys, time
from pathlib import Path

import numpy as np, pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import kalshi_taker_fee  # noqa: E402
from kalshi_client import result_payout  # noqa: E402
from matcher import NameMatcher  # noqa: E402

STALE_S = 3.0
SIZE_MAX_AGE_S = 30.0
US_DEFAULT_SIZE = 3.0
CAP = 100
GAP_S = 5.0
K_RATE, US_RATE, REBATE_KEEP = 0.07, 0.0695, 0.30


def load(d: Path):
    kq = pd.read_csv(d / "arb_kq.csv.gz")
    pq = pd.read_csv(d / "arb_pq.csv.gz")
    ps = pd.read_csv(d / "arb_ps.csv.gz")
    pm = pd.read_csv(d / "arb_pmatches.csv")
    kres = pd.read_csv(d / "arb_kres.csv")
    return kq, pq, ps, pm, kres


def us_settlements(pm: pd.DataFrame, path: Path, refresh: bool) -> dict:
    """{slug: 0/1/None} from Polymarket US's public settlement endpoint (cached)."""
    cache = json.loads(path.read_text()) if path.exists() else {}
    todo = [s for s in pm.slug if s not in cache or (refresh and cache[s] is None)]
    if todo:
        import requests
        for s in todo:
            cache[s] = None
            for attempt in range(4):
                try:
                    r = requests.get(f"https://gateway.polymarket.us/v1/markets/{s}/settlement", timeout=10)
                except Exception:  # noqa: BLE001
                    time.sleep(2); continue
                if r.status_code == 429:  # ~1 request / 2s is the gateway's real limit
                    time.sleep(float(r.headers.get("Retry-After", 10))); continue
                v = r.json().get("settlement") if r.ok else None
                cache[s] = None if v is None else float(v)
                break
            time.sleep(1.0)
        path.write_text(json.dumps(cache))
    return cache


def us_side_book(pq: pd.DataFrame, ps: pd.DataFrame) -> pd.DataFrame:
    """Attach the latest size read (<= 30s old) to every US quote."""
    pq = pq.sort_values("ts").copy()
    ps = ps.sort_values("ts").rename(columns={"ts": "s_ts", "bid": "s_bid", "ask": "s_ask"})
    out = pd.merge_asof(pq, ps, left_on="ts", right_on="s_ts", by="cid", direction="backward",
                        tolerance=SIZE_MAX_AGE_S)
    return out


def ticks(kq, pqs, pm):
    """One row per Kalshi quote with the paired US price, size and margins."""
    k = kq.dropna(subset=["kalshi_ask"]).copy()
    k = k[(k.kalshi_ask > 0) & (k.kalshi_ask < 1) & (k.ask_size_x > 0)]
    k = k.merge(pm[["cid", "side0", "slug", "game", "title"]], on="cid", how="inner")
    k = k.sort_values("ts")
    u = pqs.rename(columns={"ts": "u_ts"}).sort_values("u_ts")
    k = pd.merge_asof(k, u, left_on="ts", right_on="u_ts", by="cid", direction="backward", tolerance=STALE_S)
    k = k.dropna(subset=["u_ts"])
    j = 1 - k.outcome_index                      # global outcome bought on US
    long_is_j = (j == k.side0)                   # US long = global outcome side0
    k["us_px"] = np.where(long_is_j, k.us_ask, 1 - k.us_bid)
    size_px = np.where(long_is_j, k.s_ask, k.s_bid)
    size = np.where(long_is_j, k.ask_size_y, k.bid_size)
    raw_px = np.where(long_is_j, k.us_ask, k.us_bid)
    known = pd.notna(size) & np.isclose(size_px.astype(float), raw_px.astype(float), atol=1e-6)
    k["us_size_meas"] = np.where(known, size, np.nan)
    k["us_size_known"] = known
    k = k.dropna(subset=["us_px"])
    k = k[(k.us_px > 0) & (k.us_px < 1)].copy()
    a, p = k.kalshi_ask.values, k.us_px.values
    k["k_fee_pc"] = K_RATE * a * (1 - a)
    k["us_fee_full_pc"] = US_RATE * p * (1 - p)
    k["pair_raw"] = a + p
    for tag, keep in (("reb", REBATE_KEEP), ("full", 1.0)):
        k[f"margin_{tag}"] = 1 - a - p - k.k_fee_pc.values - keep * k.us_fee_full_pc.values
    k["us_spread"] = k.us_ask - k.us_bid
    k["k_spread"] = k.kalshi_ask - k.kalshi_bid
    return k


def sized(k: pd.DataFrame, us_unknown: str) -> pd.DataFrame:
    """Contracts and profit per tick. US size unknown -> 3 contracts ("3") or no US limit ("kalshi")."""
    k = k.copy()
    us = k.us_size_meas.fillna(US_DEFAULT_SIZE if us_unknown == "3" else CAP)
    k["n"] = np.floor(np.minimum(np.minimum(k.ask_size_x.astype(float), us.astype(float)), CAP))
    a, p, n = k.kalshi_ask.values, k.us_px.values, k.n.values
    for tag, keep in (("reb", REBATE_KEEP), ("full", 1.0)):
        prof = np.full(len(k), -1.0)
        cand = np.flatnonzero((k[f"margin_{tag}"].values > -1e-4) & (n >= 1))
        # Kalshi's fee is rounded up to $0.0001 on the whole fill
        kfee = np.array([kalshi_taker_fee(float(a[i]), int(n[i])) for i in cand])
        prof[cand] = n[cand] * (1 - a[cand] - p[cand] - keep * k.us_fee_full_pc.values[cand]) - kfee
        k[f"profit_{tag}"] = prof
    return k


def episodes(k: pd.DataFrame, tag: str, min_ticks: int = 2) -> pd.DataFrame:
    k = k.sort_values(["ticker", "ts"])
    good = (k[f"profit_{tag}"] > 0) & (k.n >= 1)
    rows = []
    for tkr, g in k.assign(good=good.values).groupby("ticker", sort=False):
        ts, ok = g.ts.values, g.good.values
        start = None
        for idx in range(len(g) + 1):
            cont = idx < len(g) and ok[idx] and (start is not None and ts[idx] - ts[idx - 1] <= GAP_S)
            if idx < len(g) and ok[idx] and start is None:
                start = idx
                continue
            if cont:
                continue
            if start is not None:
                end = idx - 1
                if end - start + 1 >= min_ticks:
                    t2 = g.iloc[start + 1]
                    rows.append(dict(ticker=tkr, cid=t2.cid, game=t2.game, title=t2.title, slug=t2.slug,
                                     outcome_index=int(t2.outcome_index), in_play=int(t2.in_play),
                                     start=ts[start], end=ts[end], dur=ts[end] - ts[start], ticks=end - start + 1,
                                     n=t2.n, profit=t2[f"profit_{tag}"], margin=t2[f"margin_{tag}"],
                                     k_ask=t2.kalshi_ask, us_px=t2.us_px, us_size_known=bool(t2.us_size_known),
                                     us_spread=t2.us_spread, k_spread=t2.k_spread, cost=t2.n * (t2.kalshi_ask + t2.us_px)))
                start = idx if (idx < len(g) and ok[idx]) else None
    return pd.DataFrame(rows)


def settle_pairs(ep, pm, kres, uset):
    """Actual payout of each episode's pair: Kalshi YES on i + US on 1-i."""
    kpay = dict(zip(kres.ticker, kres.result.map(lambda r: result_payout(r if isinstance(r, str) else None))))
    side0 = dict(zip(pm.cid, pm.side0)); slug = dict(zip(pm.cid, pm.slug))
    out = []
    for e in ep.itertuples():
        kp = kpay.get(e.ticker)
        s = uset.get(slug[e.cid])
        if s is None or kp is None:
            out.append(np.nan); continue
        j = 1 - e.outcome_index
        long_won = s  # 1 if long won, 0 if short won, fractional if voided at a value
        up = long_won if j == side0[e.cid] else 1 - long_won
        out.append(e.n * (kp + up) - e.cost - (e.n * (1 - e.k_ask - e.us_px) - e.profit))  # payout - cost - fees
    ep = ep.copy(); ep["settled_pnl"] = out
    return ep


def pct(x, q): return float(np.percentile(x, q)) if len(x) else float("nan")


def summarize(ep, days, label):
    print(f"\n### {label}")
    if ep.empty:
        print("no episodes"); return
    by_m = ep.groupby("cid").profit.sum().sort_values(ascending=False)
    tot = ep.profit.sum()
    print(f"episodes {len(ep)} on {ep.cid.nunique()} matches  ({len(ep)/days:.1f}/day, {ep.cid.nunique()/days:.1f} matches/day)")
    print(f"profit total ${tot:.2f}  (${tot/days:.2f}/day)  median/episode ${ep.profit.median():.3f}  mean ${ep.profit.mean():.3f}")
    print(f"margin per pair at the 2nd tick: median {100*ep.margin.median():.2f}c, p90 {100*pct(ep.margin,90):.2f}c, max {100*ep.margin.max():.2f}c")
    print(f"contracts: median {ep.n.median():.0f}, p90 {pct(ep.n,90):.0f};  US size known on {100*ep.us_size_known.mean():.0f}% of episodes")
    print(f"duration: median {ep.dur.median():.1f}s, p75 {pct(ep.dur,75):.1f}s, p90 {pct(ep.dur,90):.1f}s, max {ep.dur.max():.0f}s;  ticks median {ep.ticks.median():.0f}")
    for ph, g in ep.groupby("in_play"):
        print(f"  {'in-play' if ph else 'pre-match'}: {len(g)} episodes, {g.cid.nunique()} matches, ${g.profit.sum():.2f}")
    for gm, g in ep.groupby("game"):
        print(f"  {gm}: {len(g)} episodes, {g.cid.nunique()} matches, ${g.profit.sum():.2f}")
    for t in (3, 5, 10):
        print(f"  top {t} matches: {100*by_m.head(t).sum()/tot:.0f}% of profit")
    print(f"  spreads at the 2nd tick: US median {100*ep.us_spread.median():.1f}c, Kalshi median {100*ep.k_spread.median():.1f}c;"
          f" episodes with a US spread > 10c: {100*(ep.us_spread>0.10).mean():.0f}% (${ep.profit[ep.us_spread>0.10].sum():.2f})")
    if "settled_pnl" in ep:
        s = ep.dropna(subset=["settled_pnl"])
        print(f"  settled with each venue's real payout: {len(s)} episodes, ${s.settled_pnl.sum():.2f} vs ${s.profit.sum():.2f} locked")
    top = ep.groupby(["cid", "title"]).agg(eps=("profit", "size"), profit=("profit", "sum"),
                                         settled=("settled_pnl", "sum") if "settled_pnl" in ep else ("profit", "sum"),
                                         dur=("dur", "sum")).sort_values("profit", ascending=False).head(5)
    print("  top matches:")
    for (cid, title), r in top.iterrows():
        print(f"    {str(title)[:70]:70s} {int(r.eps):4d} eps  ${r.profit:7.2f}  settled ${r.settled:7.2f}  {r.dur:6.0f}s")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("data_dir")
    ap.add_argument("--refresh-settlements", action="store_true")
    a = ap.parse_args(argv)
    d = Path(a.data_dir)
    kq, pq, ps, pm, kres = load(d)
    pm = pm.dropna(subset=["slug"])
    uset = us_settlements(pm, d / "us_settle.json", a.refresh_settlements)

    # overlap window and coverage
    t0, t1 = max(kq.ts.min(), pq.ts.min()), min(kq.ts.max(), pq.ts.max())
    days = (t1 - t0) / 86400
    kq = kq[(kq.ts >= t0) & (kq.ts <= t1)]
    print(f"window {pd.to_datetime(t0, unit='s')} .. {pd.to_datetime(t1, unit='s')} UTC = {days:.2f} days")
    linked = sorted(set(kq.cid) & set(pm.cid))
    print(f"Polymarket US matches logged {pm.cid.nunique()}, with Kalshi quotes {len(linked)}"
          f" ({pm[pm.cid.isin(linked)].game.value_counts().to_dict()})")

    nm = NameMatcher()
    meta = pm[pm.cid.isin(linked)]
    kmeta_path = d / "arb_kevents.csv"
    if kmeta_path.exists():
        km = pd.read_csv(kmeta_path)
        km["cid"] = km.event_id.str[5:]
        km = km[km.cid.isin(linked)].merge(pm[["cid", "name0", "name1"]], on="cid")
        km["score"] = [nm.score(s, n0 if o == 0 else n1) for s, o, n0, n1 in
                       zip(km.side.astype(str), km.outcome_index, km.name0.astype(str), km.name1.astype(str))]
        print(f"name check (lag side name vs US logger's global outcome name): {int((km.score >= 85).sum())} of "
              f"{len(km)} sides score >= 85; min {km.score.min():.0f}")

    pqs = us_side_book(pq, ps)
    pqs = pqs.rename(columns={"ask_size": "ask_size_y"})
    kq = kq.rename(columns={"ask_size": "ask_size_x"})
    k = ticks(kq, pqs, pm)
    print(f"paired ticks {len(k):,} on {k.cid.nunique()} matches ({100*k.in_play.mean():.0f}% in-play);"
          f" raw pair (asks only) < $1 on {100*(k.pair_raw<1).mean():.2f}% of ticks;"
          f" after fees (rebated) {100*(k.margin_reb>0).mean():.2f}%, (full) {100*(k.margin_full>0).mean():.2f}%")
    print(f"pair cost (asks only): median ${k.pair_raw.median():.3f}, p1 ${pct(k.pair_raw,1):.3f}, min ${k.pair_raw.min():.3f}")

    # voids
    kpay = kres.set_index("ticker").result.astype(str)
    lk = kq[kq.cid.isin(linked)][["ticker", "cid", "outcome_index"]].drop_duplicates()
    lk["kres"] = lk.ticker.map(kpay)
    k_scalar = set(lk[lk.kres.str.startswith("scalar")].cid)
    g_void = set(meta[meta.result == -1].cid)
    us_none = {c for c, s in zip(meta.cid, meta.slug) if uset.get(s) is None}
    us_frac = {c for c, s in zip(meta.cid, meta.slug) if uset.get(s) not in (None, 0.0, 1.0)}
    # winner disagreement
    side0 = dict(zip(meta.cid, meta.side0)); slug = dict(zip(meta.cid, meta.slug))
    disagree = set()
    for r in lk[lk.kres.isin(["yes", "no"])].itertuples():
        s = uset.get(slug[r.cid])
        if s not in (0.0, 1.0):
            continue
        long_won = s == 1.0
        us_says_i_won = long_won if r.outcome_index == side0[r.cid] else not long_won
        if us_says_i_won != (r.kres == "yes"):
            disagree.add(r.cid)
    k_open = set(lk[lk.kres.isin(["nan", ""])].cid) - k_scalar
    print(f"\nvoids among {len(linked)} linked matches: Kalshi scalar {len(k_scalar)}, global Polymarket void {len(g_void)},"
          f" Polymarket US fractional settlement {len(us_frac)}, US no settlement yet {len(us_none)},"
          f" Kalshi no result yet {len(k_open)}; venues name different winners {len(disagree)}")
    for c in sorted(k_scalar | g_void | us_frac | disagree):
        r = meta[meta.cid == c].iloc[0]
        kr = ",".join(sorted(lk[lk.cid == c].kres.unique()))
        print(f"  {str(r.title)[:60]:60s} kalshi {kr:30s} global {r.result} US {uset.get(r.slug)}")
    # what each orientation's $1 pair paid on a void: Kalshi YES i at its scalar + US on 1 - i at its value
    worst = []
    for c in sorted(k_scalar & set(meta[meta.slug.map(lambda s: uset.get(s) is not None)].cid)):
        r = meta[meta.cid == c].iloc[0]
        u_long = uset[r.slug]
        u = {int(r.side0): u_long, 1 - int(r.side0): 1 - u_long}          # global outcome -> US payout
        kv = {int(x.outcome_index): result_payout(x.kres) for x in lk[lk.cid == c].itertuples()}
        if None in kv.values() or len(kv) < 2:
            continue
        pays = [kv[i] + u[1 - i] for i in (0, 1)]
        worst.append(min(pays))
        print(f"    void pair payouts {str(r.title).split(': ', 1)[-1][:40]:40s} K0+US1 ${pays[0]:.2f}  K1+US0 ${pays[1]:.2f}")
    if worst:
        print(f"  a void moves a 'locked' pair by up to {100*(1-min(worst)):.0f}c (median worse side "
              f"{100*(1-float(np.median(worst))):.0f}c) against a median margin under 1c")

    allvoid = k_scalar | g_void | us_frac | disagree
    sizes = (("3", "US size 3 contracts when not measured (conservative)"),
             ("kalshi", "US size unlimited when not measured: Kalshi ask size, cap 100 (upper bound)"))
    for mode, mlab in sizes:
        ks = sized(k, mode)
        for tag, flab in (("reb", "rebated US fee (30% of 0.0695, through Dec 31 2026)"), ("full", "full US fee (0.0695)")):
            ep = episodes(ks, tag)
            if not ep.empty:
                ep = settle_pairs(ep, pm, kres, uset)
            summarize(ep, days, f"{mlab}; {flab}")
            if ep.empty:
                continue
            ep.to_csv(d / f"episodes_{mode}_{tag}.csv", index=False)
            if tag != "reb":
                continue
            ep3 = episodes(ks, tag, min_ticks=3)
            print(f"  sensitivity: 3+ ticks (taken on the 2nd) {len(ep3)} episodes, ${ep3.profit.sum():.2f}"
                  f" (${ep3.profit.sum()/days:.2f}/day)")
            ep15 = episodes(ks[ks.u_ts >= ks.ts - 1.5], tag)
            print(f"  sensitivity: US quote <= 1.5s old: {len(ep15)} episodes, ${ep15.profit.sum() if len(ep15) else 0:.2f}")
            epk = episodes(ks[ks.us_size_known], tag)
            print(f"  sensitivity: only ticks with a measured US size: {len(epk)} episodes on {epk.cid.nunique() if len(epk) else 0}"
                  f" matches, ${epk.profit.sum() if len(epk) else 0:.2f}")
            # post hoc (looked at the top episodes first): long or wide episodes are likely a paused / stale book
            odd = (ep.dur > 60) | (ep.margin > 0.05)
            print(f"  post hoc: episodes lasting > 60s or > 5c a pair (paused / stale book?): {int(odd.sum())},"
                  f" ${ep.profit[odd].sum():.2f} of ${ep.profit.sum():.2f}")
            vm = ep[ep.cid.isin(allvoid)]
            print(f"  episodes on voided / disputed matches: {len(vm)} on {vm.cid.nunique()} matches"
                  f" (${vm.profit.sum():.2f} locked, ${vm.settled_pnl.sum():.2f} settled)")
            day = pd.to_datetime(ep.start, unit="s").dt.strftime("%m-%d")
            print("  by UTC day: " + ", ".join(f"{dd} {len(g)} eps ${g.profit.sum():.2f}" for dd, g in ep.groupby(day)))

if __name__ == "__main__":
    main()
