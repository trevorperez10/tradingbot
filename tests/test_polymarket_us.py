import pytest

from paper_trader import SimClock
from polymarket_us import PolyUsClient, parse_us_book, parse_us_event, side_ticker, split_ticker
from tests.test_odds_client import FakeResponse, RecordingSession


def us_event(closed=False, mtype="esports_match_winner"):
    """Trimmed /v2/leagues/cs2/events row, as seen live Nov 7 2026."""
    return {
        "id": "240312", "slug": "cs2-quin-yeo-2026-11-07", "title": "QUINTESSENCIA vs. your end",
        "startTime": "2026-11-07T19:00:00Z",
        "markets": [{
            "slug": "aec-cs2-quin-yeo-2026-11-07", "sportsMarketType": mtype, "closed": closed,
            "marketSides": [  # short side listed first on purpose
                {"description": "your end", "long": False, "price": "0.1300"},
                {"description": "QUINTESSÊNCIA", "long": True, "price": "0.8700", "team": {"name": "QUINTESSÊNCIA"}},
            ]}],
    }


def book(bids, offers):
    row = lambda px, q: {"px": {"value": px, "currency": "USD"}, "qty": q}  # noqa: E731
    return {"marketData": {"bids": [row(*b) for b in bids], "offers": [row(*o) for o in offers]}}


def test_parse_us_event_orders_long_side_first():
    e = parse_us_event(us_event(), "cs2")
    assert [o.label for o in e.outcomes] == ["QUINTESSÊNCIA", "your end"]
    assert e.outcomes[0].ticker == "PMUS:aec-cs2-quin-yeo-2026-11-07:0" and e.game == "cs2"
    assert e.start_time.isoformat() == "2026-11-07T19:00:00+00:00"
    assert parse_us_event(us_event(closed=True), "cs2") is None
    assert parse_us_event(us_event(mtype="esports_map_winner"), "cs2") is None


def test_ticker_round_trip():
    assert split_ticker(side_ticker("aec-x-y", 1)) == ("aec-x-y", 1)
    with pytest.raises(ValueError):
        split_ticker("KXCS2GAME-ABC")


def test_short_side_asks_come_from_long_bids():
    payload = book(bids=[("0.5900", "206.1"), ("0.5800", "3490.87")], offers=[("0.6050", "6.9"), ("0.6100", "5489")])
    long_ = parse_us_book("PMUS:m:0", payload)
    short = parse_us_book("PMUS:m:1", payload)
    assert [(l.price, l.size) for l in long_.yes_asks] == [(0.605, 6), (0.61, 5489)]
    assert [(l.price, l.size) for l in short.yes_asks] == [(0.41, 206), (0.42, 3490)]
    assert short.best_bid == pytest.approx(0.395) and long_.best_bid == 0.59


def test_settlement_maps_to_side_results():
    clock = SimClock()
    session = RecordingSession([{"settlement": 1}, {"settlement": 1}, FakeResponse({"code": 5}, 404),
                                {"settlement": 0.5}])
    c = PolyUsClient(session=session, clock=clock, sleep=clock.sleep, max_retries=0)
    assert c.get_market("PMUS:m:0") == {"result": "yes"}
    assert c.get_market("PMUS:m:1") == {"result": "no"}
    assert c.get_market("PMUS:m:0") == {"result": ""}       # unsettled
    assert c.get_market("PMUS:m:0") == {"result": ""}       # voided stays open


def test_esports_events_pages_each_league():
    clock = SimClock()
    session = RecordingSession([{"events": [us_event()]}, {"events": []}])
    c = PolyUsClient(["cs2", "dota2", "valorant"], session=session, clock=clock, sleep=clock.sleep)
    events = c.esports_events()
    assert len(events) == 1 and c.games == ("cs2", "dota2")   # no Valorant league on Polymarket US
    assert [u.rsplit("/", 2)[-2] for u, *_ in session.calls] == ["cs2", "dota2"]


class RateLimited(FakeResponse):
    def __init__(self, retry_after="10"):
        super().__init__({}, 429, {"Retry-After": retry_after})

    def raise_for_status(self):
        import requests
        raise requests.HTTPError("HTTP 429", response=self)


def test_both_sides_share_one_cached_book_fetch():
    clock = SimClock()
    payload = book(bids=[("0.40", "10")], offers=[("0.45", "10")])
    session = RecordingSession([payload, payload])
    c = PolyUsClient(session=session, clock=clock, sleep=clock.sleep, book_ttl_s=3)
    assert c.get_orderbook("PMUS:m:0").best_ask == 0.45 and c.get_orderbook("PMUS:m:1").best_ask == 0.60
    assert len(session.calls) == 1
    clock.sleep(3)
    c.get_orderbook("PMUS:m:0")
    assert len(session.calls) == 2


def test_book_429_raises_fast_and_pauses_reads():
    import requests
    clock = SimClock()
    payload = book(bids=[("0.40", "10")], offers=[("0.45", "10")])
    session = RecordingSession([payload, RateLimited("10"), payload])
    c = PolyUsClient(session=session, clock=clock, sleep=clock.sleep, book_ttl_s=3)
    c.get_orderbook("PMUS:m:0")
    clock.sleep(4)
    with pytest.raises(requests.HTTPError):
        c.get_orderbook("PMUS:m:0")              # no 10s sleep inside the loop
    assert clock() < 5
    assert c.get_orderbook("PMUS:m:1").best_ask == 0.60   # cooldown serves the cached book
    with pytest.raises(RuntimeError):
        c.get_orderbook("PMUS:other:0")          # nothing cached: skip without a request
    assert len(session.calls) == 2
    clock.sleep(10)
    c.get_orderbook("PMUS:m:0")
    assert len(session.calls) == 3
