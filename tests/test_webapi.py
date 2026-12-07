"""The web dashboard API: read-only, GET only, every number tagged with its evidence level and never summed across levels."""

import ast
import sqlite3
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import pmus_logger
import pmus_trader
from webapi import app as webapp
from webapi import data

NOW = 1796700000.0                      # 2026-12-07 03:20 UTC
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
