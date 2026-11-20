import inspect
import json
from datetime import datetime, timedelta, timezone

import pytest

import engine
import kalshi_client
import shadow
from database import TradeDB
from engine import BookLevel, SizingConfig
from kalshi_client import KalshiMarket, OrderBook
from odds_client import SharpMarket
from paper_trader import Signal
from shadow import ShadowExecutor, ShadowLimits, order_payload, settle_shadow, simulate_ioc

NOW = datetime(2026, 11, 13, 18, 0, tzinfo=timezone.utc)
TK0, TK1 = "KXCS2GAME-26NOV131800AB-A", "KXCS2GAME-26NOV131800AB-B"


def book(ticker, *asks):
    return OrderBook(ticker=ticker, yes_asks=tuple(BookLevel(p, s) for p, s in asks), yes_bids=(), timestamp=NOW)


def signal(ticker=TK0, i=0, fair=0.62, asks=((0.58, 100),), fair_ts=NOW, event="poly:ab"):
    sm = SharpMarket(event_id=event, sport="esports", outcomes=("A", "B"), decimal_odds=(1 / 0.62, 1 / 0.38),
                     book="polymarket_mid", timestamp=fair_ts, sharp_source="polymarket")
    b = book(ticker, *asks)
    order = engine.size_order(fair, b.yes_asks, 1000.0, SizingConfig(max_stake=50, min_edge=0.01))
    return Signal(KalshiMarket(ticker=ticker, event_id=event, outcome_index=i), sm, fair, b, order, 0.0, 1.0)


def executor(db, now=NOW, **limits):
    return ShadowExecutor(db, "run1", ShadowLimits(**limits), clock=lambda: now.timestamp())


@pytest.fixture
def db():
    with TradeDB(":memory:") as d:
        yield d


# -- the order request ----------------------------------------------------------------------------

def test_payload_is_a_v2_ioc_bid_with_dollar_strings():
    p = order_payload(TK0, 6, 0.58, "shadow-x")
    assert p == {"ticker": TK0, "client_order_id": "shadow-x", "side": "bid", "count": "6.00", "price": "0.5800",
                 "time_in_force": "immediate_or_cancel", "self_trade_prevention_type": "taker_at_cross",
                 "post_only": False, "cancel_order_on_pause": True, "reduce_only": False}


def test_ioc_takes_only_levels_at_or_below_the_limit():
    asks = [BookLevel(0.59, 50), BookLevel(0.57, 3), BookLevel(0.58, 4)]
    n, stake, fee = simulate_ioc(asks, 0.58, 10)
    assert n == 7 and stake == pytest.approx(3 * 0.57 + 4 * 0.58)
    assert fee == pytest.approx(engine.kalshi_taker_fee(0.57, 3) + engine.kalshi_taker_fee(0.58, 4))
    assert simulate_ioc(asks, 0.56, 10) == (0, 0.0, 0.0)


# -- decisions -----------------------------------------------------------------------------------

def test_would_send_and_fills_against_the_later_book(db):
    ex = executor(db)
    row = ex.on_execute(signal(), book(TK0, (0.58, 2), (0.60, 50)))       # only 2 left at the limit by then
    assert row["status"] == "would_send" and row["filled_count"] == 2 and row["intended_count"] > 2
    payload = json.loads(row["payload"])
    assert payload["side"] == "bid" and payload["price"] == "0.5800" and payload["count"] == f"{row['intended_count']}.00"
    assert row["cost"] <= 5.0 + 1e-9 and ex.open_usd == pytest.approx(row["cost"])
    assert db.shadow_orders_df().iloc[0]["status"] == "would_send"


def test_per_order_cap_limits_the_size(db):
    row = executor(db, max_order_usd=2.0).on_execute(signal(), book(TK0, (0.58, 100)))
    assert row["cost"] <= 2.0 + 1e-9 and row["filled_count"] == row["intended_count"]


def test_match_cap_covers_both_teams(db):
    ex = executor(db, max_order_usd=5, max_match_usd=6, ticker_cooldown_s=0)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))
    second = ex.on_execute(signal(ticker=TK1, i=1, fair=0.45, asks=((0.42, 100),)), book(TK1, (0.42, 100)))
    assert second["status"] == "would_send" and ex.open_by_match["poly:ab"] <= 6 + 1e-9
    other = "KXCS2GAME-26NOV131800AB-X"                                    # a fresh market, same match
    ex.open_by_match["poly:ab"] = 6.0                                       # the match is now full
    third = ex.on_execute(signal(ticker=other), book(other, (0.58, 100)))
    assert third["status"] == "blocked" and third["block_reason"] == "match_cap"


def test_cooldown_stops_a_quick_repeat_on_the_same_market(db):
    ex = executor(db)
    ex.on_execute(signal(), book(TK0, (0.58, 100)))
    assert ex.on_execute(signal(), book(TK0, (0.58, 100)))["block_reason"] == "cooldown"


def test_stale_polymarket_price_is_blocked(db):
    old = signal(fair_ts=NOW - timedelta(seconds=30))
    assert executor(db).on_execute(old, book(TK0, (0.58, 100)))["block_reason"] == "stale_fair"


def test_daily_loss_stop(db):
    ex = executor(db, max_daily_loss=5)
    first = ex.on_execute(signal(), book(TK0, (0.58, 100)))
    settle_shadow(db, {TK0: "no"}, now=lambda: NOW.timestamp())              # lost the whole stake
    db.conn.execute("UPDATE shadow_orders SET pnl = -6 WHERE order_id = ?", (first["order_id"],))
    db.conn.commit()
    later = executor(db, max_daily_loss=5, now=NOW + timedelta(minutes=5))
    assert later.on_execute(signal(ticker=TK1, i=1, fair=0.45, asks=((0.42, 100),)),
                            book(TK1, (0.42, 100)))["block_reason"] == "daily_loss_stop"


def test_open_positions_survive_a_restart(db):
    executor(db).on_execute(signal(), book(TK0, (0.58, 100)))
    again = executor(db, now=NOW + timedelta(minutes=1))
    assert again.open_usd > 0 and again.open_by_match["poly:ab"] == pytest.approx(again.open_usd)


def test_settled_orders_free_up_room_without_a_restart(db):
    clock = [NOW.timestamp()]
    ex = ShadowExecutor(db, "run1", ShadowLimits(max_open_usd=2.0, ticker_cooldown_s=0), clock=lambda: clock[0])
    first = ex.on_execute(signal(), book(TK0, (0.58, 100)))
    assert first["status"] == "would_send" and ex.open_usd > 1.5
    other = "KXCS2GAME-26NOV131800CD-C"
    assert ex.on_execute(signal(ticker=other, event="poly:cd"), book(other, (0.58, 100)))["status"] == "blocked"
    settle_shadow(db, {TK0: "yes"}, now=lambda: clock[0])                    # settled by the hourly timer
    clock[0] += 61
    later = signal(ticker=other, event="poly:cd", fair_ts=NOW + timedelta(seconds=61))
    assert ex.on_execute(later, book(other, (0.58, 100)))["status"] == "would_send"


def test_settle_books_wins_and_losses(db):
    ex = executor(db, ticker_cooldown_s=0)
    win = ex.on_execute(signal(), book(TK0, (0.58, 100)))
    n, pnl = settle_shadow(db, {TK0: "yes"}, now=lambda: NOW.timestamp())
    assert n == 1 and pnl == pytest.approx(win["filled_count"] - win["cost"], abs=0.01)
    assert settle_shadow(db, {TK0: "yes"}) == (0, 0.0)                         # nothing left to settle
    assert executor(db).open_usd == 0


def test_settle_pays_a_voided_market_at_its_value(db):
    row = executor(db).on_execute(signal(), book(TK0, (0.58, 100)))
    assert settle_shadow(db, {TK0: "scalar"}) == (0, 0.0)                     # value unknown: stays open
    n, pnl = settle_shadow(db, {TK0: "scalar:0.3300"}, now=lambda: NOW.timestamp())
    assert n == 1 and pnl == pytest.approx(row["filled_count"] * 0.33 - row["cost"], abs=0.01)


def test_paper_trader_calls_shadow_with_the_book_at_arrival(db):
    from paper_trader import PaperTrader, SimClock, TraderConfig

    class Odds:
        def get_markets(self, sports=None):
            return [SharpMarket(event_id="EV", sport="esports", outcomes=("A", "B"), decimal_odds=(1 / 0.62, 1 / 0.38),
                                book="b", timestamp=NOW)]

    class Kalshi:
        def list_markets(self):
            return [KalshiMarket(ticker=TK0, event_id="EV", outcome_index=0)]

        def get_orderbook(self, ticker):
            return book(ticker, (0.58, 100))

    seen = []
    clock = SimClock()
    t = PaperTrader(Odds(), Kalshi(), db, TraderConfig(sports=None, sizing=SizingConfig(min_edge=0.01)),
                    clock=clock, sleep=clock.sleep, seed=0, on_execute=lambda sig, b: seen.append((sig.market.ticker, b)))
    t.tick()
    assert len(seen) == 1 and seen[0][0] == TK0 and seen[0][1].best_ask == 0.58


# -- the read-only rule ----------------------------------------------------------------------------

def test_nothing_can_send_an_order():
    """Shadow mode must stay a dry run: no HTTP in shadow.py, no write endpoints in the Kalshi client."""
    src = inspect.getsource(shadow)
    assert "requests" not in src and "urllib" not in src and ".post(" not in src and "_post(" not in src
    client = inspect.getsource(kalshi_client)
    for banned in (".post(", ".put(", ".delete(", "portfolio/events/orders", "portfolio/orders\""):
        assert banned not in client, banned
