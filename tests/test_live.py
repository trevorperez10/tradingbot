import logging
from datetime import datetime, timedelta, timezone

import pytest

import odds_client
from database import TradeDB
from engine import BookLevel
from kalshi_client import KalshiEvent, KalshiOutcome, OrderBook
from live import LinkedKalshi, LiveConfig, LiveSession, in_window, select_targets, settle_live_trades
from matcher import EventResolver
from odds_client import BudgetedOddsClient, SharpMarket, SourceExhausted
from oddspapi_client import Fixture, OddsPapiClient
from paper_trader import SimClock, TraderConfig
from tests.test_odds_client import RecordingSession

T0 = datetime(2026, 11, 3, 12, tzinfo=timezone.utc)


def market(eid="e1", odds=(1.8, 2.05), sport="esports"):
    return SharpMarket(event_id=eid, sport=sport, outcomes=("A", "B"), decimal_odds=odds, book="pinnacle",
                       timestamp=T0)


class CountingSource:
    def __init__(self, result=None):
        self.calls = 0
        self.result = result if result is not None else [market()]

    def get_markets(self, sports=None):
        self.calls += 1
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def budgeted(source, clock, **kw):
    return BudgetedOddsClient(source, source_name="test", clock=clock, now=lambda: T0 + timedelta(seconds=clock()),
                              **kw)


# --------------------------------------------------------------------------
# BudgetedOddsClient: caching and throttling
# --------------------------------------------------------------------------

def test_serves_cache_between_fetches_and_refetches_after_interval():
    clock, src = SimClock(), CountingSource()
    feed = budgeted(src, clock, min_interval_s=450)
    assert feed.get_markets() == src.result and src.calls == 1
    for _ in range(299):               # 1.5s Kalshi loop for ~7.5 min
        clock.sleep(1.5)
        feed.get_markets()
    assert src.calls == 1
    clock.sleep(1.5)                   # t = 450
    feed.get_markets()
    assert src.calls == 2 and feed.fetches == 2


def test_one_hour_session_costs_eight_sharp_fetches():
    clock, src = SimClock(), CountingSource()
    feed = budgeted(src, clock, min_interval_s=450)
    while clock() < 3600:
        feed.get_markets(["esports"])
        clock.sleep(1.5)
    assert src.calls == 8              # t = 0, 450, ..., 3150


def test_fair_probabilities_are_devigged_once_per_fetch(monkeypatch):
    calls = []
    real = odds_client.engine.devig_multiplicative
    monkeypatch.setattr(odds_client.engine, "devig_multiplicative", lambda o: calls.append(o) or real(o))
    clock = SimClock()
    feed = budgeted(CountingSource([market("e1"), market("e2", (1.5, 2.6))]), clock)
    feed.get_markets()
    for _ in range(100):
        assert feed.fair_probs("e1") == pytest.approx(real((1.8, 2.05)))
    assert len(calls) == 2             # once per market, at fetch time
    assert feed.fair_probs("missing") is None


def test_quota_guardrail_halts_and_logs(caplog):
    clock, src = SimClock(), CountingSource()
    quota = iter([12, 10, 9])
    feed = budgeted(src, clock, min_interval_s=450, quota_remaining=lambda: next(quota), min_quota=10)
    with caplog.at_level(logging.WARNING, logger="odds_client"):
        feed.get_markets()             # 12 left -> fetch
        clock.sleep(450); feed.get_markets()   # 10 left -> still fetch (not below 10)
        clock.sleep(450); feed.get_markets()   # 9 left -> halt, no fetch
    assert src.calls == 2
    assert feed.halted and "quota remaining 9 < 10" in feed.halt_reason
    assert "feed halted: quota remaining 9 < 10" in caplog.text
    clock.sleep(5000)
    assert feed.get_markets() == [] and src.calls == 2   # halted for good, stale cache withheld
    st = feed.status()
    assert st.halted and st.next_fetch_in_s is None and st.quota_remaining == 9


def test_quota_check_failure_skips_fetch_and_retries_next_interval():
    clock, src = SimClock(), CountingSource()
    answers = iter([RuntimeError("timeout"), 200])

    def quota():
        a = next(answers)
        if isinstance(a, Exception):
            raise a
        return a

    feed = budgeted(src, clock, min_interval_s=450, quota_remaining=quota)
    assert feed.get_markets() == [] and src.calls == 0 and feed.errors == 1 and not feed.halted
    clock.sleep(450)
    assert feed.get_markets() and src.calls == 1 and feed.last_error is None


def test_source_exhausted_halts():
    clock = SimClock()
    feed = budgeted(CountingSource(SourceExhausted("monthly allowance used")), clock)
    feed.get_markets()
    assert feed.halted and feed.halt_reason == "monthly allowance used"


def test_oddspapi_quota_exhausted_is_a_source_exhausted():
    from oddspapi_client import QuotaExhausted
    assert issubclass(QuotaExhausted, SourceExhausted)


def test_source_error_keeps_cache_until_stale():
    clock, src = SimClock(), CountingSource()
    feed = budgeted(src, clock, min_interval_s=450, max_staleness_s=900)
    feed.get_markets()
    src.result = RuntimeError("502")
    clock.sleep(450)
    assert feed.get_markets() == [market()] and feed.errors == 1   # cached, still fresh (450s old)
    clock.sleep(451)
    assert feed.get_markets() == []                                 # 901s old: withheld


def test_session_fetch_cap():
    clock, src = SimClock(), CountingSource()
    feed = budgeted(src, clock, min_interval_s=1, max_fetches=3)
    for _ in range(10):
        feed.get_markets()
        clock.sleep(1)
    assert src.calls == 3 and feed.halted and "3 sharp fetches" in feed.halt_reason


def test_before_fetch_runs_first_and_errors_are_contained():
    clock, order = SimClock(), []
    src = CountingSource()
    src.get_markets = lambda sports=None: order.append("fetch") or [market()]
    feed = budgeted(src, clock, before_fetch=lambda: order.append("retarget"))
    feed.get_markets()
    assert order == ["retarget", "fetch"]

    def boom():
        raise ValueError("kalshi down")
    feed2 = budgeted(CountingSource(), clock, before_fetch=boom)
    assert feed2.get_markets() == [] and feed2.errors == 1 and "kalshi down" in feed2.last_error


def test_sport_filter_and_status_row():
    clock = SimClock()
    feed = budgeted(CountingSource([market("e1"), market("t1", sport="tennis")]), clock, min_interval_s=450)
    assert [m.event_id for m in feed.get_markets(["esports"])] == ["e1"]
    clock.sleep(100)
    row = feed.status().as_row()
    assert row["fetches"] == 1 and row["halted"] == 0 and row["cached_markets"] == 2
    assert row["cache_age_s"] == 100 and row["next_fetch_in_s"] == 350
    assert row["last_fetch_at"] == T0.isoformat()


# --------------------------------------------------------------------------
# Match-window targeting
# --------------------------------------------------------------------------

def fx(fid, a, b, start, tid=101):
    return Fixture(fid, "cs2", tid, f"T{tid}", a, b, start)


def kev(ticker, a, b, start):
    return KalshiEvent(f"KXCS2GAME-{ticker}", f"{a} vs. {b}",
                       (KalshiOutcome(f"KXCS2GAME-{ticker}-A", a), KalshiOutcome(f"KXCS2GAME-{ticker}-B", b)),
                       start, series_ticker="KXCS2GAME")


@pytest.mark.parametrize("offset_h, inside", [(1, True), (2, True), (2.5, False), (-1, True), (-4, False)])
def test_in_window(offset_h, inside):
    assert in_window(T0 + timedelta(hours=offset_h), T0, 2 * 3600, 3 * 3600) is inside
    assert in_window(None, T0, 2 * 3600, 3 * 3600) is False


def test_select_targets_only_links_in_window_matches():
    fixtures = {
        "soon": fx("soon", "Natus Vincere", "FURIA", T0 + timedelta(hours=1)),
        "later": fx("later", "G2", "Vitality", T0 + timedelta(hours=5), tid=102),
        "live": fx("live", "B8", "Legacy", T0 - timedelta(minutes=30), tid=103),
        "nokalshi": fx("nokalshi", "Team X", "Team Y", T0 + timedelta(minutes=30), tid=104),
    }
    kalshi = [kev("NAVIFUR", "Natus Vincere", "FURIA", T0 + timedelta(hours=1)),
              kev("G2VIT", "G2", "Vitality", T0 + timedelta(hours=5)),
              kev("B8LGC", "Legacy", "B8", T0)]
    events, res, targets = select_targets(fixtures, kalshi, EventResolver(), T0, 2 * 3600, 3 * 3600)
    assert {e.event_id for e in events} == {"oddspapi:soon", "oddspapi:live", "oddspapi:nokalshi"}
    assert targets == {"soon", "live"}
    linked = LinkedKalshi(rest=None)
    linked.update(res)
    assert {m.event_id for m in linked.list_markets()} == {"oddspapi:soon", "oddspapi:live"}


def test_oddspapi_targeting_limits_odds_calls():
    from tests.test_oddspapi_client import CS2_FIXTURES, CS2_ODDS_A, make_client
    client, session, *_ = make_client([CS2_FIXTURES])
    client.target_fixture_ids = set()
    assert client.get_markets() == [] and len(session.calls) == 1        # fixtures only, no odds call
    client, session, *_ = make_client([CS2_FIXTURES, CS2_ODDS_A], odds_refresh_s=0)
    client.target_fixture_ids = {"f1"}
    markets = client.get_markets()
    assert [m.event_id for m in markets] == ["oddspapi:f1"]
    assert session.calls[1][1]["tournamentIds"] == "101"                  # one odds call, one tournament


# --------------------------------------------------------------------------
# Live session end to end (fake Kalshi, real OddsPapiClient on a recorded session)
# --------------------------------------------------------------------------

def account(remaining):
    return {"current_subscription_id": "s", "subscriptions": [
        {"subscription_id": "s", "is_active": True, "plan": "free", "request_limit": 250,
         "request_count": 250 - remaining, "bookmakers": {"pinnacle": {"has_live_odds": False}}}]}


def fixtures_payload(start):
    return [{"fixtureId": "f1", "tournamentId": 101, "tournamentName": "IEM China", "hasOdds": True,
             "startTime": start.isoformat().replace("+00:00", "Z"),
             "participant1Name": "Natus Vincere", "participant2Name": "Furia"},
            {"fixtureId": "f9", "tournamentId": 109, "tournamentName": "Far Future Cup", "hasOdds": True,
             "startTime": (start + timedelta(days=2)).isoformat().replace("+00:00", "Z"),
             "participant1Name": "G2", "participant2Name": "Vitality"}]


def odds_payload(p1=1.70, p2=2.30):
    from tests.test_oddspapi_client import odds_row
    return [odds_row("f1", 171, p1, p2)]


class FakeKalshi:
    """Esports events + order books + market results, all free calls on real Kalshi."""
    def __init__(self, start):
        self.event_calls = 0
        self.books = 0
        self.event = KalshiEvent("KXCS2GAME-NAVIFUR", "Natus Vincere vs. FURIA",
                                 (KalshiOutcome("KXCS2GAME-NAVIFUR-FURIA", "FURIA"),
                                  KalshiOutcome("KXCS2GAME-NAVIFUR-NAVI", "Natus Vincere")),
                                 start, series_ticker="KXCS2GAME")
        self.results = {}

    def esports_events(self):
        self.event_calls += 1
        return [self.event]

    def get_orderbook(self, ticker):
        self.books += 1
        # NAVI fair ~0.57 vs a 0.45 ask: tradable edge. FURIA (fair ~0.43) at 0.60: no trade.
        price = 0.45 if ticker.endswith("NAVI") else 0.60
        return OrderBook(ticker=ticker, yes_asks=(BookLevel(price, 500),), yes_bids=(), timestamp=T0)

    def get_market(self, ticker):
        return {"result": self.results.get(ticker, "")}


def live_session(tmp_path, payloads, cfg=None, start_in=timedelta(hours=1)):
    clock = SimClock()
    now = lambda: T0 + timedelta(seconds=clock())  # noqa: E731
    session = RecordingSession(payloads)
    oddspapi = OddsPapiClient("KEY", games=("cs2",), session=session, clock=clock, sleep=clock.sleep, now=now)
    kalshi = FakeKalshi(T0 + start_in)
    db = TradeDB(str(tmp_path / "live.db"))
    cfg = cfg or LiveConfig(trader=TraderConfig(sports=("esports",), poll_interval=1.5))
    live = LiveSession(db, cfg, oddspapi=oddspapi, kalshi=kalshi, clock=clock, sleep=clock.sleep, now=now,
                       run_id="live-test")
    return live, session, kalshi, db, clock


def test_live_hour_spends_one_request_per_sharp_check(tmp_path):
    start = T0 + timedelta(hours=1)
    payloads = [account(240), fixtures_payload(start), odds_payload()]
    payloads += [x for _ in range(7) for x in (account(238), odds_payload())]
    live, session, kalshi, db, clock = live_session(tmp_path, payloads)
    summary = live.run(3600, settle=False)

    paths = [c[0].rsplit("/", 1)[-1] for c in session.calls]
    assert paths.count("account") == 8 and paths.count("fixtures") == 1 and paths.count("odds-by-tournaments") == 8
    assert live.oddspapi.requests_made == 9          # account() is unmetered
    assert all(c[1].get("tournamentIds") == "101" for c in session.calls if c[0].endswith("odds-by-tournaments"))
    assert kalshi.event_calls == 4                    # >=600s apart, only at sharp checks: t=0/900/1800/2700
    assert kalshi.books > 1000                        # fast loop: ~2400 ticks, plus post-latency re-reads

    trades = db.trades_df()
    assert summary.fills > 0 and set(trades["ticker"]) == {"KXCS2GAME-NAVIFUR-NAVI"}
    assert trades["total_cost"].sum() <= 50.0 + 1e-9  # per-ticker exposure cap across the hour
    assert (trades["edge"] >= 0.04).all()
    fs = db.feed_status_df().iloc[0]
    assert fs["fetches"] == 8 and fs["quota_remaining"] == 238 and fs["linked_markets"] == 2 and not fs["halted"]
    assert len(db.scans_df()) == 8 and (db.scans_df()["matched"] == 1).all()
    assert db.runs_df().iloc[0]["simulated"] == 0
    db.close()


def test_live_quota_guardrail_stops_trading(tmp_path):
    start = T0 + timedelta(hours=1)
    payloads = [account(12), fixtures_payload(start), odds_payload(), account(11), odds_payload(), account(9)]
    live, session, kalshi, db, clock = live_session(tmp_path, payloads)
    live.run(3600, settle=False)
    fs = db.feed_status_df().iloc[0]
    assert fs["halted"] and "quota remaining 9 < 10" in fs["halt_reason"]
    assert [c[0].rsplit("/", 1)[-1] for c in session.calls].count("odds-by-tournaments") == 2
    # last good fetch at t=450, stale after 900s more: no fills after t=1350
    last_fill = db.trades_df()["fill_ts"].max()
    assert datetime.fromisoformat(last_fill) <= live.trader._wall0 + timedelta(seconds=1350 + 2)
    db.close()


def test_live_session_request_cap(tmp_path):
    start = T0 + timedelta(hours=1)
    payloads = [account(200), fixtures_payload(start), odds_payload()] + [account(200), odds_payload()] * 7
    cfg = LiveConfig(max_sharp_requests=4, trader=TraderConfig(sports=("esports",), poll_interval=1.5))
    live, session, kalshi, db, clock = live_session(tmp_path, payloads, cfg)
    live.run(3600, settle=False)
    assert live.oddspapi.requests_made == 4
    assert live.feed.halted and "local cap" in live.feed.halt_reason
    db.close()


def test_out_of_window_match_is_not_priced(tmp_path):
    start = T0 + timedelta(hours=6)
    payloads = [account(200), fixtures_payload(start)] + [account(200)] * 7
    live, session, kalshi, db, clock = live_session(tmp_path, payloads, start_in=timedelta(hours=6))
    live.run(3600, settle=False)
    assert all(not c[0].endswith("odds-by-tournaments") for c in session.calls)
    assert live.oddspapi.requests_made == 1 and db.trades_df().empty
    db.close()


def test_settle_live_trades_from_market_results(tmp_path):
    start = T0 + timedelta(hours=1)
    payloads = [account(240), fixtures_payload(start), odds_payload()] + [account(240), odds_payload()] * 7
    live, session, kalshi, db, clock = live_session(tmp_path, payloads)
    live.run(900, settle=False)
    n_open = len(db.open_trades())
    assert n_open > 0
    assert settle_live_trades(db, kalshi) == (0, 0.0)            # no results yet: all stay open
    kalshi.results["KXCS2GAME-NAVIFUR-NAVI"] = "yes"
    n, pnl = settle_live_trades(db, kalshi)
    trades = db.trades_df()
    assert n == n_open and (trades["won"] == 1).all()
    assert pnl == pytest.approx((trades["contracts"] - trades["total_cost"]).sum(), abs=0.01)
    db.close()


def test_settle_live_trades_pays_voided_markets_at_the_settlement_value(tmp_path):
    start = T0 + timedelta(hours=1)
    payloads = [account(240), fixtures_payload(start), odds_payload()] + [account(240), odds_payload()] * 7
    live, session, kalshi, db, clock = live_session(tmp_path, payloads)
    live.run(900, settle=False)
    kalshi.get_market = lambda tk: {"result": "scalar", "settlement_value_dollars": "0.3200"}
    n, pnl = settle_live_trades(db, kalshi)
    trades = db.trades_df()
    assert n == len(trades) > 0 and trades["won"].isna().all() and (trades["status"] == "settled").all()
    assert pnl == pytest.approx((0.32 * trades["contracts"] - trades["total_cost"]).sum(), abs=0.01)
    db.close()
