import csv
import json

import pytest

from tax_ledger import build, positions

T1, T2, T3 = "KXCS2GAME-26NOV161400YDIA-Y", "KXCS2GAME-26NOV161500ABCD-A", "KXDOTA2GAME-26DEC311800EFGH-E"


def fill(fid, ticker, n, px, fee, when, action="buy", side="yes"):
    return {"fill_id": fid, "ticker": ticker, "count_fp": f"{n}.00", "yes_price_dollars": f"{px:.4f}",
            "no_price_dollars": f"{1 - px:.4f}", "fee_cost": f"{fee:.4f}", "created_time": when, "action": action,
            "outcome_side": side}


def settle(ticker, result, held, revenue_cents, when, fee):
    return {"ticker": ticker, "market_result": result, "yes_count_fp": f"{held}.00", "no_count_fp": "0.00",
            "revenue": revenue_cents, "settled_time": when, "fee_cost": f"{fee:.4f}"}


FILLS = [fill("f1", T1, 2, 0.93, 0.01, "2026-11-16T19:31:06Z"),
         fill("f2", T2, 3, 0.58, 0.02, "2026-11-16T20:00:00Z"), fill("f3", T2, 1, 0.60, 0.01, "2026-11-16T20:05:00Z"),
         fill("f4", T3, 5, 0.70, 0.03, "2026-12-31T22:00:00Z")]
SETTLES = [settle(T1, "yes", 2, 200, "2026-11-16T21:00:00Z", 0.01),
           settle(T2, "no", 4, 0, "2026-11-16T22:00:00Z", 0.03)]


def test_positions_cost_proceeds_and_gain():
    closed, still_open, notes = positions(FILLS, SETTLES)
    by = {r["ticker"]: r for r in closed}
    assert by[T1]["cost_basis"] == pytest.approx(1.87) and by[T1]["proceeds"] == 2.0
    assert by[T1]["gain_loss"] == pytest.approx(0.13)
    assert by[T2]["contracts"] == 4 and by[T2]["cost_basis"] == pytest.approx(3 * 0.58 + 0.60 + 0.03)
    assert by[T2]["gain_loss"] == pytest.approx(-(1.74 + 0.60 + 0.03))
    assert [r["ticker"] for r in still_open] == [T3] and notes == []


def test_sales_before_settlement_and_mismatch_notes():
    fills = FILLS[:1] + [fill("s1", T1, 1, 0.97, 0.01, "2026-11-16T20:30:00Z", action="sell")]
    closed, _, notes = positions(fills, [settle(T1, "yes", 1, 100, "2026-11-16T21:00:00Z", 0.02)])
    (r,) = closed
    assert r["proceeds"] == pytest.approx(1.0 + 0.96) and r["gain_loss"] == pytest.approx(1.96 - 1.87)
    _, _, notes = positions(FILLS[:1], [settle(T1, "yes", 3, 300, "2026-11-16T21:00:00Z", 0.01)])
    assert notes and "3 contracts held" in notes[0]


def test_build_archives_and_writes_yearly_files(tmp_path):
    r = build(tmp_path, FILLS[:2], SETTLES[:1])
    r = build(tmp_path, FILLS[1:], SETTLES)                  # second run: overlapping records merge, nothing doubles
    assert r["fills"] == 4 and r["settlements"] == 2 and r["closed"] == 2 and r["open"] == 1
    assert len(json.loads((tmp_path / "fills.json").read_text())) == 4
    rows = list(csv.DictReader((tmp_path / "ledger-2026.csv").open()))
    assert {x["ticker"] for x in rows} == {T1, T2}
    summary = list(csv.DictReader((tmp_path / "summary-2026.csv").open()))
    assert summary[-1]["period"] == "2026" and float(summary[-1]["gain_loss"]) == pytest.approx(0.13 - 2.37)
    assert [x["ticker"] for x in csv.DictReader((tmp_path / "open-positions.csv").open())] == [T3]
    assert (tmp_path / "checks.txt").read_text() == "no mismatches\n"
