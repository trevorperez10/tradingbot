"""The hedged quoting shadow test (mm_live.py --hedged) for the web dashboard. Read-only.

The bot sends no orders: a "request" is one it would have sent, and a fill is simulated from the trades that really happened.
What it measures is whether we keep up in live matches. Verdicts on profit come from the forward tests in FORWARD. Their rules
allow only the number of matches to be shown before the look, so this page counts matches and computes no result.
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
# The tests on future matches: first and last start, looked at once `look` matches have a fill, no verdict under `least`.
# research/ isn't on the server, so the numbers are repeated here; tests/test_webapi_hedged.py checks them against the rules.
FORWARD = {
    "hedged_quotes_forward": dict(name="Does it make money?", start=1798416000.0,
        asks="The strategy as it stands, held to the result.",
        bar="Return held to the result t 2.5 or more, value after 30 minutes t 2 or more, both halves positive, at least $10 a day."),
    "hedged_quotes_pause_forward": dict(name="Does pausing after a jump help?", start=1798502400.0,
        asks="The same, but both bids are pulled for 2 seconds after a price jump of 2 cents or more.",
        bar="Better than without the pause: t 2 or more after 5 minutes, and still ahead after 30 minutes and at the result."),
    "hedged_quotes_dodge_forward": dict(name="Does avoiding connected traders help?", start=1798675200.0,
        asks="The same, but a bid is pulled while a trader connected directly to the exchange looks likely to hit it.",
        bar="Better than without it and than pulling at the wrong times: t 2 or more after 5 minutes for both. Still ahead of the rule after 30 minutes and at the result, with at least 80% of its dollars."),
}
LAST, LOOK, LEAST = 1801440000.0, 300, 150
SHARE = 713 / 880                        # of the finished matches of Dec 2-26, those where the strategy had a fill (the rules count only these)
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


def forward(paths: Paths, reg: dict, now: float) -> list[dict]:
    """Progress of each forward test: finished matches, roughly how many count, and when the look is due at the last week's pace."""
    m = None
    try:
        if paths.pmus and paths.mm:
            con = connect(paths.mm)
            try:
                k = read(con, "SELECT cid, start_ts FROM mm_links WHERE start_ts >= ?", (min(now - 8 * DAY, *(t["start"] for t in FORWARD.values())),))
            finally:
                con.close()
            con = connect(paths.pmus)
            try:
                m = k.merge(read(con, "SELECT cid, result FROM pmus_matches"), on="cid", how="left")
            finally:
                con.close()
    except (sqlite3.Error, pd.errors.DatabaseError):
        pass                                                                    # shown as unknown, never as 0
    out = []
    for i, t in FORWARD.items():
        e = reg.get(i)
        row = {"id": i, **t, "status": e.status if e else None, "evidence": e.evidence if e else "simulated_fill", "summary": e.summary if e else None, "last": LAST, "look": LOOK, "least": LEAST}
        if m is not None:
            x = m[(m["start_ts"] >= t["start"]) & (m["start_ts"] < LAST) & (m["start_ts"] <= now)]
            done = int(x["result"].notna().sum())
            week = m[m["start_ts"].between(now - 8 * DAY, now - DAY) & m["result"].notna()]  # skips the last day: results arrive late
            pace, have = len(week) / 7 * SHARE, done * SHARE
            due = max(now, t["start"]) + max(LOOK - have, 0) / pace * DAY if pace else math.inf
            row |= {"finished": done, "waiting": len(x) - done, "counted": min(round(have), LOOK), "per_day": pace, "due": min(due, LAST), "at_cutoff": due > LAST,
                    "expected": min(LOOK, round(have + pace * max(LAST - max(now, t["start"]), 0) / DAY))}
        out.append(row)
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
           for e in (reg.get(i) for i in ("hedged_quotes_audit", "hedged_quotes")) if e]
    lim = mm_live.HEDGED
    base = {"generated_ts": now, "reference": ref, "forward": forward(paths, reg, now), "rule": {"k": lim.k, "quote_size": lim.quote_size, "max_net": lim.max_net, "delay_s": lim.shadow_delay_s}}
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
