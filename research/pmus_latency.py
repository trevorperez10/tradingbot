"""How much does reacting faster than a 1.5s poll add to the Polymarket US gap strategy? Descriptive, read-only.

    python research/pmus_latency.py MM_DB PMUS_DB          # snapshots of the server's mm.db and pmus.db

Measurement FIXED Dec 4 2026 before this script ran on any data (descriptive: no pass rule; it decides whether to
build a WebSocket version of the trader in shadow, which is the user's call either way):

Data: mm.db's sub-second log (global best prices per change, US top-5 book per change, receive time on the server)
for linked esports matches, while both feeds were connected; live intervals (first to last `live = 1` row) and
results from pmus.db.

Gap: the frozen pmus_score thresholds on the sub-second data: match live on US; global mid for the team (its own
token, spread <= 4c, mid 5-95%) >= 35%; US spread <= 6c, team's US ask 5-95c, US market open; fair / cost_of(ask) - 1
>= 4% (rebated fee). Signal t0 = the first moment of a gap, at most one per team per 5 minutes (as the trader).
Episode = from a gap's start to the first moment it's gone (for duration only).

At each delay d in DELAYS after t0, the order would buy at the trader's limit L = limit_cost(fair(t0), ask(t0))
(<= ask + 2c, still +4%): fillable if the US ask at t0 + d is <= L; contracts = size at prices <= L in the 5 kept
levels; price paid = that ask (best level; deeper levels ignored for the value). Measures per signal and d:
- fillable (share of signals); contracts on offer at <= L (median);
- left60 = team's global mid 60s after t0 + d (last valid one at or before, within 30s; else the result if the match
  ended) / cost - 1;
- held = result payout (1 / 0, void 0.5) / cost - 1, settled matches only;
- dollars at a $5 order: min($5, contracts x cost) x held (and x left60).
Pooled over signals, standard errors clustered by match. Never one vote per match.

Poll model (today's trader): the 1.5s poll looks at t0 + u, u on a 0.15s grid in [0, 1.5) (10 phases, averaged; a
fill needs the gap still there at t0 + u), and the order arrives POLL_RTT (0.3s) later. Fast model: order arrives at
t0 + FAST_D (0.25s: ~0.05s feed + the ~0.2s order round trip seen in live orders). The headline is fast - poll,
paired per signal, held $ at $5 and its clustered SE, plus $/day over the logged span.

Check against reality: for each live order in pmus_orders, the latest sub-second signal on that team in the 10s
before the order's ts gives an observed reaction time (ts - t0), compared with the poll model's.

Caveats written before running: receive times include each feed's ~45ms delay (equal on both, so delays are
relative); the poll model ignores the event list's own staleness (0-2s, which makes the poll look better than it
is); other traders taking the asks faster than us aren't visible beyond what the book shows; best-level price only.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mm_sim  # noqa: E402
import pmus_score as S  # noqa: E402
from pmus_trader import limit_cost  # noqa: E402

DELAYS = (0.0, 0.1, 0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0)
POLL_S, POLL_PHASES, POLL_RTT, FAST_D = 1.5, 10, 0.3, 0.25
ORDER_USD, LOOKBACK_S = 5.0, 10.0
EPS = 1e-9


def clustered(x: np.ndarray, groups: np.ndarray) -> tuple[float, float, int]:
    """Mean of x and its standard error clustered by group."""
    ok = ~np.isnan(x)
    x, groups = x[ok], groups[ok]
    if len(x) == 0:
        return math.nan, math.nan, 0
    m = x.mean()
    s = pd.Series(x - m).groupby(groups).sum().to_numpy()
    g = len(s)
    se = math.sqrt(g / max(g - 1, 1) * (s ** 2).sum()) / len(x)
    return m, se, g


def ratio(num: np.ndarray, den: np.ndarray, groups: np.ndarray) -> tuple[float, float, int]:
    """sum(num) / sum(den) with a delta-method SE clustered by group (pooled return on cost)."""
    ok = ~(np.isnan(num) | np.isnan(den)) & (den > 0)
    num, den, groups = num[ok], den[ok], groups[ok]
    if den.sum() <= 0:
        return math.nan, math.nan, 0
    r = num.sum() / den.sum()
    s = pd.Series(num - r * den).groupby(groups).sum().to_numpy()
    g = len(s)
    se = math.sqrt(g / max(g - 1, 1) * (s ** 2).sum()) / den.sum()
    return r, se, g


class View:
    """Team j of one match: global fair, US book, live and feed-up checks."""

    def __init__(self, m: mm_sim.Match, j: int, live: tuple[float, float]):
        self.t, self.m, self.live = mm_sim.Team(m, j), m, live

    def gap(self, t: float) -> tuple[float, float] | None:
        """(fair, ask) if the frozen gap condition holds at t."""
        if not (self.live[0] <= t <= self.live[1]) or not mm_sim.is_up(self.m.up, t):
            return None
        fair = self.t.fair(t)
        if fair is None or fair < S.MIN_FAIR:
            return None
        state, levels, ask = self.t.book(t)
        if state != "MARKET_STATE_OPEN" or ask is None or not levels or not 0.05 <= ask <= 0.95:
            return None
        if ask - levels[0][0] > S.MAX_US_SPREAD + EPS or fair / S.cost_of(ask) - 1 < S.MIN_EDGE:
            return None
        return fair, ask

    def offer(self, t: float, limit: float) -> tuple[float | None, float]:
        """(best ask if <= limit, contracts at prices <= limit) at t."""
        if not mm_sim.is_up(self.m.up, t):
            return None, 0.0
        i = bisect.bisect_right(self.t.us_ts, t) - 1
        if i < 0:
            return None, 0.0
        state, bids, asks = self.t.us_rows[i]
        if state != "MARKET_STATE_OPEN":
            return None, 0.0
        bl, al = json.loads(bids or "[]"), json.loads(asks or "[]")
        lv = [(p, q) for p, q in al] if self.t.long else [(round(1 - p, 4), q) for p, q in bl]
        lv = [(p, q) for p, q in lv if p <= limit + EPS]
        if not lv:
            return None, 0.0
        return min(p for p, _ in lv), float(sum(q for _, q in lv))

    def value_at(self, t: float) -> float | None:
        """Team's global mid at t (last valid within 30s before), else None."""
        i = bisect.bisect_right(self.t.g_ts, t) - 1
        while i >= 0 and self.t.g_ts[i] >= t - 30:
            v = self.t.fair(self.t.g_ts[i])
            if v is not None:
                return v
            i -= 1
        return None


def team_signals(v: View) -> tuple[list[float], list[float], list[float]]:
    """Signal times (5-min cooldown), episode durations and every episode start for one team."""
    times = sorted(set(v.t.g_ts) | set(v.t.us_ts))
    times = [t for t in times if v.live[0] <= t <= v.live[1]]
    sig, durs, starts, on, since, last = [], [], [], False, None, -math.inf
    for t in times:
        g = v.gap(t) is not None
        if g and not on:
            on, since = True, t
            starts.append(t)
            if t - last >= S.COOLDOWN_S:
                sig.append(t)
                last = t
        elif not g and on:
            on = False
            durs.append(t - since)
    return sig, durs, starts


def measure(v: View, t0: float, payout: float | None, last_ts: float) -> dict:
    fair0, ask0 = v.gap(t0)
    lim = limit_cost(fair0, ask0)
    row = {"t0": t0, "fair": fair0, "ask0": ask0, "limit": lim}

    def at(d: float, need_gap_at: float | None = None) -> dict:
        none = {"fill": 0.0, "n": 0.0, "held": math.nan, "left60": math.nan, "usd": 0.0,
                "pnl": 0.0 if payout is not None else math.nan, "pnl60": 0.0}
        if lim is None or (need_gap_at is not None and v.gap(need_gap_at) is None):
            return none
        ask, n = v.offer(t0 + d, lim)
        if ask is None or n <= 0:
            return none
        c = S.cost_of(ask)
        later = v.value_at(t0 + d + 60)
        if later is None and payout is not None and last_ts < t0 + d + 60:
            later = payout
        held = payout / c - 1 if payout is not None else math.nan
        left = later / c - 1 if later is not None else math.nan
        usd = min(ORDER_USD, n * c)
        return {"fill": 1.0, "n": n, "held": held, "left60": left, "usd": usd,
                "pnl": usd * held if payout is not None else math.nan, "pnl60": usd * left if later is not None else math.nan}

    for d in DELAYS:
        for k, x in at(d).items():
            row[f"{k}@{d}"] = x
    fast = at(FAST_D)
    polls = [at(u + POLL_RTT, need_gap_at=t0 + u) for u in np.arange(POLL_PHASES) * POLL_S / POLL_PHASES]
    for k in fast:
        row[f"{k}@fast"] = fast[k]
        vals = [p[k] for p in polls]
        row[f"{k}@poll"] = float(np.nanmean(vals)) if not all(math.isnan(x) for x in vals) else math.nan
    return row


def live_intervals(pmus_db: str) -> dict[str, tuple[float, float]]:
    con = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT cid, MIN(ts), MAX(ts) FROM pmus_quotes WHERE live = 1 GROUP BY cid").fetchall()
    finally:
        con.close()
    return {c: (a, b) for c, a, b in rows}


def reaction_check(pmus_db: str, sigs: pd.DataFrame) -> pd.DataFrame:
    """Observed delay from a sub-second gap start to each live order."""
    con = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True)
    try:
        o = pd.read_sql_query("SELECT ts, cid, side, status, qty, fill_qty, latency_ms FROM pmus_orders WHERE mode = 'live'", con)
    finally:
        con.close()
    if o.empty or sigs.empty:
        return pd.DataFrame()
    starts = sigs[["cid", "team", "ep_start"]].drop_duplicates()
    out = []
    for r in o.itertuples():
        s = starts[(starts["cid"] == r.cid) & (starts["team"] == r.side) & (starts["ep_start"] <= r.ts) & (starts["ep_start"] >= r.ts - LOOKBACK_S)]
        if len(s):
            out.append({"cid": r.cid, "react": r.ts - s["ep_start"].max(), "rtt": (r.latency_ms or math.nan) / 1000,
                        "fill_frac": (r.fill_qty or 0) / r.qty if r.qty else math.nan})
    return pd.DataFrame(out)


def run(mm_db: str, pmus_db: str) -> str:
    live = live_intervals(pmus_db)
    matches = mm_sim.load(mm_db, pmus_db, settled_only=False)
    rows, durs, eps = [], [], []
    for m in matches:
        if m.cid not in live:
            continue
        for j in (0, 1):
            v = View(m, j, live[m.cid])
            pay = None if m.result is None else (0.5 if m.result == -1 else float(m.result == j))
            sig, d, starts = team_signals(v)
            durs += d
            eps += [{"cid": m.cid, "team": j, "ep_start": t} for t in starts]
            last_ts = max(v.t.g_ts[-1] if v.t.g_ts else 0, v.t.us_ts[-1] if v.t.us_ts else 0)
            for t0 in sig:
                r = measure(v, t0, pay, last_ts)
                r.update(cid=m.cid, team=j, settled=pay is not None)
                rows.append(r)
    df = pd.DataFrame(rows)
    if df.empty:
        return "no signals"
    out = []
    span_days = (df["t0"].max() - df["t0"].min()) / 86400
    durs = np.array(durs)
    out.append(f"{len(df)} signals on {df['cid'].nunique()} matches ({df['settled'].sum()} on settled matches), "
               f"{span_days:.2f} days of signals; {len(durs)} gap episodes")
    out.append(f"episode length: median {np.median(durs):.2f}s, p25 {np.percentile(durs, 25):.2f}s, p75 {np.percentile(durs, 75):.2f}s, "
               f"p90 {np.percentile(durs, 90):.1f}s; under 0.25s {np.mean(durs < 0.25):.0%}, under 1.5s {np.mean(durs < 1.5):.0%}")
    g = df["cid"].to_numpy()
    st = df[df["settled"]]
    gs = st["cid"].to_numpy()
    out.append("\ndelay   fillable  contracts(med)  left60 (per $)     held (per $, settled)   $ at $5 held / signal")
    for d in list(DELAYS) + ["fast", "poll"]:
        k = f"@{d}"
        fill = df[f"fill{k}"].mean()
        nmed = df.loc[df[f"fill{k}"] > 0, f"n{k}"].median() if f"n{k}" in df else math.nan
        l = ratio((df[f"left60{k}"] * df[f"usd{k}"]).to_numpy(float), df[f"usd{k}"].to_numpy(float), g)
        h = ratio((st[f"held{k}"] * st[f"usd{k}"]).to_numpy(float), st[f"usd{k}"].to_numpy(float), gs)
        p = clustered(st[f"pnl{k}"].to_numpy(float), gs)
        out.append(f"{str(d):>6}  {fill:7.0%}  {nmed:12.1f}  {l[0]:+7.2%} ± {l[1]:.2%}   {h[0]:+7.2%} ± {h[1]:.2%}        "
                   f"${p[0]:+.3f} ± {p[1]:.3f}")
    diff = (st["pnl@fast"] - st["pnl@poll"]).to_numpy(float)
    dm, dse, dg = clustered(diff, gs)
    d60 = (df["pnl60@fast"] - df["pnl60@poll"]).to_numpy(float)
    m60, se60, _ = clustered(d60, g)
    per_day = len(df) / span_days if span_days > 0 else math.nan
    out.append(f"\nfast ({FAST_D}s) - poll (1.5s + {POLL_RTT}s): fillable {df['fill@fast'].mean() - df['fill@poll'].mean():+.0%}; "
               f"held ${dm:+.3f} ± {dse:.3f} a signal ({dg} settled matches), left60 ${m60:+.3f} ± {se60:.3f}")
    out.append(f"~{per_day:.0f} signals a day -> held ${dm * per_day:+.2f} ± {dse * per_day:.2f} a day, "
               f"left60 ${m60 * per_day:+.2f} ± {se60 * per_day:.2f} a day, at a $5 order")
    rc = reaction_check(pmus_db, pd.DataFrame(eps))
    if len(rc):
        out.append(f"\nlive orders matched to a sub-second gap start within {LOOKBACK_S:.0f}s: {len(rc)}; reaction (order ts - gap start) "
                   f"median {rc['react'].median():.2f}s, p25 {rc['react'].quantile(.25):.2f}s, p75 {rc['react'].quantile(.75):.2f}s; "
                   f"order round trip median {rc['rtt'].median():.2f}s; mean fill {rc['fill_frac'].mean():.0%}")
        out.append(f"poll model's mean delay: {POLL_S / 2 - POLL_S / POLL_PHASES / 2 + POLL_RTT:.2f}s")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("mm_db")
    ap.add_argument("pmus_db")
    a = ap.parse_args(argv)
    print(run(a.mm_db, a.pmus_db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
