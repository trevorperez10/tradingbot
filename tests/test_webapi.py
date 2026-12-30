"""The web dashboard API: read-only, GET only, every number tagged with its evidence level and never summed across levels."""

import ast
import dataclasses
import numpy as np
import sqlite3
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import mm_logger
import pmus_logger
import pmus_trader
from webapi import app as webapp
from webapi import data

NOW = 1796700000.0                      # 2026-12-08 03:20 UTC
DAY = 86400.0


def order(mode, cid, ts, status="filled", fill_qty=10, fill_px=0.50, ask=0.50, cost=5.0, fair=0.55, edge=0.08, pnl=None, payout=None,
          settled_ts=None, block_reason=None, qty=10, latency_ms=60.0):
    return dict(mode=mode, ts=ts, cid=cid, status=status, fill_qty=fill_qty, fill_px=fill_px, ask=ask, cost=cost, fair=fair, edge=edge,
                pnl=pnl, payout=payout, settled_ts=settled_ts, block_reason=block_reason, qty=qty, latency_ms=latency_ms, limit_cost=ask + 0.01)


@pytest.fixture
def paths(tmp_path):
    db = tmp_path / "pmus.db"
    p = pmus_logger.PmusDB(str(db))
    p.conn.executescript(pmus_trader.SCHEMA)
    for cid, n0, n1 in (("A", "Alpha", "Beta"), ("B", "Gamma", "Delta"), ("C", "Eps", "Zeta")):
        p.upsert_match(dict(cid=cid, slug=f"aec-cs2-{cid}", game="cs2", title=f"{n0} vs {n1}", name0=n0, name1=n1, side0=0, start_ts=NOW - DAY))
    rows = [
        # real: A won (+5 on 5), B lost (-5 on 5), C open; one partial fill at 0.51 against a 0.50 ask (1c slippage)
        order("live", "A", NOW - 2 * DAY, pnl=5.0, payout=10.0, settled_ts=NOW - DAY),
        order("live", "B", NOW - 2 * DAY, pnl=-5.0, payout=0.0, settled_ts=NOW - 3600),
        order("live", "C", NOW - 600, fill_qty=5, fill_px=0.51, cost=2.6),
        order("live", "C", NOW - 500, status="unfilled", fill_qty=0, fill_px=None, cost=None),
        order("live", "C", NOW - 400, status="blocked", fill_qty=None, fill_px=None, cost=None, block_reason="daily loss"),
        # real, stage 1 (before PmusLimits.stage_start): kept out of every real-money figure, reported on its own
        order("live", "B", pmus_trader.PmusLimits().stage_start - 600, pnl=-7.0, payout=0.0, cost=7.0, settled_ts=pmus_trader.PmusLimits().stage_start + 60),
        # shadow: A won +20 on 20 (must never appear in a real-money figure)
        order("shadow", "A", NOW - 2 * DAY, cost=20.0, fill_qty=40, pnl=20.0, payout=40.0, settled_ts=NOW - DAY),
    ]
    with p.conn:
        for r in rows:
            p.conn.execute(f"INSERT INTO pmus_orders ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", tuple(r.values()))
        p.conn.execute("INSERT INTO pmus_status (id, started_ts, updated_ts, linked, live, polls, errors, limited, note) "
                       "VALUES (1, ?, ?, 12, 3, 100, 0, 0, '')", (NOW - DAY, NOW - 5))
        p.conn.execute("INSERT INTO pmus_quotes VALUES (?, ?, 'C', 1, 0.40, 0.42, 0.47, 0.49)", (NOW - 3, NOW - 3))
    p.close()
    return data.Paths(pmus=str(db), mm=None, mmk=None, kalshi_ledger=None)


def test_real_money_figures_from_the_orders_table(paths):
    o = data.overview(paths, "30d", now=NOW)
    real = o["kpis"]["pmus_real"]
    assert real["evidence"] == "real"
    assert real["pnl"] == pytest.approx(0.0) and real["matches"] == 2
    assert real["wins"] == 1 and real["losses"] == 1 and real["win_rate"] == pytest.approx(0.5)
    assert real["open_matches"] == 1 and real["open_cost"] == pytest.approx(2.6)
    assert real["avg_slippage_c"] == pytest.approx(5 * 1.0 / 25)      # contract-weighted over fills entered in the window
    shadow = o["kpis"]["pmus_shadow"]
    assert shadow["evidence"] == "shadow" and shadow["pnl"] == pytest.approx(20.0)


def test_real_money_counts_the_current_stage_only(paths):
    o = data.overview(paths, "all", now=NOW)
    assert o["kpis"]["pmus_real"]["pnl"] == pytest.approx(0.0) and o["kpis"]["pmus_real"]["matches"] == 2
    assert o["real_earlier_stages"]["pnl"] == pytest.approx(-7.0) and o["real_earlier_stages"]["matches"] == 1
    assert o["execution"]["pmus_real"]["orders"] == 4


def test_today_only_counts_what_settled_today(paths):
    o = data.overview(paths, "today", now=NOW)
    assert o["kpis"]["pmus_real"]["pnl"] == pytest.approx(-5.0)
    assert o["risk"]["daily_pnl"] == pytest.approx(-5.0)
    assert o["risk"]["daily_room"] == pytest.approx(pmus_trader.PmusLimits().max_daily_loss - 5.0)


def test_execution_counts_sent_orders_only(paths):
    ex = data.overview(paths, "30d", now=NOW)["execution"]["pmus_real"]
    assert ex["orders"] == 4 and ex["filled"] == 3                # the blocked signal isn't an order
    assert ex["fill_rate"] == pytest.approx(0.75)
    assert ex["held_back"] == {"daily loss": 1}


def test_every_series_and_book_names_one_evidence_level(paths):
    o = data.overview(paths, "all", now=NOW)
    for sect in ("kpis", "execution"):
        for v in o[sect].values():
            assert v["evidence"] in data.EVIDENCE
    for s in o["performance"]:
        assert s["evidence"] in data.EVIDENCE
    assert {s["key"] for s in o["performance"]} == {"pmus_real", "pmus_shadow"}
    real = next(s for s in o["performance"] if s["key"] == "pmus_real")
    assert [p["cum_pnl"] for p in real["points"]] == pytest.approx([5.0, 0.0])


def test_markets_orient_to_global_outcome_zero(paths):
    m = data.overview(paths, "30d", now=NOW)["markets"]
    assert len(m) == 1 and m[0]["team0"] == "Eps"
    assert m[0]["global_mid"] == pytest.approx(0.48) and m[0]["us_ask"] == pytest.approx(0.42)
    assert m[0]["best_side"] == "Eps" and m[0]["best_edge"] > 0.04


def test_missing_data_is_none_not_zero(tmp_path):
    db = tmp_path / "empty.db"
    pmus_logger.PmusDB(str(db)).close()
    o = data.overview(data.Paths(pmus=str(db), mm=None, mmk=None, kalshi_ledger=None), "7d", now=NOW)
    assert o["kpis"] == {} and o["risk"] is None and o["markets"] == []


def test_connections_are_read_only(paths):
    con = data.connect(paths.pmus)
    with pytest.raises(sqlite3.OperationalError):
        con.execute("DELETE FROM pmus_orders")
    con.close()


def test_api_has_only_get_routes(paths, monkeypatch):
    for r in webapp.app.routes:
        assert set(getattr(r, "methods", None) or {"GET"}) <= {"GET", "HEAD"}, r.path
    monkeypatch.setattr(data.Paths, "from_env", classmethod(lambda cls: paths))
    webapp._cache.clear()
    c = TestClient(webapp.app)
    assert c.get("/api/overview?range=7d").status_code == 200
    assert c.get("/api/overview?range=bogus").status_code == 422
    assert c.post("/api/overview").status_code == 405


def test_api_imports_no_order_code():
    for f in Path(data.__file__).parent.glob("*.py"):
        tree = ast.parse(f.read_text())
        names = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
        assert "executor" not in names | mods, f


# ---- Hand-calculated fixtures (each number worked out by hand in the comment) -----------------------------------------

def test_clustered_roi_by_hand():
    # Two matches: +5 on 5, -5 on 5. r = 0 / 10 = 0. Residuals (pnl - r*cost) = 5, -5; sum of squares 50;
    # se = sqrt(50 * n/(n-1) = 100) / 10 = 1.0
    roi, se = data.clustered_roi(pd.Series([5.0, -5.0]), pd.Series([5.0, 5.0]))
    assert roi == pytest.approx(0.0) and se == pytest.approx(1.0)


def test_max_drawdown_by_hand():
    # Settled P&L in settlement order 3, -5, 4, -6 -> cumulative 3, -2, 2, -4. Peak (floored at 0) 3, 3, 3, 3.
    # Drawdowns 0, -5, -1, -7 -> max drawdown -7, peak 3.
    led = pd.DataFrame({"settled_ts": [1.0, 2.0, 3.0, 4.0], "pnl": [3.0, -5.0, 4.0, -6.0]})
    assert data.max_drawdown(led, 0.0) == (pytest.approx(-7.0), pytest.approx(3.0))


def test_both_teams_bought_is_one_win_and_one_loss_not_a_void():
    # Paper bought both teams of match M: team 0 won (10 contracts paid $10), team 1 lost (10 paid $0).
    # Summed per match that is payout 10 / contracts 20 = 0.5 a contract -> "void" (the old bug). Per position: 1 W, 1 L.
    led = pd.DataFrame({"cid": ["M", "M"], "pos": ["M:0", "M:1"], "ts": [0.0, 0.0], "settled_ts": [10.0, 10.0],
                        "cost": [6.0, 4.5], "fee": [0.1, 0.1], "pnl": [4.0, -4.5], "contracts": [10, 10], "payout": [10.0, 0.0],
                        "fair": [np.nan, np.nan], "edge": [np.nan, np.nan], "slip_c": [np.nan, np.nan]})
    m = data.book_metrics(led, 0.0, 100.0)
    assert (m["wins"], m["losses"], m["voids"], m["matches"], m["positions"]) == (1, 1, 0, 1, 2)
    assert m["win_rate"] == pytest.approx(0.5) and m["roi"] == pytest.approx(-0.5 / 10.5)
    assert m["fees"] == pytest.approx(0.2)


def test_expected_win_rate_is_per_position():
    # Position X: 90 contracts at fair 0.9; position Y: 10 contracts at fair 0.3. Per position mean = (0.9 + 0.3) / 2 = 0.6
    # (contract-weighted over rows would give 0.84, a different unit from the per-position win rate).
    led = pd.DataFrame({"cid": ["X", "Y"], "pos": ["X:0", "Y:0"], "ts": [0.0, 0.0], "settled_ts": [1.0, 1.0], "cost": [80.0, 3.0],
                        "fee": [0, 0], "pnl": [10.0, -3.0], "contracts": [90, 10], "payout": [90.0, 0.0], "fair": [0.9, 0.3],
                        "edge": [0.0, 0.0], "slip_c": [0.0, 0.0]})
    assert data.book_metrics(led, 0.0, 10.0)["expected_win_rate"] == pytest.approx(0.6)


def test_fill_rate_and_contract_weighted_fill_fraction_by_hand(tmp_path):
    # Live orders: 10 of 10 filled, 1 of 2 filled, 0 of 8 (unfilled), one error (outcome unknown), one blocked signal.
    # Fill rate = orders with a fill / orders sent = 2 / 4 = 0.5 (error counts as sent, blocked doesn't).
    # Fill fraction = contracts filled / asked over known outcomes = (10 + 1 + 0) / (10 + 2 + 8) = 11 / 20 = 0.55
    # (the old per-order mean would be (1 + 0.5 + 0) / 3 = 0.5).
    db = tmp_path / "p.db"
    p = pmus_logger.PmusDB(str(db))
    p.conn.executescript(pmus_trader.SCHEMA)
    rows = [order("live", "A", NOW - 900, qty=10, fill_qty=10), order("live", "A", NOW - 800, qty=2, fill_qty=1, cost=0.5),
            order("live", "B", NOW - 700, status="unfilled", qty=8, fill_qty=0, fill_px=None, cost=None),
            order("live", "B", NOW - 600, status="error", qty=4, fill_qty=None, fill_px=None, cost=None),
            order("live", "B", NOW - 500, status="blocked", qty=4, fill_qty=None, fill_px=None, cost=None, block_reason="cooldown")]
    with p.conn:
        for r in rows:
            p.conn.execute(f"INSERT INTO pmus_orders ({', '.join(r)}) VALUES ({', '.join('?' * len(r))})", tuple(r.values()))
    p.close()
    o = data.overview(data.Paths(pmus=str(db), mm=None, mmk=None, kalshi_ledger=None), "today", now=NOW, probe=False)
    ex = o["execution"]["pmus_real"]
    assert ex["orders"] == 4 and ex["filled"] == 2 and ex["fill_rate"] == pytest.approx(0.5)
    assert ex["fill_fraction"] == pytest.approx(0.55) and ex["fill_fraction_order_mean"] == pytest.approx(0.5)
    assert ex["by_status"] == {"filled": 2, "unfilled": 1, "error": 1}
    # The error order counts against the total-loss room at full size for 24h, as the trader counts it:
    # 4 contracts at limit 0.51 + fee(0.51) each.
    unk = 4 * (0.51 + pmus_trader.fee(0.51))
    assert o["risk"]["unknown_orders"] == 1 and o["risk"]["unknown_cost"] == pytest.approx(unk)
    assert o["risk"]["total_room"] == pytest.approx(pmus_trader.PmusLimits().max_total_loss - o["risk"]["open_cost"] - unk)


def test_utc_day_boundary():
    # A position settled one second before UTC midnight belongs to the previous day; one at midnight to the new day.
    midnight = pd.Timestamp("2026-12-07", tz="UTC").timestamp()
    led = pd.DataFrame({"cid": ["P", "Q"], "pos": ["P:0", "Q:0"], "ts": [midnight - 3600] * 2, "settled_ts": [midnight - 1, midnight],
                        "cost": [5.0, 5.0], "fee": [0, 0], "pnl": [2.0, -1.0], "contracts": [10, 10], "payout": [7.0, 4.0],
                        "fair": [np.nan] * 2, "edge": [np.nan] * 2, "slip_c": [np.nan] * 2})
    start, end, _ = data.window("today", midnight + 60)
    assert start == midnight
    assert data.book_metrics(led, start, end)["pnl"] == pytest.approx(-1.0)
    assert [p["day"] for p in data.daily_series(led, 0, end)] == ["2026-12-06", "2026-12-07"]


def test_today_prior_is_yesterday_up_to_the_same_time(paths):
    k = data.overview(paths, "today", now=NOW, probe=False)["kpis"]["pmus_real"]
    day0 = pd.Timestamp(NOW, unit="s", tz="UTC").normalize().timestamp()
    assert k["prior_window"] == [pytest.approx(day0 - DAY), pytest.approx(NOW - DAY)]
    # A settled at NOW - DAY: just outside [day0 - DAY, NOW - DAY), so no prior figure (None, never 0)
    assert k["prior_pnl"] is None


# ---- Kalshi attribution and rebates -----------------------------------------------------------------------------------

def test_kalshi_book_counts_only_confirmed_bot_positions(tmp_path):
    f = tmp_path / "attribution_positions.csv"
    pd.DataFrame([
        dict(ticker="KXCS2GAME-26NOV1-A", event_ticker="KXCS2GAME-26NOV1", **{"class": "bot"}, opened_utc="2026-11-20T10:00:00Z",
             closed_utc="2026-11-20T12:00:00Z", cost_basis=4.0, gain_loss=1.0, contracts=5, payout=5.0),
        dict(ticker="KXCS2GAME-26NOV2-B", event_ticker="KXCS2GAME-26NOV2", **{"class": "mixed"}, opened_utc="2026-11-20T10:00:00Z",
             closed_utc="2026-11-20T12:00:00Z", cost_basis=9.0, gain_loss=-9.0, contracts=10, payout=0.0),
        dict(ticker="KXEPLGAME-X-Y", event_ticker="KXEPLGAME-X", **{"class": "manual"}, opened_utc="2026-11-20T10:00:00Z",
             closed_utc="2026-11-20T12:00:00Z", cost_basis=9.0, gain_loss=-9.0, contracts=10, payout=0.0),
    ]).to_csv(f, index=False)
    led, counts = data.kalshi_attribution(str(f))
    assert list(led["pos"]) == ["KXCS2GAME-26NOV1-A"] and led["pnl"].sum() == pytest.approx(1.0)
    assert counts["positions"] == {"bot": 1, "mixed": 1, "manual": 1}


def test_rebates_are_reported_not_added(tmp_path, paths):
    c = tmp_path / "cash.csv"
    c.write_text("date_utc,type,amount,status,transaction_id\n2026-11-23 19:33:39,deposit,75.0,completed,a\n"
                 "2026-11-30 01:00:00,taker fee rebate,1.18,completed,b\n")
    p = data.Paths(pmus=paths.pmus, mm=None, mmk=None, kalshi_ledger=None, pmus_cash=str(c))
    o = data.overview(p, "30d", now=NOW, probe=False)
    assert o["rebates"]["total"] == pytest.approx(1.18) and o["rebates"]["count"] == 1
    assert o["kpis"]["pmus_real"]["pnl"] == pytest.approx(0.0)           # unchanged by the rebate


# ---- Health: unknown is never healthy, stale is degraded, API health is separate -------------------------------------

def _health(paths, units, now=NOW):
    d = data.load(paths, now)
    return data.health(d, units=units, probe=False)


def all_units(state="active", result="success", exit_ts="Tue 2026-12-08 03:00:00 UTC"):
    svc = {u: {"ActiveState": state, "SubState": "running", "Result": result, "ExecMainStatus": "0",
               "ExecMainExitTimestamp": "", "ActiveEnterTimestamp": "Sun 2026-12-06 17:16:00 UTC"} for u in data.SERVICES}
    jobs = {j[0]: {"ActiveState": "inactive", "SubState": "dead", "Result": result, "ExecMainStatus": "0",   # oneshot, finished
                   "ExecMainExitTimestamp": exit_ts} for j in data.JOBS}
    return svc | jobs


def test_health_unknown_without_systemd_is_not_healthy(paths):
    h = _health(paths, None)
    assert h["status"] == "unknown"
    assert any(c["group"] == "service" and c["status"] == "unknown" for c in h["components"])


def test_health_all_ok(paths):
    h = _health(paths, all_units())
    assert h["status"] == "healthy", h["problems"]
    feed = next(c for c in h["components"] if c["group"] == "feed")
    assert feed["age_s"] == pytest.approx(5.0) and feed["errors"] == 0


def test_health_stale_heartbeat_or_failed_job_is_degraded(paths):
    assert _health(paths, all_units(), now=NOW + 600)["status"] == "degraded"
    units = all_units()
    units["mm-sim"]["Result"] = "exit-code"
    units["mm-sim"]["ExecMainStatus"] = "1"
    h = _health(paths, units)
    assert h["status"] == "degraded" and any("Maker sim" in p for p in h["problems"])
    units = all_units()
    units["mm-logger"]["ActiveState"] = "failed"
    assert _health(paths, units)["status"] == "degraded"


def test_missing_values_are_none_not_zero(paths):
    h = _health(paths, all_units())
    shadow = next(c for c in h["components"] if c["name"].startswith("Shadow"))
    assert shadow["last_ts"] is not None
    paper = next(c for c in h["components"] if c["name"].startswith("In-play paper"))
    assert paper["last_ts"] is None and paper["age_s"] is None            # no paper rows: unavailable, not "0s ago"


def test_api_health_does_not_claim_system_health(paths, monkeypatch):
    c = TestClient(webapp.app)
    body = c.get("/api/health").json()
    assert body["api"] == "ok" and body["scope"] == "api_process_only" and "ok" not in body


def test_a_job_running_now_is_ok_until_it_overruns(paths):
    units = all_units()
    units["mm-sim"].update(ActiveState="activating", ExecMainExitTimestamp="", ExecMainStartTimestamp="Tue 2026-12-08 03:15:00 UTC")
    assert _health(paths, units)["status"] == "healthy"
    units["mm-sim"]["ExecMainStartTimestamp"] = "Mon 2026-12-07 23:00:00 UTC"     # running 4h20m against a 2h gap
    assert _health(paths, units)["status"] == "degraded"


def test_low_disk_space_is_a_problem(paths, monkeypatch):
    from types import SimpleNamespace
    at = lambda gb: data.disk_component(paths.pmus, NOW, usage=lambda p: SimpleNamespace(total=38e9, used=0, free=gb * 1e9))
    assert [at(g)["status"] for g in (23, 5.9, 1.9, 0)] == ["ok", "stale", "down", "down"]
    low = at(1.0)
    monkeypatch.setattr(data, "disk_component", lambda path, now: low)
    h = data.health(data.load(paths, NOW), units=all_units(), probe=True)
    assert h["status"] == "degraded" and "Disk space low: 1.0 GB free" in h["problems"]


def test_closed_sockets_are_idle_only_when_there_is_no_match_to_follow(paths, tmp_path):
    db, st = str(tmp_path / "mm.db"), {"started_ts": NOW - DAY, "updated_ts": NOW - 5, "links": 0}
    m = mm_logger.MmDB(db)
    m.con.executemany("INSERT INTO mm_conn VALUES (?, ?, 0, 'links changed')", [(NOW - 3600, "global"), (NOW - 3600, "us")])
    m.con.commit()
    p = dataclasses.replace(paths, mm=db)

    def sockets(start=NOW - DAY, **kw):
        m.set_status(**{**st, **kw})
        con = sqlite3.connect(paths.pmus)
        con.execute("UPDATE pmus_matches SET start_ts = ? WHERE cid = 'C'", (start,))      # C is being quoted live
        con.commit(), con.close()
        h = _health(p, all_units())
        return {c["status"] for c in h["components"] if "socket" in c["name"]}, h["status"]

    assert sockets() == ({"idle"}, "healthy")
    assert sockets(links=2) == ({"down"}, "degraded")                     # matches to follow, but not connected
    assert sockets(updated_ts=NOW - 600) == ({"down"}, "degraded")        # the recorder itself has stopped
    assert sockets(start=NOW - 3600) == ({"down"}, "degraded")            # a match is in play and it isn't following it
    assert sockets(start=NOW - 60) == ({"idle"}, "healthy")               # just started: the list refreshes every 5 minutes
