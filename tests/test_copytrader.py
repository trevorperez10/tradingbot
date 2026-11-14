from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

import copytrader
from copytrader import CopySession, FollowConfig, backfill, copy_fair, load_leaders, rank
from database import TradeDB
from kalshi_client import KalshiEvent, KalshiOutcome
from paper_trader import SimClock, TraderConfig
from polymarket_client import PolyMatch, PolyTrade
from tests.test_live import FakeKalshi
from tests.test_trader_scoring import history
from trader_scoring import ScoreConfig

T0 = datetime(2026, 11, 7, 12, tzinfo=timezone.utc)
LEAD, OTHER = "0xlead", "0xother"


def poly_match(cid="0xc1", outcomes=("Natus Vincere", "FURIA"), start=T0 + timedelta(hours=1), closed=False,
               winner=None):
    return PolyMatch(event_id="e" + cid, condition_id=cid, slug=cid, title=" vs ".join(outcomes), game="cs2",
                     outcomes=outcomes, token_ids=("t0", "t1"), start_time=start, closed=closed, winner=winner,
                     volume=1e5, league="IEM")


def fill(wallet, outcome, price, at_s, side="BUY", cid="0xc1", size=200.0):
    ts = int((T0 + timedelta(seconds=at_s)).timestamp())
    return PolyTrade(f"{wallet}:{cid}:{outcome}:{side}:{at_s}", wallet, cid, f"t{outcome}", outcome, side, price,
                     size, ts, wallet)


class FakePoly:
    """Serves scripted fills once their timestamp has passed, newest first like the Data API."""

    def __init__(self, clock, matches, fills):
        self.clock, self.matches_, self.fills = clock, matches, fills
        self.trade_calls = 0
        self.since_args = []

    def upcoming(self, games, now, ahead_s, in_play_s, min_volume=0.0):
        return list(self.matches_)

    def trades_since(self, cids, since_ts):
        self.trade_calls += 1
        self.since_args.append(since_ts)
        now_ts = (T0 + timedelta(seconds=self.clock())).timestamp()
        out = [f for f in self.fills if f.condition_id in cids and since_ts <= f.ts <= now_ts]
        return sorted(out, key=lambda f: -f.ts)


class FakePolyUs:
    """Polymarket US side of the same match: long = Natus Vincere. Asks: NAVI 0.48, FURIA 1 - 0.40 = 0.60."""
    def __init__(self, start):
        from polymarket_us import side_ticker
        self.slug = "aec-cs2-navi-fur-2026-11-07"
        self.event = KalshiEvent("PMUS-cs2-navi-fur", "Natus Vincere vs. FURIA",
                                 (KalshiOutcome(side_ticker(self.slug, 0), "Natus Vincere"),
                                  KalshiOutcome(side_ticker(self.slug, 1), "FURIA")), start, game="cs2")
        self.results = {}

    def esports_events(self):
        return [self.event]

    def get_orderbook(self, ticker):
        from polymarket_us import parse_us_book
        return parse_us_book(ticker, {"marketData": {"bids": [{"px": {"value": "0.40"}, "qty": "900"}],
                                                     "offers": [{"px": {"value": "0.48"}, "qty": "900"}]}}, T0)

    def get_market(self, ticker):
        return {"result": self.results.get(ticker, "")}


def session(tmp_path, fills, leaders=None, matches=None, ttl=300.0, polyus=False):
    clock = SimClock()
    now = lambda: T0 + timedelta(seconds=clock())  # noqa: E731
    poly = FakePoly(clock, matches or [poly_match()], fills)
    kalshi = FakeKalshi(T0 + timedelta(hours=1))
    db = TradeDB(str(tmp_path / "copy.db"))
    cfg = FollowConfig(games=("cs2",), poll_s=15, signal_ttl_s=ttl,
                       trader=TraderConfig(sports=("esports",), poll_interval=1.5))
    s = CopySession(db, leaders or {LEAD: 0.10}, cfg, poly=poly, kalshi=kalshi, clock=clock, sleep=clock.sleep,
                    now=now, run_id="copy-test", polyus=FakePolyUs(T0 + timedelta(hours=1)) if polyus else None)
    return s, db, kalshi, poly


def test_copy_fair_scales_follower_cost_by_leader_edge():
    cfg = ScoreConfig()
    assert copy_fair(0.50, 0.10, cfg) == pytest.approx(1.10 * (0.51 + 0.07 * 0.51 * 0.49))
    assert copy_fair(0.97, 0.50, cfg) == 0.99


def test_leader_buy_is_copied_on_the_same_side_only(tmp_path):
    s, db, kalshi, poly = session(tmp_path, [fill("0xmm", 1, 0.50, 50, "SELL"), fill(LEAD, 0, 0.50, 100)])
    summary = s.run(900, settle=False)["kalshi"]
    trades = db.trades_df()
    assert summary.fills > 0 and set(trades["ticker"]) == {"KXCS2GAME-NAVIFUR-NAVI"}
    assert (trades["sharp_source"] == "copy").all() and (trades["edge"] >= 0.04).all()
    assert trades["total_cost"].sum() <= 50 + 1e-9
    sig = db.copy_signals_df().iloc[0]
    assert sig["status"] == "active" and sig["kalshi_ticker"] == "KXCS2GAME-NAVIFUR-NAVI"
    assert 0 <= sig["lag_s"] <= 15 and sig["outcome_name"] == "Natus Vincere"
    assert poly.trade_calls == pytest.approx(900 / 15, abs=2)


def test_polyus_leg_trades_the_same_signals_in_its_own_run(tmp_path):
    s, db, kalshi, _ = session(tmp_path, [fill(LEAD, 0, 0.50, 100)], polyus=True)
    out = s.run(900, settle=False)
    trades = db.trades_df()
    assert set(out) == {"kalshi", "polyus"} and out["polyus"].fills > 0 and out["kalshi"].fills > 0
    pm = trades[trades["run_id"] == "copy-test-pmus"]
    assert set(pm["ticker"]) == {"PMUS:aec-cs2-navi-fur-2026-11-07:0"}
    assert set(trades.loc[trades["run_id"] == "copy-test", "ticker"]) == {"KXCS2GAME-NAVIFUR-NAVI"}
    # Polymarket US fee theta 0.095 at 0.48: fee per contract 0.095 * 0.48 * 0.52
    row = pm.iloc[0]
    assert row["fee"] >= 0.095 * row["contracts"] * 0.48 * 0.52 - 1e-9
    sig = db.copy_signals_df().iloc[0]
    assert sig["kalshi_ticker"] == "KXCS2GAME-NAVIFUR-NAVI" and sig["polyus_ticker"].startswith("PMUS:")
    assert set(db.runs_df()["run_id"]) == {"copy-test", "copy-test-pmus"}


def test_settlement_router_settles_both_venues(tmp_path):
    s, db, kalshi, _ = session(tmp_path, [fill(LEAD, 0, 0.50, 100)], polyus=True)
    s.run(600, settle=False)
    pmus = s.venues["polyus"].client
    kalshi.results["KXCS2GAME-NAVIFUR-NAVI"] = "yes"
    pmus.results["PMUS:aec-cs2-navi-fur-2026-11-07:0"] = "yes"
    n, _ = copytrader.settle_live_trades(db, copytrader.SettlementRouter(kalshi, pmus))
    assert n == len(db.trades_df()) and db.open_trades() == []


def test_cheap_opposite_side_is_never_bought(tmp_path):
    # Leader backs FURIA (Kalshi ask 0.60 > fair ~0.58). NAVI is cheap but is the side the leader faded.
    s, db, *_ = session(tmp_path, [fill(LEAD, 1, 0.50, 100)])
    s.run(900, settle=False)
    assert db.trades_df().empty
    assert s.trader.summary.checks > 0 and s.trader.summary.skips


def test_signal_expires_after_ttl(tmp_path):
    s, db, *_ = session(tmp_path, [fill(LEAD, 0, 0.50, 100)], ttl=60)
    s.trader.config = replace(s.trader.config, max_exposure_per_ticker=1000)  # only the TTL stops it
    s.run(1800, settle=False)
    fills_ts = [datetime.fromisoformat(t) for t in db.trades_df()["fill_ts"]]
    assert len(fills_ts) > 1 and max(fills_ts) <= s.trader._wall0 + timedelta(seconds=100 + 15 + 60 + 2)


def test_opposing_leaders_cancel(tmp_path):
    s, db, *_ = session(tmp_path, [fill(LEAD, 0, 0.50, 100), fill(OTHER, 1, 0.50, 101)],
                        leaders={LEAD: 0.10, OTHER: 0.10})
    s.run(600, settle=False)
    assert db.trades_df().empty
    assert sorted(db.copy_signals_df()["status"]) == ["active", "conflict"]


def test_non_leaders_and_old_buys_are_ignored(tmp_path):
    s, db, *_ = session(tmp_path, [fill("0xrandom", 0, 0.50, 100), fill(LEAD, 0, 0.50, -30),
                                   fill(LEAD, 0, 0.98, 200)])
    s.run(600, settle=False)
    assert db.trades_df().empty and db.copy_signals_df().empty
    assert s.feed.stats.fills_seen == 3 and s.feed.stats.leader_buys == 0  # pre-session buy seen, not copied


def test_unlinked_match_is_logged_not_traded(tmp_path):
    other = poly_match("0xc2", outcomes=("Vitality", "MOUZ"))
    s, db, *_ = session(tmp_path, [fill(LEAD, 0, 0.50, 100, cid="0xc2")], matches=[other])
    s.run(300, settle=False)
    assert db.trades_df().empty and db.copy_signals_df().iloc[0]["status"] == "unlinked"


def test_copy_trades_settle_from_kalshi(tmp_path):
    s, db, kalshi, _ = session(tmp_path, [fill(LEAD, 0, 0.50, 100)])
    s.run(600, settle=False)
    kalshi.results["KXCS2GAME-NAVIFUR-NAVI"] = "no"
    n, pnl = copytrader.settle_live_trades(db, kalshi)
    assert n == len(db.trades_df()) > 0 and pnl == pytest.approx(-db.trades_df()["total_cost"].sum(), abs=0.01)


# --------------------------------------------------------------------------
# Backfill + rank
# --------------------------------------------------------------------------

class FakeHistoryClient:
    def __init__(self, ms, fills):
        self.ms, self.fills = ms, fills
        self.requests_made = 0
        self.fetched = []

    def matches(self, game, closed, since=None, until=None, min_volume=0.0):
        return [m for m in self.ms if m.game == game]

    def iter_trades(self, cids):
        self.fetched += cids
        return iter([f for f in self.fills if f.condition_id in cids])


def test_backfill_stores_resolved_matches_once(tmp_path):
    ms = [poly_match("0xa", closed=True, winner=0), poly_match("0xb", closed=True, winner=None)]
    client = FakeHistoryClient(ms, [fill(LEAD, 0, 0.5, 1, cid="0xa"), fill(OTHER, 1, 0.5, 2, cid="0xa")])
    with TradeDB(str(tmp_path / "h.db")) as db:
        stats = backfill(db, client, ["cs2"], 30, 0, T0, progress=lambda _: None)
        assert stats == {"matches": 2, "fetched": 1, "trades": 2}
        assert client.fetched == ["0xa"]                      # voided match skipped
        backfill(db, client, ["cs2"], 30, 0, T0, progress=lambda _: None)
        assert client.fetched == ["0xa"]                      # complete markets aren't refetched
        m = db.poly_matches_df().set_index("condition_id")
        assert m.loc["0xa", "trades_complete"] == 1 and m.loc["0xb", "trades_complete"] == 0


def test_rank_records_scores_and_feeds_follow(tmp_path):
    t, m = history()
    with TradeDB(str(tmp_path / "r.db")) as db:
        for r in m.itertuples():
            db.upsert_poly_match(poly_match(r.condition_id, start=datetime.fromtimestamp(r.start_ts, timezone.utc),
                                            closed=True, winner=r.winner), T0)
            db.mark_trades_complete(r.condition_id)
        db.insert_poly_trades([PolyTrade(f"k{i}", w, c, f"t{o}", o, side, p, sz, ts, "")
                               for i, (c, w, o, side, p, sz, ts) in enumerate(t.itertuples(index=False))])
        scores, text = rank(db, ["cs2"], ScoreConfig(min_matches=20), top=10, delays=[0, 60], now=T0)
        assert scores.set_index("wallet").loc["good", "qualified"]
        assert "**1 qualified**" in text and "Copy return by delay" in text
        assert load_leaders(db, 5, max_edge=1.0) == {"good": pytest.approx(scores.set_index("wallet").loc["good", "copy_edge"])}
        assert load_leaders(db, 5) == {"good": 0.10}                     # capped by default
        assert "Selection check (out of sample)" in text


def test_polls_page_back_only_to_the_newest_fill_seen(tmp_path):
    s, db, _, poly = session(tmp_path, [fill("0xmm", 0, 0.50, 100, "SELL"), fill("0xmm", 0, 0.50, 400, "SELL")])
    s.run(600, settle=False)
    t0 = int(T0.timestamp())
    assert poly.since_args[0] == t0 - 120                     # nothing seen yet: session start minus overlap
    assert poly.since_args[-1] == t0 + 400 - 120              # rolled forward with the newest fill
    assert s.feed.stats.fills_seen == 2                       # overlap re-reads are deduped


def test_feed_uses_server_clock_for_session_start(tmp_path):
    s, db, _, poly = session(tmp_path, [fill(LEAD, 0, 0.50, 100)])
    poly.server_offset_s = 3600.0       # local clock an hour slow, as seen live after a sleep
    s.run(300, settle=False)
    # since_ts is an hour later on the server clock, so the buy at T0+100 counts as pre-session
    assert s.feed.since_ts == int(T0.timestamp()) + 3600 and db.copy_signals_df().empty
