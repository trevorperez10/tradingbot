import json
import math
from pathlib import Path

import pytest

import mm_live as M
import mm_sim as S

ROOT = Path(__file__).resolve().parents[1]
T = 1_800_000_000.0
LINK = dict(cid="c1", slug="aec-cs2-a-b", game="cs2", side0=0, tok0="111", tok1="222", start_ts=T, name0="A", name1="B")


def engine(**kw):
    lim = M.MmLimits(**{"stop_file": "/nonexistent/MM_STOP", **kw})
    e = M.Engine(lim)
    e.set_links([LINK])
    e.feeds = {"global": True, "us": True}
    return e


def book(bids, offers, state="MARKET_STATE_OPEN"):
    return {"state": state, "bids": bids, "offers": offers}


def test_target_follows_the_mm_sim_rule():
    e = engine()
    e.g[("c1", 0)] = (0.59, 0.61)                    # fair 0.60 -> bid 0.57
    e.us["aec-cs2-a-b"] = book([(0.55, 10)], [(0.62, 10)])
    assert e.target(("c1", 0), T) == 0.57
    e.us["aec-cs2-a-b"] = book([(0.55, 10)], [(0.57, 10)])          # would cross the US ask: no quote
    assert e.target(("c1", 0), T) is None
    e.us["aec-cs2-a-b"] = book([(0.55, 10)], [(0.62, 10)], state="MARKET_STATE_HALTED")
    assert e.target(("c1", 0), T) is None
    e.us["aec-cs2-a-b"] = book([(0.55, 10)], [(0.62, 10)])
    e.g[("c1", 0)] = (0.55, 0.61)                    # spread 6c: no fair
    assert e.target(("c1", 0), T) is None
    e.g[("c1", 1)] = (0.39, 0.41)                    # team 1 (short side): fair 0.40 -> 0.37, ask = 1 - best long bid = 0.45
    assert e.target(("c1", 1), T) == 0.37
    e.g[("c1", 1)] = (0.30, 0.32)                    # underdog under 35%
    assert e.target(("c1", 1), T) is None
    e.g[("c1", 1)] = (0.39, 0.41)
    e.held[("c1", 0)] = 5                            # once team 0 holds, team 1 is never quoted
    assert e.target(("c1", 1), T) is None
    e.feeds["us"] = False
    assert e.target(("c1", 0), T) is None


def test_place_keep_move_and_pull():
    e = engine()
    e.g[("c1", 0)] = (0.59, 0.61)
    e.us["aec-cs2-a-b"] = book([(0.55, 10)], [(0.65, 10)])
    k = ("c1", 0)
    a = e.evaluate(k, T)
    assert a == {"kind": "place", "price": 0.57, "qty": 5}
    e.done(k, a, True, "o1", 200, T)
    assert e.evaluate(k, T + 0.1) is None
    e.g[k] = (0.61, 0.63)
    assert e.evaluate(k, T + 0.2) == {"kind": "move", "price": 0.59, "qty": 5}
    e.done(k, {"kind": "move", "price": 0.59, "qty": 5}, True, "o1", 200, T + 0.2)
    e.g[k] = (0.50, 0.60)                            # fair invalid
    assert e.evaluate(k, T + 0.3) == {"kind": "pull"}
    e.done(k, {"kind": "pull"}, True, "o1", 200, T + 0.3)
    assert k not in e.quotes and "o1" not in e.by_order


def test_caps_on_sides_open_dollars_and_request_budget():
    e = engine(max_sides=1)
    e.links["c2"] = {**LINK, "cid": "c2", "slug": "aec-cs2-c-d"}
    e.by_slug["aec-cs2-c-d"] = "c2"
    for cid, slug in (("c1", "aec-cs2-a-b"), ("c2", "aec-cs2-c-d")):
        e.g[(cid, 0)] = (0.59, 0.61)
        e.us[slug] = book([(0.55, 10)], [(0.65, 10)])
    a = e.evaluate(("c1", 0), T)
    e.done(("c1", 0), a, True, "o1", 200, T)
    assert e.evaluate(("c2", 0), T) is None          # one side at a time
    e = engine(max_open_usd=2.0)                     # 5 x 0.57 = 2.85 > 2
    e.g[("c1", 0)] = (0.59, 0.61)
    e.us["aec-cs2-a-b"] = book([(0.55, 10)], [(0.65, 10)])
    assert e.evaluate(("c1", 0), T) is None
    e = engine(req_per_s=0.001, req_burst=1)         # one place, then no budget: a needed move becomes a pull
    e.g[("c1", 0)] = (0.59, 0.61)
    e.us["aec-cs2-a-b"] = book([(0.55, 10)], [(0.65, 10)])
    a = e.evaluate(("c1", 0), T)
    e.done(("c1", 0), a, True, "o1", 200, T)
    e.g[("c1", 0)] = (0.61, 0.63)
    assert e.evaluate(("c1", 0), T + 0.01) == {"kind": "pull"}


def test_shadow_queue_matches_mm_sim_on_its_own_test_case():
    # tests/test_mm.py: global 0.59/0.61, K 2c, US bids 0.58 x 20 / 0.57 x 50, then trades 0.58 x 25 SELL, 0.58 x 1 BUY, 0.57 x 3 SELL
    trades = [(0.58, 25, "ORDER_SIDE_SELL"), (0.58, 1, "ORDER_SIDE_BUY"), (0.57, 3, "ORDER_SIDE_SELL")]
    bk = [[0.58, 20], [0.57, 50]]
    g = S.Match("c1", 0, 0, T, {0: __import__("pandas").DataFrame([dict(ts=T, bid=0.59, ask=0.61)]),
                                1: __import__("pandas").DataFrame([dict(ts=T, bid=0.39, ask=0.41)])},
                __import__("pandas").DataFrame([dict(ts=T - 1, state="MARKET_STATE_OPEN", bids=json.dumps(bk), asks=json.dumps([[0.62, 10]]))]),
                __import__("pandas").DataFrame([dict(ts=T + 5 + i, price=p, qty=q, taker_side=s) for i, (p, q, s) in enumerate(trades)]),
                [(T - 1000, math.inf)])
    want = [(x["price"], x["contracts"]) for x in S.simulate(g, 0.02, 0.25)]
    e = engine(k=0.02, quote_size=10, max_team=50)
    e.g[("c1", 0)] = (0.59, 0.61)
    e.us["aec-cs2-a-b"] = book([tuple(x) for x in bk], [(0.62, 10)])
    k = ("c1", 0)
    a = e.evaluate(k, T)
    e.done(k, a, True, "s1", None, T)
    e.join_queue(k)
    got = []
    for p, q, s in trades:
        for key, n, price in e.shadow_trade("aec-cs2-a-b", p, q, s):
            e.fill(key, n, price)
            got.append((price, n))
    assert got == want == [(0.58, 5), (0.58, 5)]


def test_a_fill_blocks_the_other_team_and_failures_trip_the_breaker():
    e = engine()
    e.g[("c1", 0)], e.g[("c1", 1)] = (0.59, 0.61), (0.39, 0.41)
    e.us["aec-cs2-a-b"] = book([(0.30, 10)], [(0.65, 10)])
    for j in (0, 1):
        a = e.evaluate(("c1", j), T)
        e.done(("c1", j), a, True, f"o{j}", 200, T)
    e.fill(("c1", 0), 2, 0.57)
    assert e.evaluate(("c1", 1), T + 1) == {"kind": "pull"} and e.open_cost == pytest.approx(1.14)
    e2 = engine(max_errors=2)
    e2.done(("c1", 0), {"kind": "place", "price": 0.5, "qty": 5}, False, None, None, T)
    assert e2.halted is None
    e2.done(("c1", 0), {"kind": "place", "price": 0.5, "qty": 5}, False, None, 503, T)
    assert e2.halted and e2.target(("c1", 0), T) is None
    e3 = engine()
    e3.done(("c1", 0), {"kind": "place", "price": 0.5, "qty": 5}, False, None, 400, T)   # post-only would cross: pause, no breaker
    assert e3.errors == 0 and e3.paused[("c1", 0)] > T


class FakeTrader:
    def __init__(self, open_orders=()):
        self.calls, self._open = [], list(open_orders)

    def create_order(self, body, idempotency_key):
        self.calls.append(("create", body))
        return 200, {"id": f"x{len(self.calls)}", "executions": []}

    def modify_order(self, oid, body):
        self.calls.append(("modify", oid, body))
        return 200, {}

    def cancel_order(self, oid, slug):
        self.calls.append(("cancel", oid, slug))
        return 200, {}

    def cancel_open(self, slugs):
        raise AssertionError("the maker never cancels by market")

    def open_orders(self, slugs):
        return self._open

    def order(self, oid):
        return {"id": oid, "state": "ORDER_STATE_PARTIALLY_FILLED", "cumQuantity": "3", "avgPx": {"value": "0.43"}}


def maker(tmp_path, trader=None, mode="shadow"):
    e = engine()
    e.mode = mode
    mk = M.Maker(M.Store(str(tmp_path / "ml.db")), e, lambda: [], lambda path: {}, str(tmp_path / "none.db"), trader=trader,
                 wall=lambda: T)
    mk.set_links([LINK])
    return mk


def test_live_bodies_are_post_only_and_expire_and_stops_cancel_only_our_ids(tmp_path):
    tr = FakeTrader()
    mk = maker(tmp_path, tr, "live")
    e = mk.engine
    e.g[("c1", 1)] = (0.39, 0.41)                    # team 1 is the short side: an ASK on YES at 1 - 0.37
    e.us["aec-cs2-a-b"] = book([(0.30, 10)], [(0.65, 10)])
    ok, oid, http, resp, body = mk._send(("c1", 1), {"kind": "place", "price": 0.37, "qty": 5})
    assert ok and body["side"] == "ASK" and body["price"]["value"] == "0.63" and body["post_only"] is True
    assert body["time_in_force"] == "TIME_IN_FORCE_GOOD_TILL_DATE" and body["expiration_time_ms"] == int((T + M.EXPIRE_S) * 1000)
    e.done(("c1", 1), {"kind": "place", "price": 0.37, "qty": 5}, ok, oid, http, T)
    e.fill(("c1", 1), 2, 0.37)
    ok, _, _, _, mbody = mk._send(("c1", 1), {"kind": "move", "price": 0.38, "qty": 3})
    assert tr.calls[-1][0] == "modify" and mbody["quantity"] == "5"      # total = 2 filled + 3 resting
    mk.cancel_ours()
    assert tr.calls[-1] == ("cancel", oid, "aec-cs2-a-b") and not e.quotes


def test_live_fills_from_stream_and_lookup_are_booked_once(tmp_path):
    tr = FakeTrader()
    mk = maker(tmp_path, tr, "live")
    e = mk.engine
    e.quotes[("c1", 1)] = M.Quote(0.57, 5, "o9")
    e.by_order["o9"] = ("c1", 1)
    msg = json.dumps({"orderSubscriptionUpdate": {"execution": {"type": "EXECUTION_TYPE_PARTIAL_FILL", "lastShares": "2",
                                                                 "lastPx": {"value": "0.43"}, "tradeId": "t1",
                                                                 "order": {"id": "o9", "marketSlug": "aec-cs2-a-b"}}}})
    for f in M.parse_private(msg) * 2:                # the same trade twice: booked once
        mk.live_fill(f["order_id"], f["qty"], f["yes_px"], f["trade_id"], "stream")
    assert e.held[("c1", 1)] == 2 and e.quotes[("c1", 1)].left == 3
    mk.lookup()                                      # the exchange says 3 filled in all: one more
    assert e.held[("c1", 1)] == 3
    rows = mk.store.con.execute("SELECT price, qty, src FROM ml_fills ORDER BY id").fetchall()
    assert rows == [(0.57, 2.0, "stream"), (0.57, 1.0, "lookup")]   # short side: 1 - 0.43


def test_an_unanswered_place_is_found_and_cancelled_but_a_manual_order_is_left(tmp_path):
    body = M.order_body("aec-cs2-a-b", 0, 0.57, 5, T)
    tr = FakeTrader(open_orders=[{"id": "manual", "side": "BID", "price": {"value": "0.40"}, "quantity": "5"},
                                 {"id": "lost", "side": "BID", "price": {"value": "0.57"}, "quantity": "5"}])
    mk = maker(tmp_path, tr, "live")
    mk.orphans = [(T, body)]
    assert mk.sweep_orphans() == 1 and tr.calls == [("cancel", "lost", "aec-cs2-a-b")] and mk.orphans == []


def test_loss_stops_halt_and_the_total_stop_is_permanent(tmp_path):
    mk = maker(tmp_path)
    st = mk.store
    st.fill("shadow", T, ("c1", 0), LINK, 0.5, 100, None, None, "shadow")
    st.con.execute("UPDATE ml_fills SET settled_ts = ?, pnl = -50", (T,))
    st.con.commit()
    mk.refresh_limits()
    assert "total loss stop" in mk.engine.halted
    mk.engine.halted = None
    mk.refresh_limits()
    assert "total loss stop" in mk.engine.halted     # persisted


def test_shadow_sends_nothing_and_only_real_money_builds_a_trader():
    src = (ROOT / "mm_live.py").read_text()
    assert ".post(" not in src and "PMUS_ORDER_PATH" not in src and "cancel_open(" not in src.replace("def cancel_open", "")
    i = src.index("PmusTrader(pmus_auth_from_env()")
    assert "if a.real_money:" in src[i - 200:i]
    assert "/orders/open/cancel" not in src


def test_executor_cancel_open_refuses_an_empty_market_list():
    import executor
    t = object.__new__(executor.PmusTrader)
    with pytest.raises(ValueError):
        executor.PmusTrader.cancel_open(t, [])
