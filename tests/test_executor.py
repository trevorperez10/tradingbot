import json
from pathlib import Path

import pytest
import requests
from cryptography.hazmat.primitives.asymmetric import rsa

import executor
from database import TradeDB
from executor import DemoExecutor, DemoLimits, DemoTrader, NotDemoError, demo_auth_from_env, reconcile, require_demo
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
    the demo host before anything else. shadow.py and kalshi_client.py stay read-only."""
    senders = [p.name for p in ROOT.glob("*.py") if ".post(" in p.read_text() and "portfolio" in p.read_text()]
    assert senders == ["executor.py"]
    src = (ROOT / "executor.py").read_text()
    init = src[src.index("class DemoTrader"):src.index("def create_order")]
    assert "self.base_url = require_demo(base_url)" in init
    assert "/portfolio/orders\"" not in src.replace("v1 /portfolio/orders writes", "")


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
