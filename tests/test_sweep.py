import sqlite3
import pandas as pd
from datetime import datetime, timedelta, timezone

import pytest

import engine
from database import TradeDB
from engine import BookLevel, SizingConfig
from kalshi_client import KalshiEvent, KalshiOutcome, OrderBook
from live import settle_live_trades
from odds_client import CompositeOddsClient, SharpMarket, SourceExhausted, combine_lines
from oddspapi_client import Fixture, OddsPapiClient, OddsPapiHistory, latest_quote
from paper_trader import SimClock, TraderConfig
from sweep import DailySweep, SweepConfig, SweepFeed, grade_report
from tests.test_odds_client import FakeResponse

T0 = datetime(2026, 11, 3, 12, tzinfo=timezone.utc)


def line(book, odds, eid="e1"):
    return SharpMarket(event_id=eid, sport="esports", outcomes=("A", "B"), decimal_odds=odds, book=book, timestamp=T0)


# --------------------------------------------------------------------------
# combine_lines / CompositeOddsClient
# --------------------------------------------------------------------------

def test_pinnacle_wins_when_present():
    m = combine_lines(line("pinnacle", (1.8, 2.05)), [line("1xbet", (1.5, 2.5)), line("cloudbet", (1.5, 2.5))])
    assert (m.book, m.sharp_source, m.decimal_odds) == ("pinnacle", "pinnacle", (1.8, 2.05))


def test_fallback_is_median_of_individually_devigged_books():
    books = [line("a", (1.80, 2.00)), line("b", (1.85, 1.95)), line("c", (1.70, 2.15))]
    m = combine_lines(None, books)
    fair = sorted(engine.devig_multiplicative(b.decimal_odds)[0] for b in books)
    assert m.sharp_source == "fallback" and m.book == "fallback:a+b+c"
    assert m.fair_probs[0] == pytest.approx(fair[1] / (fair[1] + sorted(
        engine.devig_multiplicative(b.decimal_odds)[1] for b in books)[1]))
    assert sum(1 / o for o in m.decimal_odds) == pytest.approx(1.0)  # zero vig: already fair


def test_fallback_needs_two_books_by_default():
    assert combine_lines(None, [line("a", (1.8, 2.0))]) is None
    assert combine_lines(None, []) is None
    assert combine_lines(None, [line("a", (1.8, 2.0))], min_fallback_books=1).sharp_source == "fallback"


def test_fallback_rejects_books_that_disagree():
    assert combine_lines(None, [line("a", (1.5, 2.6)), line("b", (2.4, 1.6))]) is None


class Static:
    def __init__(self, result):
        self.result = result

    def get_markets(self, sports=None):
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def test_composite_chooses_per_event_and_survives_a_dead_book():
    client = CompositeOddsClient(
        Static([line("pinnacle", (1.8, 2.05), "e1")]),
        [Static([line("a", (1.5, 2.5), "e1"), line("a", (1.8, 2.0), "e2")]),
         Static([line("b", (1.85, 1.95), "e2"), line("b", (1.9, 1.9), "e3")]),
         Static(RuntimeError("down"))])
    got = {m.event_id: m.sharp_source for m in client.get_markets()}
    assert got == {"e1": "pinnacle", "e2": "fallback"}           # e3 has just one book
    assert [n for n, _ in client.last_errors] == ["Static"]


def test_composite_propagates_exhausted_quota():
    with pytest.raises(SourceExhausted):
        CompositeOddsClient(Static(SourceExhausted("used up")), []).get_markets()


# --------------------------------------------------------------------------
# Free price history
# --------------------------------------------------------------------------

def snaps(*rows):
    return [{"createdAt": t, "price": p, "active": a} for t, p, a in rows]


def history(book_prices, market=171):
    """book -> (p1, p2), or (p1, p2, active). Older snapshots are included, out of order."""
    out = {}
    for book, q in book_prices.items():
        active = q[2] if len(q) > 2 else True
        out[book] = {"markets": {str(market): {"outcomes": {
            str(market): {"players": {"0": snaps(("2026-11-03T11:00:00Z", q[0], active),
                                                 ("2026-11-03T01:00:00Z", 9.0, True))}},
            str(market + 1): {"players": {"0": snaps(("2026-11-03T11:00:00Z", q[1], active))}}}}}}
    return {"bookmakers": out}


def test_latest_quote_rules():
    assert latest_quote(history({"pinnacle": (1.8, 2.05)}), "pinnacle", 171)[:2] == (1.8, 2.05)  # latest, not last
    assert latest_quote(history({"pinnacle": (1.8, 2.05, False)}), "pinnacle", 171) is None
    assert latest_quote(history({"pinnacle": (1.8, 2.05)}), "1xbet", 171) is None
    assert latest_quote({}, "pinnacle", 171) is None


class RoutedSession:
    """Fake requests.Session that answers by endpoint and records every call."""
    def __init__(self, fixtures, prices):
        self.fixtures, self.prices = fixtures, prices  # prices: fixture id -> {book: quote}
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        path = url.rsplit("/", 1)[-1]
        self.calls.append((path, dict(params or {})))
        if path == "account":
            return FakeResponse({"current_subscription_id": "s", "subscriptions": [
                {"subscription_id": "s", "request_limit": 250, "request_count": 10, "plan": "free"}]})
        if path == "fixtures":
            return FakeResponse(self.fixtures)
        if path == "historical-odds":
            wanted = params["bookmakers"].split(",")
            quotes = self.prices.get(params["fixtureId"], {})
            return FakeResponse(history({b: q for b, q in quotes.items() if b in wanted}))
        raise AssertionError(f"unexpected metered call: {path}")

    def count(self, path):
        return sum(1 for p, _ in self.calls if p == path)


def fixture_row(fid, a, b, start, tid=1):
    return {"fixtureId": fid, "tournamentId": tid, "tournamentName": f"T{tid}", "hasOdds": False,
            "startTime": start.isoformat().replace("+00:00", "Z"), "participant1Name": a, "participant2Name": b}


def client(session, clock):
    return OddsPapiClient("KEY", games=("cs2",), session=session, clock=clock, sleep=clock.sleep,
                          now=lambda: T0 + timedelta(seconds=clock()))


def test_history_stops_reading_once_pinnacle_prices_and_costs_no_quota():
    clock = SimClock()
    session = RoutedSession([], {"f1": {"pinnacle": (1.8, 2.05), "1xbet": (1.7, 2.1)}})
    c = client(session, clock)
    m = OddsPapiHistory(c).price(Fixture("f1", "cs2", 1, "T1", "A", "B", T0))
    assert m.sharp_source == "pinnacle" and session.count("historical-odds") == 1
    assert session.calls[0][1]["bookmakers"] == "pinnacle,1xbet,cloudbet"
    assert c.requests_made == 0


def test_history_reads_more_books_when_pinnacle_is_missing():
    clock = SimClock()
    session = RoutedSession([], {"f1": {"cloudbet": (1.31, 3.15), "marathonbet": (1.29, 3.28)}})
    c = client(session, clock)
    m = OddsPapiHistory(c).price(Fixture("f1", "cs2", 1, "T1", "A", "B", T0))
    assert m.sharp_source == "fallback" and m.book == "fallback:cloudbet+marathonbet"
    assert session.count("historical-odds") == 2 and clock() == pytest.approx(5.0)  # 5s cooldown between calls
    assert all(len(p["bookmakers"].split(",")) <= 3 for _, p in session.calls)


def test_history_counts_priced_and_unpriced():
    clock = SimClock()
    start = T0 + timedelta(hours=2)
    session = RoutedSession([fixture_row("f1", "A", "B", start), fixture_row("f2", "C", "D", start),
                             fixture_row("f3", "E", "F", start)],
                            {"f1": {"pinnacle": (1.8, 2.05)}, "f2": {"cloudbet": (1.3, 3.1), "1xbet": (1.3, 3.2)}})
    c = client(session, clock)
    c.require_odds = False
    h = OddsPapiHistory(c)
    assert {m.event_id for m in h.get_markets(["esports"])} == {"oddspapi:f1", "oddspapi:f2"}
    assert h.last_pass == {"pinnacle": 1, "fallback": 1, "unpriced": 1}


# --------------------------------------------------------------------------
# Feed: never trade a match once it is about to start
# --------------------------------------------------------------------------

def test_feed_hides_matches_about_to_start_and_replaces_lines():
    clock = SimClock()
    def m(eid, mins):
        return line("pinnacle", (1.8, 2.05), eid).model_copy(update={"start_time": T0 + timedelta(minutes=mins)})
    feed = SweepFeed(Static([m("soon", 10), m("later", 120), line("pinnacle", (1.8, 2.05), "nostart")]),
                     min_interval_s=10_000, stop_before_start_s=60, clock=clock,
                     now=lambda: T0 + timedelta(seconds=clock()))
    assert {x.event_id for x in feed.get_markets()} == {"soon", "later"}   # unknown start: never tradable
    clock.sleep(9 * 60 + 1)
    assert {x.event_id for x in feed.get_markets()} == {"later"}
    fresh = m("later", 120).model_copy(update={"decimal_odds": (1.5, 2.6)})
    feed.replace_market("later", fresh)
    assert feed.fair_probs("later") == pytest.approx(tuple(fresh.fair_probs))
    feed.replace_market("later", None)
    assert feed.get_markets() == [] and feed.fair_probs("later") is None


# --------------------------------------------------------------------------
# Full sweep on simulated time
# --------------------------------------------------------------------------

class FakeKalshi:
    def __init__(self, events, asks):
        self.events, self.asks = events, asks
        self.results = {}

    def esports_events(self):
        return self.events

    def get_orderbook(self, ticker):
        return OrderBook(ticker=ticker, yes_asks=(BookLevel(self.asks.get(ticker, 0.95), 500),), yes_bids=(),
                         timestamp=T0)

    def get_market(self, ticker):
        return {"result": self.results.get(ticker, "")}


def kev(code, a, b, start):
    t = f"KXCS2GAME-{code}"
    return KalshiEvent(t, f"{a} vs. {b}", (KalshiOutcome(f"{t}-A", a), KalshiOutcome(f"{t}-B", b)), start,
                       series_ticker="KXCS2GAME")


def sweep_setup(tmp_path, prices, asks, fixtures=None, events=None, hours=3.0):
    clock = SimClock()
    now = lambda: T0 + timedelta(seconds=clock())  # noqa: E731
    soon, later = T0 + timedelta(minutes=30), T0 + timedelta(minutes=170)  # both inside a 3h sweep window
    fixtures = fixtures or [fixture_row("pin", "Natus Vincere", "Furia", later, tid=1),
                            fixture_row("fb", "Eyeballers", "Eac", later, tid=2),
                            fixture_row("soon", "G2", "Vitality", soon, tid=3),
                            fixture_row("none", "Heroic", "Astralis", later, tid=4),
                            fixture_row("nokalshi", "Team X", "Team Y", later, tid=5)]
    events = events or [kev("PIN", "Natus Vincere", "FURIA", later), kev("FB", "Eyeballers", "EAC", later),
                        kev("SOON", "G2", "Vitality", soon), kev("NONE", "Heroic", "Astralis", later)]
    session = RoutedSession(fixtures, prices)
    oddspapi = OddsPapiClient("KEY", games=("cs2",), session=session, clock=clock, sleep=clock.sleep, now=now)
    db = TradeDB(str(tmp_path / "sweep.db"))
    kalshi = FakeKalshi(events, asks)
    cfg = SweepConfig(hours=hours, trader=TraderConfig(sports=("esports",), poll_interval=5.0))
    sweep = DailySweep(db, cfg, oddspapi=oddspapi, kalshi=kalshi, clock=clock, sleep=clock.sleep, now=now,
                       run_id="sweep-test")
    return sweep, session, kalshi, db, clock


PRICES = {"pin": {"pinnacle": (1.70, 2.30)}, "fb": {"cloudbet": (1.31, 3.15), "marathonbet": (1.29, 3.28)},
          "soon": {"pinnacle": (1.70, 2.30)}}
ASKS = {"KXCS2GAME-PIN-A": 0.45, "KXCS2GAME-FB-A": 0.60, "KXCS2GAME-SOON-A": 0.45}


def test_sweep_trades_both_sources_and_spends_little_quota(tmp_path):
    sweep, session, kalshi, db, clock = sweep_setup(tmp_path, PRICES, ASKS)
    summary = sweep.run(settle=False)
    assert session.count("fixtures") == 1 and sweep.oddspapi.requests_made == 1   # 3h sweep: one metered call
    assert sweep.history.last_pass["unpriced"] >= 1
    trades = db.trades_df()
    assert set(trades["sharp_source"]) == {"pinnacle", "fallback"}
    fb = trades[trades["sharp_source"] == "fallback"]
    assert (fb["sharp_book"] == "fallback:cloudbet+marathonbet").all() and set(fb["ticker"]) == {"KXCS2GAME-FB-A"}
    assert (trades.groupby("ticker")["total_cost"].sum() <= 50 + 1e-9).all()
    assert "KXCS2GAME-NONE-A" not in set(trades["ticker"])                        # no price from any book
    assert (trades["edge"] >= 0.04).all() and summary.fills == len(trades)
    assert db.feed_status_df().iloc[0]["source"] == "oddspapi:composite"
    assert db.runs_df().iloc[0]["simulated"] == 0
    db.close()


def test_no_trades_after_match_start_cutoff(tmp_path):
    sweep, session, kalshi, db, clock = sweep_setup(tmp_path, PRICES, ASKS)
    # Enough cash and exposure room that only the cutoff can stop a market from filling.
    sweep.trader.config = TraderConfig(bankroll=1_000_000, sports=("esports",), poll_interval=5.0,
                                       sizing=SizingConfig(max_stake=1.0), max_exposure_per_ticker=10_000)
    sweep.trader.cash = 1_000_000.0
    while clock() < 40 * 60:              # the SOON match starts at +30 min
        sweep.trader.tick()
        clock.sleep(30)

    wall0 = sweep.trader._wall0
    minutes = lambda ts: (datetime.fromisoformat(ts) - wall0).total_seconds() / 60  # noqa: E731
    fills = db.trades_df()
    soon = fills[fills["ticker"] == "KXCS2GAME-SOON-A"]
    assert 28 <= minutes(soon["signal_ts"].max()) <= 29               # traded right up to the 60s cutoff...
    assert minutes(soon["fill_ts"].max()) < 30                        # ...and never at or after the start
    assert minutes(fills[fills["ticker"] == "KXCS2GAME-PIN-A"]["fill_ts"].max()) > 39   # other matches carry on
    db.close()


def test_recheck_blocks_signal_when_line_has_moved(tmp_path):
    sweep, session, kalshi, db, clock = sweep_setup(tmp_path, {"pin": {"pinnacle": (1.70, 2.30)}},
                                                    {"KXCS2GAME-PIN-A": 0.50})
    sweep.feed.refresh(("esports",))
    assert sweep.feed.fair_probs("oddspapi:pin")[0] > 0.56            # cached line says +edge at 0.50
    session.prices["pin"] = {"pinnacle": (2.10, 1.75)}                # Pinnacle moved; Kalshi already followed
    sweep.trader.tick()
    assert db.trades_df().empty
    assert sum(v for k, v in sweep.trader.summary.skips.items() if k.startswith("recheck_")) >= 1
    assert sweep.feed.fair_probs("oddspapi:pin")[0] < 0.50            # cache now holds the fresh line
    db.close()


def test_recheck_failure_means_no_trade(tmp_path):
    sweep, session, kalshi, db, clock = sweep_setup(tmp_path, {"pin": {"pinnacle": (1.70, 2.30)}},
                                                    {"KXCS2GAME-PIN-A": 0.45})
    sweep.feed.refresh(("esports",))
    sweep.history.price = lambda fx: (_ for _ in ()).throw(TimeoutError("history down"))
    sweep.trader.tick()
    assert db.trades_df().empty and sweep.trader.summary.skips["recheck_no_line"] >= 1
    db.close()


def test_failed_pricing_pass_retries_soon(tmp_path):
    sweep, session, kalshi, db, clock = sweep_setup(tmp_path, PRICES, ASKS, hours=0.1)
    real = kalshi.esports_events
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise TimeoutError("kalshi down")
        return real()

    kalshi.esports_events = flaky
    sweep.run(settle=False)
    assert calls["n"] == 2 and sweep.feed.fetches == 1 and sweep.feed.last_error is None
    db.close()


def test_grade_settles_and_reports_by_source(tmp_path):
    sweep, session, kalshi, db, clock = sweep_setup(tmp_path, PRICES, ASKS)
    sweep.run(settle=False)
    kalshi.results.update({"KXCS2GAME-PIN-A": "yes", "KXCS2GAME-FB-A": "no"})
    n, pnl = settle_live_trades(db, kalshi)
    assert n > 0 and len(db.open_trades()) > 0                        # SOON hasn't resolved: stays open
    report = grade_report(db.trades_df())
    for word in ("| all", "| pinnacle", "| fallback", "distinct match"):
        assert word in report
    db.close()


def test_grade_report_empty():
    import pandas as pd
    assert "No sweep trades" in grade_report(pd.DataFrame({"run_id": pd.Series(dtype=str)}))


def test_settlement_skips_mock_tickers_and_survives_api_errors(tmp_path):
    from tests.test_database import make_trade
    with TradeDB(str(tmp_path / "s.db")) as db:
        db.insert(make_trade(ticker="KXMOCKTEN-TEN001-A"))
        db.insert(make_trade(ticker="KXBROKEN"))
        db.insert(make_trade(ticker="KXGOOD", contracts=10, total_cost=5.0))

        class Rest:
            def get_market(self, ticker):
                if ticker == "KXBROKEN":
                    raise TimeoutError("x")
                assert not ticker.startswith("KXMOCK")
                return {"result": "yes"}

        assert settle_live_trades(db, Rest()) == (1, 5.0)
        assert len(db.open_trades()) == 2


def test_old_database_gets_sharp_source_column(tmp_path):
    path = str(tmp_path / "old.db")
    with TradeDB(path) as db:
        pass
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE paper_trades DROP COLUMN sharp_source")
    conn.commit()
    conn.close()
    with TradeDB(path) as db:
        assert "sharp_source" in db.trades_df().columns


def test_sweep_publishes_kalshi_vs_book_quotes(tmp_path):
    sweep, session, kalshi, db, clock = sweep_setup(tmp_path, PRICES, ASKS)
    sweep.trader.tick()                                       # first tick prices; links apply from the next
    sweep.trader.tick()
    sweep.publish_unpriced()
    q = db.quotes_df().set_index("ticker")
    pin = q.loc["KXCS2GAME-PIN-A"]
    assert (pin["sharp_source"], pin["kalshi_ask"], pin["run_id"]) == ("pinnacle", 0.45, "sweep-test")
    assert pin["book_lines"] == "pinnacle 1.700" and pin["side"] == "Natus Vincere"
    fee = engine.fee_per_contract(0.45)
    assert pin["edge"] == pytest.approx(engine.edge(pin["fair_prob"], 0.45 + fee))
    fb = q.loc["KXCS2GAME-FB-A"]
    assert fb["sharp_source"] == "fallback" and fb["book_lines"] == "cloudbet 1.310, marathonbet 1.290"
    none = q.loc["KXCS2GAME-NONE-A"]                          # linked, but no book prices it: Kalshi side only
    assert pd.isna(none["sharp_source"]) and pd.isna(none["fair_prob"]) and none["kalshi_ask"] == 0.95
    db.close()


def test_quote_side_follows_book_outcome_order(tmp_path):
    events = [kev("PIN", "FURIA", "Natus Vincere", T0 + timedelta(minutes=170))]   # Kalshi lists them reversed
    sweep, session, kalshi, db, clock = sweep_setup(
        tmp_path, {"pin": {"pinnacle": (1.70, 2.30)}}, {"KXCS2GAME-PIN-B": 0.45},
        fixtures=[fixture_row("pin", "Natus Vincere", "Furia", T0 + timedelta(minutes=170))], events=events)
    sweep.trader.tick()
    sweep.trader.tick()
    q = db.quotes_df().set_index("ticker")
    assert q.loc["KXCS2GAME-PIN-B", "side"] == "Natus Vincere" and q.loc["KXCS2GAME-PIN-B", "book_lines"] == "pinnacle 1.700"
    assert q.loc["KXCS2GAME-PIN-A", "side"] == "Furia" and q.loc["KXCS2GAME-PIN-A", "book_lines"] == "pinnacle 2.300"
    db.close()


def test_sweep_prices_cs2_and_dota2_with_their_own_market_ids(tmp_path):
    clock = SimClock()
    now = lambda: T0 + timedelta(seconds=clock())  # noqa: E731
    start = T0 + timedelta(hours=2)

    class TwoGames(RoutedSession):
        def get(self, url, params=None, headers=None, timeout=None):
            path = url.rsplit("/", 1)[-1]
            if path == "fixtures":
                self.calls.append((path, dict(params)))
                return FakeResponse(self.fixtures[params["sportId"]])
            if path == "historical-odds":
                self.calls.append((path, dict(params)))
                market = 161 if params["fixtureId"].startswith("d") else 171
                return FakeResponse(history({b: q for b, q in self.prices.get(params["fixtureId"], {}).items()
                                             if b in params["bookmakers"].split(",")}, market=market))
            return super().get(url, params, headers, timeout)

    session = TwoGames({17: [fixture_row("c1", "Natus Vincere", "Furia", start)],
                        16: [fixture_row("d1", "Yellow Submarine", "OG", start, tid=2)]},
                       {"c1": {"pinnacle": (1.70, 2.30)}, "d1": {"pinnacle": (1.60, 2.50)}})
    oddspapi = OddsPapiClient("KEY", games=("cs2", "dota2"), session=session, clock=clock, sleep=clock.sleep, now=now)
    dota = KalshiEvent("KXDOTA2GAME-YSOG", "OG vs. Yellow Submarine",
                       (KalshiOutcome("KXDOTA2GAME-YSOG-OG", "OG"), KalshiOutcome("KXDOTA2GAME-YSOG-YS", "Yellow Submarine")),
                       start, series_ticker="KXDOTA2GAME")
    kalshi = FakeKalshi([kev("NAVI", "Natus Vincere", "FURIA", start), dota],
                        {"KXCS2GAME-NAVI-A": 0.45, "KXDOTA2GAME-YSOG-YS": 0.50})
    with TradeDB(str(tmp_path / "two.db")) as db:
        sweep = DailySweep(db, SweepConfig(games=("cs2", "dota2"), trader=TraderConfig(sports=("esports",))),
                           oddspapi=oddspapi, kalshi=kalshi, clock=clock, sleep=clock.sleep, now=now)
        sweep.trader.tick()
        sweep.trader.tick()
        assert session.count("fixtures") == 2 and oddspapi.requests_made == 2     # one request per game
        assert oddspapi.max_requests == 12
        q = db.quotes_df().set_index("ticker")
        ys = q.loc["KXDOTA2GAME-YSOG-YS"]                                         # Kalshi lists OG first
        assert ys["side"] == "Yellow Submarine" and ys["book_lines"] == "pinnacle 1.600"
        assert q.loc["KXDOTA2GAME-YSOG-OG", "book_lines"] == "pinnacle 2.500"
        trades = db.trades_df()
        assert set(trades["ticker"]) == {"KXCS2GAME-NAVI-A", "KXDOTA2GAME-YSOG-YS"}
