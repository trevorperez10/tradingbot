import json
from datetime import timedelta
from pathlib import Path

import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa

import executor
from database import TradeDB
from executor import (DemoExecutor, DemoLimits, DemoTrader, LiveExecutor, LiveLimits, LiveTrader, NotDemoError,
                      demo_auth_from_env, live_auth_from_env, reconcile, require_demo, settle_live_orders)
from kalshi_client import KalshiAuth, KalshiAuthError
from tests.test_odds_client import FakeResponse
from tests.test_shadow import NOW, TK0, TK1, book, executor as shadow_executor, signal

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def auth():
    return KalshiAuth("demo-key-id", rsa.generate_private_key(public_exponent=65537, key_size=2048),
                      clock=lambda: NOW.timestamp())


@pytest.fixture
def db():
    with TradeDB(":memory:") as d:
        yield d


class PostSession(requests.Session):
    """Records POSTs; answers from a queue (a dict -> 201 body, a FakeResponse, or an exception)."""

    def __init__(self, answers):
        super().__init__()
        self.answers, self.posts = list(answers), []

    def post(self, url, data=None, headers=None, timeout=None):
        self.posts.append((url, json.loads(data), headers))
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a if isinstance(a, FakeResponse) else FakeResponse(a, status_code=201)


class FakeTrader:
    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def create_order(self, body):
        self.calls.append(body)
        return self.answers.pop(0)


# -- demo only ----------------------------------------------------------------------------

@pytest.mark.parametrize("url", ["https://api.elections.kalshi.com/trade-api/v2",
                                 "https://external-api.kalshi.com/trade-api/v2",
                                 "http://external-api.demo.kalshi.co/trade-api/v2",
                                 "https://external-api.demo.kalshi.co.example.com/trade-api/v2",
                                 "https://trading-api.kalshi.com/trade-api/v2"])
def test_anything_but_the_demo_exchange_is_refused(url, auth):
    with pytest.raises(NotDemoError):
        require_demo(url)
    with pytest.raises(NotDemoError):
        DemoTrader(auth, base_url=url)


def test_demo_hosts_are_accepted(auth):
    assert DemoTrader(auth).base_url == executor.DEMO_BASE
    assert require_demo("https://demo-api.kalshi.co/trade-api/v2/") == "https://demo-api.kalshi.co/trade-api/v2"


def test_production_credentials_are_never_used(monkeypatch):
    for k in ("KALSHI_DEMO_API_KEY", "KALSHI_DEMO_PRIVATE_KEY_PATH", "KALSHI_DEMO_PRIVATE_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("KALSHI_API_KEY", "prod-key")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----")
    with pytest.raises(KalshiAuthError, match="DEMO"):
        demo_auth_from_env()


def test_only_executor_can_place_orders_and_only_on_demo():
    """Repo-wide: the one module that POSTs to a Kalshi portfolio endpoint is executor.py, and its client checks
    the demo host before anything else. shadow.py and kalshi_client.py stay read-only. Real money (production) is
    reachable only through LiveTrader(real_money=True), built only by executor.py's own CLI and by lagtrader.py
    under --real-money."""
    senders = [p.name for p in ROOT.glob("*.py") if ".post(" in p.read_text() and "portfolio" in p.read_text()]
    assert senders == ["executor.py"]
    src = (ROOT / "executor.py").read_text()
    init = src[src.index("class DemoTrader"):src.index("def _setup")]
    assert "self.base_url = require_demo(base_url)" in init
    live_init = src[src.index("class LiveTrader"):src.index("class DemoLimits")]
    assert "if real_money is not True" in live_init and "require_live(PROD_BASE)" in live_init
    assert "/portfolio/orders\"" not in src.replace("v1 /portfolio/orders writes", "")
    builders = sorted(p.name for p in ROOT.glob("*.py") if "LiveTrader(" in p.read_text())
    assert builders == ["executor.py", "lagtrader.py"]
    lt = (ROOT / "lagtrader.py").read_text()
    i = lt.index("LiveTrader(live_auth_from_env()")
    assert "if args.real_money:" in lt[i - 200:i]
    for name in ("shadow.py", "kalshi_client.py"):
        assert "PROD_BASE" not in (ROOT / name).read_text()
    # Polymarket US: the order POST lives only in executor.py, behind real_money=True, built only by executor.py's
    # signed-read check and pmus_trader.py under --real-money. The logger and the price-rule modules stay read-only.
    pm_senders = [p.name for p in ROOT.glob("*.py") if ".post(" in p.read_text() and "PMUS_ORDER_PATH" in p.read_text()]
    assert pm_senders == ["executor.py"]
    pm_init = src[src.index("class PmusTrader"):src.index("def _read")]
    assert "if real_money is not True" in pm_init and "require_pmus(PMUS_BASE)" in pm_init
    pm_builders = sorted(p.name for p in ROOT.glob("*.py") if "PmusTrader(" in p.read_text())
    assert pm_builders == ["executor.py", "mm_live.py", "pmus_trader.py"]
    pt = (ROOT / "pmus_trader.py").read_text()
    i = pt.index("PmusTrader(pmus_auth_from_env()")
    assert "if args.real_money:" in pt[i - 200:i] and "api.polymarket.us" not in pt
    # The maker pilot (Dec 10 2026): same gate, and it never cancels by market (that would hit the user's own orders).
    ml = (ROOT / "mm_live.py").read_text()
    i = ml.index("PmusTrader(pmus_auth_from_env()")
    assert "if a.real_money:" in ml[i - 200:i] and "/orders/open/cancel" not in ml and ".post(" not in ml
    for name in ("pmus_logger.py", "pmus_score.py", "pmus_paper.py", "pmus_quick.py", "pmus_cut.py", "polymarket_us.py"):
        assert "PmusTrader" not in (ROOT / name).read_text() and "/v2/orders" not in (ROOT / name).read_text()


# -- the order request --------------------------------------------------------------------------

def test_create_order_posts_a_signed_v2_body_to_demo(auth):
    s = PostSession([{"order_id": "o1", "fill_count": "0.00", "remaining_count": "0.00", "ts_ms": 1}])
    http, data = DemoTrader(auth, session=s).create_order({"ticker": TK0, "side": "bid"})
    (url, body, headers), = s.posts
    assert url == "https://external-api.demo.kalshi.co/trade-api/v2/portfolio/events/orders"
    assert body == {"ticker": TK0, "side": "bid"} and http == 201 and data["order_id"] == "o1"
    assert headers["KALSHI-ACCESS-KEY"] == "demo-key-id" and headers["KALSHI-ACCESS-SIGNATURE"]


def test_a_timeout_is_not_retried(auth):
    s = PostSession([requests.Timeout("slow")])
    http, data = DemoTrader(auth, session=s).create_order({"ticker": TK0})
    assert http is None and "Timeout" in data["error"] and len(s.posts) == 1


# -- the hook ----------------------------------------------------------------------------------

def demo(db, answers, tmp_path, **limits):
    limits.setdefault("stop_file", str(tmp_path / "STOP"))
    t = FakeTrader(answers)
    return DemoExecutor(shadow_executor(db, ticker_cooldown_s=0), t, db, DemoLimits(**limits),
                        clock=lambda: NOW.timestamp()), t


OK = (201, {"order_id": "ex-1", "fill_count": "2.00", "remaining_count": "0.00", "average_fill_price": "0.5800",
            "average_fee_paid": "0.0171", "ts_ms": 1})


def test_would_send_goes_to_demo_with_the_shadow_body(db, tmp_path):
    ex, t = demo(db, [OK], tmp_path)
    row = ex.on_execute(signal(), book(TK0, (0.58, 100)))
    (body,) = t.calls
    shadow_body = json.loads(row["payload"])
    assert body == {**shadow_body, "client_order_id": body["client_order_id"]}
    assert body["client_order_id"].startswith("demo-") and body["time_in_force"] == "immediate_or_cancel"
    d = db.demo_orders_df().iloc[0]
    assert d.status == "accepted" and d.order_id == "ex-1" and d.fill_count == 2 and d.shadow_order_id == row["order_id"]


def test_blocked_shadow_decisions_send_nothing(db, tmp_path):
    ex, t = demo(db, [], tmp_path)
    ex.shadow.limits = ex.shadow.limits.__class__(max_fair_age_s=-1)          # every fair counts as stale
    assert ex.on_execute(signal(), book(TK0, (0.58, 100)))["block_reason"] == "stale_fair"
    assert t.calls == [] and db.demo_orders_df().empty


def test_stop_file_halts_sending(db, tmp_path):
    (tmp_path / "STOP").touch()
    ex, t = demo(db, [], tmp_path)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))
    assert t.calls == [] and db.demo_orders_df().iloc[0].status == "stopped"


def test_error_breaker_and_daily_cap(db, tmp_path):
    err = (500, {"error": {"code": "internal"}})
    ex, t = demo(db, [err, err], tmp_path, max_consecutive_errors=2)
    ex.on_execute(signal(ticker=TK0), book(TK0, (0.58, 100)))
    ex.on_execute(signal(ticker=TK1, i=1, fair=0.45, asks=((0.42, 100),)), book(TK1, (0.42, 100)))
    assert ex.halted and len(t.calls) == 2
    ex.on_execute(signal(ticker="KXCS2GAME-26NOV131800AB-X"), book("KXCS2GAME-26NOV131800AB-X", (0.58, 100)))
    assert len(t.calls) == 2 and db.demo_orders_df().status.tolist() == ["error", "error", "stopped"]

    ex2, t2 = demo(db, [OK], tmp_path, max_orders_per_day=2)    # 2 already sent today (the errors count)
    ex2.on_execute(signal(ticker="KXCS2GAME-26NOV131800AB-Y"), book("KXCS2GAME-26NOV131800AB-Y", (0.58, 100)))
    assert t2.calls == [] and "daily cap" in db.demo_orders_df().error.iloc[-1]


def test_reconcile_compares_exchange_fills(db, tmp_path):
    ex, _ = demo(db, [OK], tmp_path)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))

    class Fills:
        def fills(self, min_ts=None):
            return [{"order_id": "ex-1", "count_fp": "1.00"}, {"order_id": "lost", "count_fp": "3.00"}]

    r = reconcile(db, Fills())
    assert r["mismatched"] == [{"order_id": "ex-1", "ticker": TK0, "response_fill": 2.0, "fills": 1.0}]
    assert r["fills_for_unlogged_orders"] == {"lost": 3.0}


def test_lagtrader_demo_needs_shadow(monkeypatch):
    import lagtrader
    with pytest.raises(SystemExit):
        lagtrader.main(["--demo", "--db", ":memory:", "--seconds", "0"])


# -- real money ----------------------------------------------------------------------------------

def test_live_trader_needs_real_money_spelled_out(auth):
    with pytest.raises(NotDemoError):
        LiveTrader(auth, real_money=False)
    with pytest.raises(TypeError):
        LiveTrader(auth)
    assert LiveTrader(auth, real_money=True).base_url == "https://api.elections.kalshi.com/trade-api/v2"


def test_live_credentials_are_their_own(monkeypatch):
    for k in ("KALSHI_LIVE_API_KEY", "KALSHI_LIVE_PRIVATE_KEY_PATH", "KALSHI_LIVE_PRIVATE_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("KALSHI_API_KEY", "read-key")
    monkeypatch.setenv("KALSHI_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----")
    monkeypatch.setenv("KALSHI_DEMO_API_KEY", "demo-key")
    with pytest.raises(KalshiAuthError, match="LIVE"):
        live_auth_from_env()


class FakeLive(LiveTrader):
    def __init__(self, auth, answers):
        super().__init__(auth, real_money=True)
        self.answers, self.calls = list(answers), []

    def create_order(self, body):
        self.calls.append(body)
        return self.answers.pop(0)


def filled(n, px=0.58, oid="ex-1"):
    return (201, {"order_id": oid, "fill_count": f"{n}.00", "remaining_count": "0.00",
                  "average_fill_price": f"{px:.4f}", "average_fee_paid": "0.0171", "ts_ms": 1})


def live(db, auth, answers, tmp_path, now=NOW, **limits):
    limits.setdefault("stop_file", str(tmp_path / "LIVE_STOP"))
    t = FakeLive(auth, answers)
    return LiveExecutor(shadow_executor(db, now=now, ticker_cooldown_s=0), t, db, LiveLimits(**limits),
                        clock=lambda: now.timestamp()), t


def test_live_executor_sends_the_shadow_order_and_records_real_cost(db, auth, tmp_path):
    ex, t = live(db, auth, [filled(3)], tmp_path)
    row = ex.on_execute(signal(), book(TK0, (0.58, 100)))
    (body,) = t.calls
    assert body["ticker"] == TK0 and body["side"] == "bid" and body["time_in_force"] == "immediate_or_cancel"
    r = db.live_orders_df().iloc[0]
    assert r.status == "accepted" and r.event_id == "poly:ab" and r.shadow_order_id == row["order_id"]
    assert r.cost == pytest.approx(3 * 0.58 + 3 * 0.0171) and db.demo_orders_df().empty
    assert body["client_order_id"].startswith("live-")
    with pytest.raises(TypeError):
        LiveExecutor(shadow_executor(db), FakeTrader([]), db)


def test_live_order_size_cap(db, auth, tmp_path):
    ex, t = live(db, auth, [], tmp_path, max_order_usd=1.0)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))
    assert t.calls == [] and db.live_orders_df().error.iloc[0].startswith("order $")


def test_live_match_and_open_caps_use_real_fills_and_unknown_orders(db, auth, tmp_path):
    ex, t = live(db, auth, [filled(3), (None, {"error": "Timeout"})], tmp_path, max_match_usd=2.5)
    ex.on_execute(signal(ticker=TK0), book(TK0, (0.58, 100)))                       # $1.79 real on poly:ab
    ex.on_execute(signal(ticker=TK1, i=1, fair=0.45, asks=((0.42, 100),)), book(TK1, (0.42, 100)))   # fate unknown
    open_usd, by_event = db.live_open_cost(since_ts=0)
    assert by_event["poly:ab"] > 1.79 and len(t.calls) == 2
    ex.on_execute(signal(ticker="KXCS2GAME-26NOV131800AB-Z"), book("KXCS2GAME-26NOV131800AB-Z", (0.58, 100)))
    assert len(t.calls) == 2 and db.live_orders_df().error.iloc[-1].startswith("match $")
    ex2, t2 = live(db, auth, [], tmp_path, max_open_usd=2.5)                         # another match, open cap
    ex2.on_execute(signal(ticker="KXCS2GAME-26NOV131800CD-X", event="poly:cd"),
                   book("KXCS2GAME-26NOV131800CD-X", (0.58, 100)))
    assert t2.calls == [] and db.live_orders_df().error.iloc[-1].startswith("open $")


def test_live_daily_and_total_loss_stops(db, auth, tmp_path):
    ex, t = live(db, auth, [filled(3), filled(3, oid="ex-2")], tmp_path, max_daily_loss=1.0, max_total_loss=3.0)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))
    settle_live_orders(db, {TK0: "no"}, now=lambda: NOW.timestamp())                # lose $1.79 today
    assert db.live_settled_pnl() == pytest.approx(-1.79, abs=0.01)
    ex.on_execute(signal(ticker=TK1, i=1, fair=0.45, asks=((0.42, 100),)), book(TK1, (0.42, 100)))
    assert len(t.calls) == 1 and db.live_orders_df().error.iloc[-1].startswith("daily loss")

    later = NOW.timestamp() + 86400                                                  # next day: daily stop resets
    ex2, t2 = live(db, auth, [filled(3, oid="ex-3")], tmp_path, now=NOW.replace(day=14), max_daily_loss=1.0,
                   max_total_loss=3.0)
    day2 = NOW.replace(day=14)
    tk = "KXCS2GAME-26NOV141800EF-E"
    ex2.on_execute(signal(ticker=tk, event="poly:ef", fair_ts=day2), book(tk, (0.58, 100)))
    assert len(t2.calls) == 1
    settle_live_orders(db, {tk: "no"}, now=lambda: later)                           # total now ~ -3.1
    ex2.on_execute(signal(ticker="KXCS2GAME-26NOV131800CD-X", event="poly:cd", fair_ts=day2),
                   book("KXCS2GAME-26NOV131800CD-X", (0.58, 100)))
    assert len(t2.calls) == 1 and ex2.halted and "floor" in ex2.halted


def test_default_floor_is_the_starting_balance(db, auth, tmp_path):
    assert LiveLimits().max_total_loss == 0.0
    ex, t = live(db, auth, [filled(3), filled(3, oid="ex-2")], tmp_path, max_total_loss=0.0, max_daily_loss=100.0)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))
    settle_live_orders(db, {TK0: "no"}, now=lambda: NOW.timestamp())                # any settled loss crosses $0
    tk = "KXCS2GAME-26NOV131800GH-G"
    ex.on_execute(signal(ticker=tk, event="poly:gh"), book(tk, (0.58, 100)))
    assert len(t.calls) == 1 and ex.halted and "floor" in ex.halted
    again, t2 = live(db, auth, [], tmp_path, max_total_loss=0.0)                    # a restart stays stopped
    tk2 = "KXCS2GAME-26NOV131800JK-J"
    again.on_execute(signal(ticker=tk2, event="poly:jk"), book(tk2, (0.58, 100)))
    assert t2.calls == [] and again.halted


def test_live_stop_file(db, auth, tmp_path):
    (tmp_path / "LIVE_STOP").touch()
    ex, t = live(db, auth, [], tmp_path)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))
    assert t.calls == [] and db.live_orders_df().status.tolist() == ["stopped"]


PAUSED = (409, {"error": {"code": "trading_is_paused", "message": "trading is paused"}})


def test_a_paused_market_pauses_that_market_not_the_breaker(db, auth, tmp_path):
    other = "KXCS2GAME-26NOV131800CD-C"
    clock = [NOW.timestamp()]
    ex, t = live(db, auth, [PAUSED, PAUSED, PAUSED, filled(2, oid="ex-2"), filled(2, oid="ex-3")], tmp_path)
    ex.clock = lambda: clock[0]
    ex.on_execute(signal(ticker=TK0), book(TK0, (0.58, 100)))                         # paused -> TK0 rests 5 min
    ex.on_execute(signal(ticker=TK0, fair=0.66), book(TK0, (0.58, 100)))              # not sent
    for tk in (TK1, other):                                                           # two more paused markets
        ex.on_execute(signal(ticker=tk, event="poly:" + tk), book(tk, (0.58, 100)))
    assert not ex.halted and ex.errors_in_row == 0 and len(t.calls) == 3
    ex.on_execute(signal(ticker="KXCS2GAME-26NOV131800EF-E", event="poly:ef"),
                  book("KXCS2GAME-26NOV131800EF-E", (0.58, 100)))                     # other markets still trade
    clock[0] += 301
    ex.on_execute(signal(ticker=TK0, fair=0.70, fair_ts=NOW + timedelta(seconds=301)),
                  book(TK0, (0.58, 100)))                                             # TK0 back after the pause
    df = db.live_orders_df()
    assert df.status.tolist() == ["error", "stopped", "error", "error", "accepted", "accepted"]
    assert df.error.iloc[1] == "market paused" and [c["ticker"] for c in t.calls][-1] == TK0


def test_other_errors_still_trip_the_breaker(db, auth, tmp_path):
    bad = (400, {"error": {"code": "invalid_parameters"}})
    ex, t = live(db, auth, [PAUSED, bad, (None, {"error": "Timeout"}), bad], tmp_path)
    for i, tk in enumerate([TK0, TK1, "KXCS2GAME-26NOV131800CD-C", "KXCS2GAME-26NOV131800EF-E", "KXX-1"]):
        ex.on_execute(signal(ticker=tk, event=f"poly:{i}"), book(tk, (0.58, 100)))
    assert ex.halted and "3 failed sends" in ex.halted and len(t.calls) == 4


def test_live_orders_settle_voided_markets_at_their_value(db, auth, tmp_path):
    ex, t = live(db, auth, [filled(2, px=0.47)], tmp_path)
    ex.on_execute(signal(fair=0.52, asks=((0.47, 100),)), book(TK0, (0.47, 100)))
    cost = db.live_orders_df().cost.iloc[0]
    n, pnl = settle_live_orders(db, {TK0: "scalar:0.6700"}, now=lambda: NOW.timestamp())
    r = db.live_orders_df().iloc[0]
    assert n == 1 and r.result == "scalar:0.6700" and r.pnl == pytest.approx(2 * 0.67 - cost, abs=1e-4)


def test_reconcile_real_money_reads_live_orders(db, auth, tmp_path):
    ex, _ = live(db, auth, [filled(3)], tmp_path)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))

    class Fills:
        def fills(self, min_ts=None):
            return [{"order_id": "ex-1", "count_fp": "3.00"}]

    r = reconcile(db, Fills(), real_money=True)
    assert r["accepted"] == 1 and r["mismatched"] == [] and r["fills_for_unlogged_orders"] == {}


def test_lagtrader_demo_and_real_money_are_exclusive():
    import lagtrader
    with pytest.raises(SystemExit):
        lagtrader.main(["--shadow", "--demo", "--real-money", "--db", ":memory:", "--seconds", "0"])
    with pytest.raises(SystemExit):
        lagtrader.main(["--real-money", "--db", ":memory:", "--seconds", "0"])
