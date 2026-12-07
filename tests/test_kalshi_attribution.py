"""Bot / manual attribution of Kalshi fills: exact order-id matches only, unknown when a lost-response send could explain
a fill, duplicates collapsed, discrepancies reported, never guessed, reruns identical. Synthetic records only."""

import json
from datetime import datetime, timezone

import pytest

import kalshi_attribution as A

T0 = datetime(2026, 11, 20, 12, 0, tzinfo=timezone.utc).timestamp()


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


def order(live_id, ts, ticker, status="accepted", order_id=None, fill_count=0.0, price=0.60, count=5.0, http=201):
    return {"live_id": live_id, "client_order_id": f"live-r-{live_id}", "created_ts": ts, "ticker": ticker, "price": price,
            "count": count, "status": status, "http_status": http, "order_id": order_id, "fill_count": fill_count, "cost": None,
            "error_code": None}


def fill(fid, oid, ticker, ts, count=5.0, price=0.60, fee=0.07, side="yes", action="buy"):
    return {"fill_id": fid, "order_id": oid, "ticker": ticker, "created_time": iso(ts), "count_fp": str(count),
            "yes_price_dollars": str(price), "no_price_dollars": str(round(1 - price, 4)), "fee_cost": str(fee),
            "side": side, "outcome_side": side, "action": action}


def settle(ticker, result="yes", contracts=5.0, revenue_cents=500):
    return {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "settled_time": iso(T0 + 86400), "market_result": result,
            "revenue": revenue_cents, "yes_count_fp": str(contracts), "no_count_fp": "0", "fee_cost": None}


def by_id(res):
    return {r["fill_id"]: r for r in res.fills}


def test_exact_order_id_is_bot_everything_else_manual():
    orders = [order("a", T0, "KXCS2GAME-X-A", order_id="ord-1", fill_count=5),
              order("z", T0 + 3600, "KXCS2GAME-Q-Q", status="stopped")]          # the log runs past the manual fill
    fills = [fill("f1", "ord-1", "KXCS2GAME-X-A", T0 + 1),
             fill("f2", "ord-9", "KXEPLGAME-Y-B", T0 + 50),        # someone else's order, same period
             fill("f0", "ord-0", "KXEPLGAME-Z-C", T0 - 86400)]     # before the bot's first send
    res = A.reconcile(orders, fills, [settle("KXCS2GAME-X-A")])
    f = by_id(res)
    assert (f["f1"]["class"], f["f1"]["reason"]) == ("bot", "order_id")
    assert (f["f2"]["class"], f["f2"]["reason"]) == ("manual", "order_id_not_in_bot_log")
    assert (f["f0"]["class"], f["f0"]["reason"]) == ("manual", "before_bot_log")
    pos = {p["ticker"]: p for p in res.positions}
    assert pos["KXCS2GAME-X-A"]["class"] == "bot"
    assert pos["KXCS2GAME-X-A"]["gain_loss"] == pytest.approx(5.0 - (5 * 0.60 + 0.07))   # the ledger's own P&L
    assert res.discrepancies == []
    after = by_id(A.reconcile(orders, [fill("f9", "ord-5", "KXEPLGAME-W-W", T0 + 7200)], []))
    assert (after["f9"]["class"], after["f9"]["reason"]) == ("manual", "after_bot_log")


def test_lost_response_send_makes_nearby_fill_unknown_not_bot():
    orders = [order("a", T0, "KXCS2GAME-X-A", status="error", http=503, price=0.77, count=2)]
    fills = [fill("near", "ord-7", "KXCS2GAME-X-A", T0 + 3, count=2, price=0.76),      # could be that order
             fill("late", "ord-8", "KXCS2GAME-X-A", T0 + A.UNKNOWN_WINDOW_S + 10, price=0.76),
             fill("dear", "ord-9", "KXCS2GAME-X-A", T0 + 5, price=0.80),                # above the limit: can't be it
             fill("other", "ord-6", "KXCS2GAME-X-B", T0 + 3, price=0.70)]               # different market
    f = by_id(A.reconcile(orders, fills, []))
    assert f["near"]["class"] == "unknown" and f["near"]["reason"] == "possible_lost_response:a"
    assert {f[k]["class"] for k in ("late", "dear", "other")} == {"manual"}


def test_definite_rejection_explains_nothing():
    orders = [order("a", T0, "KXCS2GAME-X-A", status="error", http=409)]                 # trading_is_paused: nothing placed
    f = by_id(A.reconcile(orders, [fill("x", "ord-7", "KXCS2GAME-X-A", T0 + 1)], []))
    assert f["x"]["class"] == "manual"


def test_ambiguous_fill_lists_every_candidate_send():
    orders = [order("a", T0, "KXCS2GAME-X-A", status="error", http=None),
              order("b", T0 + 10, "KXCS2GAME-X-A", status="error", http=503)]
    f = by_id(A.reconcile(orders, [fill("x", "ord-7", "KXCS2GAME-X-A", T0 + 12)], []))
    assert f["x"]["reason"] == "possible_lost_response:a,b"


def test_unknown_fill_makes_the_position_unknown_and_mixed_stays_mixed():
    orders = [order("a", T0, "KXCS2GAME-X-A", order_id="ord-1", fill_count=5),
              order("b", T0 + 20, "KXCS2GAME-X-A", status="error", http=503),
              order("c", T0, "KXCS2GAME-Y-B", order_id="ord-2", fill_count=5)]
    fills = [fill("f1", "ord-1", "KXCS2GAME-X-A", T0 + 1), fill("f2", "ord-x", "KXCS2GAME-X-A", T0 + 25),
             fill("f3", "ord-2", "KXCS2GAME-Y-B", T0 + 1), fill("f4", "ord-y", "KXCS2GAME-Y-B", T0 + 3600)]
    pos = {p["ticker"]: p["class"] for p in A.reconcile(orders, fills, []).positions}
    assert pos == {"KXCS2GAME-X-A": "unknown", "KXCS2GAME-Y-B": "mixed"}


def test_duplicate_fills_counted_once_and_conflicts_reported():
    orders = [order("a", T0, "KXCS2GAME-X-A", order_id="ord-1", fill_count=5)]
    f1 = fill("f1", "ord-1", "KXCS2GAME-X-A", T0 + 1)
    changed = {**f1, "count_fp": "9"}
    res = A.reconcile(orders, [f1, dict(f1), changed], [settle("KXCS2GAME-X-A")])
    assert len(res.fills) == 1 and res.fills[0]["count"] == 5
    assert any("different content" in d for d in res.discrepancies)
    assert any("2 duplicate fill rows collapsed" in d for d in res.discrepancies)
    assert res.positions[0]["contracts"] == 5


def test_log_vs_exchange_fill_count_mismatch_is_reported_not_fixed():
    orders = [order("a", T0, "KXCS2GAME-X-A", order_id="ord-1", fill_count=5),
              order("b", T0 + 5, "KXCS2GAME-X-B", order_id="ord-2", fill_count=0)]
    fills = [fill("f1", "ord-1", "KXCS2GAME-X-A", T0 + 1, count=3), fill("f2", "ord-2", "KXCS2GAME-X-B", T0 + 6, count=2)]
    res = A.reconcile(orders, fills, [])
    assert sum("logged 5 contracts filled, exchange fills 3" in d for d in res.discrepancies) == 1
    assert sum("logged 0 contracts filled, exchange fills 2" in d for d in res.discrepancies) == 1
    assert {r["class"] for r in res.fills} == {"bot"}                # the order id still proves whose fill it is


def test_rerun_is_byte_identical_and_inputs_untouched(tmp_path):
    orders = [order("a", T0, "KXCS2GAME-X-A", order_id="ord-1", fill_count=5)]
    fills = [fill("f1", "ord-1", "KXCS2GAME-X-A", T0 + 1), fill("f2", "ord-9", "KXEPLGAME-Y-B", T0 + 50)]
    sets = [settle("KXCS2GAME-X-A")]
    paths = {}
    for name, obj in (("orders", {"source": {"file": "x.db", "sha256": "0" * 64}, "orders": orders}), ("fills", fills), ("sets", sets)):
        paths[name] = tmp_path / f"{name}.json"
        paths[name].write_text(json.dumps(obj))
    before = {k: p.read_bytes() for k, p in paths.items()}
    args = ["reconcile", "--orders", str(paths["orders"]), "--fills", str(paths["fills"]), "--settlements", str(paths["sets"])]
    A.main(args + ["--out", str(tmp_path / "o1")])
    A.main(args + ["--out", str(tmp_path / "o1")])                   # same folder again
    A.main(args + ["--out", str(tmp_path / "o2")])
    for name in ("attribution_fills.csv", "attribution_positions.csv", "report.txt"):
        assert (tmp_path / "o1" / name).read_bytes() == (tmp_path / "o2" / name).read_bytes()
    assert {k: p.read_bytes() for k, p in paths.items()} == before


def test_extract_refuses_to_overwrite(tmp_path):
    out = tmp_path / "orders.json"
    out.write_text("{}")
    with pytest.raises(SystemExit):
        A.main(["extract", "--db", str(tmp_path / "none.db"), "--sha256", "x", "--out", str(out)])
    assert out.read_text() == "{}"


def test_module_cannot_trade():
    src = open(A.__file__).read()
    assert "import executor" not in src and "from executor" not in src
