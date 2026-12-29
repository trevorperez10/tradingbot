import json
import math
from pathlib import Path

import pytest

import mm_live as M
import mm_sim as S

ROOT = Path(__file__).resolve().parents[1]
T = 1_800_000_000.0
M.LOOKUP_GAP_S = 0.0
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
    tr = FakeTrader(open_orders=[{"id": "manual", "side": "BID", "price": {"value": "0.40"}, "quantity": "5"},
                                 {"id": "lost", "side": "BID", "price": {"value": "0.57"}, "quantity": "5"}])
    tr.create_order = lambda body, idempotency_key: (None, {"error": "Timeout"})
    mk = maker(tmp_path, tr, "live")
    asyncio.run(mk._do(K0, {"kind": "place", "price": 0.57, "qty": 5}))
    assert mk.engine.unknown == {"c1"} and mk.engine.reserved_usd == pytest.approx(5 * 0.57)       # nothing on this match until we know
    mk.cancel_again(mk.settle_unknown(mk.look_for(mk.in_doubt())))
    assert tr.calls == [("cancel", "lost", "aec-cs2-a-b")] and mk.unknown == {} and mk.engine.unknown == {"c1"}    # until it is final
    assert mk.store.con.execute("SELECT status, order_id FROM ml_actions").fetchall() == [("found", "lost")]
    mk.book_answers([("lost", {"state": "ORDER_STATE_CANCELED", "cumQuantity": "2", "avgPx": {"value": "0.57"}})])
    mk.reserve()
    assert mk.engine.held[K0] == 2 and not mk.engine.unknown and not mk.engine.reserved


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


# -- two-sided shadow (--hedged) --------------------------------------------------------------------
import asyncio
import dataclasses
import sqlite3

SLUG = "aec-cs2-a-b"
K0, K1 = ("c1", 0), ("c1", 1)


def hedged(**kw):
    e = M.Engine(dataclasses.replace(M.HEDGED, stop_file="/nonexistent/MM_STOP", shadow_delay_s=0.0, **kw))
    e.set_links([LINK])
    e.feeds, e.live = {"global": True, "us": True}, {"c1"}
    e.g[K0], e.g[K1] = (0.59, 0.61), (0.39, 0.41)
    e.us[SLUG] = book([(0.55, 10)], [(0.65, 10)])
    return e


def test_hedged_limits_are_the_forward_rule():
    import sys
    sys.path.insert(0, str(ROOT / "research" / "triangulation"))
    import budget
    import net
    import study
    h, cell = M.HEDGED, budget.CELLS["15 a second, 3c, within 1c"]
    assert (h.k, h.max_net, h.lean, h.band) == (study.BASE["k"], study.BASE["max_net"], study.BASE["skew"], cell["band"])
    assert (h.quote_size, h.min_fair) == (net.SIZE, net.MIN_FAIR)


def test_hedged_never_sends_more_than_18_requests_in_any_second():
    """Polymarket US allows 25 a second from our address, shared with the trader and the price log (another page says 20)."""
    b, sent = M.Bucket(M.HEDGED.req_per_s, M.HEDGED.req_burst), []
    for i in range(1000):                              # quiet, then 9s of wanting to send every 10 ms
        now = T + (0 if i < 100 else 5) + i * 0.01
        if (i < 5 or i >= 100) and b.take(now):
            sent.append(now)
    assert max(sum(t <= s < t + 1 for s in sent) for t in sent) <= 18


def test_hedged_quotes_both_teams_leans_and_stops_at_the_net_cap():
    e = hedged()
    assert (e.target(K0, T), e.target(K1, T)) == (0.57, 0.37)
    e.fill(K0, 10, 0.57)
    assert (e.target(K0, T), e.target(K1, T)) == (0.56, 0.37)              # half the cap held: 0.5c lower, rounded down
    e.fill(K0, 9.5, 0.56)
    assert e.target(K0, T) is None and e.target(K1, T) == 0.37            # room 0.5: no whole contract left
    e.fill(K1, 19.5, 0.37)
    assert e.target(K0, T) == 0.57 and e.open_cost == 0                    # all paired under $1: nothing left to lose
    e.live = set()
    assert e.target(K0, T) is None                                         # only while in play
    e.live, e.g[K0] = {"c1"}, (0.86, 0.88)
    assert e.target(K0, T) is None                                         # outside 15-85c


def test_hedged_schedule_sends_price_cuts_first_within_the_budget_and_only_the_newest_price():
    e = hedged(req_per_s=1.0, req_burst=2.0)
    since = {K0: T, K1: T}
    assert [(k, a["kind"], a["price"], a["qty"]) for k, a, _ in e.schedule(since, T)] == [(K0, "place", 0.57, 10), (K1, "place", 0.37, 10)] and not since
    for k, p in ((K0, 0.57), (K1, 0.37)):
        e.done(k, {"kind": "place", "price": p, "qty": 10}, True, f"s{k[1]}", None, T)
    e.g[K0], e.g[K1] = (0.60, 0.62), (0.38, 0.40)
    assert e.schedule({K0: T, K1: T}, T) == []                             # 1c away: left alone
    e.g[K0], e.g[K1] = (0.63, 0.65), (0.35, 0.37)
    since = {K0: T, K1: T + 0.5}
    out = e.schedule(since, T + 1)                                         # one request available
    assert [(k, a["kind"], a["price"]) for k, a, _ in out] == [(K1, "move", 0.33)] and list(since) == [K0]
    e.g[K0] = (0.64, 0.66)
    assert [(k, a["price"]) for k, a, _ in e.schedule(since, T + 2)] == [(K0, 0.62)]
    e.feeds["global"] = False
    e.busy.clear()
    assert [a["kind"] for _, a, _ in e.schedule({K0: T, K1: T}, T + 10)] == ["pull", "pull"]


def test_hedged_fills_are_fractional_capped_by_the_trade_and_free_the_other_side():
    e = hedged()
    e.quotes[K0] = M.Quote(0.57, 10, "s0", queue=5)
    assert e.shadow_trade(SLUG, 0.57, 6.5, "ORDER_SIDE_SELL") == [(K0, 1.5, 0.57)]      # 5 ahead of us
    assert e.shadow_trade(SLUG, 0.56, 0.4, "ORDER_SIDE_SELL") == [(K0, 0.4, 0.57)]      # past us, but only 0.4 traded
    e.fill(K0, 0.4, 0.57)
    assert e.quotes[K0].left == pytest.approx(9.6) and e.quotes[K0].filled == pytest.approx(0.4)


def test_a_fractional_live_fill_is_not_booked_again_by_the_lookup(tmp_path):
    tr = FakeTrader()
    tr.order = lambda oid: {"id": oid, "state": "ORDER_STATE_PARTIALLY_FILLED", "cumQuantity": "0.3", "avgPx": {"value": "0.57"}}
    mk = maker(tmp_path, tr, "live")
    mk.engine.quotes[K0], mk.engine.by_order["o1"] = M.Quote(0.57, 5, "o1"), K0
    mk.live_fill("o1", 0.3, 0.57, "t1", "stream")
    mk.lookup()
    assert mk.engine.held[K0] == pytest.approx(0.3) and mk.store.con.execute("SELECT COUNT(*) FROM ml_fills").fetchone() == (1,)


def test_nothing_is_sent_unless_it_was_saved_first_and_quoting_resumes_once_it_can(tmp_path):
    tr = FakeTrader()
    mk = maker(tmp_path, tr, "live")
    seen, good, a = [], mk.store.action, {"kind": "place", "price": 0.57, "qty": 5}
    create = tr.create_order
    tr.create_order = lambda *x, **k: (seen.append(mk.store.con.execute("SELECT status FROM ml_actions").fetchall()), create(*x, **k))[1]
    asyncio.run(mk._do(K0, a))
    assert seen == [[("pending",)]]                                        # on disk before it went out
    assert mk.store.con.execute("SELECT status, order_id FROM ml_actions").fetchall() == [("ok", "x1")]

    def full(*x, **k):
        raise sqlite3.OperationalError("database or disk is full")
    mk.store.action = full
    asyncio.run(mk._do(K1, dict(a, price=0.37)))
    assert len(tr.calls) == 1 and mk.engine.halted.startswith(M.UNSAVED) and K1 not in mk.engine.busy
    asyncio.run(mk._do(K0, {"kind": "pull"}))                              # a pull goes out even so
    assert tr.calls[-1][0] == "cancel" and mk.unsaved and K0 not in mk.engine.quotes
    fill = mk.store.fill
    mk.store.fill = full
    mk.engine.by_order["x1"] = K0
    mk.live_fill("x1", 2, 0.57, "t9", "stream")
    held = dict(mk.engine.held)
    mk.refresh_limits()
    assert mk.engine.held == held and mk.engine.halted                     # memory is newer than the database: kept
    mk.unsaved = [((good if f is full and i == 0 else fill), x, k) for i, (f, x, k) in enumerate(mk.unsaved)]
    mk.store.action, mk.store.fill = good, fill
    assert mk.flush_unsaved() and mk.engine.halted is None
    assert mk.store.con.execute("SELECT qty FROM ml_fills").fetchall() == [(2.0,)]


def test_hedged_shadow_lands_after_the_delay_and_a_quote_that_would_cross_is_refused(tmp_path):
    e = hedged()
    e.mode = "shadow"
    mk = M.Maker(M.Store(str(tmp_path / "h.db")), e, lambda: [], lambda path: {}, str(tmp_path / "none.db"), wall=lambda: T)
    mk.store.meta("variant", "hedged")

    async def go():
        mk.dirty = {K0, K1}
        mk.step()
        assert e.busy == {K0, K1} and not e.quotes and e.resting_usd() == pytest.approx(9.4)
        e.us[SLUG] = book([(0.55, 10)], [(0.56, 10)])                       # the ask drops under our 57c before it arrives
        await asyncio.sleep(0.05)
    asyncio.run(go())
    assert set(e.quotes) == {K1} and e.paused[K0] > T and e.errors == 0
    mk.on_us(json.dumps({"trade": {"id": "t1", "marketSlug": SLUG, "price": {"value": "0.64"}, "quantity": "4", "taker": {"side": "ORDER_SIDE_BUY"}}}), T)
    assert e.held[K1] == 4
    text = M.report(str(tmp_path / "h.db"))
    assert "refused on arrival 50.0%" in text and "paired: 0%" in text


def test_live_cids_needs_a_fresh_in_play_row(tmp_path):
    db = str(tmp_path / "p.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE pmus_quotes (ts REAL, cid TEXT, live INTEGER)")
    con.executemany("INSERT INTO pmus_quotes VALUES (?,?,?)", [(T - 9, "a", 0), (T - 1, "a", 1), (T - 9, "b", 1), (T - 1, "b", 0), (T - 99, "c", 1)])
    con.commit()
    assert M.live_cids(db, ["a", "b", "c", "d"], T) == {"a"} and M.live_cids(str(tmp_path / "no.db"), ["a"], T) == set()


def test_hedged_can_never_run_with_real_money(tmp_path):
    with pytest.raises(SystemExit):
        M.main(["--hedged", "--real-money", "--db", str(tmp_path / "x.db")])
    unit = (ROOT / "deploy" / "mm-hedged.service").read_text()
    assert "--hedged" in unit and "MM_FLAG" not in unit and "real-money" not in unit and "mm-live.env" not in unit


def test_a_feed_marked_down_for_being_quiet_comes_back_with_its_next_message(tmp_path):
    mk = maker(tmp_path, None, "shadow")
    clock = [T]
    mk.wall = lambda: clock[0]
    mk.set_links([LINK])
    for feed in ("global", "us"):
        mk.conn(feed, True)
    clock[0] = T + 21
    mk.step()
    assert mk.engine.feeds == {"global": False, "us": False}
    mk.on_us("{}", T + 22)
    mk.on_global("PONG", T + 22)
    assert mk.engine.feeds == {"global": True, "us": True} and K0 in mk.dirty


# -- live fills that race with a cancel, a re-price or an answer ----------------------------------------
class Exchange(FakeTrader):
    """Orders with a real state. `before` runs inside a write, before it is answered: a fill racing with our request."""
    def __init__(self):
        super().__init__()
        self.book, self.before, self.http = {}, lambda oid: None, 200

    def create_order(self, body, idempotency_key):
        oid = f"n{len(self.book) + 1}"
        self.book[oid] = dict(total=float(body["quantity"]), px=float(body["price"]["value"]), cum=0.0, paid=0.0, state="ORDER_STATE_NEW")
        self.before(oid)
        return 200, {"id": oid}

    def modify_order(self, oid, body):
        self.before(oid)
        self.book[oid].update(total=float(body["quantity"]), px=float(body["price"]["value"]))
        return 200, {}

    def cancel_order(self, oid, slug):
        self.calls.append(("cancel", oid))
        self.before(oid)
        if self.http == 200 and self.book[oid]["state"] != "ORDER_STATE_FILLED":
            self.book[oid]["state"] = "ORDER_STATE_CANCELED"
        return self.http, {}

    def trade(self, oid, qty, px=None):
        o = self.book[oid]
        o["cum"], o["paid"] = o["cum"] + qty, o["paid"] + qty * (px or o["px"])
        if o["cum"] >= o["total"] - 1e-9:
            o["state"] = "ORDER_STATE_FILLED"

    def order(self, oid):
        o = self.book[oid]
        return {"id": oid, "state": o["state"], "cumQuantity": str(o["cum"]), "avgPx": {"value": str(o["paid"] / o["cum"])} if o["cum"] else None}


def live(tmp_path):
    ex = Exchange()
    mk = maker(tmp_path, ex, "live")
    clock = [T]
    mk.wall = lambda: clock[0]
    asyncio.run(mk._do(K0, {"kind": "place", "price": 0.57, "qty": 5}))
    return ex, mk, clock


def fills(mk):
    return mk.store.con.execute("SELECT price, qty, src FROM ml_fills ORDER BY id").fetchall()


@pytest.mark.parametrize("http", [200, 400])
def test_a_fill_just_before_a_cancel_is_booked_by_the_stream_or_else_by_the_lookup(tmp_path, http):
    for i, stream in enumerate((True, False)):
        (tmp_path / str(i)).mkdir()
        ex, mk, clock = live(tmp_path / str(i))
        ex.http, ex.before = http, lambda oid: ex.trade(oid, 5 if http == 400 else 2)
        asyncio.run(mk._do(K0, {"kind": "pull"}))
        assert not mk.engine.quotes and not fills(mk)
        n = 5 if http == 400 else 2
        if stream:
            mk.live_fill("n1", n, 0.57, "t1", "stream")
        mk.lookup()
        mk.live_fill("n1", n, 0.57, "t1", "stream")                          # again, or late: nothing more
        assert fills(mk) == [(0.57, float(n), "stream" if stream else "lookup")] and mk.engine.held[K0] == n
        assert mk.orders["n1"].final is not None and mk.store.unconfirmed_orders("live") == {}


def test_a_fill_while_a_reprice_is_out_leaves_the_right_size_resting(tmp_path):
    ex, mk, clock = live(tmp_path)
    ex.before = lambda oid: ex.trade(oid, 2)
    asyncio.run(mk._do(K0, {"kind": "move", "price": 0.55, "qty": 5}))
    mk.live_fill("n1", 2, 0.57, "t1", "stream")
    q = mk.engine.quotes[K0]
    assert (q.price, q.left, q.filled) == (0.55, 3, 2)                       # 5 in all, 2 gone
    ex.trade("n1", 1)
    clock[0] += M.LOOKUP_S
    mk.lookup()
    assert fills(mk) == [(0.57, 2.0, "stream"), (0.55, 1.0, "lookup")] and mk.engine.quotes[K0].left == 2   # the missing part's own price


def test_the_stream_heard_during_a_reprice_is_not_undone_by_its_answer(tmp_path):
    ex, mk, clock = live(tmp_path)
    ex.before = lambda oid: (ex.trade(oid, 2), mk.live_fill(oid, 2, 0.57, "t1", "stream"))
    mk.store.con.execute("SELECT 1")
    asyncio.run(mk._do(K0, {"kind": "move", "price": 0.55, "qty": 5}))
    assert mk.engine.quotes[K0].left == 3 and mk.engine.quotes[K0].filled == 2 and mk.engine.held[K0] == 2


def test_a_fill_heard_before_the_place_is_answered_is_kept_and_booked(tmp_path):
    ex = Exchange()
    mk = maker(tmp_path, ex, "live")
    ex.before = lambda oid: (ex.trade(oid, 2), mk.live_fill(oid, 2, 0.57, "t1", "stream"), mk.live_fill(oid, 2, 0.57, "t1", "stream"))
    asyncio.run(mk._do(K0, {"kind": "place", "price": 0.57, "qty": 5}))
    assert fills(mk) == [(0.57, 2.0, "stream")] and mk.engine.quotes[K0].left == 3 and mk.early == []
    mk.live_fill("the-holders-own", 7, 0.5, "t2", "stream")
    assert len(fills(mk)) == 1


def test_the_lookup_first_and_the_stream_after_count_once(tmp_path):
    ex, mk, clock = live(tmp_path)
    ex.trade("n1", 2)
    mk.lookup()
    mk.live_fill("n1", 2, 0.57, "t1", "stream")
    ex.trade("n1", 1)
    mk.live_fill("n1", 1, 0.57, "t2", "stream")
    assert [f[1:] for f in fills(mk)] == [(2.0, "lookup"), (1.0, "stream")] and mk.engine.quotes[K0].left == 2


def test_a_late_fill_on_an_old_order_does_not_shrink_the_new_quote_and_survives_a_lost_link(tmp_path):
    ex, mk, clock = live(tmp_path)
    asyncio.run(mk._do(K0, {"kind": "pull"}))
    asyncio.run(mk._do(K0, {"kind": "place", "price": 0.56, "qty": 5}))
    mk.live_fill("n1", 2, 0.57, "t1", "stream")
    assert mk.engine.quotes[K0].order_id == "n2" and mk.engine.quotes[K0].left == 5 and mk.engine.held[K0] == 2
    mk.set_links([])
    mk.live_fill("n1", 1, 0.57, "t2", "stream")
    assert sum(f[1] for f in fills(mk)) == 3


def test_an_order_still_open_without_a_quote_is_cancelled_again_and_halts_quoting_if_never_confirmed(tmp_path):
    ex, mk, clock = live(tmp_path)
    ex.http = 400                                                            # refused, and the order in fact still rests
    asyncio.run(mk._do(K0, {"kind": "pull"}))
    mk.lookup()
    assert ex.calls == [("cancel", "n1")] * 2 and mk.engine.halted is None
    clock[0] += M.UNCONFIRMED_S + 1
    mk.lookup()
    assert mk.engine.halted.startswith(M.UNCONFIRMED)
    ex.http = 200
    clock[0] += M.CONFIRM_S
    mk.lookup()                                                              # this cancel works
    clock[0] += M.CONFIRM_S
    mk.lookup()
    assert mk.engine.halted is None and mk.orders["n1"].final is not None


def test_a_throttled_cancel_keeps_the_quote():
    e = engine()
    e.quotes[K0] = M.Quote(0.57, 5, "o1")
    e.done(K0, {"kind": "pull"}, False, "o1", 429, T)
    assert K0 in e.quotes


def test_a_reprice_that_changes_the_order_id_halts(tmp_path):
    ex, mk, clock = live(tmp_path)
    ex.modify_order = lambda oid, body: (200, {"id": "other"})
    asyncio.run(mk._do(K0, {"kind": "move", "price": 0.55, "qty": 5}))
    assert "changed the order id" in mk.engine.halted and mk.engine.target(K0, T) is None


def test_a_restart_books_what_filled_while_we_were_down(tmp_path):
    ex, mk, clock = live(tmp_path)
    mk.live_fill("n1", 1, 0.57, "t1", "stream")
    ex.trade("n1", 1)
    ex.trade("n1", 2)
    mk.store.con.close()
    mk2 = maker(tmp_path, ex, "live")
    mk2.refresh_limits()
    mk2.live_fill("n1", 1, 0.57, "t1", "stream")                             # already on disk
    assert mk2.confirm(0) == 0 or mk2.confirm(2) == 0
    assert [f[1:] for f in fills(mk2)] == [(1.0, "stream"), (2.0, "lookup")] and mk2.engine.held[K0] == 3
    assert ex.book["n1"]["state"] == "ORDER_STATE_CANCELED"                 # it was still open: cancelled


def doubt(tmp_path, position, keys=(K0,)):
    """Places without an answer, nothing open on the exchange, this position there; looked at for a minute."""
    ex, now = Exchange(), [T]
    ex.create_order = lambda body, idempotency_key: (None, {"error": "Timeout"})
    ex.open_orders = lambda slugs: []
    ex.positions = lambda: {LINK["slug"]: {"netPositionDecimal": str(position)}}
    mk = maker(tmp_path, ex, "live")
    mk.wall = lambda: now[0]
    for k in keys:
        asyncio.run(mk._do(k, {"kind": "place", "price": 0.57 if k == K0 else 0.37, "qty": 5}))
    for _ in range(12):
        now[0] += 5
        mk.settle_unknown(mk.look_for(mk.in_doubt()))
    return mk


def test_a_place_that_left_no_trace_is_written_off_and_quoting_goes_on(tmp_path):
    mk = doubt(tmp_path, 0)
    assert not mk.unknown and not mk.engine.unknown and mk.engine.halted is None
    assert mk.store.con.execute("SELECT status FROM ml_actions").fetchall() == [("not placed",)]


@pytest.mark.parametrize("position, keys", [(5, (K0,)), (0, (K0, K1))])          # K0 and K1 could both have filled and cancel out
def test_what_cannot_be_explained_halts_across_restarts_until_a_person_has_checked(tmp_path, position, keys, capsys):
    mk = doubt(tmp_path, position, keys)
    assert M.CHECK in mk.engine.halted and not fills(mk)                     # never a guessed fill
    mk.store.con.close()
    mk2 = maker(tmp_path, Exchange(), "live")
    assert M.CHECK in mk2.engine.halted and mk2.engine.reserved_usd > 0
    mk2.store.con.close()
    assert M.main(["--db", str(tmp_path / "ml.db"), "--checked"]) == 0
    mk3 = maker(tmp_path, Exchange(), "live")
    assert mk3.engine.halted is None and not mk3.unknown


def test_an_unknown_fill_on_our_market_is_matched_to_the_place_that_got_no_answer(tmp_path):
    ex = Exchange()
    create = ex.create_order
    ex.create_order = lambda *a, **k: (create(*a, **k), (None, {"error": "Timeout"}))[1]
    ex.open_orders = lambda slugs: []                                        # filled already, so not open
    ex.positions = lambda: {}
    look = ex.order
    ex.order = lambda oid: dict(look(oid), side="BID", price={"value": "0.57"}, quantity="5")
    mk = maker(tmp_path, ex, "live")
    mk.live_fill("the-holders-own", 7, 0.5, "t2", "stream", "another-market")
    asyncio.run(mk._do(K0, {"kind": "place", "price": 0.57, "qty": 5}))
    ex.trade("n1", 5)
    mk.live_fill("n1", 5, 0.57, "t1", "stream", LINK["slug"])
    assert not fills(mk)
    mk.settle_unknown(mk.look_for(mk.in_doubt()))
    mk.lookup()
    assert fills(mk) == [(0.57, 5.0, "stream")] and mk.engine.held[K0] == 5 and not mk.unknown and mk.engine.halted is None


def test_a_reprice_without_an_answer_is_pulled_not_trusted(tmp_path):
    ex, mk, clock = live(tmp_path)
    ex.modify_order = lambda oid, body: (503, {})
    asyncio.run(mk._do(K0, {"kind": "move", "price": 0.55, "qty": 5}))
    e = mk.engine
    e.feeds["private"] = True
    e.g[K0], e.us[LINK["slug"]] = (0.59, 0.61), book([(0.55, 10)], [(0.65, 10)])
    assert e.target(K0, T) == 0.57 == e.quotes[K0].price and e.evaluate(K0, T) == {"kind": "pull"}       # it may rest at 0.55 or 0.57


def test_books_are_forgotten_when_a_feed_drops(tmp_path):
    mk = maker(tmp_path)
    mk.engine.g[K0], mk.engine.us[LINK["slug"]] = (0.59, 0.61), book([(0.55, 10)], [(0.65, 10)])
    assert mk.engine.target(K0, T) == 0.57
    mk.conn("global", False)
    mk.conn("global", True)
    assert mk.engine.target(K0, T) is None and mk.engine.us
    mk.conn("us", False)
    assert not mk.engine.us


def test_final_is_never_saved_before_the_fills_it_covers(tmp_path):
    ex, mk, clock = live(tmp_path)
    ex.trade("n1", 5)
    fill = mk.store.fill

    def full(*a, **k):
        raise sqlite3.OperationalError("database or disk is full")
    mk.store.fill = full
    mk.lookup()                                                              # only the fill's own write is refused
    assert mk.store.unconfirmed_orders("live") and [f.__name__ for f, _, _ in mk.unsaved] == ["full", "order"]
    mk.unsaved[0] = (fill, *mk.unsaved[0][1:])
    assert mk.flush_unsaved() and fills(mk) == [(0.57, 5.0, "lookup")] and not mk.store.unconfirmed_orders("live")
