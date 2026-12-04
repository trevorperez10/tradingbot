from datetime import datetime, timezone

import pytest

from database import TradeDB
from engine import BookLevel, SizingConfig
from kalshi_client import KalshiMarket, OrderBook
from mock_world import MockWorld
from odds_client import SharpMarket
from paper_trader import MockSettler, PaperTrader, SimClock, TraderConfig, main

TICKER = "KX-EV1-A"
NOW = datetime(2026, 11, 3, tzinfo=timezone.utc)
NO_FEE = SizingConfig(fee_rate=0.0, max_stake=50.0)


class StubOdds:
    """Fixed 0.60 / 0.40 fair after devig (no vig)."""
    def get_markets(self, sports=None):
        return [SharpMarket(event_id="EV1", sport="tennis", outcomes=("A", "B"),
                            decimal_odds=(1 / 0.6, 1 / 0.4), book="stub", timestamp=NOW)]


class StubKalshi:
    """Serves a scripted sequence of ask books; repeats the last one."""
    def __init__(self, *books):
        self.books = [list(b) for b in books]
        self.reads = []

    def list_markets(self):
        return [KalshiMarket(ticker=TICKER, event_id="EV1", outcome_index=0),
                KalshiMarket(ticker="UNLINKED")]

    def get_orderbook(self, ticker):
        self.reads.append(ticker)
        asks = self.books.pop(0) if len(self.books) > 1 else self.books[0]
        return OrderBook(ticker=ticker, yes_asks=tuple(asks), yes_bids=(), timestamp=NOW)


class FixedSettler:
    def __init__(self, winners):
        self.winners = winners

    def winner(self, event_id):
        return self.winners.get(event_id)


@pytest.fixture
def db():
    with TradeDB(":memory:") as d:
        yield d


def make_trader(kalshi, db, **cfg):
    clock = SimClock()
    config = TraderConfig(**({"sizing": NO_FEE} | cfg))
    return PaperTrader(StubOdds(), kalshi, db, config, clock=clock, sleep=clock.sleep, seed=0), clock


def test_fill_after_latency_is_logged(db):
    trader, clock = make_trader(StubKalshi([BookLevel(0.50, 1000)]), db)
    [tid] = trader.tick()
    row = db.get(tid)
    assert 1.0 <= row["latency_s"] <= 1.5
    assert clock() == pytest.approx(row["latency_s"], abs=1e-3)
    lag = datetime.fromisoformat(row["fill_ts"]) - datetime.fromisoformat(row["signal_ts"])
    assert lag.total_seconds() == pytest.approx(row["latency_s"], abs=1e-3)
    # quarter Kelly on $1000 at 0.50 vs 0.60 fair = $50 = max stake -> 100 contracts
    assert (row["contracts"], row["total_cost"], row["fair_prob"]) == (100, 50.0, pytest.approx(0.6))
    assert row["sharp_odds"] == pytest.approx(1 / 0.6)
    assert row["depth_contracts"] == 1000
    assert trader.cash == pytest.approx(950.0)


def test_book_is_reread_after_latency(db):
    kalshi = StubKalshi([BookLevel(0.50, 1000)])
    trader, _ = make_trader(kalshi, db)
    trader.tick()
    assert kalshi.reads == [TICKER, TICKER]  # signal read + post-latency read; unlinked market ignored


def test_edge_gone_after_latency_skips(db):
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)], [BookLevel(0.70, 1000)]), db)
    assert trader.tick() == []
    assert db.open_trades() == []
    assert trader.summary.skips["after_latency:no_depth"] == 1  # nothing left at or under the limit


def test_depth_shrinks_after_latency(db):
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)], [BookLevel(0.50, 12), BookLevel(0.66, 500)]), db)
    [tid] = trader.tick()
    row = db.get(tid)
    assert row["contracts"] == 12 and row["size_reason"] == "depth"
    assert row["depth_contracts"] == 512


def test_cheaper_book_after_latency_never_spends_more(db):
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 20)], [BookLevel(0.40, 1000)]), db)
    [tid] = trader.tick()
    row = db.get(tid)
    assert row["total_cost"] <= 10.0 + 1e-9  # signal committed 20 @ 0.50
    assert row["fill_price"] == pytest.approx(0.40) and row["signal_ask"] == pytest.approx(0.50)


def test_per_ticker_exposure_cap_across_ticks(db):
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)]), db,
                            sizing=SizingConfig(fee_rate=0.0, max_stake=20.0), max_exposure_per_ticker=50.0)
    trader.run(10)
    assert sum(r["total_cost"] for r in db.open_trades()) == pytest.approx(50.0)
    assert trader.summary.fills == 3          # 20 + 20 + 10
    assert trader.summary.skips["exposure_cap"] >= 1


def test_run_respects_poll_interval(db):
    trader, clock = make_trader(StubKalshi([BookLevel(0.70, 10)]), db, poll_interval=2.0)
    trader.run(10)
    assert trader.summary.ticks == 5 and clock() == pytest.approx(10.0)


def test_settle_open_updates_pnl_and_cash(db):
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)]), db)
    trader.tick()
    assert trader.settle_open(FixedSettler({"EV1": 0})) == 1
    assert trader.summary.pnl == pytest.approx(50.0)  # 100 contracts paid $1, cost $50
    assert trader.cash == pytest.approx(1050.0)
    assert db.open_trades() == []


def test_settle_open_leaves_unresolved_and_other_runs(db):
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)]), db)
    trader.tick()
    assert trader.settle_open(FixedSettler({})) == 0
    other, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)]), db)
    assert other.settle_open(FixedSettler({"EV1": 1})) == 0
    assert len(db.open_trades()) == 1


def test_mock_settler_is_consistent_per_event(clock):
    world = MockWorld(seed=4, clock=clock)
    settler = MockSettler(world)
    eid = next(iter(world.events))
    assert len({settler.winner(eid) for _ in range(50)}) == 1


def test_latency_config_validation():
    with pytest.raises(ValueError):
        TraderConfig(latency_range=(1.5, 1.0))
    with pytest.raises(ValueError):
        TraderConfig(poll_interval=0)


def test_main_end_to_end_with_mocks(tmp_path, capsys):
    path = str(tmp_path / "run.db")
    [summary] = main(["--seconds", "300", "--seed", "7", "--db", path])
    assert "run " in capsys.readouterr().out
    assert summary.fills > 0 and summary.settled == summary.fills
    with TradeDB(path) as db:
        df = db.trades_df()
    assert len(df) == summary.fills
    assert (df["status"] == "settled").all()
    assert df["latency_s"].between(1.0, 1.5 + 1e-6).all()
    assert (df["total_cost"] <= 50.0 + 1e-9).all()
    assert (df.groupby("ticker")["total_cost"].sum() <= 50.0 + 1e-6).all()
    assert (df["edge"] >= 0.04 - 1e-9).all()
    assert (df["contracts"] <= df["depth_contracts"]).all()
    assert df["pnl"].sum() == pytest.approx(summary.pnl, abs=0.01)
    # One winner per event: same outcome -> same result, other outcome -> opposite.
    winners = df.assign(winner=df["outcome_index"].where(df["won"] == 1, 1 - df["outcome_index"]))
    assert (winners.groupby("event_id")["winner"].nunique() == 1).all()


class FlakyKalshi(StubKalshi):
    """Fails every third order-book read, like a flaky network."""
    def __init__(self, *books):
        super().__init__(*books)
        self.n = 0

    def get_orderbook(self, ticker):
        self.n += 1
        if self.n % 3 == 0:
            raise TimeoutError("read timed out")
        return super().get_orderbook(ticker)


def test_order_book_errors_skip_the_market_not_the_run(db):
    trader, clock = make_trader(FlakyKalshi([BookLevel(0.50, 1000)]), db,
                                sizing=SizingConfig(fee_rate=0.0, max_stake=10.0), max_exposure_per_ticker=50.0)
    trader.run(20)
    assert trader.summary.skips["book_error"] >= 3
    assert trader.summary.ticks >= 10 and trader.summary.fills > 0


def test_persistent_edge_stops_at_one_kelly_position(db):
    # Quarter Kelly here is $50 (1000 * 0.25 * 0.2); the exposure cap is far higher, so only Kelly can stop it.
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)]), db,
                            sizing=SizingConfig(fee_rate=0.0, max_stake=20.0), max_exposure_per_ticker=500.0)
    trader.run(60)
    assert sum(r["total_cost"] for r in db.open_trades()) == pytest.approx(50.0)
    assert trader.summary.skips["kelly"] >= 1


def test_resuming_a_run_keeps_exposure_and_cash(db):
    first, _ = make_trader(StubKalshi([BookLevel(0.50, 1000)]), db)
    first.run_id = "resume-me"
    first.tick()
    clock = SimClock()
    again = PaperTrader(StubOdds(), StubKalshi([BookLevel(0.50, 1000)]), db, TraderConfig(sizing=NO_FEE),
                        clock=clock, sleep=clock.sleep, seed=0, run_id="resume-me")
    assert again.exposure == {TICKER: pytest.approx(50.0)} and again.cash == pytest.approx(950.0)
    assert again.tick() == [] and sum(r["total_cost"] for r in db.open_trades("resume-me")) == pytest.approx(50.0)


def test_min_fair_skips_underdog_sides(db):
    # StubOdds: side A fair 0.60. A floor of 0.65 makes A an "underdog" for this test.
    trader, _ = make_trader(StubKalshi([BookLevel(0.50, 100)]), db, min_fair=0.65)
    assert trader.tick() == [] and trader.summary.skips["below_min_fair"] == 1
    trader2, _ = make_trader(StubKalshi([BookLevel(0.50, 100)]), db, min_fair=0.55)
    assert len(trader2.tick()) == 1
