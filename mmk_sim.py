"""Resting-order (maker) test on Polymarket US priced off KALSHI, simulated on mmk_logger.py's log. Pure pandas, no orders.

    python mmk_sim.py --db mmk.db            # cell table + the fixed verdict (from mk_fills)
    python mmk_sim.py --update --db mmk.db   # fetch results, score newly settled events into mk_fills (server: mmk-sim.timer)

RULE FIXED Dec 3 2026, before the logger had written a row (only arb_logger's links and the two feeds' message shapes were
known). Don't change it after looking. It is mm_sim.py's rule with Kalshi as the fair value instead of global Polymarket:
the same fill engine (mm_sim.simulate, imported unchanged), the same constants, the same pass bar.

Strategy, per linked Polymarket US market (arb_logger groups) and side s (US long / short):
- Fair = mid of side s's own Kalshi YES market (k_long / k_short; soccer's short side: 1 - the long market's mid), only
  when that Kalshi book has both a best bid and ask with spread <= 4c, the mid is inside 5-95% and the side is >= 35%. Both
  feeds must be up (mm_conn: 'kalshi' and 'us'). Kalshi is seen only at the logger's poll times (~1s in play, 5s pre-match).
- Quote: a bid for side s on Polymarket US at floor_cent(fair - K), re-placed LAT seconds after every logged Kalshi change
  (using that change), pulled LAT after the fair stops being valid; post-only against the US ask seen LAT earlier; market
  open. Queue and fills exactly as mm_sim: join behind the shown size at our price (infinite below the 5 levels kept),
  trades hitting side s's bids at our price use up the queue first, a trade through our price fills all we have left.
- Size: 10 contracts a quote, at most 50 a side per US market, one side per US market once filled. No maker fee. Held to
  the result at Polymarket US's own settlement (long pays its settlement value, short 1 - it; voids at their value).
- Every phase (pre-match and in-play).
Grid: K in 1/2/3/4c x LAT in 0.25/0.5/1.5s.
Measures: pooled over dollars, errors clustered by US event (pmus_paper.stats, cid = US event): held ROI, and markouts
(the side's Kalshi fair h seconds after the fill, else its last valid one before, minus the price) at 10 / 60 / 300s.

Decision (LAT 0.25s), on the groups where Kalshi is the leader, i.e. every group except esports (esports is reported
beside it as the control and is in no verdict):
- Train / test: settled US events with any fill at 0.25s, split at the median start. Pick K with the best train
  300s-markout t among K with >= 30 train events with fills.
- Looks on day 7 (if >= 100 such events), 14 and 21 (last), days from the first mm_conn row.
- PASS: the picked K on test has held ROI > 0 with t >= 2.5, 300s markout > 0 with t >= 3, and >= $10/day of test P&L.
  FAIL: the test held ROI's 95% upper bound below 0 at any look, or no PASS at the last look.
  A PASS only earns a discussion of a small real-money maker test with the user; nothing here places orders.

TWO-SIDED VARIANT (classic market making), RULE FIXED Dec 3 2026 at the user's request, when mmk.db had no result, no fill
and no scored market (mk_results / mk_fills / mk_scored all empty). A separate test with its own verdict; it changes
nothing above. Differences from the one-sided rule, everything else identical (fair, spread / 5-95% validity, LAT, post-only,
queue and fill engine logic, 10 contracts a quote, no fee, settlement, grid, clustering, split, looks and pass bar):
- Both sides are quoted at once, all the time: bid long at floor_cent(fair_long - K) and bid short at
  floor_cent(fair_short - K) (a long offer at 1 - that), each while its own fair is valid. No 35% floor (a classic maker
  quotes both sides; the short bid IS the offer). No "one side per market": filling one side doesn't stop the other.
- Inventory: net = long contracts - short contracts held. A side quotes (and fills) only up to |net| <= 50 after the fill
  (`MAX_NET`), and at most 200 contracts bought on a side per market (`MAX_GROSS`). No skewing of prices by inventory.
- P&L: every fill held to the result (a long + a short contract pay exactly $1, which is the round trip's locked spread;
  the netting Polymarket US does is the same money). ROI = P&L over all money spent on fills (gross, conservative).
  Markouts per fill as above. Stored in mk_fills2; verdict = the same procedure on those fills (leader groups, LAT 0.25s).
Also reported (descriptive): share of contracts matched into round trips (min(long, short) x 2 / all) and the P&L of the
matched part vs the leftover inventory.
"""

from __future__ import annotations

import argparse
import bisect
import math
import sqlite3
import sys
import time

import pandas as pd
import requests

import mm_sim
import pmus_paper
from mm_sim import Match, Team, simulate, up_intervals
from polymarket_us import POLY_US_BASE

K_GRID = (0.01, 0.02, 0.03, 0.04)
LAT_GRID = (0.25, 0.5, 1.5)
PRIMARY_LAT = 0.25
HORIZONS = (10, 60, 300)
LOOK_DAYS, MIN_FIRST_LOOK, MIN_TRAIN = (7, 14, 21), 100, 30
T_HELD, T_MARK, MIN_PER_DAY = 2.5, 3.0, 10.0
CONTROL = ("esports",)
RESULT_AFTER_S = 3 * 3600.0        # ask for a result once the event started this long ago
FILL_COLS = ["cid", "slug", "grp", "k", "lat", "team", "ts", "price", "contracts", "cost", "pnl", "mark10", "mark60",
             "mark300", "start_ts"]
SIM_SCHEMA = """
CREATE TABLE IF NOT EXISTS mk_results (slug TEXT PRIMARY KEY, settlement REAL NOT NULL, ts REAL NOT NULL);
CREATE TABLE IF NOT EXISTS mk_fills (cid TEXT NOT NULL, slug TEXT NOT NULL, grp TEXT, k REAL NOT NULL, lat REAL NOT NULL,
    team INTEGER, ts REAL, price REAL, contracts INTEGER, cost REAL, pnl REAL, mark10 REAL, mark60 REAL, mark300 REAL,
    start_ts REAL);
CREATE INDEX IF NOT EXISTS idx_mk_fills ON mk_fills (k, lat);
CREATE TABLE IF NOT EXISTS mk_scored (slug TEXT PRIMARY KEY, ts REAL NOT NULL, fills INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS mk_fills2 (cid TEXT NOT NULL, slug TEXT NOT NULL, grp TEXT, k REAL NOT NULL, lat REAL NOT NULL,
    team INTEGER, ts REAL, price REAL, contracts INTEGER, cost REAL, pnl REAL, mark10 REAL, mark60 REAL, mark300 REAL,
    start_ts REAL);
CREATE INDEX IF NOT EXISTS idx_mk_fills2 ON mk_fills2 (k, lat);
"""
MAX_NET, MAX_GROSS = 50, 200           # two-sided variant: |long - short| and contracts bought a side per market

# The fill engine and validity constants are mm_sim's own (imported, not copied), so both tests stay identical.
assert (mm_sim.MAX_G_SPREAD, mm_sim.MIN_FAIR, mm_sim.LO, mm_sim.HI, mm_sim.QUOTE_SIZE, mm_sim.MAX_TEAM) == \
    (0.04, 0.35, 0.05, 0.95, 10, 50)


def kalshi_frame(k: pd.DataFrame, complement: bool = False) -> pd.DataFrame:
    """mk_k rows (ts, bid, ask) as the (ts, bid, ask) frame mm_sim.Team reads; complement = the other side's view."""
    d = k[["ts", "bid", "ask"]].copy()
    if complement:
        d = pd.DataFrame({"ts": d["ts"], "bid": 1 - d["ask"], "ask": 1 - d["bid"]})
    d = d.astype({"bid": float, "ask": float}).round({"bid": 4, "ask": 4})
    return d.where(d.notna(), None).reset_index(drop=True)


def payout(settlement: float | None, team: int) -> float | None:
    """Team 0 = US long. Long pays the settlement value, short 1 - it."""
    if settlement is None:
        return None
    return float(settlement) if team == 0 else 1.0 - float(settlement)


def simulate_two_sided(m: Match, k: float, lat: float) -> list[dict]:
    """The two-sided variant (module docstring): mm_sim.simulate's events, queue and fill logic, with both sides quoted
    at once under an inventory limit instead of the 35% floor and one side per market."""
    teams = [Team(m, 0), Team(m, 1)]
    events = []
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

    def room(j: int) -> int:
        net = held[0] - held[1] if j == 0 else held[1] - held[0]
        return max(0, min(MAX_NET - net, MAX_GROSS - held[j]))

    fills = []
    for when, _, kind, j, x in events:
        t = teams[j]
        if kind == "quote":
            fair = t.fair(x)
            state, _, seen_ask = t.book(x)
            target = None if fair is None else mm_sim.floor_cent(fair - k)
            size = min(mm_sim.QUOTE_SIZE, room(j))
            ok = (target is not None and mm_sim.LO <= target <= mm_sim.HI and mm_sim.is_up(m.up, when)
                  and state == "MARKET_STATE_OPEN" and seen_ask is not None and target < seen_ask - mm_sim.EPS and size > 0)
            if not ok:
                quote[j] = None
                continue
            if quote[j] is None or abs(target - quote[j]) > mm_sim.EPS or left[j] == 0:
                _, levels_now, _ = t.book(when)
                quote[j], queue[j], left[j] = target, mm_sim.queue_at(levels_now, target), size
        else:
            price, qty = x
            q = quote[j]
            if q is None or left[j] <= 0 or price > q + mm_sim.EPS:
                continue
            if price < q - mm_sim.EPS:
                got = left[j]
            else:
                queue[j] -= qty
                got = 0 if queue[j] >= 0 else min(left[j], -queue[j])
                queue[j] = max(queue[j], 0.0)
            got = int(math.floor(min(got, room(j))))
            if got <= 0:
                continue
            left[j] -= got
            held[j] += got
            fills.append({"cid": m.cid, "team": j, "ts": when, "price": q, "contracts": got})
    return fills


def round_trips(d: pd.DataFrame) -> dict:
    """Descriptive: per market, min(long, short) contracts are matched pairs (each pays exactly $1). Share of contracts
    matched, and the P&L of the matched part (average-price pairs) vs the leftover inventory."""
    if d.empty:
        return {"contracts": 0, "matched_share": math.nan, "matched_pnl": 0.0, "leftover_pnl": 0.0}
    matched = pnl_m = 0.0
    for _, x in d.groupby("slug"):
        n = {j: x.loc[x["team"] == j, "contracts"].sum() for j in (0, 1)}
        avg = {j: (x.loc[x["team"] == j, "cost"].sum() / n[j]) if n[j] else 0.0 for j in (0, 1)}
        pairs = min(n[0], n[1])
        matched += 2 * pairs
        pnl_m += pairs * (1 - avg[0] - avg[1])
    total = float(d["contracts"].sum())
    return {"contracts": total, "matched_share": matched / total if total else math.nan, "matched_pnl": pnl_m,
            "leftover_pnl": float(d["pnl"].sum()) - pnl_m}


def score(m: Match, fills: list[dict], settlement: float | None) -> pd.DataFrame:
    if not fills:
        return pd.DataFrame()
    teams = [Team(m, 0), Team(m, 1)]
    rows = []
    for f in fills:
        t, n, p = teams[f["team"]], f["contracts"], f["price"]
        pay = payout(settlement, f["team"])
        r = dict(f, cost=n * p, start_ts=m.start_ts, status="settled" if pay is not None else "open",
                 pnl=None if pay is None else n * (pay - p))
        for h in HORIZONS:
            later = None
            i = bisect.bisect_right(t.g_ts, f["ts"] + h) - 1
            while i >= 0 and later is None:
                later = t.fair(t.g_ts[i])
                i -= 1
            r[f"mark{h}"] = None if later is None else n * (later - p)
        rows.append(r)
    return pd.DataFrame(rows)


def load(db: str, slugs: set[str] | None = None) -> list[tuple[Match, dict]]:
    """(Match, link row) per US market. Match.cid is the US market slug; side0 = 0 (team 0 = US long)."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        links = pd.read_sql_query("SELECT * FROM mk_links", con)
        conn = pd.read_sql_query("SELECT ts, feed, up FROM mm_conn", con)
        conn["feed"] = conn["feed"].replace({"kalshi": "global"})          # mm_sim.up_intervals' names
        up = up_intervals(conn)
        res = dict(con.execute("SELECT slug, settlement FROM mk_results").fetchall()) if con.execute(
            "SELECT 1 FROM sqlite_master WHERE name = 'mk_results'").fetchone() else {}
        out = []
        for l in links.itertuples():
            if slugs is not None and l.slug not in slugs:
                continue
            kl = pd.read_sql_query("SELECT ts, bid, ask FROM mk_k WHERE ticker = ? ORDER BY ts", con, params=(l.k_long,))
            ks = (pd.read_sql_query("SELECT ts, bid, ask FROM mk_k WHERE ticker = ? ORDER BY ts", con, params=(l.k_short,))
                  if l.k_short else None)
            us = pd.read_sql_query("SELECT ts, state, bids, asks FROM mm_us WHERE slug = ? ORDER BY ts", con, params=(l.slug,))
            tr = pd.read_sql_query("SELECT ts, price, qty, taker_side FROM mm_us_trades WHERE slug = ? ORDER BY ts", con,
                                   params=(l.slug,))
            if kl.empty or us.empty:
                continue
            g = {0: kalshi_frame(kl), 1: kalshi_frame(ks) if ks is not None and len(ks) else kalshi_frame(kl, complement=True)}
            r = res.get(l.slug)
            out.append((Match(l.slug, 0, None, float(l.start_ts or 0), g, us, tr, up),
                        {"us_event": l.us_event, "grp": l.grp, "settlement": None if r is None else float(r)}))
        return out
    finally:
        con.close()


def market_settlement(session: requests.Session, slug: str) -> float | None:
    """Long side's settlement price (1, 0, or a void value), None while open. Public GET."""
    try:
        r = session.get(f"{POLY_US_BASE}/v1/markets/{slug}/settlement", timeout=8)
        if r.status_code != 200:
            return None
        v = r.json().get("settlement")
        return None if v is None else float(v)
    except (requests.RequestException, ValueError, TypeError):
        return None


def fetch_results(db: str, now: float | None = None, session: requests.Session | None = None) -> int:
    """Polymarket US settlement for linked markets that started RESULT_AFTER_S ago and have none yet."""
    now = time.time() if now is None else now
    session = session or requests.Session()
    con = sqlite3.connect(db, timeout=60)
    try:
        con.executescript(SIM_SCHEMA)
        todo = [r[0] for r in con.execute("SELECT slug FROM mk_links WHERE start_ts < ? AND slug NOT IN (SELECT slug FROM mk_results)",
                                          (now - RESULT_AFTER_S,))]
    finally:
        con.close()
    got = []
    for slug in todo:
        s = market_settlement(session, slug)
        if s is not None:
            got.append((slug, float(s), now))
        time.sleep(0.4)
    if got:
        con = sqlite3.connect(db, timeout=60)
        try:
            with con:
                con.executemany("INSERT OR REPLACE INTO mk_results VALUES (?, ?, ?)", got)
        finally:
            con.close()
    return len(got)


def update(db: str, now: float | None = None) -> int:
    """Score every settled market not scored yet, all cells, into mk_fills (once). Returns markets scored."""
    now = time.time() if now is None else now
    con = sqlite3.connect(db, timeout=60)
    try:
        con.executescript(SIM_SCHEMA)
        todo = [r[0] for r in con.execute("SELECT slug FROM mk_results WHERE slug NOT IN (SELECT slug FROM mk_scored)")]
    finally:
        con.close()
    n = 0
    for slug in todo:
        rows: dict[str, list[tuple]] = {"mk_fills": [], "mk_fills2": []}
        for m, info in load(db, {slug}):
            for k in K_GRID:
                for lat in LAT_GRID:
                    for table, sim in (("mk_fills", simulate), ("mk_fills2", simulate_two_sided)):
                        d = score(m, sim(m, k, lat), info["settlement"])
                        if len(d):
                            d = d.assign(slug=m.cid, cid=info["us_event"], grp=info["grp"], k=k, lat=lat)
                            rows[table] += [tuple(r) for r in d[FILL_COLS].itertuples(index=False)]
        con = sqlite3.connect(db, timeout=60)
        try:
            with con:
                for table, r in rows.items():
                    con.executemany(f"INSERT INTO {table} VALUES ({','.join('?' * len(FILL_COLS))})", r)
                con.execute("INSERT OR REPLACE INTO mk_scored VALUES (?, ?, ?)", (slug, now, len(rows["mk_fills"])))
        finally:
            con.close()
        n += 1
    return n


def stored_cells(db: str, control: bool = False, two_sided: bool = False) -> dict[tuple[float, float], pd.DataFrame]:
    """mk_fills (or mk_fills2, the two-sided variant) per cell: the leader groups or the esports control."""
    table = "mk_fills2" if two_sided else "mk_fills"
    # Read cell by cell with the group filter in SQL, and share repeated strings: reading the whole table and
    # filtering in pandas OOM-killed mmk-sim at its 500 MB cap once mk_fills2 reached ~450k rows (Dec 12 2026).
    groups = ",".join("?" * len(CONTROL))
    where = f"grp {'IN' if control else 'NOT IN'} ({groups}) AND ROUND(k, 4) = ? AND ROUND(lat, 4) = ?"
    cols = ",".join(FILL_COLS)
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        has = con.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone()
        out = {}
        for k in K_GRID:
            for lat in LAT_GRID:
                f = (pd.read_sql_query(f"SELECT {cols} FROM {table} WHERE {where} ORDER BY rowid", con,
                                       params=(*sorted(CONTROL), k, lat)) if has else pd.DataFrame(columns=FILL_COLS))
                for c in ("cid", "slug", "grp", "team"):
                    if f[c].dtype == object:
                        f[c] = f[c].map(lambda x: sys.intern(x) if isinstance(x, str) else x)
                out[(k, lat)] = f.assign(status="settled")
    finally:
        con.close()
    return out


def verdict(cells: dict[tuple[float, float], pd.DataFrame], start: float, now: float) -> dict:
    """The fixed decision (module docstring); the same procedure as mm_sim.verdict at this module's grid."""
    saved = (mm_sim.K_GRID, mm_sim.PRIMARY_LAT, mm_sim.LOOK_DAYS, mm_sim.MIN_FIRST_LOOK, mm_sim.MIN_TRAIN,
             mm_sim.T_HELD, mm_sim.T_MARK, mm_sim.MIN_PER_DAY)
    assert saved == (K_GRID, PRIMARY_LAT, LOOK_DAYS, MIN_FIRST_LOOK, MIN_TRAIN, T_HELD, T_MARK, MIN_PER_DAY)
    return mm_sim.verdict(cells, start, now)


def cell_line(k: float, lat: float, d: pd.DataFrame) -> str:
    s = mm_sim.cell_stats(d)
    pct = lambda x: f"{x['roi'] * 100:+.1f}%" if x["roi"] == x["roi"] else "   n/a"
    if not s["matches"]:
        return f"{k * 100:.0f}c   {lat:<5}  0"
    h = s["held"]
    return (f"{k * 100:.0f}c   {lat:<5}  {s['matches']:>7} {s['fills']:>5} {s['contracts']:>9}  {pct(h)} +/- {h['se'] * 100:.1f}  "
            f"{pct(s['mark10']):>8} {pct(s['mark60']):>8} {pct(s['mark300']):>8}")


def report(db: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    try:
        start = con.execute("SELECT MIN(ts) FROM mm_conn").fetchone()[0]
        has = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'mk_fills'").fetchone()
        by = pd.read_sql_query(f"SELECT grp, k, cid, cost, pnl, mark300 FROM mk_fills WHERE lat = {PRIMARY_LAT}", con) if has else None
        scored = con.execute("SELECT COUNT(*) FROM mk_scored").fetchone()[0] if has else 0
    finally:
        con.close()
    if start is None:
        return "Kalshi-anchored maker test: no data yet"
    head = "K     LAT    events fills contracts  held ROI          mark10   mark60   mark300"
    lines = [f"Kalshi-anchored maker test (mmk_sim.py; {scored} settled US markets scored; pooled over dollars, errors by event)",
             "Leader groups (the verdict):", head]
    cells = stored_cells(db)
    lines += [cell_line(k, lat, d) for (k, lat), d in cells.items()]
    one_sided = verdict_line("verdict (one-sided)", verdict(cells, start, now))
    del cells  # free before the much larger two-sided table is read
    lines += ["Esports control (global leads there; not in the verdict):", head]
    lines += [cell_line(k, lat, d) for (k, lat), d in stored_cells(db, control=True).items()]
    if by is not None and len(by):
        lines.append(f"By group at {PRIMARY_LAT}s (informational): events, held ROI by K")
        for g, x in by.groupby("grp"):
            parts = []
            for k, y in x.groupby("k"):
                s = pmus_paper.stats(y.assign(status="settled"))
                parts.append(f"{k * 100:.0f}c {s['roi'] * 100:+.1f}% +/- {s['se'] * 100:.1f}")
            lines.append(f"  {g:8s} {x['cid'].nunique():4d}  " + "  ".join(parts))
    cells2 = stored_cells(db, two_sided=True)
    lines += ["Two-sided variant, leader groups (its own verdict):", head]
    lines += [cell_line(k, lat, d) for (k, lat), d in cells2.items()]
    lines.append(f"Two-sided round trips at {PRIMARY_LAT}s (descriptive): share of contracts matched, matched / leftover P&L")
    for k in K_GRID:
        rt = round_trips(cells2[(k, PRIMARY_LAT)])
        if rt["contracts"]:
            lines.append(f"  {k * 100:.0f}c  {rt['matched_share'] * 100:.0f}% of {rt['contracts']:.0f}  "
                         f"${rt['matched_pnl']:+.2f} / ${rt['leftover_pnl']:+.2f}")
    lines.append(one_sided)
    lines.append(verdict_line("verdict (two-sided)", verdict(cells2, start, now)))
    return "\n".join(lines)


def verdict_line(label: str, v: dict) -> str:
    pct = lambda s: f"{s['roi'] * 100:+.1f}%"
    return (f"{label}: {v['verdict']} (day {v['days']:.1f}, {v['matches']} events with fills at {PRIMARY_LAT}s"
            + (f"; picked {v['k'] * 100:.0f}c, test held {pct(v['test_held'])} t {v['test_held']['t']:.2f}, 300s markout "
               f"{pct(v['test_mark300'])} t {v['test_mark300']['t']:.2f}, ${v['per_day']:.2f}/day" if v.get("k") else "") + ")")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default="mmk.db")
    ap.add_argument("--update", action="store_true", help="fetch results and score newly settled markets first")
    a = ap.parse_args(argv)
    if a.update:
        print(f"results: {fetch_results(a.db)} new; scored {update(a.db)} newly settled markets")
    print(report(a.db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
