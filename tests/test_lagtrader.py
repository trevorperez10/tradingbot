from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from database import TradeDB
from engine import BookLevel, SizingConfig
from kalshi_client import KalshiEvent, KalshiOutcome, KalshiRestClient, OrderBook
from lagtrader import (ClobBooks, FavConfig, KalshiFavourites, LagConfig, LagFeed, LagQuoteLog, grade_quotes,
                       parse_clob_book, run_together)
from paper_trader import PaperTrader, SimClock, TraderConfig
from polymarket_client import PolyMatch
from tests.test_odds_client import FakeResponse, RecordingSession

NOW = datetime(2026, 11, 9, 20, 0, tzinfo=timezone.utc)
SERVER = "Mon, 09 Nov 2026 20:00:00 GMT"
TK0, TK1 = "KXCS2GAME-26NOV091930NAVIFUR-NAVI", "KXCS2GAME-26NOV091930NAVIFUR-FUR"


def clob_row(token, bids, asks, ts=NOW - timedelta(seconds=3)):
    """Shape of one POST /books entry (checked live Nov 9 2026): bids ascending, asks descending."""
    return {"market": "0xc1", "asset_id": token, "timestamp": str(int(ts.timestamp() * 1000)),
            "bids": [{"price": str(p), "size": "100"} for p in sorted(bids)],
            "asks": [{"price": str(p), "size": "100"} for p in sorted(asks, reverse=True)],
            "tick_size": "0.01", "last_trade_price": "0.5"}


def match(start=NOW - timedelta(minutes=20), cid="0xc1"):
    return PolyMatch(event_id="e1", condition_id=cid, slug="cs2-navi-fur", title="NAVI vs FURIA", game="cs2",
                     outcomes=("Natus Vincere", "FURIA"), token_ids=("tok0", "tok1"), start_time=start,
                     closed=False, winner=None, volume=1e5, league="IEM")


def kalshi_event(start=NOW - timedelta(minutes=20)):
    return KalshiEvent("KXCS2GAME-26NOV091930NAVIFUR", "Natus Vincere vs FURIA",
                       (KalshiOutcome(TK0, "Natus Vincere"), KalshiOutcome(TK1, "FURIA")), start, game="cs2",
                       series_ticker="KXCS2GAME")


def book(ticker, *asks):
    return OrderBook(ticker=ticker, yes_asks=tuple(BookLevel(p, s) for p, s in asks), yes_bids=(), timestamp=NOW)


class FakePoly:
    def __init__(self, matches):
        self.matches = matches

    def upcoming(self, games, now, ahead_s, in_play_s, min_volume=0.0):
        return list(self.matches)


class FakeRest:
    def __init__(self, books, events=None):
        self.books, self.events = books, events or [kalshi_event()]
        self.batch_calls, self.single_calls = 0, []
        self.results = {}

    def esports_events(self):
        return self.events

    def get_orderbooks(self, tickers):
        self.batch_calls += 1
        return {t: self.books[t] for t in tickers if t in self.books}

    def get_orderbook(self, ticker):
        self.single_calls.append(ticker)
        return self.books[ticker]

    def get_market(self, ticker):
        return {"result": self.results.get(ticker, "")}


class FakeClob:
    def __init__(self, quotes=None, error=None):
        self.quotes, self.error = quotes or {}, error
        self.calls = []

    def books(self, token_ids):
        self.calls.append(list(token_ids))
        if self.error:
            raise self.error
        return {t: q for t, q in self.quotes.items() if t in token_ids}


def quotes(bid0, ask0, last=None):
    """Both tokens' books. Like the live API, both carry the same market-wide last_trade_price."""
    rows = [clob_row("tok0", [bid0], [ask0]), clob_row("tok1", [round(1 - ask0, 2)], [round(1 - bid0, 2)])]
    if last is not None:
        for r in rows:
            r["last_trade_price"] = str(last)
    return {r["asset_id"]: parse_clob_book(r, NOW.timestamp()) for r in rows}


def feed_for(rest, clob, matches=None, clock=None, recorder=None, **cfg):
    clock = clock or SimClock()
    return LagFeed(FakePoly(matches or [match()]), rest, clob, LagConfig(**cfg), clock=clock, wall=lambda: NOW,
                   recorder=recorder), clock


# -- Polymarket CLOB ---------------------------------------------------------------

def test_parse_clob_book_takes_best_levels_regardless_of_order():
    q = parse_clob_book(clob_row("tok0", [0.40, 0.48, 0.47], [0.55, 0.50, 0.52]), NOW.timestamp())
    assert (q.bid, q.ask) == (0.48, 0.50) and q.mid == pytest.approx(0.49) and q.spread == pytest.approx(0.02)
    assert q.age_s == pytest.approx(3.0)


def test_parse_clob_book_one_sided_has_no_mid():
    q = parse_clob_book(clob_row("tok0", [], [0.01]), None)
    assert q.mid is None and q.age_s is None


class PostSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def post(self, url, json=None, timeout=None):
        self.calls.append((url, json))
        return self.responses.pop(0)


def test_clob_books_posts_token_batches_and_reads_server_date():
    rows = [clob_row("tok0", [0.48], [0.50]), clob_row("tok1", [0.50], [0.52])]
    session = PostSession([FakeResponse(rows, headers={"Date": SERVER})])
    out = ClobBooks(session=session).books(["tok0", "tok1"])
    url, body = session.calls[0]
    assert url.endswith("/books") and body == [{"token_id": "tok0"}, {"token_id": "tok1"}]
    assert out["tok1"].mid == pytest.approx(0.51) and out["tok0"].age_s == pytest.approx(3.0)


# -- Kalshi batch books ------------------------------------------------------------

def test_get_orderbooks_repeats_tickers_param_in_chunks_of_100():
    tickers = [f"KX-{i}" for i in range(150)]
    payload = lambda ts: {"orderbooks": [{"ticker": t, "orderbook_fp": {"no_dollars": [["0.55", "10"]],
                                                                        "yes_dollars": []}} for t in ts]}
    session = RecordingSession([payload(tickers[:100]), payload(tickers[100:])])
    out = KalshiRestClient(session=session).get_orderbooks(tickers)
    assert len(out) == 150 and out["KX-7"].best_ask == pytest.approx(0.45)
    assert [len(c[1]["tickers"]) for c in session.calls] == [100, 50]
    assert isinstance(session.calls[0][1]["tickers"], list)   # requests repeats a list param; a comma join is one ticker


# -- feed ----------------------------------------------------------------------------

def test_feed_links_in_play_matches_and_prices_from_the_mid():
    rest = FakeRest({TK0: book(TK0, (0.48, 100)), TK1: book(TK1, (0.53, 100))})
    feed, _ = feed_for(rest, FakeClob(quotes(0.50, 0.52)))
    markets = feed.list_markets()
    assert [(m.ticker, m.event_id, m.outcome_index) for m in markets] == [(TK0, "poly:0xc1", 0), (TK1, "poly:0xc1", 1)]
    (sm,) = feed.get_markets()
    assert sm.fair_probs[0] == pytest.approx(0.51) and sm.sharp_source == "polymarket"
    assert rest.batch_calls == 1
    feed.get_orderbook(TK0)
    assert rest.single_calls == []          # served from the batch


def test_feed_skips_pre_match_unless_asked():
    later = NOW + timedelta(minutes=10)
    rest = FakeRest({}, events=[kalshi_event(later)])
    feed, _ = feed_for(rest, FakeClob(quotes(0.50, 0.52)), matches=[match(start=later)])
    assert feed.list_markets() == [] and feed.get_markets() == []
    feed2, _ = feed_for(rest, FakeClob(quotes(0.50, 0.52)), matches=[match(start=later)], in_play_only=False)
    assert len(feed2.list_markets()) == 2


def test_feed_drops_wide_or_decided_polymarket_books():
    rest = FakeRest({TK0: book(TK0, (0.48, 100)), TK1: book(TK1, (0.53, 100))})
    wide, _ = feed_for(rest, FakeClob(quotes(0.40, 0.60)))
    wide.list_markets()
    assert wide.get_markets() == []
    decided, _ = feed_for(rest, FakeClob(quotes(0.98, 0.99)))
    decided.list_markets()
    assert decided.get_markets() == []


def test_polymarket_failure_means_no_fair_values_this_tick():
    rest = FakeRest({TK0: book(TK0, (0.48, 100))})
    feed, _ = feed_for(rest, FakeClob(error=RuntimeError("timeout")))
    feed.list_markets()
    assert feed.get_markets() == [] and feed.stats["poly_errors"] == 1


def test_stale_batch_falls_back_to_a_fresh_single_book():
    rest = FakeRest({TK0: book(TK0, (0.48, 100)), TK1: book(TK1, (0.53, 100))})
    feed, clock = feed_for(rest, FakeClob(quotes(0.50, 0.52)))
    feed.list_markets()
    feed.get_markets()
    clock.sleep(1.0)                        # the post-latency re-read
    feed.get_orderbook(TK0)
    assert rest.single_calls == [TK0]


# -- trading -------------------------------------------------------------------------

def run_tick(asks0, asks1, max_edge=0.04, min_edge=0.01, matches=None, poly=(0.50, 0.52), last=None):
    """Fair 0.51 / 0.49 from Polymarket. Kalshi fee 0.07."""
    rest = FakeRest({TK0: book(TK0, *asks0), TK1: book(TK1, *asks1)})
    clock = SimClock()
    db = TradeDB(":memory:")
    qlog = LagQuoteLog(db)
    feed, _ = feed_for(rest, FakeClob(quotes(*poly, last=last)), clock=clock, recorder=qlog.record, matches=matches)
    trader = PaperTrader(feed, feed, db, TraderConfig(max_edge=max_edge, sports=None, latency_range=(0.5, 0.5),
                                                      sizing=SizingConfig(min_edge=min_edge, max_stake=50)),
                         clock=clock, sleep=clock.sleep, seed=0)
    qlog.run_id = trader.run_id
    trader.tick()
    qlog.flush()
    return trader, db


def test_buys_a_small_gap_and_logs_every_quote():
    # side 0: ask 0.48 -> edge 0.51 / (0.48 + 0.0175) - 1 = +2.5%; side 1: ask 0.53 vs fair 0.49 -> negative
    trader, db = run_tick([(0.48, 100)], [(0.53, 100)])
    trades = db.trades_df(trader.run_id)
    assert list(trades.ticker) == [TK0] and trades.sharp_source.iloc[0] == "polymarket"
    q = db.lag_quotes_df(trader.run_id).set_index("ticker")
    assert len(q) == 2 and q.loc[TK0, "edge"] == pytest.approx(0.51 / (0.48 + 0.07 * 0.48 * 0.52) - 1)
    assert q.loc[TK0, "in_play"] == 1 and q.loc[TK0, "poly_spread"] == pytest.approx(0.02)
    assert q.loc[TK1, "edge"] < 0


def test_gap_above_max_edge_is_skipped_as_a_likely_stale_fair():
    trader, db = run_tick([(0.40, 100)], [(0.53, 100)])   # +22% "edge": Polymarket is probably behind
    assert db.trades_df(trader.run_id).empty and trader.summary.skips["above_max_edge"] == 1
    assert len(db.lag_quotes_df(trader.run_id)) == 2       # still logged for grading


def test_max_edge_off_by_default():
    trader, db = run_tick([(0.40, 100)], [(0.53, 100)], max_edge=None)
    assert list(db.trades_df(trader.run_id).ticker) == [TK0]


# -- grading -------------------------------------------------------------------------

def test_grade_quotes_samples_once_per_ticker_minute_and_scores_results():
    rows = [dict(ticker=TK0, event_id="poly:0xc1", ts=60.0 * m + s, kalshi_ask=0.48, edge=0.025)
            for m in range(3) for s in (0, 20, 40)]
    rows += [dict(ticker=TK1, event_id="poly:0xc1", ts=10.0, kalshi_ask=0.60, edge=-0.2)]
    g = grade_quotes(pd.DataFrame(rows), {TK0: "yes", TK1: "no"}, bands=[-1, 0, 0.04, 10]).set_index("edge band")
    assert g.loc["[0.0, 0.04)", "quotes"] == 3                    # 9 ticks, 3 distinct minutes
    assert g.loc["[0.0, 0.04)", "realised"] == pytest.approx(1 / (0.48 + 0.07 * 0.48 * 0.52) - 1)
    assert g.loc["[-1.0, 0.0)", "realised"] == pytest.approx(-1.0)


def test_grade_quotes_ignores_unresolved_markets():
    rows = [dict(ticker=TK0, event_id="poly:0xc1", ts=0.0, kalshi_ask=0.48, edge=0.025)]
    assert grade_quotes(pd.DataFrame(rows), {TK0: ""}, bands=[-1, 0, 10]).empty


def test_quote_log_records_match_and_side_names():
    trader, db = run_tick([(0.48, 100)], [(0.53, 100)])
    q = db.lag_quotes_df(trader.run_id).set_index("ticker")
    assert q.loc[TK1, "side"] == "FURIA" and q.loc[TK1, "match_title"] == "Natus Vincere vs FURIA"


def test_opportunity_episodes_split_on_leaving_band_or_gaps():
    from lagtrader import opportunity_episodes
    def row(ts, edge, ticker=TK0, ask=0.48):
        return dict(run_id="r", ticker=ticker, event_id="poly:0xc1", outcome_index=0, match_title="m", side="s",
                    ts=ts, edge=edge, kalshi_ask=ask, ask_size=50, fair_prob=0.5)
    rows = [row(0, -0.02), row(1.5, 0.02, ask=0.47), row(3, 0.03), row(4.5, 0.025),   # one stretch, 3 quotes
            row(6, 0.08),                                                          # above max: ends it
            row(7.5, 0.02), row(30, 0.02),                                         # 22s gap: two stretches
            row(1.5, 0.015, ticker=TK1)]                                           # other ticker, its own
    ep = opportunity_episodes(pd.DataFrame(rows), 0.01, 0.04).sort_values(["ticker", "start"])
    assert list(ep[ep.ticker == TK0].quotes) == [3, 1, 1] and list(ep[ep.ticker == TK1].quotes) == [1]
    first = ep[(ep.ticker == TK0)].iloc[0]
    assert (first.start, first.duration_s, first.best_edge, first.entry_ask) == (1.5, 3.0, 0.03, 0.47)
    assert opportunity_episodes(pd.DataFrame(rows), 0.10, None).empty


def test_old_lag_quotes_tables_gain_name_columns(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE lag_quotes (run_id TEXT NOT NULL, ts REAL NOT NULL, ticker TEXT NOT NULL, "
                "event_id TEXT NOT NULL, outcome_index INTEGER NOT NULL, in_play INTEGER NOT NULL, fair_prob REAL NOT NULL, "
                "poly_spread REAL, poly_age_s REAL, kalshi_ask REAL, ask_size INTEGER, kalshi_bid REAL, edge REAL)")
    con.commit(); con.close()
    with TradeDB(path) as db:
        db.insert_lag_quotes([dict(run_id="r", ts=1.0, ticker=TK0, event_id="e", outcome_index=0, in_play=1,
                                   fair_prob=0.5, side="FURIA")])
        assert db.lag_quotes_df().side.iloc[0] == "FURIA"


def test_log_has_both_venues_depth_and_last_trade():
    trader, db = run_tick([(0.48, 100), (0.49, 30), (0.55, 999)], [(0.53, 100)])
    q = db.lag_quotes_df(trader.run_id).set_index("ticker")
    navi = q.loc[TK0]
    assert (navi.poly_bid, navi.poly_ask, navi.poly_last) == (0.50, 0.52, 0.5)
    assert navi.ask_size == 100 and navi.ask_size_2c == 130 and navi.start_ts == pytest.approx(match().start_time.timestamp())
    assert q.loc[TK1, "poly_bid"] == pytest.approx(0.48)       # side 1 logs its own token's book


def test_pre_match_sides_are_logged_but_never_traded():
    later = NOW + timedelta(minutes=30)
    trader, db = run_tick([(0.48, 100)], [(0.53, 100)], matches=[match(start=later)])
    assert db.trades_df(trader.run_id).empty
    q = db.lag_quotes_df(trader.run_id)
    assert len(q) == 2 and set(q.in_play) == {0} and q.edge.max() > 0.01


def test_wide_polymarket_books_are_logged_raw_but_not_traded():
    trader, db = run_tick([(0.40, 100)], [(0.53, 100)], poly=(0.40, 0.60), max_edge=None)
    assert db.trades_df(trader.run_id).empty                   # spread 0.20 > max_spread
    q = db.lag_quotes_df(trader.run_id).set_index("ticker")
    assert q.loc[TK0, "fair_prob"] == pytest.approx(0.50) and q.loc[TK0, "poly_spread"] == pytest.approx(0.20)


def test_market_wide_last_trade_is_oriented_to_each_side():
    trader, db = run_tick([(0.70, 10)], [(0.32, 10)], poly=(0.68, 0.70), last=0.30)   # last trade was on side 1
    q = db.lag_quotes_df(trader.run_id).set_index("ticker")
    assert q.loc[TK0, "poly_last"] == pytest.approx(0.70) and q.loc[TK1, "poly_last"] == pytest.approx(0.30)


def test_quote_log_flushes_on_size_or_time():
    db = TradeDB(":memory:")
    clock = SimClock()
    qlog = LagQuoteLog(db, "r", flush_every=100, flush_s=15, clock=clock)
    row = dict(ts=1.0, ticker=TK0, event_id="e", outcome_index=0, in_play=1, fair_prob=0.5)
    qlog.record([row] * 10)
    assert db.lag_quotes_df().empty                           # 10 rows, 0s: still buffered
    clock.sleep(15)
    qlog.record([row])
    assert len(db.lag_quotes_df()) == 11                      # 15s passed: flushed
    qlog.record([row] * 100)
    assert len(db.lag_quotes_df()) == 111                     # size limit


def test_quote_flush_survives_a_locked_database():
    import sqlite3

    class LockedOnce(TradeDB):
        fails = 1

        def insert_lag_quotes(self, rows):
            if self.fails:
                self.fails -= 1
                raise sqlite3.OperationalError("database is locked")
            super().insert_lag_quotes(rows)

    db = LockedOnce(":memory:")
    qlog = LagQuoteLog(db, "r", flush_every=1)
    row = dict(ts=1.0, ticker=TK0, event_id="e", outcome_index=0, in_play=1, fair_prob=0.5)
    qlog.record([row])                                        # flush fails: kept, no exception
    assert db.lag_quotes_df().empty and len(qlog.rows) == 1
    qlog.record([row])                                        # next flush writes both
    assert len(db.lag_quotes_df()) == 2 and qlog.rows == []


def test_file_databases_use_wal(tmp_path):
    with TradeDB(str(tmp_path / "w.db")) as db:
        assert db.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_lag_quotes_window_and_columns():
    db = TradeDB(":memory:")
    db.insert_lag_quotes([dict(run_id=r, ts=float(k), ticker=TK0, event_id="e", outcome_index=0, in_play=1,
                               fair_prob=0.5) for r in ("a", "b") for k in range(10)])
    w = db.lag_quotes_df("a", since_ts=7, columns=("ts", "ticker"))
    assert list(w.columns) == ["ts", "ticker"] and list(w.ts) == [7.0, 8.0, 9.0]


def test_heartbeat_reports_even_with_nothing_linked():
    beats = []
    other = KalshiEvent("KXCS2GAME-X", "Team Liquid vs G2", (KalshiOutcome("KX-A", "Team Liquid"), KalshiOutcome("KX-B", "G2")),
                        NOW, game="cs2", series_ticker="KXCS2GAME")
    rest = FakeRest({}, events=[other])                                   # a different match on Kalshi: nothing links
    clock = SimClock()
    feed = LagFeed(FakePoly([match()]), rest, FakeClob(), LagConfig(), clock=clock, wall=lambda: NOW,
                   heartbeat=beats.append, heartbeat_s=30)
    feed.list_markets()
    assert feed.get_markets() == []
    assert len(beats) == 1 and beats[0]["linked_markets"] == 0 and beats[0]["target_fixtures"] == 1
    feed.get_markets()
    assert len(beats) == 1                                                # throttled
    clock.sleep(30)
    feed.get_markets()
    assert len(beats) == 2 and beats[1]["source"] == "lagtrader" and beats[1]["updated_ts"] == NOW.isoformat()


# -- tennis ----------------------------------------------------------------------------

def test_tennis_links_without_a_game_and_labels_the_sport():
    tk0, tk1 = "KXATPMATCH-26NOV09FRITIR-FRI", "KXATPMATCH-26NOV09FRITIR-TIR"
    m = PolyMatch(event_id="e2", condition_id="0xc1", slug="atp-fritz-tirante", title="Fritz vs Tirante", game="atp",
                  outcomes=("Taylor Fritz", "Thiago Agustin Tirante"), token_ids=("tok0", "tok1"),
                  start_time=NOW - timedelta(minutes=20), closed=False, winner=None, volume=1e5, league="Paris")
    ev = KalshiEvent("KXATPMATCH-26NOV09FRITIR", "Fritz vs Tirante",
                     (KalshiOutcome(tk0, "Taylor Fritz"), KalshiOutcome(tk1, "Thiago Agustin Tirante")),
                     NOW - timedelta(minutes=20), game=None, series_ticker="KXATPMATCH")
    rest = FakeRest({tk0: book(tk0, (0.48, 100)), tk1: book(tk1, (0.53, 100))}, events=[ev])
    feed, _ = feed_for(rest, FakeClob(quotes(0.50, 0.52)), matches=[m], sport="tennis", games=("atp", "wta"))
    assert [km.ticker for km in feed.list_markets()] == [tk0, tk1]
    (sm,) = feed.get_markets()
    assert sm.sport == "tennis"


def test_tennis_cli_uses_the_tennis_series(monkeypatch):
    import lagtrader
    seen = {}

    class Rest:
        def __init__(self, series_tickers=None):
            seen["series"] = series_tickers

    monkeypatch.setattr(lagtrader, "KalshiRestClient", Rest)
    monkeypatch.setattr(lagtrader, "grade", lambda db, rest, run: "graded")
    assert lagtrader.main(["--sport", "tennis", "--db", ":memory:", "--grade"]) == 0
    assert seen["series"] == list(lagtrader.TENNIS_KALSHI_SERIES)
    with pytest.raises(SystemExit):
        lagtrader.main(["--sport", "tennis", "--games", "cs2", "--db", ":memory:", "--grade"])


# -- Kalshi favourites -----------------------------------------------------------------

def fav_setup(asks0=((0.70, 100),), asks1=((0.32, 100),), **fav):
    rest = FakeRest({TK0: book(TK0, *asks0), TK1: book(TK1, *asks1)})
    clock = SimClock()
    db = TradeDB(":memory:")
    feed, _ = feed_for(rest, FakeClob(quotes(0.50, 0.52)), clock=clock)
    lag = PaperTrader(feed, feed, db, TraderConfig(sports=None, latency_range=(0.5, 0.5), max_edge=0.04,
                                                   sizing=SizingConfig(min_edge=0.01, max_stake=50)),
                      clock=clock, sleep=clock.sleep, seed=0)
    favs = KalshiFavourites(feed, FavConfig(**fav))
    trader = PaperTrader(favs, favs, db, TraderConfig(
        sports=None, latency_range=(0.5, 0.5), max_exposure_per_ticker=20, max_edge=None, min_fair=None,
        sizing=SizingConfig(kelly_multiplier=1e9, max_stake=5, min_edge=0.03)), clock=clock, sleep=clock.sleep, seed=1)
    return lag, trader, favs, feed, db, clock


def test_favourites_offer_only_the_kalshi_favourite_and_throttle():
    lag, _, favs, feed, _, clock = fav_setup()
    feed.get_markets()                                     # the lag trader's poll fills the shared books
    (sm,) = favs.get_markets()
    assert sm.sharp_source == "kalshi_fav"
    assert sm.fair_probs[0] == pytest.approx((0.70 + 0.07 * 0.7 * 0.3) * 1.045)
    assert favs.get_markets() == []                        # offered under 300s ago
    clock.sleep(301)
    assert len(favs.get_markets()) == 1


def test_favourites_skip_outside_the_ask_range():
    _, _, favs, feed, _, _ = fav_setup(asks0=((0.97, 100),), asks1=((0.05, 100),))
    feed.get_markets()
    assert favs.get_markets() == []


def test_favourites_buy_flat_stakes_beside_the_lag_trader():
    lag, fav, _, _, db, clock = fav_setup(asks0=((0.70, 100), (0.71, 100), (0.74, 100)))
    run_together([lag, fav], duration_s=3.0, poll_s=1.5, clock=clock, sleep=clock.sleep)
    t = db.trades_df(fav.run_id)
    assert len(t) == 1 and t.ticker.iloc[0] == TK0 and t.sharp_source.iloc[0] == "kalshi_fav"
    assert t.total_cost.iloc[0] <= 5.0 + 1e-9 and t.fill_price.iloc[0] <= 0.71
    assert db.trades_df(lag.run_id).empty                  # both sides are outside the lag band


def test_quoted_tickers_and_minute_asks(tmp_path):
    with TradeDB(str(tmp_path / "q.db")) as db:
        log = LagQuoteLog(db)
        log.run_id = "r1"
        rows = [dict(ts=t, ticker=TK0, event_id="poly:a", outcome_index=0, in_play=1, fair_prob=0.7, poly_spread=0.01,
                     kalshi_ask=0.70, ask_size=10, edge=0.0, match_title="A vs B", side="A") for t in (0, 10, 70)]
        rows.append({**rows[0], "ts": 80, "in_play": 0})
        log.record(rows)
        log.flush()
        db.upsert_results({TK0: "yes"}, 100)
        assert db.lag_quoted_tickers(since_ts=0, quiet_s=100, now=200) == [TK0]
        assert db.lag_quoted_tickers(since_ts=0, quiet_s=100, now=150) == []
        m = db.lag_minute_asks_df()
        assert list(m.ts) == [0.0, 70.0] and set(m.result) == {"yes"}


# -- dashboard speed helpers ---------------------------------------------------------------------------------------

def _q(run, ts, ticker=TK0):
    return dict(ts=ts, ticker=ticker, event_id="poly:a", outcome_index=0, in_play=1, fair_prob=0.5, poly_spread=0.01,
                kalshi_ask=0.48, ask_size=10, edge=0.01, run_id=run)


def test_lag_sessions_are_kept_by_a_trigger(tmp_path):
    path = str(tmp_path / "s.db")
    with TradeDB(path) as db:
        db.insert_lag_quotes([_q("r1", 10), _q("r1", 30), _q("r2", 50)])
        db.insert_lag_quotes([_q("r1", 5)])
        s = db.lag_sessions_df().set_index("run_id")
        assert s.loc["r1"].tolist() == [5, 30, 3] and s.loc["r2"].tolist() == [50, 50, 1]
    import sqlite3
    con = sqlite3.connect(path)                     # an old DB: quotes but no summary table or trigger yet
    con.execute("DROP TRIGGER lag_sessions_upkeep"); con.execute("DROP TABLE lag_sessions"); con.commit(); con.close()
    with TradeDB(path) as db:                       # opening it back-fills and re-arms the trigger
        assert db.lag_sessions_df().set_index("run_id").loc["r1", "quotes"] == 3
        db.insert_lag_quotes([_q("r2", 60)])
        assert db.lag_sessions_df().set_index("run_id").loc["r2"].tolist() == [50, 60, 2]


def test_latest_quotes_per_ticker_and_rowid_top_ups(tmp_path):
    with TradeDB(str(tmp_path / "m.db")) as db:
        db.insert_lag_quotes([_q("r1", 10), _q("r1", 20), _q("r1", 15, TK1)])
        m = db.latest_lag_quotes_df([TK0, TK1, "nope"]).set_index("ticker")
        assert m.loc[TK0, "ts"] == 20 and m.loc[TK1, "ts"] == 15 and "nope" not in m.index
        first = db.lag_quotes_df("r1", columns=["ts"], after_rowid=0)
        db.insert_lag_quotes([_q("r1", 30)])
        more = db.lag_quotes_df("r1", columns=["ts"], after_rowid=int(first["_rowid"].max()))
        assert more["ts"].tolist() == [30]
