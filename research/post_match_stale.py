"""Post-decision stale prices on Kalshi and Polymarket US (Nov 30 2026). Rules fixed before running.

Question: once an esports (or tennis) match is effectively decided, can the winning side still be bought below $1
after fees on Kalshi or Polymarket US, for how long, with how much size, and is it worth trading? Global Polymarket
"resolution snipers" (buying 0.95+) were reliable but earned ~0.2% (90-day wallet study). The thinner US venues might
leave more on the table.

    .venv/bin/python research/post_match_stale.py DATA_DIR [--fetch]

DATA_DIR holds read-only server exports (sqlite3 -readonly -csv, gzipped; queries at the bottom) and, after --fetch,
cached public Kalshi /markets (close_time, settlement_ts, result) and /markets/trades, and Polymarket US
/v1/markets/{slug}/settlement.

DEFINITIONS (fixed before any result was computed)
  * Global price of a side: Kalshi study = lag_quotes.fair_prob (global Polymarket CLOB mid for that side, logged
    every ~1.5s with the Kalshi book). US study = pmus_quotes global outcome-0 mid (g_bid + g_ask) / 2, or the only
    side present when the other is empty (no asks on a side = nobody sells it); outcome 1 = 1 - that.
  * Decided at T: the first time a side's global price is >= DECIDED (0.97) and stays >= 0.97 on every logged row for
    SUSTAIN_S (60s), with no logging gap over GAP_S (5s) in that window. Confirmed at C = T + 60s. Nothing is bought
    before C. The decided side is the one predicted to win.
  * Window: C to the last logged quote of that match on that venue (the loggers stop when global Polymarket closes
    the market), and, for Kalshi, C to the market's close_time and settlement_ts (/markets). The Kalshi window after
    the logs stop is seen only through public prints (/markets/trades).
  * Entry, per venue, per match, per threshold X in (0.97, 0.98, 0.99): a signal is the first row at or after C whose
    ask for the decided side is <= X; it fills at the NEXT row of that market (Kalshi ticker / US match) if that row
    is within GAP_S and its ask is still <= X, at that row's ask, for that row's size capped at CAP (1000) contracts.
    Kalshi: YES ask of the decided side's own market, size = ask_size. Polymarket US: decided side = US long -> us_ask,
    else short at 1 - us_bid; size from the pmus_sizes read of that match within 30s at that price, else 3 contracts
    (unknown). One fill per match ("first") is the headline; "per minute" (one fill per market-minute, the visible
    size, not consumed) is an upper bound on capacity.
  * Fees: Kalshi 0.07 x C x P x (1-P) rounded up to $0.0001 (engine.kalshi_taker_fee). Polymarket US 0.0695 x C x
    p x (1-p) unrounded; "rebated" = 30% of it (70% weekly rebate through Dec 31 2026) is the headline, "full" too.
  * Payout per contract: Kalshi market_results via kalshi_client.result_payout (voids pay the scalar value).
    Polymarket US: /settlement value of the long (0 / 1 / fraction on voids); short = 1 - that. Unknown -> dropped.
  * Bad outcome: payout below the all-in cost (a loss or a void that settled under the price). Break-even bad rate
    = 1 - mean all-in cost per contract (dollar-weighted), since winners pay $1 and losers ~$0.
  * Lock-up: Kalshi settlement_ts minus fill time. Polymarket US: pmus_matches.result_ts (when the logger saw global
    Polymarket resolve) minus fill time, a proxy (US settles on its own clock).
  * Per day = matches and profit divided by the days the venue's export spans.

PASS RULE (per venue, per sport, per threshold; the first-fill version only):
  (1) pooled ROI (profit / all-in cost) > 0 with t >= 3, standard error clustered by match;
  (2) the one-sided 95% Clopper-Pearson upper bound of the bad-outcome rate (by match) is below the break-even rate;
  (3) expected profit at least $10 a day.
  A venue passes if any threshold passes all three; anything else is NOT WORTH TRADING. Descriptive extras (stricter
  0.99 decision, per-minute capacity, prints after the logs stop) cannot change the verdict.

Server exports (the lag_quotes filter keeps only rows whose side is >= 0.95 on global, so a dip below that shows as a
logging gap and breaks the sustain window, which is the intended reading):
  lag_esp.csv.gz / lag_ten.csv.gz  select ts, ticker, substr(event_id,6) cid, outcome_index, in_play, fair_prob,
                                   poly_bid, poly_ask, kalshi_ask, ask_size, kalshi_bid, start_ts from lag_quotes
                                   where fair_prob >= 0.95        (lag_trades.db / lag_tennis.db)
  kres_esp.csv.gz / kres_ten.csv.gz  select * from market_results
  pq.csv.gz   select ts, cid, live, us_bid, us_ask, g_bid, g_ask from pmus_quotes where g_bid >= 0.95 or g_ask <= 0.05
              or g_bid is null or g_ask is null
  ps.csv.gz   select * from pmus_sizes;   pm.csv.gz  select * from pmus_matches
"""
import argparse, json, math, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np, pandas as pd, requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import kalshi_taker_fee  # noqa: E402
from kalshi_client import result_payout  # noqa: E402

DECIDED, SUSTAIN_S, GAP_S, CAP = 0.97, 60.0, 5.0, 1000
XS = (0.97, 0.98, 0.99)
US_FEE, US_REBATE, US_DEFAULT = 0.0695, 0.30, 3.0
KB = "https://api.elections.kalshi.com/trade-api/v2"
G = "https://gateway.polymarket.us"


# ---------------------------------------------------------------- decision detection
def decided_at(ts, price, decided=DECIDED):
    """First T where price >= decided on every row for SUSTAIN_S with no gap > GAP_S. ts sorted. None if never."""
    ok = price >= decided
    gap = np.diff(ts, prepend=ts[0]) > GAP_S
    start = None
    for i in range(len(ts)):
        if not ok[i] or (gap[i] and start is not None):
            start = None
            if not ok[i]:
                continue
        if start is None:
            start = i
        if ts[i] - ts[start] >= SUSTAIN_S:
            return ts[start]
    return None


def clustered(profit, cost, match):
    """Pooled ROI and its match-clustered SE."""
    d = pd.DataFrame(dict(p=profit, c=cost, m=match)).groupby("m").sum()
    n = len(d)
    if n < 2 or d.c.sum() <= 0:
        return float("nan"), float("nan"), n
    r = d.p.sum() / d.c.sum()
    u = d.p - r * d.c
    se = math.sqrt(n / (n - 1) * (u ** 2).sum()) / d.c.sum()
    return r, se, n


def cp_upper(k, n, a=0.05):
    """One-sided Clopper-Pearson upper bound: the p where P(X <= k | n, p) = a (bisection, no scipy)."""
    if n == 0 or k >= n:
        return 1.0
    def cdf(p):
        return sum(math.comb(n, i) * p ** i * (1 - p) ** (n - i) for i in range(k + 1))
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) > a else (lo, mid)
    return hi


def get(s, url, q=None):
    for _ in range(8):
        try:
            r = s.get(url, params=q, timeout=30)
            if r.status_code == 429:
                time.sleep(float(r.headers.get("Retry-After") or 3)); continue
            if r.status_code >= 500:
                time.sleep(2); continue
            if r.status_code >= 400:
                return None
            return r.json()
        except requests.RequestException:
            time.sleep(2)
    return None


# ---------------------------------------------------------------- Kalshi
def kalshi_decisions(q, decided=DECIDED):
    """One row per cid: decided ticker, T, C, last logged ts of that ticker."""
    out = []
    for (cid, tk), g in q.groupby(["cid", "ticker"], sort=False):
        ts = g.ts.to_numpy(); fp = g.fair_prob.to_numpy()
        t = decided_at(ts, fp, decided)
        if t is not None:
            out.append(dict(cid=cid, ticker=tk, T=t, C=t + SUSTAIN_S, last_ts=ts[-1], start_ts=g.start_ts.iloc[0]))
    d = pd.DataFrame(out)
    return d.sort_values("T").groupby("cid").head(1).reset_index(drop=True) if len(d) else d


def kalshi_fills(q, dec, X, per_minute=False):
    rows = []
    qq = q[q.ticker.isin(dec.ticker)]
    C = dec.set_index("ticker").C
    for tk, g in qq.groupby("ticker", sort=False):
        g = g[g.ts >= C[tk]]
        if len(g) < 2:
            continue
        ts = g.ts.to_numpy(); ask = g.kalshi_ask.to_numpy(); sz = g.ask_size.to_numpy()
        sig = np.where((ask <= X + 1e-9) & ~np.isnan(ask))[0]
        used = set()
        for i in sig:
            if i + 1 >= len(ts) or ts[i + 1] - ts[i] > GAP_S:
                continue
            a = ask[i + 1]
            if np.isnan(a) or a > X + 1e-9 or np.isnan(sz[i + 1]) or sz[i + 1] < 1:
                continue
            key = int(ts[i + 1] // 60) if per_minute else 0
            if key in used:
                continue
            used.add(key)
            n = int(min(sz[i + 1], CAP))
            rows.append(dict(ticker=tk, ts=ts[i + 1], price=a, n=n, fee=kalshi_taker_fee(round(a, 2), n)))
            if not per_minute:
                break
    return pd.DataFrame(rows)


def fetch_kalshi(dd, tickers, starts):
    """Cache /markets/{t} and /markets/trades (from start - 1h) for each decided ticker and its sibling."""
    mk = dd / "k_markets.json"; tr = dd / "k_trades.json"
    M = json.loads(mk.read_text()) if mk.exists() else {}
    Tr = json.loads(tr.read_text()) if tr.exists() else {}
    s = requests.Session()

    def one(t):
        out = {}
        if t not in M:
            j = get(s, f"{KB}/markets/{t}")
            out["m"] = (j or {}).get("market")
        if t not in Tr:
            rows, cur = [], None
            while True:
                q = {"ticker": t, "limit": 1000, "min_ts": int(starts[t])}
                if cur:
                    q["cursor"] = cur
                j = get(s, f"{KB}/markets/trades", q)
                if not j:
                    break
                rows += [(x["created_time"], x["taker_side"], float(x["yes_price_dollars"]), float(x["count_fp"]))
                         for x in j.get("trades", [])]
                cur = j.get("cursor")
                if not cur or len(rows) > 200000:
                    break
            out["t"] = rows
        return t, out

    todo = [t for t in tickers if t not in M or t not in Tr]
    print(f"fetching {len(todo)} Kalshi tickers", flush=True)
    with ThreadPoolExecutor(4) as ex:
        for i, (t, o) in enumerate(ex.map(one, todo)):
            if "m" in o:
                M[t] = o["m"]
            if "t" in o:
                Tr[t] = o["t"]
            if i % 200 == 199:
                mk.write_text(json.dumps(M)); tr.write_text(json.dumps(Tr)); print(i + 1, flush=True)
    mk.write_text(json.dumps(M)); tr.write_text(json.dumps(Tr))
    return M, Tr


def sibling(tk, tickers_by_event):
    ev = tk.rsplit("-", 1)[0]
    return [t for t in tickers_by_event.get(ev, []) if t != tk]


def iso(s):
    return pd.Timestamp(s).timestamp() if s else float("nan")


def report_fills(name, f, days, payout_of, cost_col="all_in"):
    """Print the pass-rule block for one fill set. Returns a verdict bool."""
    if f.empty:
        print(f"  {name}: no fills"); return False
    f = f.copy()
    f["pay"] = f.apply(payout_of, axis=1)
    f = f[f.pay.notna()]
    if f.empty:
        print(f"  {name}: no settled fills"); return False
    f["cost"] = f.price * f.n + f[cost_col]
    f["profit"] = f.pay * f.n - f.cost
    r, se, n = clustered(f.profit, f.cost, f.match)
    bad = (f.groupby("match").apply(lambda g: (g.pay * g.n).sum() < g.cost.sum())).sum()
    be = 1 - f.cost.sum() / f.n.sum()
    ub = cp_upper(int(bad), n)
    pday = f.profit.sum() / days
    ok = (r > 0 and se > 0 and r / se >= 3) and ub < be and pday >= 10
    if se == 0 and r > 0:
        ok = ub < be and pday >= 10
    t = r / se if se > 0 else float("inf")
    print(f"  {name}: {n} matches ({n/days:.1f}/day), {len(f)} fills, {f.n.sum():,.0f} contracts, "
          f"avg price {f.price.mul(f.n).sum()/f.n.sum():.4f}, cost ${f.cost.sum():,.0f} (${f.cost.sum()/days:,.0f}/day)\n"
          f"      ROI {r*100:+.2f}% +/- {se*100:.2f} (t {t:.2f}), profit ${f.profit.sum():,.2f} (${pday:.2f}/day); "
          f"bad outcomes {int(bad)}/{n} = {bad/n*100:.1f}% (95% upper {ub*100:.1f}%) vs break-even {be*100:.2f}%"
          f"  -> {'PASS' if ok else 'fail'}")
    worst = f.groupby("match").profit.sum().nsmallest(3)
    print(f"      worst matches: " + ", ".join(f"{m[:40]} ${v:.2f}" for m, v in worst.items()))
    return ok


def kalshi_study(dd, sport, fetch):
    q = pd.read_csv(dd / f"lag_{sport}.csv.gz")
    res = pd.read_csv(dd / f"kres_{sport}.csv.gz")
    R = dict(zip(res.ticker, res.result))
    days = (q.ts.max() - q.ts.min()) / 86400
    print(f"\n=== Kalshi {sport}: {q.cid.nunique()} matches with a side >= 0.95 on global, {days:.1f} days ===")
    dec = kalshi_decisions(q)
    dec99 = kalshi_decisions(q, 0.99)
    print(f"decided (global >= {DECIDED} for {SUSTAIN_S:.0f}s): {len(dec)} matches; at 0.99: {len(dec99)}")
    dec["win_logged"] = (dec.last_ts - dec.C).clip(lower=0)
    print(f"window C -> last logged quote (global close): median {dec.win_logged.median()/60:.1f} min, "
          f"p25 {dec.win_logged.quantile(.25)/60:.1f}, p90 {dec.win_logged.quantile(.9)/60:.1f}")
    # payouts known?
    dec["res"] = dec.ticker.map(R)
    known = dec.res.notna()
    pay = dec.res.map(lambda v: result_payout(v) if isinstance(v, str) else None)
    voids = dec.res.fillna("").str.startswith("scalar").sum()
    lost = (pay == 0).sum()
    print(f"results known {known.sum()}: decided side won {(pay == 1).sum()}, LOST {lost}, void {voids} "
          f"(void payouts: {sorted(pay[dec.res.fillna('').str.startswith('scalar')].round(2).tolist())})")
    for _, x in dec[pay == 0].iterrows():
        print(f"   lost: {x.ticker}  T {pd.Timestamp(x['T'], unit='s')}")
    # ask availability in the logged window
    qq = q.merge(dec[["ticker", "C"]], on="ticker")
    qq = qq[qq.ts >= qq.C]
    for X in XS:
        m = qq[qq.kalshi_ask <= X + 1e-9]
        print(f"  ask <= {X}: {m.ticker.nunique()} of {len(dec)} decided matches ({m.ticker.nunique()/max(len(dec),1)*100:.0f}%), "
              f"{len(m)/max(len(qq),1)*100:.1f}% of post-C rows; size at ask median {m.ask_size.median() if len(m) else 0:.0f}, "
              f"p90 {m.ask_size.quantile(.9) if len(m) else 0:.0f}")
    print("  best Kalshi ask after C, by match: " + str(qq.groupby("ticker").kalshi_ask.min().describe()[["count", "25%", "50%", "75%"]].round(3).to_dict()))
    # Kalshi metadata: close / settlement, prints after the logs stop
    M = Tr = {}
    if fetch or (dd / "k_markets.json").exists():
        by_ev = {}
        for t in res.ticker.tolist() + q.ticker.unique().tolist():
            by_ev.setdefault(t.rsplit("-", 1)[0], set()).add(t)
        by_ev = {k: sorted(v) for k, v in by_ev.items()}
        want, starts = [], {}
        for _, x in dec.iterrows():
            for t in [x.ticker] + sibling(x.ticker, by_ev):
                want.append(t); starts[t] = x.C
        if fetch:
            M, Tr = fetch_kalshi(dd, want, starts)
        else:
            M = json.loads((dd / "k_markets.json").read_text()); Tr = json.loads((dd / "k_trades.json").read_text())
        dec["close"] = dec.ticker.map(lambda t: iso((M.get(t) or {}).get("close_time")))
        dec["settle"] = dec.ticker.map(lambda t: iso((M.get(t) or {}).get("settlement_ts")))
        w = dec.dropna(subset=["close", "settle"])
        print(f"  C -> Kalshi close_time: median {(w.close - w.C).median()/60:.0f} min, p90 {(w.close - w.C).quantile(.9)/60:.0f}; "
              f"C -> settlement: median {(w.settle - w.C).median()/60:.0f} min, p90 {(w.settle - w.C).quantile(.9)/60:.0f} "
              f"({len(w)} matches); last logged quote -> close median {(w.close - w.last_ts).median()/60:.0f} min")
        # prints: someone bought the decided side at <= X after C (taker YES on it, or taker NO on the sibling)
        pr = []
        for _, x in dec.iterrows():
            for t in [x.ticker] + sibling(x.ticker, by_ev):
                for ct, side, yp, cnt in Tr.get(t) or []:
                    ts = iso(ct)
                    if ts < x.C:
                        continue
                    if t == x.ticker and side == "yes":
                        pr.append(dict(cid=x.cid, ts=ts, price=yp, n=cnt, after_logs=ts > x.last_ts))
                    elif t != x.ticker and side == "no":
                        pr.append(dict(cid=x.cid, ts=ts, price=round(1 - yp, 4), n=cnt, after_logs=ts > x.last_ts))
        pr = pd.DataFrame(pr)
        if len(pr):
            for X in XS:
                p = pr[pr.price <= X + 1e-9]
                print(f"  prints buying the decided side at <= {X} after C: {p.cid.nunique()} matches, {p.n.sum():,.0f} contracts "
                      f"(${(p.n * p.price).sum():,.0f}; {p.n.sum()/days:,.0f} contracts/day), "
                      f"{p.after_logs.mean()*100 if len(p) else 0:.0f}% after the logs stopped")
            # Descriptive (added after the first run; no verdict): what every taker who bought the decided side at
            # <= X after C earned, held to Kalshi's result, losses included. ("After global closed" can't be used as
            # an ended flag: Gamma closedTime is the UMA resolution, hours after Kalshi has already settled.)
            paycid = dict(zip(dec.cid, dec.ticker.map(R)))
            pb = pr.copy()
            pb["pay"] = pb.cid.map(lambda c: result_payout(paycid[c]) if isinstance(paycid.get(c), str) else None)
            pb = pb[pb.pay.notna() & (pb.price >= 0.5)]
            pb["cost"] = pb.n * (pb.price + 0.07 * pb.price * (1 - pb.price)); pb["profit"] = pb.n * pb.pay - pb.cost
            for X in XS:
                p = pb[pb.price <= X + 1e-9]
                if len(p):
                    r, se, n = clustered(p.profit, p.cost, p.cid)
                    print(f"    prints <= {X} held to result: {n} matches, {p.n.sum():,.0f} contracts, ROI {r*100:+.2f}% +/- "
                          f"{se*100:.2f}, profit ${p.profit.sum():,.0f}, matches lost {(p.groupby('cid').pay.first() == 0).sum()}")
    # fills + pass rule
    dec["match"] = dec.cid
    tk2m = dict(zip(dec.ticker, dec.cid))

    def payout(x):
        v = R.get(x.ticker)
        return result_payout(v) if isinstance(v, str) else None
    verdict = False
    for X in XS:
        f = kalshi_fills(q, dec, X)
        if len(f):
            f["match"] = f.ticker.map(tk2m); f["all_in"] = f.fee
        verdict |= report_fills(f"first fill, ask <= {X}", f, days, payout)
        if len(f) and "settle" in dec:
            st = f.ticker.map(dict(zip(dec.ticker, dec.settle)))
            print(f"      lock-up (fill -> Kalshi settlement): median {(st - f.ts).median()/60:.0f} min, p90 {(st - f.ts).quantile(.9)/60:.0f}")
        fm = kalshi_fills(q, dec, X, per_minute=True)
        if len(fm):
            fm["match"] = fm.ticker.map(tk2m); fm["all_in"] = fm.fee
            fm["pay"] = fm.apply(payout, axis=1); fm = fm[fm.pay.notna()]
            prof = (fm.pay * fm.n - fm.price * fm.n - fm.fee).sum()
            print(f"      per-minute upper bound: {len(fm)} fills, {fm.n.sum():,.0f} contracts, profit ${prof:,.2f} (${prof/days:.2f}/day)")
    print(f"VERDICT Kalshi {sport}: {'PASS' if verdict else 'NOT WORTH TRADING'}")


# ---------------------------------------------------------------- Polymarket US
def us_study(dd, fetch):
    q = pd.read_csv(dd / "pq.csv.gz").sort_values(["cid", "ts"])
    ps = pd.read_csv(dd / "ps.csv.gz").sort_values("ts")
    pm = pd.read_csv(dd / "pm.csv.gz")
    days = (q.ts.max() - q.ts.min()) / 86400
    gb, ga = q.g_bid, q.g_ask
    q["m0"] = np.where(gb.notna() & ga.notna(), (gb + ga) / 2, np.where(gb.notna(), gb, ga))
    print(f"\n=== Polymarket US esports: {q.cid.nunique()} matches in the export, {days:.1f} days ===")
    out = []
    for cid, g in q.groupby("cid", sort=False):
        ts = g.ts.to_numpy(); m0 = g.m0.to_numpy()
        for o, pr in ((0, m0), (1, 1 - m0)):
            pr = np.nan_to_num(pr, nan=0.0)
            t = decided_at(ts, pr)
            if t is not None:
                out.append(dict(cid=cid, o=o, T=t, C=t + SUSTAIN_S, last_ts=ts[-1]))
    dec = pd.DataFrame(out).sort_values("T").groupby("cid").head(1).merge(pm, on="cid")
    # US long is global outcome 0 when side0 == 0
    dec["us_long"] = (dec.o == 0) == (dec.side0 == 0)
    print(f"decided: {len(dec)} matches; window C -> last logged row: median {(dec.last_ts - dec.C).median()/60:.1f} min, "
          f"p90 {(dec.last_ts - dec.C).quantile(.9)/60:.1f}; C -> global result seen: median "
          f"{(dec.result_ts - dec.C).median()/60:.0f} min, p90 {(dec.result_ts - dec.C).quantile(.9)/60:.0f}")
    # US settlements
    sf = dd / "us_settle.json"
    S = json.loads(sf.read_text()) if sf.exists() else {}
    if fetch:
        s = requests.Session()
        for slug in dec.slug:
            if slug not in S or S[slug] is None:
                j = get(s, f"{G}/v1/markets/{slug}/settlement")
                S[slug] = None if not j or "settlement" not in j else float(j["settlement"])
        sf.write_text(json.dumps(S))
    dec["us_long_pay"] = dec.slug.map(lambda x: S.get(x))
    dec["pay"] = np.where(dec.us_long, dec.us_long_pay, 1 - dec.us_long_pay)
    dec.loc[dec.us_long_pay.isna(), "pay"] = np.nan
    print(f"results known {dec.pay.notna().sum()}: decided side won {(dec.pay == 1).sum()}, LOST {(dec.pay == 0).sum()}, "
          f"void/fraction {((dec.pay > 0) & (dec.pay < 1)).sum()} (global says lost {((dec.result >= 0) & (dec.result != dec.o)).sum()}, "
          f"void {(dec.result == -1).sum()})")
    # price rows after C
    qq = q.merge(dec[["cid", "C", "us_long"]], on="cid")
    qq = qq[qq.ts >= qq.C].copy()
    qq["ask"] = np.where(qq.us_long, qq.us_ask, 1 - qq.us_bid)
    for X in XS:
        m = qq[qq.ask <= X + 1e-9]
        print(f"  ask <= {X}: {m.cid.nunique()} of {len(dec)} matches, {len(m)/max(len(qq),1)*100:.1f}% of post-C rows")
    print("  best US ask after C, by match: " + str(qq.groupby("cid").ask.min().describe()[["count", "25%", "50%", "75%"]].round(3).to_dict()))
    P = dict(zip(dec.cid, dec.pay))
    verdict = False
    for X in XS:
        rows = []
        for cid, g in qq.groupby("cid", sort=False):
            ts = g.ts.to_numpy(); a = g.ask.to_numpy(); lg = g.us_long.iloc[0]
            for i in np.where(a <= X + 1e-9)[0]:
                if i + 1 < len(ts) and ts[i + 1] - ts[i] <= GAP_S and a[i + 1] <= X + 1e-9:
                    t, p = ts[i + 1], a[i + 1]
                    s = ps[(ps.cid == cid) & (ps.ts <= t) & (ps.ts >= t - 30)]
                    n = US_DEFAULT
                    if len(s):
                        s = s.iloc[-1]
                        if lg and abs(s.ask - p) < 1e-6:
                            n = s.ask_size
                        elif not lg and abs((1 - s.bid) - p) < 1e-6:
                            n = s.bid_size
                    n = min(float(n), CAP)
                    if n <= 0:
                        break
                    fee = US_FEE * n * p * (1 - p)
                    rows.append(dict(match=cid, ts=t, price=p, n=n, fee_full=fee, fee_reb=US_REBATE * fee,
                                     sized=n != US_DEFAULT))
                    break
        f = pd.DataFrame(rows)
        if len(f):
            print(f"  [US size measured on {f.sized.mean()*100:.0f}% of fills; else {US_DEFAULT:.0f} contracts]")
            st = f.match.map(dict(zip(dec.cid, dec.result_ts)))
            for lab, col in (("rebated fee", "fee_reb"), ("full fee", "fee_full")):
                ok = report_fills(f"first fill, ask <= {X}, {lab}", f, days, lambda x: P.get(x.match), cost_col=col)
                verdict |= ok and col == "fee_reb"
            print(f"      lock-up proxy (fill -> global result seen): median {(st - f.ts).median()/60:.0f} min, p90 {(st - f.ts).quantile(.9)/60:.0f}")
        else:
            print(f"  first fill, ask <= {X}: no fills")
    print(f"VERDICT Polymarket US esports: {'PASS' if verdict else 'NOT WORTH TRADING'}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("data_dir")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--only", choices=["esp", "ten", "us"])
    a = ap.parse_args()
    dd = Path(a.data_dir)
    for sport in ("esp", "ten"):
        if a.only in (None, sport) and (dd / f"lag_{sport}.csv.gz").exists():
            kalshi_study(dd, sport, a.fetch)
    if a.only in (None, "us") and (dd / "pq.csv.gz").exists():
        us_study(dd, a.fetch)
