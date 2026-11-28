import base64
import json

import pandas as pd
import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives import serialization

import executor as X
import pmus_logger as L
import pmus_trader as T

NOW = 1_795_800_000.0


def secret():
    k = ed25519.Ed25519PrivateKey.generate()
    raw = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    return k, base64.b64encode(raw + k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()


# -- the order client (executor.py) --------------------------------------------------------------------------

def test_signature_is_ed25519_over_timestamp_method_path():
    k, sec = secret()
    h = X.PmusAuth("key-1", sec).headers("POST", "/v2/orders", now_ms=1700000000123)
    assert h["X-PM-Access-Key"] == "key-1" and h["X-PM-Timestamp"] == "1700000000123"
    k.public_key().verify(base64.b64decode(h["X-PM-Signature"]), b"1700000000123POST/v2/orders")


def test_the_client_needs_real_money_spelled_out_and_the_real_host():
    _, sec = secret()
    with pytest.raises(X.NotDemoError):
        X.PmusTrader(X.PmusAuth("k", sec), real_money=1)
    with pytest.raises(X.NotDemoError):
        X.require_pmus("https://gateway.polymarket.us")
    assert X.PmusTrader(X.PmusAuth("k", sec), real_money=True).base_url == "https://api.polymarket.us"


class Post:
    def __init__(self, answers):
        self.answers, self.posts = list(answers), []

    def post(self, url, data=None, headers=None, timeout=None):
        self.posts.append((url, json.loads(data), headers))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        r = requests.Response()
        r.status_code, r._content = a[0], json.dumps(a[1]).encode()
        return r


def test_create_order_posts_once_signed_with_an_idempotency_key():
    _, sec = secret()
    s = Post([requests.Timeout("slow")])
    t = X.PmusTrader(X.PmusAuth("k", sec), real_money=True, session=s)
    http, data = t.create_order({"marketSlug": "m"}, "pmus-1")
    (url, body, h), = s.posts
    assert url == "https://api.polymarket.us/v2/orders" and body == {"marketSlug": "m"} and http is None and "Timeout" in data["error"]
    assert h["Idempotency-Key"] == "pmus-1" and h["X-PM-Signature"] and len(s.posts) == 1


def test_fills_are_summed_from_the_executions():
    d = {"id": "o1", "executions": [{"type": "EXECUTION_TYPE_NEW"},
                                    {"type": "EXECUTION_TYPE_PARTIAL_FILL", "lastShares": "3", "lastPx": {"value": "0.50"}, "commissionNotionalCollected": {"value": "0.05"}},
                                    {"type": "EXECUTION_TYPE_FILL", "lastShares": "1", "lastPx": {"value": "0.52"}, "commissionNotionalCollected": {"value": "0.02"}},
                                    {"type": "EXECUTION_TYPE_EXPIRED"}]}
    f = X.pmus_fills(d)
    assert f["filled"] == 4 and f["yes_px"] == pytest.approx(0.505) and f["fee"] == pytest.approx(0.07)


# -- pricing -----------------------------------------------------------------------------------------------

def test_limit_clears_the_edge_and_stays_near_the_ask():
    assert T.limit_cost(0.59, 0.50) == 0.52            # capped 2c over the ask
    lc = T.limit_cost(0.54, 0.50)                      # 0.52 would be only +2.4%, 0.51 is +4.8%
    assert lc == 0.51 and 0.54 / T.S.cost_of(lc) - 1 >= 0.04
    assert T.limit_cost(0.51, 0.50) is None


def test_the_second_team_is_an_ask_on_the_yes_book():
    b, px = T.order_body("m", 1, 0.40, 12)
    assert b == {"marketSlug": "m", "side": "ASK", "price": {"value": "0.60", "currency": "USD"}, "quantity": "12",
                 "time_in_force": "TIME_IN_FORCE_IMMEDIATE_OR_CANCEL"} and px == 0.60
    assert T.order_body("m", 0, 0.40, 3)[0]["side"] == "BID"


# -- the hook ----------------------------------------------------------------------------------------------

LINKS = {"slug-a": {"cid": "c1", "side0": 0, "game": "cs2", "start_ts": 0.0, "tokens": ("t0", "t1")},
         "slug-r": {"cid": "r1", "side0": 0, "game": "r6", "start_ts": 0.0, "tokens": ("u0", "u1")}}


def row(t, cid="c1", b=0.48, a=0.50, gb=0.58, ga=0.60, live=1):
    return (NOW + t, NOW + t, cid, live, b, a, gb, ga)


class Clock:
    def __init__(self):
        self.t = NOW

    def __call__(self):
        return self.t


@pytest.fixture
def hook(tmp_path):
    with L.PmusDB(":memory:") as db:
        c = Clock()
        h = T.PmusTraderHook(db, T.PmusLimits(stop_file=str(tmp_path / "STOP")), wall=c, settle_every_s=1e9)
        yield h, db, c


def poll(h, c, t, **kw):
    c.t = NOW + t
    h([row(t, **kw)], LINKS)


def test_a_signal_becomes_a_shadow_order_that_fills_on_the_next_poll(hook):
    h, db, c = hook
    poll(h, c, 0)
    o = h.orders.frame()
    assert list(o.status) == ["pending"] and o.qty[0] == 9 and o.limit_cost[0] == 0.52   # $5 at 0.52 + full fee
    assert json.loads(o.request[0])["side"] == "BID"
    poll(h, c, 1.5, a=0.51)
    o = h.orders.frame()
    assert o.status[0] == "filled" and o.fill_px[0] == 0.51 and o.cost[0] == pytest.approx(9 * (0.51 + T.fee(0.51)), abs=1e-4)


def test_a_gone_price_does_not_fill_and_size_on_offer_caps_it(hook):
    h, db, c = hook
    poll(h, c, 0)
    poll(h, c, 1.5, a=0.53)
    assert h.orders.frame().status[0] == "unfilled"
    db.add_size((NOW + 300, "c1", None, 0.48, 50, 0.50, 4, 0, 0))
    poll(h, c, 300)
    poll(h, c, 301.5)
    assert h.orders.frame().fill_qty.iloc[-1] == 4


def test_cooldown_minor_games_and_holding_the_other_side(hook):
    h, db, c = hook
    poll(h, c, 0)
    poll(h, c, 1.5)
    poll(h, c, 3)                                 # same side again inside 5 min: not an attempt
    assert len(h.orders.frame()) == 1
    poll(h, c, 4.5, cid="r1")                     # R6 is logged, never traded
    assert len(h.orders.frame()) == 1
    poll(h, c, 6, b=0.36, a=0.38, gb=0.55, ga=0.57)   # now the other team looks cheap (US long bid .36 -> short ask .64 vs fair .45: no)
    poll(h, c, 7.5, b=0.48, a=0.50, gb=0.40, ga=0.42)  # outcome 1 fair .59 vs short ask .52: signal, but we hold the long side
    o = h.orders.frame()
    assert o.block_reason.iloc[-1] == "holds_other_side" and o.us_side.iloc[-1] == 1


def test_match_cap_and_settlement(hook):
    h, db, c = hook
    for k in range(5):
        poll(h, c, k * 301)
        poll(h, c, k * 301 + 1.5)
    o = h.orders.frame()
    assert (o.status == "filled").sum() == 4 and o.block_reason.iloc[-1] == "match cap"
    h.session = type("S", (), {"get": lambda self, url, timeout=None: type("R", (), {"status_code": 200, "json": lambda s: {"settlement": 1}})()})()
    assert h.settle() == 4
    o = h.orders.frame()
    assert o.pnl.dropna().gt(0).all() and T.report(db).count("4 settled") == 1


class FakeTrader:
    def __init__(self, answers):
        self.answers, self.sent = list(answers), []

    def create_order(self, body, key):
        self.sent.append(body)
        return self.answers.pop(0)


def live_hook(tmp_path, answers, **limits):
    db = L.PmusDB(":memory:")
    c = Clock()
    h = T.PmusTraderHook(db, T.PmusLimits(stop_file=str(tmp_path / "STOP"), **limits), trader=FakeTrader(answers), wall=c, settle_every_s=1e9)
    return h, c


def test_live_sends_the_same_order_and_records_the_real_fill(tmp_path):
    fill = {"id": "o9", "executions": [{"type": "EXECUTION_TYPE_FILL", "lastShares": "9", "lastPx": {"value": "0.50"}, "commissionNotionalCollected": {"value": "0.16"}}]}
    h, c = live_hook(tmp_path, [(200, fill)])
    poll(h, c, 0)
    lv = h.orders.frame("live")
    assert h.trader.sent == [json.loads(h.orders.frame("shadow").request[0])]
    assert lv.status[0] == "filled" and lv.fill_qty[0] == 9 and lv.cost[0] == pytest.approx(9 * 0.5 + 0.16) and lv.order_id[0] == "o9"


def test_rejections_pause_the_market_errors_halt_and_the_stop_file_stops(tmp_path):
    h, c = live_hook(tmp_path, [(400, {"message": "market closed"}), (503, {}), (None, {"error": "Timeout"}), (503, {})], cooldown_s=0)
    poll(h, c, 0)
    assert h.orders.frame("live").status[0] == "rejected" and h.paused["c1"] > c.t
    LINKS["slug-b"] = {"cid": "c2", "side0": 0, "game": "cs2", "start_ts": 0.0, "tokens": ("x", "y")}
    try:
        for k in range(3):
            poll(h, c, 1 + k, cid="c2")
        assert h.halted and "3 failed" in h.halted
        poll(h, c, 10, cid="c2")
        assert h.orders.frame("live").block_reason.iloc[-1].startswith("halted")
    finally:
        del LINKS["slug-b"]
    h2, c2 = live_hook(tmp_path, [])
    (tmp_path / "STOP").write_text("")
    poll(h2, c2, 0)
    assert h2.orders.frame("live").block_reason[0] == "stop file" and h2.trader.sent == []


def test_a_stale_quote_is_never_sent(tmp_path):
    h, c = live_hook(tmp_path, [])
    c.t = NOW + 10
    h([row(0)], LINKS)
    assert set(h.orders.frame().block_reason) == {"quote 10.0s old"} and h.trader.sent == []


def test_a_pending_order_already_holds_its_side_and_sizes_are_whole_contracts(hook):
    h, db, c = hook
    poll(h, c, 0)                                       # long side pending
    poll(h, c, 0.5, b=0.48, a=0.50, gb=0.40, ga=0.42)   # the other side signals before the first has filled
    o = h.orders.frame()
    assert o.block_reason.iloc[-1] == "holds_other_side"
    db.add_size((NOW + 1, "c1", None, 0.48, 50, 0.50, 6.2, 0, 0))
    poll(h, c, 1.5)
    assert h.orders.frame().fill_qty[0] == 6


# -- order lookup, pending resolution, reconcile ---------------------------------------------------------------

class Get:
    def __init__(self, answers):
        self.answers, self.gets = dict(answers), []

    def get(self, url, params=None, headers=None, timeout=None):
        path = url.replace("https://api.polymarket.us", "")
        self.gets.append((path, params))
        r = requests.Response()
        r.status_code, r._content = 200, json.dumps(self.answers[path]).encode()
        return r


def test_order_lookup_uses_the_singular_path_and_reads_the_fill():
    _, sec = secret()
    o = {"id": "o1", "state": "ORDER_STATE_CANCELED", "cumQuantity": "3", "avgPx": {"value": "0.4200"},
         "commissionNotionalTotalCollected": {"value": "0.05"}}
    s = Get({"/v2/order/o1": {"order": o}})
    t = X.PmusTrader(X.PmusAuth("k", sec), real_money=True, session=s)
    assert t.order("o1") == o and s.gets[0][0] == "/v2/order/o1"
    f = X.pmus_order_fill(o)
    assert f["filled"] == 3 and f["yes_px"] == 0.42 and f["fee"] == 0.05
    assert X.pmus_order_fill({**o, "state": "ORDER_STATE_PENDING_NEW"}) is None


class LookupTrader(FakeTrader):
    def __init__(self, answers, orders):
        super().__init__(answers)
        self.orders = orders

    def order(self, oid):
        return self.orders[oid]


def test_a_pending_live_order_is_resolved_from_the_exchange(tmp_path):
    db = L.PmusDB(":memory:")
    c = Clock()
    tr = LookupTrader([(200, {"id": "o7", "pending": True})], {})
    h = T.PmusTraderHook(db, T.PmusLimits(stop_file=str(tmp_path / "STOP")), trader=tr, wall=c, settle_every_s=1e9)
    poll(h, c, 0)
    assert h.orders.frame("live").status[0] == "pending"
    tr.orders["o7"] = {"state": "ORDER_STATE_NEW"}
    assert h.resolve_pending() == 0
    tr.orders["o7"] = {"state": "ORDER_STATE_FILLED", "cumQuantity": "9", "avgPx": {"value": "0.50"},
                       "commissionNotionalTotalCollected": {"value": "0.16"}}
    assert h.resolve_pending() == 1
    lv = h.orders.frame("live")
    assert lv.status[0] == "filled" and lv.fill_qty[0] == 9 and lv.cost[0] == pytest.approx(4.66)


def test_reconcile_compares_logged_positions_with_the_exchange():
    db = L.PmusDB(":memory:")
    od = T.OrderDB(db.conn)
    base = dict(mode="live", ts=NOW, cid="c1", status="filled", fill_qty=9, cost=4.6)
    od.insert({**base, "slug": "aec-cs2-a", "us_side": 0})
    od.insert({**base, "slug": "aec-cs2-b", "us_side": 1, "fill_qty": 5})
    od.insert({**base, "slug": "aec-cs2-c", "us_side": 0, "settled_ts": NOW})  # settled: not expected on the exchange
    od.insert({**base, "slug": "aec-cs2-d", "us_side": 0, "status": "error", "fill_qty": None})

    class Ex:
        def positions(self):
            return {"aec-cs2-a": {"netPositionDecimal": "9.0000"}, "aec-cs2-b": {"netPositionDecimal": "-4.0000"},
                    "aec-lol-e": {"netPositionDecimal": "2"}, "aec-cs2-old": {"netPositionDecimal": "3", "expired": True},
                    "atc-lal-x": {"netPositionDecimal": "12.32"}}

        def balance(self):
            return {"currentBalance": 100}

    r = X.pmus_reconcile(db.conn, Ex())
    assert r["mismatched"] == [{"slug": "aec-cs2-b", "logged": -5.0, "exchange": -4.0}, {"slug": "aec-lol-e", "logged": 0.0, "exchange": 2.0}]
    assert [u["slug"] for u in r["unknown_outcome_orders"]] == ["aec-cs2-d"] and r["other_positions"] == {"atc-lal-x": 12.32}



def test_real_orders_stop_when_the_rebate_ends(tmp_path):
    h, c = live_hook(tmp_path, [], rebate_until=NOW - 1)
    poll(h, c, 0)
    assert h.orders.frame("live").block_reason[0] == "rebate ended" and h.trader.sent == []
    assert h.orders.frame("shadow").status[0] == "pending"                 # shadow keeps measuring
    assert T.PmusLimits().rebate_until == 1798761600.0                      # 2027-01-01 00:00 UTC


def test_live_vs_shadow_flags_the_stop_rule():
    rows = []
    for k in range(60):
        for mode, pnl in (("live", -2.0 + (k % 2) * 0.5), ("shadow", 1.0 + (k % 2) * 0.5)):
            rows.append(dict(mode=mode, ts=NOW + k, cid=f"c{k}", status="filled", cost=5.0, pnl=pnl, settled_ts=NOW + k))
    msg = T.live_vs_shadow(pd.DataFrame(rows))
    assert "on 60 matches" in msg and "STOP RULE MET" in msg
    assert T.live_vs_shadow(pd.DataFrame([r for r in rows if r["mode"] == "shadow"])) is None
    few = pd.DataFrame([r for r in rows if r["cid"] in {f"c{k}" for k in range(10)}])
    assert "STOP RULE" not in T.live_vs_shadow(few)                          # under 50 real matches: no call yet
