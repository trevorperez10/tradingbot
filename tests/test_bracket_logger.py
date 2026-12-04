"""bracket_logger.py: buy-every-leg arbitrage inside Kalshi mutually exclusive events (read-only)."""
import json
import sqlite3
from pathlib import Path

import pytest

import bracket_logger as B
from tests.conftest import FakeClock

T = 1_796_104_800.0          # 2026-12-01 06:00 UTC


# -- fixtures shaped like the live API (checked Nov 30 2026) ----------------------------------------------------------

def mk(ticker, st=None, lo=None, hi=None, label="", vol="1000.00", status="active"):
    return {"ticker": ticker, "status": status, "strike_type": st, "floor_strike": lo, "cap_strike": hi,
            "yes_sub_title": label, "volume_24h_fp": vol, "close_time": "2026-12-02T09:00:00Z"}


def temp_event(et="KXHIGHLAX-26DEC01", series="KXHIGHLAX"):
    ms = [mk(f"{et}-T63", "less", None, 63), mk(f"{et}-B63.5", "between", 63, 64), mk(f"{et}-B65.5", "between", 65, 66),
          mk(f"{et}-B67.5", "between", 67, 68), mk(f"{et}-T68", "greater", 68, None)]
    return {"event_ticker": et, "series_ticker": series, "title": "LA high", "category": "Climate and Weather",
            "mutually_exclusive": True, "markets": ms}


def book(yes_bids, no_bids):
    f = lambda rows: [[f"{p:.4f}", f"{s:.2f}"] for p, s in rows]
    return {"orderbook_fp": {"yes_dollars": f(yes_bids), "no_dollars": f(no_bids)}}


class Resp:
    def __init__(self, payload, status=200, headers=None):
        self.status_code, self._p, self.headers = status, payload, headers or {}

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, events, books):
        self.events, self.books, self.calls = events, books, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if url.endswith("/series"):
            return Resp({"series": [{"ticker": "KXHIGHLAX", "fee_multiplier": 1}, {"ticker": "KXINX", "fee_multiplier": 0.5}]})
        if url.endswith("/events"):
            return Resp({"events": self.events, "cursor": ""})
        if url.endswith("/markets/orderbooks"):
            ts = params["tickers"]
            assert isinstance(ts, list) and len(ts) <= 100
            return Resp({"orderbooks": [dict(ticker=t, **self.books[t]) for t in ts if t in self.books]})
        raise AssertionError(url)


# -- math -------------------------------------------------------------------------------------------------------------

def test_fee_matches_engine_and_rounds_up_to_a_hundredth_of_a_cent():
    from engine import kalshi_taker_fee
    for p, c in ((0.5, 1), (0.03, 7), (0.97, 100), (0.41, 13)):
        assert B.fee(p, c) == kalshi_taker_fee(p, c)
    assert B.fee(0.5, 1, rate=0.035) == 0.0088          # 0.00875 rounded up
    assert B.fee(0.5, 0) == 0 and B.fee(0.5, 3, rate=0) == 0


def test_yes_walk_buys_full_sets_until_the_next_one_stops_paying():
    legs = [[(0.30, 10), (0.32, 50)], [(0.30, 5), (0.31, 100)], [(0.30, 100)]]
    w = B.walk_sets(legs, "yes")
    # 0.90 + fees 3 x 0.0147 = 0.9441 < 1: 5 sets; then 0.91 + ... = 0.9541: 5 more; then 0.92+...: 50 more (cap of leg 0)
    assert w.margin == pytest.approx(1 - 0.9 - 3 * 0.07 * 0.3 * 0.7)
    assert w.sets == 60 and w.payout == 60
    assert w.cost == pytest.approx(10 * 0.30 + 50 * 0.32 + 5 * 0.30 + 55 * 0.31 + 60 * 0.30)
    fees = B.fee(0.30, 10) + B.fee(0.32, 50) + B.fee(0.30, 5) + B.fee(0.31, 55) + B.fee(0.30, 60)
    assert w.fees == pytest.approx(fees)
    assert w.profit == pytest.approx(60 - w.cost - fees, abs=1e-4)
    best = B.walk_sets(legs, "yes", best_only=True)
    assert best.sets == 5 and best.profit == pytest.approx(5 - 4.5 - B.fee(0.3, 5) * 3, abs=1e-4)


def test_yes_needs_every_leg_and_a_sum_under_a_dollar():
    assert B.walk_sets([[(0.30, 10)], []], "yes").sets == 0            # a leg with no ask: no set
    w = B.walk_sets([[(0.50, 10)], [(0.49, 10)]], "yes")                # 0.99 + 2 x ~0.0175 > 1
    assert w.sets == 0 and w.margin < 0


def test_no_side_pays_k_minus_one_and_skips_legs_worth_nothing():
    # YES bids 0.40 / 0.40 / 0.35 / 0.00 -> NO asks 0.60 / 0.60 / 0.65; the 4th leg has no NO ask at all
    legs = [[(0.60, 20)], [(0.60, 30)], [(0.65, 10), (0.70, 100)], []]
    w = B.walk_sets(legs, "no")
    v = lambda p: 1 - p - 0.07 * p * (1 - p)
    assert w.legs_used == 3 and w.margin == pytest.approx(2 * v(0.60) + v(0.65) - 1)
    # 10 sets on 3 legs (pay 2), then leg 3 at 0.70: 2 v(0.6) + v(0.7) - 1 = 0.0928 > 0 -> 10 more (leg 0 runs out)
    assert w.sets == 20 and w.payout == pytest.approx(10 * 2 + 10 * 2)
    assert w.cost == pytest.approx(20 * 0.6 + 20 * 0.6 + 10 * 0.65 + 10 * 0.70)


def test_no_side_needs_two_legs_with_value():
    assert B.walk_sets([[(0.10, 5)], [(0.999, 5)]], "no").sets == 0     # only one leg is worth anything
    assert B.walk_sets([[(0.60, 5)], [(0.45, 5)]], "no").sets == 0      # 0.4 + 0.55 - fees < 1


def test_no_levels_come_from_yes_bids():
    ob = B.parse_orderbook("X", book([(0.40, 12), (0.38, 5)], [(0.55, 7)]))
    assert B.no_levels(ob) == [(0.60, 12.0), (0.62, 5.0)]
    assert B.yes_levels(ob) == [(0.45, 7.0)]


# -- exhaustive check -------------------------------------------------------------------------------------------------

def test_range_checks_follow_the_strikes_precision():
    assert B.range_exhaustive(temp_event()["markets"])
    btc = [mk("a", "less", None, 49500), mk("b", "between", 49500, 49999.99), mk("c", "between", 50000, 50499.99),
           mk("d", "greater", 50499.99, None)]
    assert B.range_exhaustive(btc)
    inx = [mk("a", "less", None, 7475), mk("b", "between", 7475, 7499.9999), mk("c", "greater", 7499.9999, None)]
    assert B.range_exhaustive(inx)
    gdp = [mk("a", "less", None, 0.1), mk("b", "between", 0.1, 0.5), mk("c", "between", 0.6, 1), mk("d", "greater", 1, None)]
    assert B.range_exhaustive(gdp)


def test_range_rejects_gaps_overlaps_and_open_shapes():
    gap = [mk("a", "less", None, 63), mk("b", "between", 63, 64), mk("c", "between", 66, 67), mk("d", "greater", 67, None)]
    assert not B.range_exhaustive(gap)
    no_tail = [mk("a", "between", 0, 0), mk("b", "between", 1, 1), mk("c", "between", 2, 2)]
    assert not B.range_exhaustive(no_tail)
    dup = [mk("a", "less", None, 1.5), mk("b", "between", 1.5, 1.9), mk("c", "between", 1.5, 1.9), mk("d", "greater", 1.9, None)]
    assert not B.range_exhaustive(dup)


def test_classify_candidate_lists_are_not_exhaustive_but_soccer_with_a_tie_is():
    ev = {"series_ticker": "KXRPRESPRIMARY"}
    assert B.classify(ev, [mk("a", "custom", label="A"), mk("b", "custom", label="B"), mk("c", "custom", label="C")]) == ("other", False)
    game = {"series_ticker": "KXEPLGAME"}
    ms = [mk("a", "structured", label="Arsenal"), mk("b", "structured", label="Chelsea"), mk("c", "structured", label="Tie")]
    assert B.classify(game, ms) == ("game3", True)
    assert B.classify(game, ms[:2] + [mk("c", "structured", label="Fulham")]) == ("other", False)


def test_parse_event_keeps_mutually_exclusive_events_with_three_active_markets():
    rates = {"KXHIGHLAX": 0.07}
    e = B.parse_event(temp_event(), rates, T)
    assert e.kind == "range" and e.exhaustive and len(e.tickers) == 5 and e.vol24 == 5000 and e.interval == 20.0
    assert B.parse_event(dict(temp_event(), mutually_exclusive=False), rates, T) is None
    two = temp_event()
    two["markets"] = two["markets"][:2] + [dict(m, status="finalized") for m in two["markets"][2:]]
    assert B.parse_event(two, rates, T) is None


def test_series_rates_use_the_fee_multiplier():
    assert B.series_rates([{"ticker": "A", "fee_multiplier": 0.5}, {"ticker": "B", "fee_multiplier": 0},
                           {"ticker": "C"}]) == {"A": 0.035, "B": 0.0, "C": 0.07}


# -- the loop ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def world(tmp_path):
    clock = FakeClock(T)
    ev = temp_event()
    tk = [m["ticker"] for m in ev["markets"]]
    # YES asks 0.05 / 0.30 / 0.35 / 0.20 / 0.02 = 0.92 + fees ~0.046 -> 3.4c a set, 4 sets at best (thinnest leg)
    asks = [0.05, 0.30, 0.35, 0.20, 0.02]
    books = {t: book([(round(a - 0.02, 2), 50)], [(round(1 - a, 2), 4 if i == 2 else 40)]) for i, (t, a) in enumerate(zip(tk, asks))}
    sess = FakeSession([ev], books)
    db = B.BracketDB(str(tmp_path / "b.db"))
    lg = B.BracketLogger(db, session=sess, wall=clock, sleep=clock.tick)
    return dict(clock=clock, lg=lg, db=db, sess=sess, books=books, tk=tk, path=str(tmp_path / "b.db"))


def run_steps(w, n, dt=1.0):
    for _ in range(n):
        w["lg"].step()
        w["clock"].tick(dt)


def first_read(w):
    """Series, events, then the first book read (the bucket refills between them)."""
    for _ in range(60):
        if w["lg"].reads:
            return
        run_steps(w, 1)
    raise AssertionError("no read")


def test_an_episode_needs_two_profitable_reads_in_a_row(world):
    lg = world["lg"]
    first_read(world)
    assert len(lg.events) == 1 and lg.reads == 1 and lg.episodes == 0
    world["clock"].tick(25)
    run_steps(world, 1)
    assert lg.episodes == 1
    row = world["db"].conn.execute("SELECT side, n_legs, size_best, profit_best, margin_best, n_walk, legs FROM br_eps").fetchone()
    side, n_legs, size, profit, margin, n_walk, legs = row
    asks = [0.05, 0.30, 0.35, 0.20, 0.02]
    assert side == "yes" and n_legs == 5 and size == 4 and n_walk == 4
    assert margin == pytest.approx(1 - sum(a + 0.07 * a * (1 - a) for a in asks), abs=1e-6)
    assert profit == pytest.approx(4 - 4 * sum(asks) - sum(B.fee(a, 4) for a in asks), abs=1e-4)
    assert len(json.loads(legs)) == 5
    books_calls = [p for u, p in world["sess"].calls if u.endswith("/markets/orderbooks")]
    assert books_calls and all(isinstance(p["tickers"], list) for p in books_calls)


def test_a_losing_read_breaks_the_streak(world):
    lg = world["lg"]
    first_read(world)
    world["books"][world["tk"][1]] = book([(0.28, 50)], [(0.30, 40)])     # ask 0.70: no longer pays
    world["clock"].tick(25)
    run_steps(world, 1)
    assert lg.episodes == 0 and not lg.streak


def test_the_bucket_holds_book_reads_to_the_token_rate(world):
    lg = world["lg"]
    lg.events = {}
    lg.bucket = B.TokenBucket(2.0, 20.0, world["clock"])
    lg.bucket.tokens = 1e9
    run_steps(world, 2)                           # series + events
    lg.bucket.tokens = 0
    for e in lg.events.values():
        e.interval = 0.1
    before = lg.calls["books"]
    run_steps(world, 100, dt=0.25)                # 25s at 2 tokens/s = 50 tokens: at most ~5 book calls (10 each)
    assert lg.calls["books"] - before <= 6


def test_a_429_pauses_kalshi_calls(world):
    lg = world["lg"]

    class Limited(FakeSession):
        def get(self, url, params=None, timeout=None):
            self.calls.append(url)
            return Resp({}, status=429)
    lg.session = Limited([], {})
    run_steps(world, 1)
    assert lg.limited == 1 and not lg.bucket.can(1)
    n = len(lg.session.calls)
    run_steps(world, 30)
    assert len(lg.session.calls) == n


def test_report_runs(world):
    first_read(world)
    world["clock"].tick(25)
    run_steps(world, 2)
    world["db"].conn.commit()
    out = B.report(world["path"])
    assert "episodes" in out and "KXHIGHLAX" in out


def test_it_cannot_trade():
    src = Path(B.__file__).read_text()
    assert ".post(" not in src and "portfolio" not in src and "/orders" not in src and "/order/" not in src
    assert "executor" not in src and "KALSHI_" not in src.replace("KALSHI_API_BASE", "")
    assert "auth" not in src.lower().replace("author", "")
