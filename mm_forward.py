"""Forward check of the global-anchored maker test (mm_sim.py) with a faster measure. Read-only, pure pandas, no orders.

    python mm_forward.py --db mm.db --pmus-db pmus.db       # report + the fixed verdict (reads both DBs read-only)

RULE (fixed Dec 10 2026 ~05:45 UTC, before any match in its sample had started. Don't change it after looking.)
Why: mm_sim's frozen test needs held-to-result t >= 2.5, which a ~2% edge can't reach in 21 days (each match is close to
a coin flip; ~12,000 matches would be needed). Held P&L = markout + (result - the later price). If global's price is
calibrated, the second term averages 0, so a markout measures the same edge with far less noise. This test makes the
markout the primary measure, checks the calibration term on the same fills, and uses only matches after FORWARD_START.
mm_sim's own test and verdict are unchanged and keep running.

Sample: linked esports matches in mm.db (mm_links) with start_ts >= FORWARD_START (2026-12-10 12:00 UTC) and a result
in pmus.db. Fills = mm_sim.simulate unchanged at one cell, K = 3c, LAT = 0.25s: the cell mm_sim's frozen procedure picked
at its day-7 look on matches before FORWARD_START, so no match here was used to choose it. No other cell is tested.

Mark price of team j at time t: global Polymarket mid of team j's own token at the last change at or before t whose bid
and ask both exist with spread <= 4c (no 5-95% bound, so a decided match marks near 0 or 1). None if there is none.
Per fill (contracts n, price p):
- M30 = n x (mark(ts + 1800) - p); if the match's global log ends before ts + 1800, its last mark (the match is over).
- R = held P&L - M30 (held P&L = n x (payout - p), void 50c): the calibration term.
- Descriptive only: M300 = n x (mark(ts + 300) - p); MCLOSE = n x (last mark of the match - p).
A fill with no mark at ts + 1800 is left out of M30 and R.
Statistics: pooled over dollars (sum / cost), errors clustered by match (pmus_paper.stats).

Looks: when 150 and 300 settled matches with a fill exist (each look uses the first N by start time), and day 21 after
FORWARD_START if 300 hasn't been reached by then (with whatever count). The 300-match look, or day 21 if earlier, is last.
- PASS at a look: M30 ROI > 0 with t >= 3.0; both halves of the look's matches (split at the median start) M30 > 0;
  M300 ROI > 0; R ROI t > -2.0; and M30 >= $10 a day (M30 dollars / days from the first to the last fill, at least 1).
- FAIL at a look: the M30 95% upper bound < 0, or R ROI t <= -2.0 (results run below the markouts: global isn't
  calibrated on these fills, so markouts overstate the edge); at the last look also anything that isn't a PASS; and
  day 21 with fewer than 100 matches.
- Known limits: R has low power (its SE is about the held-to-result SE), so it catches only a gross calibration gap; the
  fill model (last in queue, fills on trades at our price) is mm_sim's and nothing here tests it. A PASS means the
  simulated edge is real in prices and not contradicted by results; it earns a discussion with the user of a small
  real-money pilot, nothing more. Nothing here places orders.
END RULE
"""

from __future__ import annotations

import argparse
import bisect
import math
import sqlite3
import time
from collections.abc import Iterable, Iterator

import pandas as pd

import mm_sim
import pmus_paper

FORWARD_START = 1796904000.0          # 2026-12-10 12:00 UTC
K, LAT = 0.03, 0.25
H_PRIMARY, H_SHORT = 1800, 300
MARK_SPREAD = 0.04
LOOKS, LAST_DAY, MIN_LAST = (150, 300), 21, 100
T_PASS, T_CALIB, MIN_PER_DAY = 3.0, -2.0, 10.0


def marks(m: mm_sim.Match, j: int) -> tuple[list[float], list[float | None]]:
    """(times, mark or None) for team j: the mid at each global change, None where it isn't a valid mark."""
    g = m.g.get(j)
    if g is None or g.empty:
        return [], []
    out = []
    for b, a in zip(g["bid"], g["ask"]):
        ok = b is not None and a is not None and b == b and a == a and a - b <= MARK_SPREAD + mm_sim.EPS
        out.append((b + a) / 2 if ok else None)
    return g["ts"].tolist(), out


def mark_at(ts: list[float], mk: list[float | None], t: float) -> float | None:
    i = bisect.bisect_right(ts, t) - 1
    while i >= 0:
        if mk[i] is not None:
            return mk[i]
        i -= 1
    return None


def score(m: mm_sim.Match, fills: list[dict]) -> pd.DataFrame:
    rows = []
    series = {j: marks(m, j) for j in (0, 1)}
    for f in fills:
        ts, mk = series[f["team"]]
        n, p = f["contracts"], f["price"]
        payout = None if m.result is None else (mm_sim.VOID_PAYOUT if m.result == -1 else float(m.result == f["team"]))
        last = mark_at(ts, mk, math.inf)
        m30 = mark_at(ts, mk, f["ts"] + H_PRIMARY)
        m5 = mark_at(ts, mk, f["ts"] + H_SHORT)
        held = None if payout is None else n * (payout - p)
        rows.append(dict(cid=m.cid, team=f["team"], ts=f["ts"], price=p, contracts=n, cost=n * p, start_ts=m.start_ts,
                         status="settled" if payout is not None else "open", pnl=held,
                         m30=None if m30 is None else n * (m30 - p), m300=None if m5 is None else n * (m5 - p),
                         mclose=None if last is None else n * (last - p),
                         r=None if (m30 is None or held is None) else held - n * (m30 - p)))
    return pd.DataFrame(rows)


def fills(matches: Iterable[mm_sim.Match]) -> pd.DataFrame:
    parts = [score(m, mm_sim.simulate(m, K, LAT)) for m in matches if m.start_ts >= FORWARD_START]
    parts = [p for p in parts if len(p)]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["cid", "team", "ts", "price", "contracts", "cost", "start_ts", "status", "pnl", "m30", "m300", "mclose", "r"])


def _stat(d: pd.DataFrame, col: str) -> dict:
    return pmus_paper.stats(d.dropna(subset=[col]).assign(status="settled"), pnl=col)


def look_stats(d: pd.DataFrame) -> dict:
    """Every measure on one look's fills (settled only)."""
    d = d[d["status"] == "settled"]
    if d.empty:
        return {"matches": 0}
    starts = d.groupby("cid")["start_ts"].first()
    med = starts.median()
    lo, hi = d[d["cid"].isin(starts[starts < med].index)], d[d["cid"].isin(starts[starts >= med].index)]
    m30 = _stat(d, "m30")
    span = max((d["ts"].max() - d["ts"].min()) / 86400, 1.0)
    return {"matches": d["cid"].nunique(), "m30": m30, "m300": _stat(d, "m300"), "mclose": _stat(d, "mclose"),
            "r": _stat(d, "r"), "held": pmus_paper.stats(d), "halves": (_stat(lo, "m30")["roi"], _stat(hi, "m30")["roi"]),
            "per_day": m30["pnl"] / span}


def judge(s: dict, last: bool) -> str:
    m30, r = s["m30"], s["r"]
    if m30["roi"] + 1.96 * m30["se"] < 0 or (r["t"] == r["t"] and r["t"] <= T_CALIB):
        return "FAIL"
    ok = (m30["roi"] > 0 and m30["t"] >= T_PASS and all(h == h and h > 0 for h in s["halves"]) and s["m300"]["roi"] > 0
          and r["t"] == r["t"] and r["t"] > T_CALIB and s["per_day"] >= MIN_PER_DAY)
    if ok:
        return "PASS"
    return "FAIL" if last else "collecting"


def verdict(d: pd.DataFrame, now: float) -> dict:
    """The fixed decision: the first look that passes or fails decides; later looks aren't taken."""
    days = (now - FORWARD_START) / 86400
    settled = d[d["status"] == "settled"] if len(d) else d
    order = settled.groupby("cid")["start_ts"].first().sort_values() if len(settled) else pd.Series(dtype=float)
    n = len(order)
    out = {"days": days, "matches": n, "verdict": "collecting", "look": None}
    looks = [(N, N == LOOKS[-1]) for N in LOOKS if n >= N]
    if days >= LAST_DAY and n < LOOKS[-1]:
        looks.append((n, True))
    for N, last in looks:
        if last and N < MIN_LAST:
            return {**out, "look": N, "verdict": "FAIL", "note": f"day {LAST_DAY} with fewer than {MIN_LAST} matches"}
        s = look_stats(settled[settled["cid"].isin(order.index[:N])])
        v = judge(s, last)
        out = {**out, "look": N, "stats": s, "verdict": v}
        if v != "collecting":
            return out
    return out


def load(db: str, pmus_db: str) -> Iterator[mm_sim.Match]:
    """One match at a time: loading every match's books at once ran the 2 GB server out of memory (Dec 12 2026)."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        cids = sorted({r[0] for r in con.execute("SELECT cid FROM mm_links WHERE start_ts >= ?", (FORWARD_START,))})
    finally:
        con.close()
    for cid in cids:
        yield from mm_sim.load(db, pmus_db, settled_only=True, cids={cid})


def report(db: str, pmus_db: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    d = fills(load(db, pmus_db))
    v = verdict(d, now)
    pct = lambda s: f"{s['roi'] * 100:+.2f}% +/- {s['se'] * 100:.2f} (t {s['t']:.2f})" if s.get("roi") == s.get("roi") else "n/a"
    lines = [f"Maker forward check (mm_forward.py; K {K * 100:.0f}c, LAT {LAT}s, matches from 2026-12-10 12:00 UTC)",
             f"verdict: {v['verdict']} (day {v['days']:.1f}, {v['matches']} settled matches with a fill"
             + (f", look at {v['look']}" if v["look"] else f"; looks at {LOOKS[0]} / {LOOKS[1]}") + ")"]
    s = v.get("stats") or look_stats(d) if len(d) else None
    if s and s.get("matches"):
        lines += [f"  M30 (primary)   {pct(s['m30'])}, halves {s['halves'][0] * 100:+.2f}% / {s['halves'][1] * 100:+.2f}%, "
                  f"${s['per_day']:.2f}/day",
                  f"  M300            {pct(s['m300'])}",
                  f"  R (held - M30)  {pct(s['r'])}",
                  f"  held, info      {pct(s['held'])}",
                  f"  close, info     {pct(s['mclose'])}"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default="mm.db")
    ap.add_argument("--pmus-db", default="pmus.db")
    a = ap.parse_args(argv)
    print(report(a.db, a.pmus_db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
