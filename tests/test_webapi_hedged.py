"""The hedged shadow page: figures worked out by hand from a small mm_live database."""

import dataclasses

import pytest
from fastapi.testclient import TestClient

import mm_live
from tests.test_webapi import DAY, NOW, all_units, paths  # noqa: F401  (paths is a fixture)
from webapi import app as webapp
from webapi import data, hedged

A, B = {"cid": "A", "slug": "s-A", "side0": 0}, {"cid": "B", "slug": "s-B", "side0": 0}


@pytest.fixture
def hp(paths, tmp_path):  # noqa: F811
    db = str(tmp_path / "mm_hedged.db")
    st = mm_live.Store(db)
    # A settled, team 0 won: 10 at 0.45 and 6 of the other team at 0.50. Cost 4.50 + 3.00, paid 10: +2.50.
    st.fill("shadow", NOW - DAY, ("A", 0), A, 0.45, 10, "o", "t1", "shadow")
    st.fill("shadow", NOW - DAY, ("A", 1), A, 0.50, 6, "o", "t2", "shadow")
    st.settle(lambda slug: 1.0, NOW - 3600)
    # B open: 8 at 0.40 and 2 at 0.55. Cost 3.20 + 1.10, one pair of 2 is safe: 2.30 at risk.
    st.fill("shadow", NOW - 60, ("B", 0), B, 0.40, 8, "o", "t3", "shadow")
    st.fill("shadow", NOW - 50, ("B", 1), B, 0.55, 2, "o", "t4", "shadow")
    for dt, status, ms in ((10.0, "ok", 20), (9.5, "ok", 40), (9.1, "refused", 60), (5.0, "ok", 2000)):
        st.action("shadow", NOW - dt, ("B", 0), "s-B", {"kind": "move", "price": 0.4, "qty": 10}, status=status, latency_ms=ms)
    st.speed(NOW - 30, 500, 0.04, 0.3, 0.03, 0, 2, 3)
    st.status(mode="shadow", started_ts=NOW - DAY, updated_ts=NOW - 20, links=5, quotes=3, halted=None, feeds='{"global": true, "us": true}')
    return dataclasses.replace(paths, hedged=db), st


def test_hedged_page_by_hand(hp):
    p = hedged.page(hp[0], NOW)
    r, s = p["result"], p["speed"]
    assert p["state"] == "running" and p["live"] == 2 and p["feeds"] == {"global": True, "us": True}
    assert (r["pnl"], r["cost"], r["matches"], r["open_matches"]) == (pytest.approx(2.5), pytest.approx(7.5), 1, 1)
    assert r["pair_pnl"] == pytest.approx(6 * 0.05) and r["unpaired_pnl"] == pytest.approx(2.2)
    assert r["open_cost"] == pytest.approx(4.3) and r["open_at_risk"] == pytest.approx(2.3)
    assert r["paired"] == pytest.approx(2 * 8 / 26)
    assert (s["requests"], s["busiest_second"], s["cap_second"], s["exchange_second"]) == (4, 3, 18, 25)
    assert s["refused"] == pytest.approx(0.25) and s["over_1s"] == pytest.approx(0.25)
    assert [m["title"] for m in p["matches"]] == ["Gamma vs Delta", "Alpha vs Beta"]
    assert p["matches"][0]["pnl"] is None and p["matches"][1]["pnl"] == pytest.approx(2.5)
    assert p["recent"][0]["team_name"] == "Gamma" and p["daily"][-1]["cum_pnl"] == pytest.approx(2.5)


def test_hedged_states(hp, paths, tmp_path):  # noqa: F811
    p, st = hp
    assert hedged.page(paths, NOW)["state"] == "not_started"
    assert hedged.page(p, NOW + 600)["state"] == "stale"
    st.status(halted="daily loss stop: -50.00 today")
    assert hedged.page(p, NOW)["state"] == "halted"
    empty = str(tmp_path / "e.db")
    mm_live.Store(empty)
    q = dataclasses.replace(p, hedged=empty)
    assert hedged.page(q, NOW)["state"] == "starting" and data.overview(q, "7d", now=NOW, probe=False)["strategies"]


def test_hedged_on_the_overview_is_shadow_and_apart_from_the_other_books(hp):
    p, st = hp
    o = data.overview(p, "7d", now=NOW, probe=False)
    row = next(s for s in o["strategies"] if s["id"] == "hedged_quotes_shadow")
    assert row["evidence"] == "shadow" and row["pnl"] == pytest.approx(2.5) and row["win_rate"] is None
    assert o["kpis"]["pmus_shadow"]["pnl"] == pytest.approx(20.0)
    units = {**all_units(), "mm-hedged": all_units()["mm-logger"]}
    health = lambda now: data.health(data.load(p, now), units=units, probe=True)
    assert not [x for x in health(NOW)["problems"] if "Hedged" in x or "mm-hedged" in x]
    st.status(halted="stop file")
    assert "Hedged quoting shadow halted: stop file" in health(NOW)["problems"]


def test_hedged_route_and_reading_after_the_bot_stopped(hp, monkeypatch):
    p, st = hp
    st.con.close()                                      # the last writer closing removes the WAL files
    monkeypatch.setattr(data.Paths, "from_env", classmethod(lambda cls: p))
    webapp._cache.clear()
    r = TestClient(webapp.app).get("/api/hedged")
    assert r.status_code == 200 and r.json()["result"]["fills"] == 4
