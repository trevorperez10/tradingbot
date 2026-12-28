"""Short-term reversal on Polymarket US: does buying a gap that opened because the US price dropped, while global stood
still, beat buying the other gaps? Backtest on the sub-second log. Read-only, no orders.

    python research/pmus_reversal.py count OUT      # signals per class only, no prices after the signal, no results
    python research/pmus_reversal.py run OUT        # the test; OUT is written by research/pmus_reversal_fetch.py

RULE (fixed Dec 26 2026, before any data for it was downloaded or any outcome by class was computed.)
Known beforehand: pmus_orderflow.py (Dec 2-6) found ~86% of gap episodes start on a global update and 67% end with
global moving back; the live trader's total result over the test period (about +4% +/- 4) is known, its split by class is not.
Idea: a US price drop that global doesn't confirm is a liquidity shock and should revert; a gap made by a global jump is
partly global noise.

Sample: esports matches in mm_links with start_ts >= 2026-12-07 00:00 UTC (after the order-flow study's data), live on US,
settled in pmus.db. Only while both feeds were connected.
Gap start t0: the first moment the frozen gap condition holds for a team (research/pmus_latency.View.gap: global mid
5-95% and >= 35%, global spread <= 4c, US market open, US spread <= 6c, ask 5-95c, fair / cost(ask) - 1 >= 4% at the
rebated fee), after a moment it didn't.
Classes, from the 10s before t0 (dA = ask(t0 - 10) - ask(t0), dF = fair(t0) - fair(t0 - 10)):
- REVERSAL: dA >= 2c and |dF| <= 0.5c.
- OTHER: every other gap start, including those with no valid price 10s earlier.
Each class is its own strategy: at most one signal per team per 300s and 20 fills a team, counted within the class.
Order: arrives 0.7s after t0 (the live trader's median reaction); limit = pmus_trader.limit_cost(fair, ask at t0). Fills
the levels at or under the limit in the US book at that moment, up to $5 before fees; no level there = no fill.
Cost = price + the FULL fee 0.0695 x p x (1 - p) (the 70% rebate ends Dec 31 2026, so any use would pay it).
Primary measure M30 = contracts x (mark(fill + 1800s) - price - fee), mark = that team's last global mid with spread <= 4c
at or before then (the last mark if the log ended). Pooled over dollars, errors clustered by match.
Second measure: held to the result (void 50c). R = held - M30.

SUPPORTED needs all of:
1. REVERSAL M30 ROI > 0 with t >= 3.0 on 100+ matches;
2. both halves of its matches (split at the median start) M30 > 0;
3. REVERSAL M30 ROI minus OTHER M30 ROI > 0 with t >= 2.0 (one regression-style difference, clustered by match);
4. R ROI t > -2.0 for REVERSAL;
5. REVERSAL M30 >= $2 a day.
Fewer than 100 REVERSAL matches: INCONCLUSIVE. Anything else: NOT SUPPORTED. SUPPORTED earns a forward paper test, no more.
Descriptive only, never the verdict: look-back 5 / 30s, delay 0.25 / 1.5s, drop >= 1 / 3c, the rebated fee, markouts at
60 / 300s, and our own real fills split by the same classes (real evidence, reported apart).
Caveats: one period, ~20 days; the same log was used for the maker tests; other traders racing for the same contracts and
quotes that vanish aren't modelled (real orders got ~34% of the contracts they asked for); M30 trusts global's price.
END RULE
"""

from __future__ import annotations

import json
import math
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mm_sim  # noqa: E402
import pmus_score as S  # noqa: E402
from pmus_trader import limit_cost  # noqa: E402

LOOK, DROP, FLAT, DELAY, ORDER_USD = 10.0, 0.02, 0.005, 0.7, 5.0
MIN_MATCHES, T_MAIN, T_DIFF, T_CALIB, MIN_PER_DAY = 100, 3.0, 2.0, -2.0, 2.0
EPS = 1e-9
VARIANTS = {"base": {}, "look 5s": {"look": 5.0}, "look 30s": {"look": 30.0}, "delay 0.25s": {"delay": 0.25},
            "delay 1.5s": {"delay": 1.5}, "drop 1c": {"drop": 0.01}, "drop 3c": {"drop": 0.03}}


def asof(ts: np.ndarray, x: np.ndarray, t) -> np.ndarray:
    """Last value of x at or before t (nan before the first)."""
    i = np.searchsorted(ts, t, side="right") - 1
    return np.where(i >= 0, x[np.maximum(i, 0)], np.nan) if len(ts) else np.full(np.shape(t), np.nan)


class Side:
    """One team of one match as arrays."""

    def __init__(self, link, g: pd.DataFrame, us: pd.DataFrame, up: list, j: int):
        self.j, self.link, self.up = j, link, up
        self.long = (link.side0 if j == 0 else 1 - link.side0) == 0
        g = g[g["j"] == j]
        self.gts, b, a = (g[c].to_numpy(float) for c in ("ts", "bid", "ask"))
        mid = (a + b) / 2
        with np.errstate(invalid="ignore"):
            tight = a - b <= S.MAX_G_SPREAD + EPS
            self.f = np.where(tight & (mid >= 0.05) & (mid <= 0.95), mid, np.nan)
        self.mark_ts, self.mark = self.gts[tight], mid[tight]
        self.uts = us["ts"].to_numpy(float)
        bb, ba = us["bb"].to_numpy(float), us["ba"].to_numpy(float)
        opened = us["open"].to_numpy(bool)
        self.ask = np.where(opened, ba if self.long else np.round(1 - bb, 4), np.nan)
        self.bid = np.where(opened, bb if self.long else np.round(1 - ba, 4), np.nan)
        self.levels = us["asks" if self.long else "bids"].to_numpy()
        self.opened = opened

    def is_up(self, t: np.ndarray) -> np.ndarray:
        s, e = np.array([x for x, _ in self.up]), np.array([y for _, y in self.up])
        i = np.searchsorted(s, t, side="right") - 1
        return (i >= 0) & (t < e[np.maximum(i, 0)])

    def starts(self) -> pd.DataFrame:
        t = np.unique(np.concatenate([self.gts, self.uts, [x for x, _ in self.up]]))
        t = t[(t >= self.link.a) & (t <= self.link.b)]
        if not len(t):
            return pd.DataFrame(columns=["t", "fair", "ask"])
        f, a, b = asof(self.gts, self.f, t), asof(self.uts, self.ask, t), asof(self.uts, self.bid, t)
        with np.errstate(invalid="ignore"):
            on = (self.is_up(t) & (f >= S.MIN_FAIR) & (a >= 0.05) & (a <= 0.95) & (a - b <= S.MAX_US_SPREAD + EPS)
                  & (f / S.cost_of(a) - 1 >= S.MIN_EDGE))
        s = on & ~np.concatenate([[False], on[:-1]])
        return pd.DataFrame({"t": t[s], "fair": f[s], "ask": a[s]})

    def reversal(self, d: pd.DataFrame, look: float = LOOK, drop: float = DROP) -> np.ndarray:
        """The class of each gap start (columns t, fair, ask)."""
        t = d["t"].to_numpy(float) - look
        ok = self.is_up(t)
        with np.errstate(invalid="ignore"):
            return (ok & (asof(self.uts, self.ask, t) - d["ask"].to_numpy(float) >= drop - EPS)
                    & (np.abs(d["fair"].to_numpy(float) - asof(self.gts, self.f, t)) <= FLAT + EPS))

    def fill(self, t: float, limit: float) -> tuple[float, float]:
        """(contracts, average price) of an IOC for ORDER_USD at t."""
        i = np.searchsorted(self.uts, t, side="right") - 1
        if i < 0 or not self.opened[i] or not self.is_up(np.array([t]))[0]:
            return 0.0, math.nan
        lv = [(p if self.long else round(1 - p, 4), q) for p, q in json.loads(self.levels[i] or "[]")]
        left, n, usd = ORDER_USD, 0.0, 0.0
        for p, q in sorted(lv):
            if p > limit + EPS or left <= EPS or p <= 0:
                break
            k = min(q, left / p)
            n, usd, left = n + k, usd + k * p, left - k * p
        return n, usd / n if n else math.nan

    def mark_at(self, t: float) -> float:
        return float(asof(self.mark_ts, self.mark, t))


def pick(d: pd.DataFrame) -> pd.DataFrame:
    """Per-class cooldown."""
    keep, last = [], -math.inf
    for t in d["t"]:
        keep.append(t - last >= S.COOLDOWN_S)
        if keep[-1]:
            last = t
    return d[keep]


def payoff(link, j: int) -> float:
    return math.nan if pd.isna(link.result) else 0.5 if link.result == -1 else float(link.result == j)


def score(s: Side, d: pd.DataFrame, delay: float) -> list[dict]:
    out, fills = [], 0
    for r in d.itertuples():
        row = {"cid": s.link.cid, "team": s.j, "start_ts": s.link.start_ts, "t0": r.t, "rev": r.rev, "n": 0.0, "ask": r.ask,
               "gap": r.fair / S.cost_of(r.ask) - 1}
        lim = limit_cost(r.fair, r.ask)
        if lim is not None and fills < S.MAX_FILLS:
            n, p = s.fill(r.t + delay, lim)
            if n > 0:
                fills += 1
                fee = S.FULL_FEE * p * (1 - p)
                row.update(n=n, price=p, cost=n * (p + fee), fee=n * fee, held=n * (payoff(s.link, s.j) - p - fee),
                           **{f"m{h}": n * (s.mark_at(r.t + delay + h) - p - fee) for h in (60, 300, 1800)})
        out.append(row)
    return out


def one(args) -> tuple[list, list]:
    link, g, us, up, orders, count_only = args
    rows, real = [], []
    for j in (0, 1):
        s = Side(link, g, us, up, j)
        st = s.starts()
        for name, v in VARIANTS.items():
            if count_only and name != "base":
                continue
            x = st.assign(rev=s.reversal(st, v.get("look", LOOK), v.get("drop", DROP)))
            for rev in (True, False):
                d = pick(x[x["rev"] == rev])
                if count_only:
                    rows += [{"cid": link.cid, "rev": rev, "variant": name} for _ in range(len(d))]
                else:
                    rows += [dict(r, variant=name) for r in score(s, d, v.get("delay", DELAY))]
        if not count_only:
            o = orders[orders["side"] == j]
            for r in o.itertuples():          # the latest gap start in the 10s before our order
                p = st[(st["t"] <= r.ts) & (st["t"] >= r.ts - 10)].tail(1)
                kind = "no gap logged" if p.empty else "reversal" if s.reversal(p)[0] else "other"
                row = {"cid": link.cid, "kind": kind, "qty": r.qty, "n": r.fill_qty or 0, "cost": r.cost, "held": r.pnl}
                if r.fill_qty and r.fill_qty > 0:
                    row["m1800"] = r.fill_qty * s.mark_at(r.ts + 1800) - r.cost
                real.append(row)
    return rows, real


def tops(us: pd.DataFrame) -> pd.DataFrame:
    """Best bid / ask from the stored levels (best first)."""
    px = lambda c: pd.to_numeric(us[c].str.extract(r"^\[\[([0-9.eE+-]+)", expand=False), errors="coerce")
    return us.assign(bb=px("bids"), ba=px("asks"), open=us["state"].eq("MARKET_STATE_OPEN"))


def tasks(out: Path, count_only: bool):
    rd = lambda n: pd.read_csv(out / f"{n}.csv.gz", engine="c", skip_blank_lines=True)
    cut = lambda d: d[~d.iloc[:, 0].astype(str).str.startswith("#done")]
    links, conn, orders = cut(rd("links")), cut(rd("conn")), cut(rd("orders"))
    conn["ts"], orders["ts"] = conn["ts"].astype(float), orders["ts"].astype(float)
    up = mm_sim.up_intervals(conn)
    g, us = cut(rd("g")), tops(cut(rd("us")))
    g, us = dict(tuple(g.groupby("cid"))), dict(tuple(us.groupby("slug")))
    links = links[links["result"].notna()]
    for l in links.itertuples(index=False):
        if l.cid in g and l.slug in us:
            yield (pd.Series(l._asdict()), g[l.cid].sort_values("ts", kind="stable"), us[l.slug].sort_values("ts", kind="stable"),
                   up, orders[orders["cid"] == l.cid], count_only)


def ratio(d: pd.DataFrame, col: str) -> dict:
    d = d.dropna(subset=[col, "cost"])
    d = d[d["cost"] > 0]
    s = d.groupby("cid")[[col, "cost"]].sum()
    if len(s) < 2:
        return {"roi": math.nan, "se": math.nan, "t": math.nan, "infl": pd.Series(dtype=float), "matches": len(s), "usd": 0.0}
    r = s[col].sum() / s["cost"].sum()
    infl = (s[col] - r * s["cost"]) / s["cost"].sum()
    se = math.sqrt(len(s) / (len(s) - 1) * (infl ** 2).sum())
    return {"roi": r, "se": se, "t": r / se, "infl": infl, "matches": len(s), "usd": s[col].sum()}


def diff(a: dict, b: dict) -> tuple[float, float, float]:
    """a - b with one match-clustered error (matches in both classes are handled together)."""
    x = a["infl"].sub(b["infl"], fill_value=0)
    se = math.sqrt(len(x) / (len(x) - 1) * (x ** 2).sum())
    d = a["roi"] - b["roi"]
    return d, se, d / se


def verdict(f: pd.DataFrame) -> tuple[str, dict]:
    f = f[f["n"] > 0].assign(r=lambda d: d["held"] - d["m1800"])
    rev, oth = f[f["rev"]], f[~f["rev"]]
    m, o = ratio(rev, "m1800"), ratio(oth, "m1800")
    st = rev.groupby("cid")["start_ts"].first()
    halves = [ratio(rev[rev["cid"].isin(st[k].index)], "m1800")["roi"] for k in (st < st.median(), st >= st.median())]
    days = max((f["t0"].max() - f["t0"].min()) / 86400, 1)
    x = {"m30": m, "other": o, "halves": halves, "diff": diff(m, o), "r": ratio(rev, "r"), "held": ratio(rev, "held"),
         "held_other": ratio(oth, "held"), "per_day": m["usd"] / days, "days": days}
    if m["matches"] < MIN_MATCHES:
        return "INCONCLUSIVE", x
    ok = (m["roi"] > 0 and m["t"] >= T_MAIN and min(halves) > 0 and x["diff"][0] > 0 and x["diff"][2] >= T_DIFF
          and x["r"]["t"] > T_CALIB and x["per_day"] >= MIN_PER_DAY)
    return "SUPPORTED" if ok else "NOT SUPPORTED", x


def fmt(s: dict) -> str:
    return f"{s['roi'] * 100:+6.2f}% +/- {s['se'] * 100:.2f} (t {s['t']:+.2f}, {s['matches']} matches)"


def report(F: pd.DataFrame, R: pd.DataFrame) -> str:
    b = F[F["variant"] == "base"]
    v, x = verdict(b)
    out = [f"VERDICT: {v}   ({x['days']:.1f} days, full fee)",
           f"  1. REVERSAL M30        {fmt(x['m30'])}", f"     OTHER M30           {fmt(x['other'])}",
           f"  2. halves              {x['halves'][0] * 100:+.2f}% / {x['halves'][1] * 100:+.2f}%",
           f"  3. difference          {x['diff'][0] * 100:+.2f}% +/- {x['diff'][1] * 100:.2f} (t {x['diff'][2]:+.2f})",
           f"  4. held - M30          {fmt(x['r'])}", f"  5. per day             ${x['per_day']:.2f}",
           f"     held, REVERSAL      {fmt(x['held'])}", f"     held, OTHER         {fmt(x['held_other'])}", "", "By class:"]
    for rev, d in b.groupby("rev"):
        k = d[d["n"] > 0]
        out.append(f"  {'REVERSAL' if rev else 'OTHER':9} {len(d):6,} signals, {len(k) / len(d):.0%} filled, median {k['n'].median():.1f} "
                   f"contracts, ${k['cost'].sum():,.0f} bought, mean price {(k['price'] * k['n']).sum() / k['n'].sum():.3f}, "
                   f"claimed gap {k['gap'].mean():.1%}; 60s {fmt(ratio(k, 'm60'))}; 300s {fmt(ratio(k, 'm300'))}")
    out += ["", "Descriptive variants (REVERSAL M30 | OTHER M30 | REVERSAL held):"]
    for name, d in F.groupby("variant", sort=False):
        k = d[d["n"] > 0]
        out.append(f"  {name:12} {fmt(ratio(k[k['rev']], 'm1800'))} | {fmt(ratio(k[~k['rev']], 'm1800'))} | {fmt(ratio(k[k['rev']], 'held'))}")
    k = b[b["n"] > 0]
    k = k.assign(cost=k["cost"] - 0.7 * k["fee"], m1800=k["m1800"] + 0.7 * k["fee"], held=k["held"] + 0.7 * k["fee"])
    out.append(f"  rebated fee  {fmt(ratio(k[k['rev']], 'm1800'))} | {fmt(ratio(k[~k['rev']], 'm1800'))} | {fmt(ratio(k[k['rev']], 'held'))}")
    out += ["", "Our real fills by the same classes (real evidence, commission charged):"]
    for kind, d in R.groupby("kind"):
        f = d[d["n"] > 0]
        out.append(f"  {kind:14} {len(d):5} orders, {len(f)} filled, {f['n'].sum() / d['qty'].sum():.0%} of contracts, ${f['cost'].sum():,.0f}; "
                   f"held {fmt(ratio(f, 'held'))}; M30 {fmt(ratio(f, 'm1800'))}")
    return "\n".join(out)


def main() -> int:
    mode, out = sys.argv[1], Path(sys.argv[2])
    rows, real = [], []
    with ProcessPoolExecutor(4) as ex:
        for a, b in ex.map(one, tasks(out, mode == "count"), chunksize=4):
            rows += a
            real += b
    F = pd.DataFrame(rows)
    if mode == "count":
        print(F.groupby("rev").agg(signals=("cid", "size"), matches=("cid", "nunique")))
        return 0
    F.to_parquet(out / "signals.parquet")
    text = report(F, pd.DataFrame(real))
    (out / "report.txt").write_text(text + "\n")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
