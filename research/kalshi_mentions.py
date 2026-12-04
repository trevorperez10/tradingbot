"""Kalshi mention markets vs base rates (research only; data from research/kalshi_mentions_fetch.py).

    .venv/bin/python research/kalshi_mentions.py run /var/tmp/kalshi_mentions      # report.txt in that folder

Question: are Kalshi "mention" markets (will speaker X say word W during event E) mispriced against the word's own
base rate, by enough for a taker to profit after the fee and spread?

RULE (fixed before any candle was fetched or any outcome was looked at; hash recorded in the report and in the
shared notes; never changed after looking):

Universe. Series in category "Mentions" (or "MENTION" in the ticker), from `/series`. Markets with result "yes" or
"no" only (voids / scalars dropped); words containing "qualify" (the "event does not qualify" leg) dropped. A market's
word = `custom_strike.Word` (else `yes_sub_title`), normalised: lower case, whitespace collapsed, stripped. Nothing
else is merged ("Ukraine" and "Ukraine / Ukrainian" are different words; "China (5+ times)" is its own word).

Anchor. A(event) = the earliest `close_time` among the event's markets. Markets close early when the word is said,
so A is at or shortly after the event starts. (Using it only times the decision; it doesn't say which words hit.)

Decision times. D24 = A - 24h and D3 = A - 3h. The quote is the last hourly candle ending at or before D (Kalshi omits
unchanged hours, so the last candle is carried forward), for a market open at D. A quote counts only with
bid >= 0.01, ask <= 0.99 and ask - bid <= 0.10.

Base rate (no look-ahead). For market (series s, word w) at decision D: earlier markets of the same s and w whose
close_time < D give n tries and h hits. Prior mean m = the YES rate of all markets of series s with close_time < D
(if fewer than 20 such markets, the YES rate of all mention markets with close_time < D). Fair q = (h + 2m)/(n + 2).
A market is eligible only with n >= 3.

Trades. 1 contract, held to settlement. YES at the candle ask a: fee 0.07 x f x a(1-a) (f = the series
`fee_multiplier`, unrounded per contract), edge = q / (a + fee) - 1. NO at 1 - bid (c = 1 - b), fee on c, edge =
(1 - q)/(c + fee) - 1. A variant trades when edge >= e. Grid: D in {D24, D3} x side {YES, NO} x e in {5%, 10%, 20%,
40%} = 16 variants. At most one trade per market per variant.

Measure. ROI = sum P&L / sum cost, pooled over trades, standard error clustered by event. Never one vote per event.

Split. Trade window: events with A in [WINDOW_START, WINDOW_END). Base rates use every earlier market (from the start
of the series). Train = events with A < SPLIT, test = A >= SPLIT. The test "halves" split test events at the median A.

Pick and pass. Pick the variant with the best train t among those with >= 30 train events with a trade. PASS needs, on
test: t >= 3, both halves positive, and at least 10 test events with a losing trade (no zero-loss passes). The report
also gives the 95% Clopper-Pearson upper bound on the per-trade loss rate vs the break-even loss rate (1 - mean cost
per contract incl. fee). Anything else: NOT SUPPORTED.

Descriptive (no verdict): calibration of the mid by price bucket at D24 / D3 (market YES rate vs mean mid, event-
clustered SE); Brier of mid vs base rate on eligible markets; word classes by base rate (n >= 5: "catchphrase" h/n >=
0.8, "rare" h/n <= 0.2, "middle"; "new" n = 0; "few" 1-4): calibration and the ROI of every YES-at-ask and every
NO-at-1-bid in the class; the same by series group (tags: Earnings / Sports / Politicians or Trump / other);
capacity from market volumes and candle volume after the decision.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import math

def _t(s: str) -> float:
    return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()


WINDOW_START = _t("2026-06-01")
WINDOW_END = _t("2026-11-30")
SPLIT = _t("2026-08-20")
DECISIONS = {"D24": 24 * 3600, "D3": 3 * 3600}
EDGES = (0.05, 0.10, 0.20, 0.40)
K_PRIOR = 2.0
MIN_N = 3
MIN_TRAIN_EVENTS = 30


def norm(w) -> str:
    return " ".join(str(w or "").lower().split())


def load_markets(outdir: Path) -> pd.DataFrame:
    ser = pd.read_parquet(outdir / "series.parquet")
    fs = sorted((outdir / "markets").glob("*.parquet"))
    df = pd.concat([pd.read_parquet(f) for f in fs if f.stat().st_size > 0], ignore_index=True)
    df = df[df.result.isin(["yes", "no"]) & df.close_ts.notna()].copy()
    df["w"] = df.word.map(norm)
    df = df[~df.w.str.contains("qualify")]
    df["anchor_ts"] = df.groupby("event_ticker").close_ts.transform("min")
    df = df.merge(ser[["series", "fee_multiplier", "tags"]], on="series", how="left")
    df["fee_multiplier"] = df.fee_multiplier.fillna(1.0).astype(float)
    df["y"] = (df.result == "yes").astype(int)
    return df.reset_index(drop=True)


def trade_window(df: pd.DataFrame) -> pd.DataFrame:
    return df[(df.anchor_ts >= WINDOW_START) & (df.anchor_ts < WINDOW_END)]


def base_rates(df: pd.DataFrame, cand: pd.DataFrame, d_ts: pd.Series) -> pd.DataFrame:
    """n, h, m, q for each candidate row at its decision time (strictly earlier closes only)."""
    out = np.full((len(cand), 3), np.nan)
    by_sw = {k: (g.close_ts.values, g.y.values) for k, g in df.sort_values("close_ts").groupby(["series", "w"])}
    by_s = {k: (g.close_ts.values, np.cumsum(g.y.values)) for k, g in df.sort_values("close_ts").groupby("series")}
    allc = df.sort_values("close_ts")
    all_ts, all_cum = allc.close_ts.values, np.cumsum(allc.y.values)
    for i, (s, w, d) in enumerate(zip(cand.series.values, cand.w.values, d_ts.values)):
        ts, ys = by_sw.get((s, w), (np.array([]), np.array([])))
        k = np.searchsorted(ts, d, side="left")
        n, h = k, ys[:k].sum()
        sts, scum = by_s[s]
        j = np.searchsorted(sts, d, side="left")
        if j >= 20:
            m = scum[j - 1] / j
        else:
            j2 = np.searchsorted(all_ts, d, side="left")
            m = all_cum[j2 - 1] / j2 if j2 else 0.5
        out[i] = (n, h, m)
    r = pd.DataFrame(out, columns=["n", "h", "m"], index=cand.index)
    r["q"] = (r.h + K_PRIOR * r.m) / (r.n + K_PRIOR)
    return r


def load_candles(outdir: Path, tickers: set) -> pd.DataFrame:
    fs = sorted((outdir / "candles").glob("*.parquet"))
    c = pd.concat([pd.read_parquet(f) for f in fs], ignore_index=True)
    return c[c.ticker.isin(tickers)].sort_values(["ticker", "ts"])


def quotes_at(cand: pd.DataFrame, cdl: pd.DataFrame, dname: str, dsec: int) -> pd.DataFrame:
    d = cand.anchor_ts - dsec
    q = cand.assign(d_ts=d)
    q = q[(q.open_ts <= q.d_ts)]
    left = q[["ticker", "d_ts"]].rename(columns={"d_ts": "ts"}).sort_values("ts")
    right = cdl[["ticker", "ts", "ask", "bid", "volume"]].sort_values("ts")
    left["ts"] = left.ts.astype("int64")
    right = right.assign(ts=right.ts.astype("int64"))
    mg = pd.merge_asof(left, right, on="ts", by="ticker", direction="backward")
    q = q.merge(mg[["ticker", "ask", "bid"]], on="ticker", how="left")
    # volume traded on the market in the 6h after D (capacity)
    after = cdl.merge(q[["ticker", "d_ts"]], on="ticker")
    after = after[(after.ts > after.d_ts) & (after.ts <= after.d_ts + 6 * 3600)]
    q = q.merge(after.groupby("ticker").volume.sum().rename("vol6h"), on="ticker", how="left")
    q["vol6h"] = q.vol6h.fillna(0)
    q["valid"] = (q.bid >= 0.01) & (q.ask <= 0.99) & ((q.ask - q.bid) <= 0.10 + 1e-9)
    q["dname"] = dname
    return q


def fee(p, f):
    return 0.07 * f * p * (1 - p)


def trades(q: pd.DataFrame, side: str, e: float | None) -> pd.DataFrame:
    q = q[q.valid]
    if side == "YES":
        cost = q.ask + fee(q.ask, q.fee_multiplier)
        pay = q.y
        fair = q.q
    else:
        c = 1 - q.bid
        cost = c + fee(c, q.fee_multiplier)
        pay = 1 - q.y
        fair = 1 - q.q
    t = q.assign(cost=cost, pay=pay, edge=fair / cost - 1)
    if e is not None:
        t = t[t.edge >= e]
    return t.assign(pnl=t.pay - t.cost)


def roi(t: pd.DataFrame) -> dict:
    if len(t) == 0:
        return {"trades": 0, "events": 0, "cost": 0.0, "pnl": 0.0, "roi": np.nan, "se": np.nan, "t": np.nan}
    g = t.groupby("event_ticker").agg(p=("pnl", "sum"), c=("cost", "sum"))
    P, C, n = g.p.sum(), g.c.sum(), len(g)
    r = P / C
    resid = g.p - r * g.c
    se = np.sqrt((resid ** 2).sum() * n / max(n - 1, 1)) / C if n > 1 else np.nan
    return {"trades": len(t), "events": n, "cost": C, "pnl": P, "roi": r, "se": se,
            "t": r / se if se and se > 0 else np.nan}


def cp_upper(k: int, n: int, a: float = 0.025) -> float:
    """Clopper-Pearson upper bound: p with P(X <= k | n, p) = a (bisection on the binomial cdf)."""
    if k >= n:
        return 1.0
    def cdf(p):
        lp, lq = math.log(p), math.log1p(-p)
        return sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq)
                   for i in range(k + 1))
    lo, hi = 1e-12, 1 - 1e-12
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if cdf(mid) > a else (lo, mid)
    return hi


def loss_check(t: pd.DataFrame) -> dict:
    n = len(t)
    losses = int((t.pay == 0).sum())
    ub = cp_upper(losses, n) if n else 1.0
    be = 1 - t.cost.mean() if n else np.nan
    ev_loss = t[t.pay == 0].event_ticker.nunique()
    return {"losses": losses, "loss_rate": losses / n if n else np.nan, "ub95": ub, "breakeven": be,
            "events_with_loss": ev_loss}


def calib(q: pd.DataFrame, by: str = "bucket") -> pd.DataFrame:
    q = q[q.valid].copy()
    q["mid"] = (q.ask + q.bid) / 2
    rows = []
    for k, g in q.groupby(by, observed=True):
        e = g.groupby("event_ticker").agg(y=("y", "sum"), mid=("mid", "sum"), n=("y", "size"))
        N = e.n.sum()
        resid = e.y - e.mid
        se = np.sqrt((resid ** 2).sum()) / N if len(e) > 1 else np.nan
        rows.append({by: k, "markets": int(N), "events": len(e), "mean_mid": e.mid.sum() / N,
                     "yes_rate": e.y.sum() / N, "diff": (e.y.sum() - e.mid.sum()) / N, "se": se})
    return pd.DataFrame(rows)


def fmt(df: pd.DataFrame) -> str:
    return df.to_string(index=False, float_format=lambda x: f"{x:.4f}")


def group_of(tags: str) -> str:
    t = str(tags or "")
    if "Earnings" in t:
        return "earnings"
    if "Sports" in t:
        return "sports"
    if "Politicians" in t or "Trump" in t:
        return "politicians"
    return "other"


def word_class(n, h):
    if n == 0:
        return "new"
    if n < 5:
        return "few(1-4)"
    r = h / n
    return "catchphrase" if r >= 0.8 else "rare" if r <= 0.2 else "middle"


def run(outdir: Path) -> None:
    rule_hash = hashlib.sha256(__doc__.encode()).hexdigest()[:8]
    lines = [f"Kalshi mention markets: rule hash {rule_hash}", ""]
    fails = json.loads((outdir / "failures.json").read_text())
    mfails = json.loads((outdir / "market_failures.json").read_text())
    assert not fails and not mfails, "download failures: finish the fetch first"
    df = load_markets(outdir)
    win = trade_window(df).copy()
    cdl = load_candles(outdir, set(win.ticker))
    lines.append(f"settled mention markets {len(df):,} on {df.event_ticker.nunique():,} events, "
                 f"{df.series.nunique()} series; trade window {len(win):,} markets on "
                 f"{win.event_ticker.nunique():,} events; markets with candles {cdl.ticker.nunique():,}")
    lines.append(f"window volume {win.volume.sum():,.0f} contracts; median a market {win.volume.median():,.0f}, "
                 f"p75 {win.volume.quantile(.75):,.0f}; per event median {win.groupby('event_ticker').volume.sum().median():,.0f}")
    lines.append("")
    qs = {}
    for dn, dsec in DECISIONS.items():
        q = quotes_at(win, cdl, dn, dsec)
        br = base_rates(df, q, q.d_ts)
        q = pd.concat([q, br], axis=1)
        q["train"] = q.anchor_ts < SPLIT
        q["group"] = q.tags.map(group_of)
        q["wclass"] = [word_class(n, h) for n, h in zip(q.n, q.h)]
        qs[dn] = q
        lines.append(f"{dn}: {len(q):,} markets open, {int(q.valid.sum()):,} with a valid quote, "
                     f"{int((q.valid & (q.n >= MIN_N)).sum()):,} eligible (n >= {MIN_N}); median vol 6h after D "
                     f"{q[q.valid].vol6h.median():,.0f}, p75 {q[q.valid].vol6h.quantile(.75):,.0f}")
    lines.append("")
    # grid
    res = []
    for dn, q in qs.items():
        el = q[q.n >= MIN_N]
        for side in ("YES", "NO"):
            for e in EDGES:
                t = trades(el, side, e)
                tr, te = roi(t[t.train]), roi(t[~t.train])
                res.append({"variant": f"{dn} {side} e>={e:.0%}", "dn": dn, "side": side, "e": e,
                            **{f"tr_{k}": v for k, v in tr.items() if k in ("events", "trades", "roi", "t")},
                            **{f"te_{k}": v for k, v in te.items() if k in ("events", "trades", "roi", "t")}})
    g = pd.DataFrame(res)
    lines += ["Grid (train | test): ROI pooled, t clustered by event", fmt(g.drop(columns=["dn", "side", "e"])), ""]
    ok = g[g.tr_events >= MIN_TRAIN_EVENTS]
    if len(ok) == 0:
        lines.append("No variant has enough train events: NOT SUPPORTED")
    else:
        pick = ok.sort_values("tr_t", ascending=False).iloc[0]
        q = qs[pick.dn]
        t = trades(q[q.n >= MIN_N], pick.side, pick.e)
        tt = t[~t.train]
        med = tt.anchor_ts.median()
        h1, h2 = roi(tt[tt.anchor_ts < med]), roi(tt[tt.anchor_ts >= med])
        te = roi(tt)
        lc = loss_check(tt)
        passed = (te["t"] >= 3) and h1["roi"] > 0 and h2["roi"] > 0 and lc["events_with_loss"] >= 10
        lines += [f"PICK {pick.variant}: train ROI {pick.tr_roi:+.2%} (t {pick.tr_t:.2f}, {int(pick.tr_events)} events)",
                  f"  test ROI {te['roi']:+.2%} +/- {te['se']:.2%} (t {te['t']:.2f}), {te['trades']} trades on "
                  f"{te['events']} events, cost ${te['cost']:.2f}",
                  f"  test halves {h1['roi']:+.2%} (t {h1['t']:.2f}) / {h2['roi']:+.2%} (t {h2['t']:.2f})",
                  f"  losses {lc['losses']} ({lc['loss_rate']:.1%}, 95% UB {lc['ub95']:.1%}) vs break-even "
                  f"{lc['breakeven']:.1%}; events with a loss {lc['events_with_loss']}",
                  f"VERDICT: {'PASS' if passed else 'NOT SUPPORTED'}", ""]
        if pick.tr_events and len(t[t.train]):
            lct = loss_check(t[t.train])
            lines.append(f"  (train losses {lct['losses']}, UB {lct['ub95']:.1%} vs break-even {lct['breakeven']:.1%})")
    lines.append(f"Positive in test: {(g.te_roi > 0).sum()} of {len(g)} variants; train: {(g.tr_roi > 0).sum()}")
    lines.append("")
    # descriptive
    bins = [0, .02, .05, .10, .20, .35, .50, .65, .80, .90, .95, .98, 1.0]
    for dn, q in qs.items():
        q = q.copy()
        q["bucket"] = pd.cut((q.ask + q.bid) / 2, bins)
        lines += [f"Calibration of the mid at {dn} (all window markets with a valid quote)", fmt(calib(q)), ""]
        el = q[q.valid & (q.n >= MIN_N)]
        mid = (el.ask + el.bid) / 2
        lines.append(f"Brier on eligible markets at {dn} ({len(el):,}): mid {((mid - el.y) ** 2).mean():.4f}, "
                     f"base rate q {((el.q - el.y) ** 2).mean():.4f}, series prior m {((el.m - el.y) ** 2).mean():.4f}")
        lines.append("")
        for col in ("wclass", "group"):
            rows = []
            for k, gq in q[q.valid].groupby(col):
                c = calib(gq.assign(one=1), "one").iloc[0]
                y, nn = roi(trades(gq, "YES", None)), roi(trades(gq, "NO", None))
                rows.append({col: k, "markets": c.markets, "events": c.events, "mean_mid": c.mean_mid,
                             "yes_rate": c.yes_rate, "diff": c["diff"], "se": c.se,
                             "YES_roi": y["roi"], "YES_t": y["t"], "NO_roi": nn["roi"], "NO_t": nn["t"]})
            lines += [f"By {col} at {dn}: calibration and every YES-at-ask / NO-at-1-bid", fmt(pd.DataFrame(rows)), ""]
        # bucket x word class ROI for the cheap / dear tails
        rows = []
        for (b, wc), gq in q[q.valid].groupby(["bucket", "wclass"], observed=True):
            y, nn = roi(trades(gq, "YES", None)), roi(trades(gq, "NO", None))
            if y["events"] >= 10:
                rows.append({"bucket": str(b), "wclass": wc, "markets": y["trades"], "events": y["events"],
                             "yes_rate": gq.y.mean(), "mean_mid": ((gq.ask + gq.bid) / 2).mean(),
                             "YES_roi": y["roi"], "YES_t": y["t"], "NO_roi": nn["roi"], "NO_t": nn["t"]})
        lines += [f"By price bucket x word class at {dn} (>= 10 events)", fmt(pd.DataFrame(rows)), ""]
    # series volume
    top = df.groupby("series").agg(markets=("ticker", "size"), events=("event_ticker", "nunique"),
                                   volume=("volume", "sum")).sort_values("volume", ascending=False).head(15)
    lines += ["Top series by settled volume (contracts)", top.to_string(), ""]
    text = "\n".join(lines)
    (outdir / "report.txt").write_text(text)
    print(text)


if __name__ == "__main__":
    cmd, out = sys.argv[1], Path(sys.argv[2])
    if cmd == "hash":
        print(hashlib.sha256(__doc__.encode()).hexdigest()[:8])
    else:
        run(out)
