import pytest

import engine
from kalshi_client import (
    MockKalshiClient, OrderBook, PublicKalshiClient, parse_orderbook, yes_asks_from_no_bids,
)
from mock_world import MockWorld, sigmoid
from odds_client import MockOddsClient
from tests.test_odds_client import RecordingSession


@pytest.fixture
def world(clock):
    return MockWorld(seed=21, clock=clock)


def test_one_linked_market_per_outcome(world):
    markets = MockKalshiClient(world).list_markets()
    assert len(markets) == 2 * len(world.events)
    assert len({m.ticker for m in markets}) == len(markets)
    for m in markets:
        assert m.event_id in world.events and m.outcome_index in (0, 1)
        assert world.get(m.event_id).outcomes[m.outcome_index] in m.title


def test_book_invariants(world, clock):
    client = MockKalshiClient(world, levels=(1, 4))
    for _ in range(50):
        clock.tick(1)
        for m in client.list_markets():
            book = client.get_orderbook(m.ticker)
            asks = [lvl.price for lvl in book.yes_asks]
            bids = [lvl.price for lvl in book.yes_bids]
            assert asks == sorted(asks) and len(set(asks)) == len(asks)
            assert bids == sorted(bids, reverse=True) and len(set(bids)) == len(bids)
            assert all(0.01 <= p <= 0.99 for p in asks + bids)
            assert all(lvl.size >= 1 for lvl in book.yes_asks + book.yes_bids)
            assert len(asks) <= 4 and len(bids) <= 4
            if asks and bids:
                assert book.best_bid < book.best_ask


def test_book_brackets_lagged_kalshi_belief(world):
    client = MockKalshiClient(world, empty_book_prob=0.0)
    for m in client.list_markets():
        book = client.get_orderbook(m.ticker)
        mid = sigmoid(world.get(m.event_id).kalshi_logits[m.outcome_index])
        assert book.best_ask >= min(mid, 0.98) - 1e-9
        assert book.best_bid <= max(mid, 0.02) + 1e-9


def test_empty_books_occur_at_configured_rate(world):
    client = MockKalshiClient(world, empty_book_prob=0.3)
    ticker = client.list_markets()[0].ticker
    empties = sum(not client.get_orderbook(ticker).yes_asks for _ in range(2000))
    assert 0.25 < empties / 2000 < 0.35


def test_unknown_ticker_raises(world):
    with pytest.raises(KeyError):
        MockKalshiClient(world).get_orderbook("NOPE")


def test_yes_asks_from_no_bids():
    asks = yes_asks_from_no_bids([[55, 20], [56, 3], [50, 0]])
    assert asks == [engine.BookLevel(0.44, 3), engine.BookLevel(0.45, 20)]
    assert yes_asks_from_no_bids(None) == []


def test_parse_orderbook():
    book = parse_orderbook("T", {"orderbook": {"yes": [[40, 10], [42, 5]], "no": [[55, 20], [56, 3]]}})
    assert book.best_ask == pytest.approx(0.44)
    assert book.best_bid == pytest.approx(0.42)
    assert [lvl.price for lvl in book.yes_bids] == [0.42, 0.40]
    assert book.ask_depth_contracts == 23
    assert book.ask_depth_dollars == pytest.approx(0.44 * 3 + 0.45 * 20)


def test_parse_orderbook_null_sides():
    book = parse_orderbook("T", {"orderbook": {"yes": None, "no": None}})
    assert book.yes_asks == () and book.yes_bids == () and book.best_ask is None


def test_public_client_paginates_and_parses():
    session = RecordingSession([
        {"markets": [{"ticker": "M1", "title": "t1", "event_ticker": "E"}], "cursor": "abc"},
        {"markets": [{"ticker": "M2", "title": "t2", "event_ticker": "E"}], "cursor": ""},
        {"orderbook": {"yes": [[30, 1]], "no": [[65, 7]]}},
    ])
    client = PublicKalshiClient(series_tickers=["KXSERIES"], session=session)
    assert [m.ticker for m in client.list_markets()] == ["M1", "M2"]
    assert session.calls[1][1]["cursor"] == "abc"
    book = client.get_orderbook("M1")
    assert session.calls[2][0].endswith("/markets/M1/orderbook")
    assert book.yes_asks == (engine.BookLevel(0.35, 7),)


def test_mocks_end_to_end_produce_some_but_not_constant_edges(clock):
    world = MockWorld(seed=99, clock=clock)
    odds, kalshi = MockOddsClient(world), MockKalshiClient(world)
    markets = kalshi.list_markets()
    checks = trades = 0
    for _ in range(120):
        clock.tick(1)
        fair = {m.event_id: m.fair_probs for m in odds.get_markets()}
        for km in markets:
            book = kalshi.get_orderbook(km.ticker)
            r = engine.size_order(fair[km.event_id][km.outcome_index], book.yes_asks, 1000.0)
            checks += 1
            trades += r.should_trade
            assert r.total_cost <= 50.0
    assert 0 < trades < checks


def test_market_result_and_payout_for_voided_markets():
    from kalshi_client import market_result, result_payout
    assert market_result({"result": "yes"}) == "yes" and market_result({"result": ""}) == ""
    assert market_result({"result": "scalar", "settlement_value_dollars": "0.3200"}) == "scalar:0.3200"
    assert market_result({"result": "scalar", "settlement_value": 67}) == "scalar:0.6700"
    assert market_result({"result": "scalar"}) == ""                          # value not known yet: stays open
    assert [result_payout(r) for r in ("yes", "no", "scalar:0.3200", "", None, "scalar:x")] == [
        1.0, 0.0, 0.32, None, None, None]
