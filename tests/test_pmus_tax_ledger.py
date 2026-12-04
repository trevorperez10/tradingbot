import csv
import json
from pathlib import Path

import pytest

import pmus_tax_ledger as X


def trade(tid, slug, side, shares, px, fee, order_id, when, title="A vs. B", outcome="A", state="TRADE_STATE_NEW"):
    return {"type": "ACTIVITY_TYPE_TRADE", "trade": {
        "id": tid, "marketSlug": slug, "state": state, "isAggressor": True, "createTime": when,
        "aggressorExecution": {"lastShares": str(shares), "lastPx": {"value": str(px)}, "commissionNotionalCollected": {"value": str(fee)},
                               "order": {"id": order_id, "side": side, "marketSlug": slug,
                                         "marketMetadata": {"title": title, "outcome": outcome}}}}}


def resolution(slug, side, net, cost, realized_after, when, title="A vs. B", outcome="A"):
    return {"type": "ACTIVITY_TYPE_POSITION_RESOLUTION", "positionResolution": {
        "marketSlug": slug, "side": side, "updateTime": when,
        "beforePosition": {"netPositionDecimal": str(net), "cost": {"value": str(cost)}, "realized": {"value": "0"},
                           "marketMetadata": {"title": title, "outcome": outcome}},
        "afterPosition": {"netPositionDecimal": "0", "realized": {"value": str(realized_after)}}}}


def cash(kind, amount, tx, when, status="ACCOUNT_BALANCE_CHANGE_STATUS_COMPLETED"):
    return {"type": kind, "accountBalanceChange": {"transactionId": tx, "status": status, "amount": {"value": str(amount)}, "createTime": when}}


ACTS = [
    # bot: long 3 @ .55 on market w (won): cost 1.65, fees .03, payout 3.00
    trade("t1", "w", "ORDER_SIDE_BUY", 3, 0.55, 0.03, "bot-1", "2026-11-30T19:00:00Z"),
    resolution("w", "POSITION_RESOLUTION_SIDE_LONG", 3, 1.65, 1.35, "2026-11-30T21:00:00Z"),
    # manual: short 2 @ YES .40 on market l (costs .60 each = 1.20), lost
    trade("t2", "l", "ORDER_SIDE_SELL", 2, 0.40, 0.02, "me-1", "2026-11-30T19:30:00Z", title="C vs. D", outcome="C"),
    resolution("l", "POSITION_RESOLUTION_SIDE_SHORT", -2, 1.20, -1.20, "2026-12-01T01:00:00Z", title="C vs. D", outcome="C"),
    # a busted trade is left out
    trade("t3", "w", "ORDER_SIDE_BUY", 5, 0.55, 0.05, "bot-2", "2026-11-30T19:05:00Z", state="TRADE_STATE_BUSTED"),
    # still open
    trade("t4", "o", "ORDER_SIDE_BUY", 4, 0.30, 0.01, "bot-3", "2026-12-01T02:00:00Z"),
    cash("ACTIVITY_TYPE_TAKER_FEE_REBATE", 1.18, "r1", "2026-11-30T14:07:44Z"),
    cash("ACTIVITY_TYPE_ACCOUNT_DEPOSIT", 100, "d1", "2026-11-29T10:00:00Z"),
]


def test_positions_gains_and_who_traded():
    closed, still_open, cashrows, notes = X.ledger(ACTS, {"bot-1", "bot-3"})
    w, l = closed
    assert (w["who"], w["team_held"], w["contracts"], w["cost_basis"], w["proceeds"], w["gain_loss"]) == ("bot", "A", 3, 1.68, 3.0, 1.32)
    assert (l["who"], l["team_held"], l["contracts"], l["cost_basis"], l["proceeds"], l["gain_loss"]) == ("manual", "D", 2, 1.22, 0.0, -1.22)
    assert [o["market"] for o in still_open] == ["o"] and still_open[0]["net_contracts"] == 4
    assert {c["type"] for c in cashrows} == {"taker fee rebate", "deposit"}
    assert any("busted trade t3" in n for n in notes)


def test_summary_splits_years_and_counts_rebates_not_deposits():
    closed, _, cashrows, _ = X.ledger(ACTS)
    year = X.summarize(closed, cashrows, 2026)[-1]
    assert year["period"] == "2026" and year["positions"] == 2 and year["gain_loss"] == pytest.approx(0.10)
    assert year["fee_rebates"] == 1.18 and year["bonuses"] == 0


def test_build_archives_and_writes_files(tmp_path):
    r = X.build(tmp_path, ACTS[:4], bot_orders={"bot-1"})
    r = X.build(tmp_path, ACTS[2:], bot_orders={"bot-1", "bot-3"})       # overlapping second fetch: no duplicates
    assert r["activities"] == len(ACTS) and r["resolved_positions"] == 2
    rows = list(csv.DictReader((tmp_path / "ledger-2026.csv").open()))
    assert [x["market"] for x in rows] == ["w", "l"]
    assert (tmp_path / "cash-2026.csv").exists() and (tmp_path / "open-positions.csv").exists()
    assert "busted" in (tmp_path / "checks.txt").read_text()


def test_fetch_stops_at_records_already_archived():
    pages = [{"activities": ACTS[:3], "nextCursor": "c1", "eof": False}, {"activities": ACTS[3:6], "nextCursor": "c2", "eof": False},
             {"activities": ACTS[6:], "nextCursor": None, "eof": True}]
    calls = []
    def get(path, **kw):
        calls.append(kw.get("cursor"))
        return pages[len(calls) - 1]
    known = {X.key(a) for a in ACTS[3:6]}
    got = X.fetch_new(get, known)
    assert calls == [None, "c1"] and len(got) == 6                       # page 2 was all known: stop


def test_the_ledger_cannot_place_orders():
    src = (Path(X.__file__)).read_text()
    assert ".post(" not in src and "/v2/orders" not in src and "PmusTrader" not in src
    assert not hasattr(X.PmusReader, "create_order")
