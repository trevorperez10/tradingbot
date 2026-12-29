"""The hedged quoting shadow test (mm_live.py --hedged) for the web dashboard. Read-only.

The bot sends no orders: a "request" is one it would have sent, and a fill is simulated from the trades that really happened.
What it measures is whether we keep up in live matches. The strategy's verdict comes from the frozen forward test
(research/triangulation/forward.py), not from this page.
"""

from __future__ import annotations

import json
import math
import sqlite3
import time

import numpy as np
import pandas as pd

import experiments
import mm_live
from webapi.data import LEDGER_COLS, STALE_S, Paths, clean, connect, daily_series, pos_key, read
from webapi.research import ratio_stats

EXCHANGE_PER_S = 25                      # Polymarket US: requests a second from one address, all our programs together
DAY = 86400.0
EMPTY = pd.DataFrame(columns=[*LEDGER_COLS, "slug", "team", "price"])


def open_db(path: str) -> sqlite3.Connection:
    """data.connect, or the file as it stands when the bot isn't running: a closed WAL database can't be opened mode=ro
    from a service that may not write next to it."""
    con = connect(path)
    try:
        con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone()
        return con
    except sqlite3.OperationalError:
        con.close()
    con = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True, timeout=10)
    con.execute("PRAGMA query_only = ON")
    return con


def _fills(con: sqlite3.Connection) -> pd.DataFrame:
    f = read(con, "SELECT ts, cid, slug, team, price, qty AS contracts, cost, payout, pnl, settled_ts FROM ml_fills WHERE mode = 'shadow'")
    if f.empty:
        return EMPTY
    for c in ("payout", "pnl", "settled_ts"):
        f[c] = pd.to_numeric(f[c], errors="coerce")
    f["pos"], f["fee"] = pos_key(f["cid"], f["team"]), 0.0                      # resting orders pay no fee
    return f.reindex(columns=EMPTY.columns)


def _status(con: sqlite3.Connection) -> dict | None:
    st = read(con, "SELECT * FROM ml_status")
    return None if st.empty else {k: None if pd.isna(v) else v for k, v in st.iloc[0].to_dict().items()}


def load(path: str) -> dict | None:
    """For the overview: the heartbeat and the simulated fills. None if the file can't be read yet."""
    try:
        con = open_db(path)
        try:
            return {"status": _status(con), "fills": _fills(con)}
        finally:
            con.close()
    except (sqlite3.Error, pd.errors.DatabaseError):
        return None


def busiest(ts: np.ndarray) -> int:
    """Most requests in any one second (sliding, not clock seconds)."""
    ts = np.sort(ts)
    return int((np.arange(1, len(ts) + 1) - np.searchsorted(ts, ts - 1.0, side="right")).max()) if len(ts) else 0


def by_match(f: pd.DataFrame) -> pd.DataFrame:
    """One row per match. A pair (one contract of each team) pays exactly $1; it is valued at each side's average price."""
    q = f.groupby(["cid", "team"])[["contracts", "cost"]].sum().unstack("team", fill_value=0.0)
    n, c = (q[x].reindex(columns=[0, 1], fill_value=0.0) for x in ("contracts", "cost"))
    avg = c / n.where(n > 0)
    m = pd.DataFrame({"n0": n[0], "n1": n[1], "avg0": avg[0], "avg1": avg[1], "cost": c[0] + c[1], "pairs": n.min(axis=1)})
    m["pair_cost"] = avg[0] + avg[1]
    m["pair_pnl"] = (m["pairs"] * (1 - m["pair_cost"])).fillna(0.0)
    m["at_risk"] = (m["cost"] - m["pairs"]).clip(lower=0)                       # the most the match can still lose
    g = f.groupby("cid")
    m["fills"], m["last_ts"], m["settled_ts"], m["slug"] = g.size(), g["ts"].max(), g["settled_ts"].max(), g["slug"].first()
    m["pnl"] = g["pnl"].sum(min_count=1).where(m["settled_ts"].notna())
    return m.reset_index()


def speed(a: pd.DataFrame, sp: pd.DataFrame) -> dict:
    """Do we keep up? Requests of the last 24 hours, and the feed's delay behind the exchange's clock."""
    w = a["latency_ms"].dropna() / 1000
    done = a[a["status"] != "pending"]
    return {
        "requests": len(a), "by_kind": a["kind"].value_counts().to_dict(), "busiest_second": busiest(a["ts"].to_numpy(dtype=float)),
        "cap_second": int(mm_live.HEDGED.req_per_s + mm_live.HEDGED.req_burst), "exchange_second": EXCHANGE_PER_S,
        "wait_median": w.median(), "wait_p99": w.quantile(0.99) if len(w) else math.nan, "wait_max": w.max(), "over_1s": (w > 1).mean() if len(w) else math.nan,
        "refused": (done["status"] == "refused").mean() if len(done) else math.nan, "errors": int((done["status"] == "error").sum()),
        "updates": int(sp["msgs"].sum()), "feed_median": sp["lag50"].median(), "feed_p99_worst": sp["lag99"].max(), "live_peak": sp["live"].max() if len(sp) else None}


def hours(a: pd.DataFrame, now: float) -> list[dict]:
    """Per UTC hour, the last 24: requests, the busiest second and the slowest 1% of waits. Quiet hours have no row."""
    out = []
    for h, g in a.groupby((a["ts"] // 3600).astype(int)):
        out.append({"ts": h * 3600.0, "requests": len(g), "busiest": busiest(g["ts"].to_numpy(dtype=float)), "wait_p99": (g["latency_ms"].dropna() / 1000).quantile(0.99)})
    return out


def _names(pmus: str | None, cids: list[str]) -> dict[str, dict]:
    if not pmus or not cids:
        return {}
    con = connect(pmus)
    try:
        q = read(con, f"SELECT cid, title, name0, name1, game FROM pmus_matches WHERE cid IN ({', '.join('?' * len(cids))})", tuple(cids))
    finally:
        con.close()
    return {r["cid"]: r for r in q.to_dict("records")}


def page(paths: Paths, now: float | None = None, limit: int = 60) -> dict:
    now = time.time() if now is None else now
    reg = {e.id: e for e in experiments.load()}
    ref = [{"id": e.id, "title": e.title, "status": e.status, "evidence": e.evidence, "summary": e.summary}
           for e in (reg.get(i) for i in ("hedged_quotes_forward", "hedged_quotes_audit", "hedged_quotes")) if e]
    lim = mm_live.HEDGED
    base = {"generated_ts": now, "reference": ref, "rule": {"k": lim.k, "quote_size": lim.quote_size, "max_net": lim.max_net, "delay_s": lim.shadow_delay_s}}
    try:
        con = open_db(paths.hedged) if paths.hedged else None
        if con is None:
            return clean({**base, "state": "not_started"})
        try:
            st, f = _status(con), _fills(con)
            a = read(con, "SELECT ts, cid, team, kind, price, qty, status, latency_ms FROM ml_actions WHERE mode = 'shadow' AND ts >= ? ORDER BY ts", (now - DAY,))
            first = con.execute("SELECT MIN(ts) FROM ml_speed").fetchone()[0]
            sp = read(con, "SELECT * FROM ml_speed WHERE ts >= ?", (now - DAY,))
        finally:
            con.close()
    except (sqlite3.Error, pd.errors.DatabaseError) as exc:
        return clean({**base, "state": "unreadable", "error": str(exc)})
    if st is None:
        return clean({**base, "state": "starting"})
    age = now - float(st["updated_ts"])
    m = by_match(f) if len(f) else pd.DataFrame()
    done = m[m["settled_ts"].notna()] if len(m) else m
    s = ratio_stats(f[f["settled_ts"].notna()]) if len(done) else {}
    recent = a.tail(25).iloc[::-1]
    names = _names(paths.pmus, sorted(set(m["cid"]) | set(recent["cid"].dropna())) if len(m) else sorted(set(recent["cid"].dropna())))
    team = lambda cid, j: (names.get(cid) or {}).get(f"name{int(j)}")
    label = lambda cid, slug=None: (names.get(cid) or {}).get("title") or slug or cid
    rows = [] if m.empty else [
        {**r, "title": label(r["cid"], r["slug"]), "team0": team(r["cid"], 0), "team1": team(r["cid"], 1), "game": (names.get(r["cid"]) or {}).get("game")}
        for r in m.sort_values("last_ts", ascending=False).head(limit).to_dict("records")]
    return clean({
        **base,
        "state": "stale" if age > STALE_S else "halted" if st["halted"] else "running",
        "updated_ts": st["updated_ts"], "started_ts": st["started_ts"], "first_ts": first, "halted": st["halted"], "feeds": json.loads(st["feeds"] or "{}"),
        "links": st["links"], "quotes": st["quotes"], "live": None if sp.empty else sp["live"].iloc[-1],
        "result": {"pnl": s.get("pnl"), "cost": s.get("cost"), "roi": s.get("roi"), "se": s.get("se"), "t": s.get("t"), "matches": len(done),
                   "fills": len(f), "contracts": f["contracts"].sum(), "matches_filled": len(m), "open_matches": len(m) - len(done),
                   "open_cost": 0.0 if m.empty else m.loc[m["settled_ts"].isna(), "cost"].sum(), "open_at_risk": 0.0 if m.empty else m.loc[m["settled_ts"].isna(), "at_risk"].sum(),
                   "paired": 2 * m["pairs"].sum() / f["contracts"].sum() if len(f) else math.nan,
                   "pair_pnl": done["pair_pnl"].sum() if len(done) else math.nan, "unpaired_pnl": (done["pnl"] - done["pair_pnl"]).sum() if len(done) else math.nan},
        "daily": daily_series(f, 0.0, now), "speed": speed(a, sp), "hours": hours(a, now), "matches": rows, "matches_total": len(m),
        "recent": [{**r, "title": label(r["cid"]), "team_name": None if pd.isna(r["team"]) else team(r["cid"], r["team"])} for r in recent.to_dict("records")],
    })
