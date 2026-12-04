"""Resting-order (maker) test on Polymarket US, simulated on the sub-second log (mm_logger.py). Pure pandas, no orders.

    python mm_sim.py --db mm.db --pmus-db pmus.db          # cell table + the fixed verdict (from mm_fills)
    python mm_sim.py --update --db mm.db --pmus-db pmus.db # score newly settled matches into mm_fills (server: mm-sim.timer)

RULE FIXED Dec 2 2026, before the logger had written a row (only the feeds' message shapes were looked at). Don't change
it after looking. research/pmus_maker_sim.py ran the same idea on the 1.5s price log and failed: fills came right after
global had moved against the bid. The question here is whether reacting in ~0.25s instead of 1.5s fixes that.

Strategy, per linked esports match (MAIN_GAMES, every phase) and team j:
- Fair = global Polymarket mid for team j's own token, only when its spread <= 4c, the mid is inside 5-95% and the side is
  >= 35%. Both feeds must be connected (mm_conn).
- Quote: a bid for team j on Polymarket US at floor_cent(fair - K). It is re-placed LAT seconds after every change in
  global's best prices (it uses the fair LAT earlier) and pulled LAT seconds after the fair stops being valid. It is
  placed only if it is below the US ask for team j that was showing LAT earlier (post-only) and the US market is open.
  Team j long on US = a long bid; short = a long offer at 1 - bid.
- Queue: on (re)placing at a new price we join behind the size the US book shows at that price (none if the price sits
  between shown levels; if it is below the 5 levels kept, we fill only on trades through it). Cancellations ahead of us are
  ignored (conservative). A US trade hitting team j's bids (taker SELL for a long team, taker BUY for a short team) at our
  price first uses up the queue, then fills us; one at a worse price for the taker fills all we have left.
- Size: 10 contracts a quote, replaced after a full fill at the next re-place; at most 50 contracts a team per match; no
  quotes for the other team once one team has a fill (Polymarket US nets the two sides of a market).
- Costs: makers pay no fee (docs.polymarket.us/fees). Held to the result; a void pays 50c.
Grid: K in 1/2/3/4c x LAT in 0.1/0.25/0.5/1.5s (1.5s is the old simulation's speed, for comparison).
Measures: pooled over dollars, errors clustered by match (pmus_paper.stats): held-to-result ROI, and markouts (global
mid h seconds after the fill minus the price) at 10 / 60 / 300s as a share of cost.

Decision (latency 0.25s, a realistic reaction + cancel from the server):
- Train / test: settled matches with any fill at 0.25s, split at the median start. Pick K with the best train 300s-markout
  t among K with >= 30 train matches with fills.
- Looks on day 7 (if >= 100 such matches), 14 and 21 (last), days from the first mm_conn row.
- PASS: the picked K on test has held ROI > 0 with t >= 2.5, 300s markout > 0 with t >= 3, and >= $10/day of test P&L at
  10 contracts a quote. FAIL: the test held ROI's 95% upper bound below 0 at any look, or no PASS at the last look.
  A PASS only earns a discussion of a small real-money maker test with the user; nothing places orders here.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import sqlite3
import time
from dataclasses import dataclass, field

import pandas as pd

import pmus_paper

K_GRID = (0.01, 0.02, 0.03, 0.04)
LAT_GRID = (0.1, 0.25, 0.5, 1.5)
PRIMARY_LAT = 0.25
MAX_G_SPREAD, MIN_FAIR, LO, HI = 0.04, 0.35, 0.05, 0.95
QUOTE_SIZE, MAX_TEAM = 10, 50
HORIZONS = (10, 60, 300)
LOOK_DAYS, MIN_FIRST_LOOK, MIN_TRAIN = (7, 14, 21), 100, 30
T_HELD, T_MARK, MIN_PER_DAY = 2.5, 3.0, 10.0
VOID_PAYOUT = 0.5
EPS = 1e-9
FILL_COLS = ["cid", "k", "lat", "team", "ts", "price", "contracts", "cost", "pnl", "mark10", "mark60", "mark300", "start_ts"]
SIM_SCHEMA = """
CREATE TABLE IF NOT EXISTS mm_fills (cid TEXT NOT NULL, k REAL NOT NULL, lat REAL NOT NULL, team INTEGER, ts REAL, price REAL,
    contracts INTEGER, cost REAL, pnl REAL, mark10 REAL, mark60 REAL, mark300 REAL, start_ts REAL);
CREATE INDEX IF NOT EXISTS idx_mm_fills ON mm_fills (k, lat);
CREATE TABLE IF NOT EXISTS mm_scored (cid TEXT PRIMARY KEY, ts REAL NOT NULL, fills INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS mm_pending (k REAL NOT NULL, lat REAL NOT NULL, matches INTEGER, fills INTEGER, contracts INTEGER,
    cost REAL, mark60 REAL, mark60_cost REAL, ts REAL NOT NULL, PRIMARY KEY (k, lat));
"""


def floor_cent(x: float) -> float:
    return math.floor(x * 100 + 1e-6) / 100


@dataclass
class Match:
    cid: str
    side0: int                      # US side (0 = long) of global outcome 0
    result: int | None              # winning global outcome, -1 void
    start_ts: float
    g: dict[int, pd.DataFrame]      # team j -> ts, bid, ask (global, that team's token)
    us: pd.DataFrame                # ts, state, bids, asks (long book, JSON [[p, q], ...])
    trades: pd.DataFrame            # ts, price, qty, taker_side (long book)
    up: list[tuple[float, float]] = field(default_factory=list)   # intervals with both feeds connected


def up_intervals(conn: pd.DataFrame) -> list[tuple[float, float]]:
    """Intervals in which both feeds were connected, from mm_conn (ts, feed, up)."""
    state, out, since = {"global": False, "us": False}, [], None
    for r in conn.sort_values("ts", kind="stable").itertuples():
        state[r.feed] = bool(r.up)
        both = state["global"] and state["us"]
        if both and since is None:
            since = r.ts
        elif not both and since is not None:
            out.append((since, r.ts))
            since = None
    if since is not None:
        out.append((since, math.inf))
    return out


def is_up(intervals: list[tuple[float, float]], t: float) -> bool:
    i = bisect.bisect_right([a for a, _ in intervals], t) - 1
    return i >= 0 and t < intervals[i][1]


class Team:
    """Team j's view of the US long book and of global."""

    def __init__(self, m: Match, j: int):
        self.j, self.long = j, (m.side0 if j == 0 else 1 - m.side0) == 0
        g = m.g.get(j, pd.DataFrame(columns=["ts", "bid", "ask"]))
        self.g_ts, self.g_bid, self.g_ask = g["ts"].tolist(), g["bid"].tolist(), g["ask"].tolist()
        self.us_ts = m.us["ts"].tolist()
        self.us_rows = list(zip(m.us["state"], m.us["bids"], m.us["asks"]))
        self._parsed: dict[int, tuple] = {}

    def fair(self, t: float) -> float | None:
        i = bisect.bisect_right(self.g_ts, t) - 1
        if i < 0:
            return None
        b, a = self.g_bid[i], self.g_ask[i]
        if b is None or a is None or (isinstance(b, float) and math.isnan(b)) or (isinstance(a, float) and math.isnan(a)):
            return None
        mid = (b + a) / 2
        if a - b > MAX_G_SPREAD + EPS or not LO <= mid <= HI:
            return None
        return mid

    def book(self, t: float) -> tuple[str | None, list[tuple[float, float]], float | None]:
        """(state, team-j bid levels best first, team-j best ask) as of t."""
        i = bisect.bisect_right(self.us_ts, t) - 1
        if i < 0:
            return None, [], None
        if i not in self._parsed:
            state, bids, asks = self.us_rows[i]
            bl, al = json.loads(bids or "[]"), json.loads(asks or "[]")
            if self.long:
                levels, ask = [(p, q) for p, q in bl], (al[0][0] if al else None)
            else:
                levels, ask = [(round(1 - p, 4), q) for p, q in al], (round(1 - bl[0][0], 4) if bl else None)
            self._parsed[i] = (state, levels, ask)
        return self._parsed[i]


def queue_at(levels: list[tuple[float, float]], price: float) -> float:
    for p, q in levels:
        if abs(p - price) < EPS:
            return q
    if levels and price < levels[-1][0] - EPS:
        return math.inf          # below the levels we keep: size unknown, only trades through it fill
    return 0.0


def simulate(m: Match, k: float, lat: float) -> list[dict]:
    """Fills for one match and one cell. Each fill: cid, team, ts, price, contracts."""
    teams = [Team(m, 0), Team(m, 1)]
    events = []                                   # (time, order, kind, team, payload)
    for t in teams:
        for gts in t.g_ts:
            events.append((gts + lat, 0, "quote", t.j, gts))
    for r in m.trades.itertuples():
        for t in teams:
            hits = (r.taker_side == "ORDER_SIDE_SELL") if t.long else (r.taker_side == "ORDER_SIDE_BUY")
            if hits and r.price is not None and r.qty:
                events.append((r.ts, 1, "trade", t.j, (r.price if t.long else round(1 - r.price, 4), r.qty)))
    events.sort(key=lambda e: (e[0], e[1]))
    quote: dict[int, float | None] = {0: None, 1: None}
    queue, left, held = {0: 0.0, 1: 0.0}, {0: 0, 1: 0}, {0: 0, 1: 0}
    fills = []
    for when, _, kind, j, x in events:
        t = teams[j]
        if kind == "quote":
            fair = t.fair(x)
            state, _, seen_ask = t.book(x)
            target = None if fair is None else floor_cent(fair - k)
            ok = (fair is not None and fair >= MIN_FAIR and target is not None and LO <= target <= HI and is_up(m.up, when)
                  and state == "MARKET_STATE_OPEN" and seen_ask is not None and target < seen_ask - EPS
                  and held[1 - j] == 0 and held[j] < MAX_TEAM)
            if not ok:
                quote[j] = None
                continue
            if quote[j] is None or abs(target - quote[j]) > EPS or left[j] == 0:
                _, levels_now, _ = t.book(when)
                quote[j], queue[j], left[j] = target, queue_at(levels_now, target), min(QUOTE_SIZE, MAX_TEAM - held[j])
        else:
            price, qty = x
            q = quote[j]
            if q is None or left[j] <= 0 or price > q + EPS:
                continue
            if price < q - EPS:
                got = left[j]
            else:
                queue[j] -= qty
                got = 0 if queue[j] >= 0 else min(left[j], -queue[j])
                queue[j] = max(queue[j], 0.0)
            got = int(math.floor(got))
            if got <= 0:
                continue
            left[j] -= got
            held[j] += got
            fills.append({"cid": m.cid, "team": j, "ts": when, "price": q, "contracts": got})
            quote[1 - j] = None                 # one side per market from the first fill on
    return fills


def score(m: Match, fills: list[dict]) -> pd.DataFrame:
    """Each fill with cost, held P&L and markouts (global mid h seconds later, else the last valid one)."""
    if not fills:
        return pd.DataFrame()
    teams = [Team(m, 0), Team(m, 1)]
    rows = []
    for f in fills:
        t, n, p = teams[f["team"]], f["contracts"], f["price"]
        payout = None if m.result is None else (VOID_PAYOUT if m.result == -1 else float(m.result == f["team"]))
        r = dict(f, cost=n * p, start_ts=m.start_ts, status="settled" if payout is not None else "open",
                 pnl=None if payout is None else n * (payout - p))
        for h in HORIZONS:
            later = None
            i = bisect.bisect_right(t.g_ts, f["ts"] + h) - 1
            while i >= 0 and later is None:
                later = t.fair(t.g_ts[i])
                i -= 1
            r[f"mark{h}"] = None if later is None else n * (later - p)
        rows.append(r)
    return pd.DataFrame(rows)


def load(db: str, pmus_db: str, settled_only: bool = True, cids: set[str] | None = None) -> list[Match]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    pcon = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True, timeout=30)
    try:
        links = pd.read_sql_query("SELECT cid, slug, side0, start_ts FROM mm_links", con)
        res = dict(pcon.execute("SELECT cid, result FROM pmus_matches").fetchall())
        conn = pd.read_sql_query("SELECT ts, feed, up FROM mm_conn", con)
        up = up_intervals(conn)
        out = []
        for l in links.itertuples():
            r = res.get(l.cid)
            if (settled_only and r is None) or (cids is not None and l.cid not in cids):
                continue
            g = pd.read_sql_query("SELECT ts, j, bid, ask FROM mm_g WHERE cid = ? ORDER BY ts", con, params=(l.cid,))
            us = pd.read_sql_query("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? ORDER BY ts", con, params=(l.slug,))
            tr = pd.read_sql_query("SELECT ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY ts", con, params=(l.slug,))
            if g.empty or us.empty:
                continue
            out.append(Match(l.cid, int(l.side0), None if r is None else int(r), float(l.start_ts or 0),
                             {j: g[g["j"] == j].reset_index(drop=True) for j in (0, 1)}, us, tr, up))
        return out
    finally:
        con.close()
        pcon.close()


def run_grid(matches: list[Match]) -> dict[tuple[float, float], pd.DataFrame]:
    out = {}
    for k in K_GRID:
        for lat in LAT_GRID:
            parts = [score(m, simulate(m, k, lat)) for m in matches]
            parts = [p for p in parts if len(p)]
            out[(k, lat)] = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
    return out


def update(db: str, pmus_db: str, now: float | None = None) -> int:
    """Score every settled match not scored yet, all cells, into mm_fills (once: a settled match's log doesn't change).
    Returns the number of matches scored."""
    now = time.time() if now is None else now
    con = sqlite3.connect(db, timeout=60)
    try:
        con.executescript(SIM_SCHEMA)
        done = {r[0] for r in con.execute("SELECT cid FROM mm_scored")}
        links = {r[0] for r in con.execute("SELECT cid FROM mm_links")}
    finally:
        con.close()
    pcon = sqlite3.connect(f"file:{pmus_db}?mode=ro", uri=True, timeout=30)
    try:
        settled = {r[0] for r in pcon.execute("SELECT cid FROM pmus_matches WHERE result IS NOT NULL")}
    finally:
        pcon.close()
    todo = (links & settled) - done
    n = 0
    for cid in sorted(todo):
        rows = []
        for m in load(db, pmus_db, cids={cid}):
            for k in K_GRID:
                for lat in LAT_GRID:
                    d = score(m, simulate(m, k, lat))
                    if len(d):
                        rows += [tuple(r) for r in d.assign(k=k, lat=lat)[FILL_COLS].itertuples(index=False)]
        con = sqlite3.connect(db, timeout=60)
        try:
            with con:
                con.executemany(f"INSERT INTO mm_fills VALUES ({','.join('?' * len(FILL_COLS))})", rows)
                con.execute("INSERT OR REPLACE INTO mm_scored VALUES (?, ?, ?)", (cid, now, len(rows)))
        finally:
            con.close()
        n += 1
    pending(db, pmus_db, (links - settled) - done, now)
    return n


def pending(db: str, pmus_db: str, cids: set[str], now: float) -> None:
    """Informational only, never in the verdict: the grid's fills so far on linked matches still waiting for a result,
    replaced on every update. The 60s markout counts fills at least 60s before the match's latest global change."""
    rows = []
    ms = load(db, pmus_db, settled_only=False, cids=cids) if cids else []
    for k in K_GRID:
        for lat in LAT_GRID:
            parts = []
            for m in ms:
                d = score(m, simulate(m, k, lat))
                if len(d):
                    last = max(float(m.g[j]["ts"].iloc[-1]) for j in (0, 1) if len(m.g[j]))
                    parts.append(d.assign(old=d["ts"] <= last - 60))
            d = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame()
            if len(d):
                o = d[d["old"] & d["mark60"].notna()]
                rows.append((k, lat, d["cid"].nunique(), len(d), int(d["contracts"].sum()), float(d["cost"].sum()),
                             float(o["mark60"].sum()), float(o["cost"].sum()), now))
            else:
                rows.append((k, lat, 0, 0, 0, 0.0, 0.0, 0.0, now))
    con = sqlite3.connect(db, timeout=60)
    try:
        with con:
            con.executescript(SIM_SCHEMA)
            con.execute("DELETE FROM mm_pending")
            con.executemany("INSERT INTO mm_pending VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    finally:
        con.close()


def stored_pending(db: str) -> pd.DataFrame:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        has = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mm_pending'").fetchone()
        return pd.read_sql_query("SELECT * FROM mm_pending ORDER BY k, lat", con) if has else pd.DataFrame()
    finally:
        con.close()


def stored_cells(db: str) -> dict[tuple[float, float], pd.DataFrame]:
    """mm_fills as the per-cell frames run_grid returns (settled matches only)."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        has = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mm_fills'").fetchone()
        f = pd.read_sql_query("SELECT * FROM mm_fills", con) if has else pd.DataFrame(columns=FILL_COLS)
    finally:
        con.close()
    f = f.assign(status="settled")
    return {(k, lat): f[(f["k"].round(4) == k) & (f["lat"].round(4) == lat)].reset_index(drop=True) for k in K_GRID for lat in LAT_GRID}


def scored_matches(db: str) -> int:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        has = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mm_scored'").fetchone()
        return con.execute("SELECT COUNT(*) FROM mm_scored").fetchone()[0] if has else 0
    finally:
        con.close()


def cell_stats(d: pd.DataFrame) -> dict:
    if d.empty:
        return {"matches": 0, "fills": 0, "held": pmus_paper.stats(pd.DataFrame(columns=["status", "cid", "cost", "pnl"]))}
    s = {"matches": d["cid"].nunique(), "fills": len(d), "contracts": int(d["contracts"].sum()), "held": pmus_paper.stats(d)}
    for h in HORIZONS:
        x = d.dropna(subset=[f"mark{h}"]).assign(status="settled")
        s[f"mark{h}"] = pmus_paper.stats(x, pnl=f"mark{h}")
    return s


def verdict(cells: dict[tuple[float, float], pd.DataFrame], start: float, now: float) -> dict:
    """The fixed decision (module docstring)."""
    days = (now - start) / 86400
    prim = {k: cells.get((k, PRIMARY_LAT), pd.DataFrame()) for k in K_GRID}
    settled = {k: d[d["status"] == "settled"] if len(d) else d for k, d in prim.items()}
    starts = pd.concat([d.groupby("cid")["start_ts"].first() for d in settled.values() if len(d)]) if any(len(d) for d in settled.values()) else pd.Series(dtype=float)
    starts = starts[~starts.index.duplicated()]
    n = len(starts)
    base = {"days": days, "matches": n, "verdict": "collecting", "look": None}
    looks = [L for L in LOOK_DAYS if days >= L and (L != LOOK_DAYS[0] or n >= MIN_FIRST_LOOK)]
    if not looks or n < 2:
        return base
    med = starts.median()
    train_ids, test_ids = set(starts[starts < med].index), set(starts[starts >= med].index)
    best, best_t = None, -math.inf
    for k, d in settled.items():
        tr = d[d["cid"].isin(train_ids)] if len(d) else d
        if len(tr) == 0 or tr["cid"].nunique() < MIN_TRAIN:
            continue
        m = pmus_paper.stats(tr.dropna(subset=["mark300"]), pnl="mark300")
        if m["t"] == m["t"] and m["t"] > best_t:
            best, best_t = k, m["t"]
    last = looks[-1] == LOOK_DAYS[-1]
    if best is None:
        return {**base, "look": looks[-1], "verdict": "FAIL" if last else "collecting", "note": "no K with enough train matches"}
    te = settled[best][settled[best]["cid"].isin(test_ids)]
    held = pmus_paper.stats(te)
    mark = pmus_paper.stats(te.dropna(subset=["mark300"]), pnl="mark300")
    span = max((te["ts"].max() - te["ts"].min()) / 86400, 1.0) if len(te) else 1.0
    per_day = held["pnl"] / span
    out = {**base, "look": looks[-1], "k": best, "train_mark300_t": best_t, "test_held": held, "test_mark300": mark, "per_day": per_day}
    if held["roi"] > 0 and held["t"] >= T_HELD and mark["roi"] > 0 and mark["t"] >= T_MARK and per_day >= MIN_PER_DAY:
        return {**out, "verdict": "PASS"}
    if held["roi"] + 1.96 * held["se"] < 0 or last:
        return {**out, "verdict": "FAIL"}
    return out


def report(db: str, pmus_db: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        start = con.execute("SELECT MIN(ts) FROM mm_conn").fetchone()[0]
    finally:
        con.close()
    if start is None:
        return "Maker test: no data yet"
    cells = stored_cells(db)
    lines = [f"Maker test (mm_sim.py; {scored_matches(db)} settled matches scored; pooled over dollars, errors by match)",
             "K     LAT    matches fills contracts  held ROI          mark10   mark60   mark300"]
    pct = lambda s: f"{s['roi'] * 100:+.1f}%" if s["roi"] == s["roi"] else "   n/a"
    for (k, lat), d in cells.items():
        s = cell_stats(d)
        if not s["matches"]:
            lines.append(f"{k * 100:.0f}c   {lat:<5}  0")
            continue
        h = s["held"]
        lines.append(f"{k * 100:.0f}c   {lat:<5}  {s['matches']:>7} {s['fills']:>5} {s['contracts']:>9}  {pct(h)} +/- {h['se'] * 100:.1f}  "
                     f"{pct(s['mark10']):>8} {pct(s['mark60']):>8} {pct(s['mark300']):>8}")
    v = verdict(cells, start, now)
    lines.append(f"verdict: {v['verdict']} (day {v['days']:.1f}, {v['matches']} matches with fills at {PRIMARY_LAT}s"
                 + (f"; picked {v['k'] * 100:.0f}c, test held {pct(v['test_held'])} t {v['test_held']['t']:.2f}, 300s markout "
                    f"{pct(v['test_mark300'])} t {v['test_mark300']['t']:.2f}, ${v['per_day']:.2f}/day" if v.get("k") else "") + ")")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default="mm.db")
    ap.add_argument("--pmus-db", default="pmus.db")
    ap.add_argument("--update", action="store_true", help="score newly settled matches into mm_fills first")
    a = ap.parse_args(argv)
    if a.update:
        print(f"scored {update(a.db, a.pmus_db)} newly settled matches")
    print(report(a.db, a.pmus_db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
