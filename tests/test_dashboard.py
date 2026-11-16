from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

import coverage
import paper_trader
from database import TradeDB
from kalshi_client import KalshiEvent, KalshiOutcome
from matcher import EventResolver, SharpEvent
from odds_client import SharpMarket

T0 = datetime(2026, 11, 4, 9, tzinfo=timezone.utc)


def kevent(ticker, a, b, game_series="KXCS2GAME"):
    return KalshiEvent(f"{game_series}-{ticker}", f"{a} vs. {b}",
                       (KalshiOutcome(f"{game_series}-{ticker}-A", a), KalshiOutcome(f"{game_series}-{ticker}-B", b)),
                       T0, series_ticker=game_series)


def sharp(eid, a, b, league="IEM China"):
    return SharpMarket(event_id=eid, sport="esports", league=league, sport_key="esport-counter-strike",
                       outcomes=(a, b), decimal_odds=(1.8, 2.05), book="pinnacle", timestamp=T0, start_time=T0)


KALSHI = [kevent("NAVIFUR", "Natus Vincere", "FURIA"), kevent("B8LGC", "B8", "Legacy"),
          kevent("TIER3", "Kuusamo.gg", "Baks eSports"), kevent("T1GEN", "T1", "Gen.G", "KXLOLGAME")]
SHARP = [sharp("s1", "Natus Vincere", "Furia"), sharp("s2", "Legacy", "B8"),
         sharp("s3", "Kuusamo Academy", "Baks eSports"), sharp("s4", "Unknown Five", "Nobody")]


# --------------------------------------------------------------------------
# coverage.py
# --------------------------------------------------------------------------

def test_scan_rows_cover_both_sides_with_reasons():
    sharp_events = [SharpEvent.from_market(m) for m in SHARP]
    res = EventResolver().resolve(sharp_events, KALSHI)
    rows = {(r["side"], r["event_key"]): r for r in coverage.scan_rows(KALSHI, sharp_events, res)}
    assert rows[("kalshi", "KXCS2GAME-NAVIFUR")]["status"] == "matched"
    assert rows[("kalshi", "KXCS2GAME-NAVIFUR")]["counterpart"] == "s1"
    assert rows[("kalshi", "KXCS2GAME-B8LGC")]["score"] == 100.0
    # Academy roster on the sharp side scores 0, so the Kalshi event stays unlinked and carries
    # the reason of whichever sharp event came closest.
    tier3 = rows[("kalshi", "KXCS2GAME-TIER3")]
    assert tier3["status"] == "unmatched" and tier3["reason"] == "below_threshold"
    assert rows[("sharp", "s3")]["status"] == "unmatched"
    assert rows[("kalshi", "KXLOLGAME-T1GEN")]["reason"] in ("no_sharp_line", "below_threshold")
    assert rows[("kalshi", "KXLOLGAME-T1GEN")]["game"] == "lol"
    assert rows[("sharp", "s4")]["reason"] == "below_threshold"
    assert rows[("sharp", "s2")]["counterpart"] == "KXCS2GAME-B8LGC"


def test_run_scan_records_summary(tmp_path):
    with TradeDB(str(tmp_path / "s.db")) as db:
        scan_id = coverage.run_scan(db, KALSHI, SHARP, "test")
        scan = db.scans_df().iloc[0]
        rows = db.match_results_df(scan_id)
    assert (scan["kalshi_events"], scan["sharp_events"], scan["matched"], scan["threshold"]) == (4, 4, 2, 85.0)
    assert len(rows) == 8 and set(rows["side"]) == {"kalshi", "sharp"}


class FakeKalshi:
    def esports_events(self):
        return KALSHI


class FakeOdds:
    def __init__(self):
        self.sports = None

    def get_markets(self, sports=None):
        self.sports = sports
        return SHARP


def test_live_scan_uses_injected_clients(tmp_path):
    odds = FakeOdds()
    with TradeDB(str(tmp_path / "s.db")) as db:
        coverage.live_scan(db, ["cs2"], odds=odds, kalshi=FakeKalshi())
        assert len(db.scans_df()) == 1
    assert odds.sports == ["esports"]


# --------------------------------------------------------------------------
# dashboard.py (Streamlit AppTest: runs the script headless)
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def populated_db(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("dash") / "dash.db")
    paper_trader.main(["--seconds", "120", "--seeds", "2", "--db", path])
    with TradeDB(path) as db:
        coverage.run_scan(db, KALSHI, SHARP, "test")
    return path


def app(monkeypatch, path):
    monkeypatch.chdir(Path(path).parent)       # the dashboard globs *.db in the working dir; keep the repo's out
    monkeypatch.setenv("DASHBOARD_DB", path)
    monkeypatch.delenv("ODDSPAPI_API_KEY", raising=False)
    return AppTest.from_file(str(Path(__file__).parent.parent / "dashboard.py"), default_timeout=60).run()


def test_dashboard_renders_all_views(monkeypatch, populated_db):
    at = app(monkeypatch, populated_db)
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Lag test", "Tennis", "Kalshi vs books", "Performance", "Trades", "Live feed",
                                          "Coverage & matcher"]
    labels = {m.label for m in at.metric}
    assert {"Trades", "Realized P&L", "ROI", "Win rate", "Avg latency", "Mean return", "t-stat"} <= labels
    assert {"Kalshi events scanned", "Linked to a sharp line"} <= labels
    linked = next(m for m in at.metric if m.label == "Linked to a sharp line")
    assert linked.value == "2"
    assert len(at.dataframe) >= 3  # trades + reasons + Kalshi/sharp tables


def test_dashboard_empty_database(monkeypatch, tmp_path):
    at = app(monkeypatch, str(tmp_path / "empty.db"))
    assert not at.exception
    infos = " ".join(i.value for i in at.info)
    assert "No paper trades yet" in infos and "No matcher scans" in infos


def test_dashboard_latest_run_filter(monkeypatch, populated_db):
    at = app(monkeypatch, populated_db)
    at.sidebar.radio[0].set_value("Latest").run()
    assert not at.exception
    assert "1 run(s)" in at.caption[0].value


def test_dashboard_runs_simulation(monkeypatch, tmp_path):
    path = str(tmp_path / "sim.db")
    at = app(monkeypatch, path)
    at.sidebar.number_input[0].set_value(60)       # seconds
    at.sidebar.button[0].click().run()             # form submit: "Run"
    assert not at.exception
    with TradeDB(path) as db:
        assert len(db.runs_df()) == 1
    assert "1 run(s)" in " ".join(c.value for c in at.sidebar.caption)


def test_dashboard_live_feed_tab(monkeypatch, tmp_path):
    path = str(tmp_path / "feed.db")
    with TradeDB(path) as db:
        coverage.run_scan(db, KALSHI, SHARP, "oddspapi:pinnacle")
        db.upsert_feed_status({"source": "oddspapi:pinnacle", "updated_ts": "2026-11-03T12:00:00+00:00",
                               "run_id": "live-x", "halted": 1, "halt_reason": "quota remaining 9 < 10",
                               "fetches": 7, "errors": 0, "last_fetch_at": "2026-11-03T11:52:00+00:00",
                               "cache_age_s": 480.0, "next_fetch_in_s": None, "quota_remaining": 9,
                               "cached_markets": 3, "linked_markets": 4, "target_fixtures": 2})
    at = app(monkeypatch, path)
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["OddsPapi quota left"] == "9" and metrics["Next sharp check"] == "halted"
    assert metrics["Linked Kalshi markets"] == "4"
    assert any("quota remaining 9 < 10" in e.value for e in at.error)


def test_dashboard_feed_tab_empty(monkeypatch, tmp_path):
    at = app(monkeypatch, str(tmp_path / "nofeed.db"))
    assert any("No live session has reported yet" in i.value for i in at.info)


def quote(ticker, side, ask, fair, edge, source="pinnacle", lines="pinnacle 1.700", run="sweep-a", hours=3, title="A vs B"):
    start = datetime.now(timezone.utc) + timedelta(hours=hours)
    return {"ticker": ticker, "run_id": run, "updated_ts": datetime.now(timezone.utc).isoformat(), "match_title": title,
            "side": side, "start_ts": start.isoformat(), "sharp_source": source, "sharp_book": source,
            "book_lines": lines, "fair_prob": fair, "kalshi_bid": ask - 0.02 if ask else None, "kalshi_ask": ask,
            "ask_depth_dollars": 500.0, "edge": edge, "min_edge": 0.04}


def test_compare_tab_puts_kalshi_and_books_side_by_side(monkeypatch, tmp_path):
    path = str(tmp_path / "quotes.db")
    with TradeDB(path) as db:
        db.upsert_quote(quote("K-A", "A", 0.50, 0.57, 0.10))
        db.upsert_quote(quote("K-B", "B", 0.52, 0.43, -0.20))
        db.upsert_quote(quote("K-C", "C", 0.60, None, None, source=None, lines=None, title="C vs D"))
        db.upsert_quote(quote("K-OLD", "Old", 0.50, 0.90, 0.70, hours=-1, title="Started"))
    at = app(monkeypatch, path)
    assert not at.exception
    metrics = {m.label: m.value for m in at.metric}
    assert metrics["Upcoming matches"] == "2"             # the started match is hidden
    assert metrics["Sides with both prices"] == "2"
    assert metrics["Best edge after fees"] == "+10.0%" and metrics["Clearing the threshold"] == "1"
    table = next(d.value for d in at.dataframe if "verdict" in d.value.columns)
    verdicts = dict(zip(table["side"], table["verdict"]))
    assert verdicts == {"A": "Clears threshold", "B": "No edge", "C": "No book line"}
    assert table.set_index("side").loc["A", "gap"] == pytest.approx(0.07)


def test_compare_tab_empty(monkeypatch, tmp_path):
    at = app(monkeypatch, str(tmp_path / "noquotes.db"))
    assert not at.exception and any("No prices yet" in i.value for i in at.info)


# --------------------------------------------------------------------------
# Lag test tab (lagtrader.py)
# --------------------------------------------------------------------------

def lag_db(path, run="lag-1"):
    """60s of quotes on one match: side A dips into the 1-4% band for ~6s and gets a paper fill."""
    import time as _time
    from database import PaperTrade
    t0 = _time.time() - 60
    rows = []
    for k in range(40):
        ts = t0 + 1.5 * k
        ask_a = 0.48 if 10 <= k <= 13 else 0.52
        for ticker, side, fair, ask in (("KXCS2GAME-X-NAVI", "Natus Vincere", 0.51, ask_a),
                                        ("KXCS2GAME-X-FUR", "FURIA", 0.49, 0.50)):
            fee = 0.07 * ask * (1 - ask)
            rows.append(dict(run_id=run, ts=ts, ticker=ticker, event_id="poly:0xc1", outcome_index=0 if side != "FURIA" else 1,
                             in_play=1, fair_prob=fair, poly_spread=0.01, poly_age_s=0.5, kalshi_ask=ask, ask_size=40,
                             kalshi_bid=ask - 0.02, edge=fair / (ask + fee) - 1, match_title="Natus Vincere vs FURIA",
                             side=side))
    fill_at = datetime.fromtimestamp(t0 + 15 + 0.7, timezone.utc)
    with TradeDB(path) as db:
        db.insert_lag_quotes(rows)
        db.insert(PaperTrade(run_id=run, signal_ts=fill_at, fill_ts=fill_at, latency_s=0.7, ticker="KXCS2GAME-X-NAVI",
                             event_id="poly:0xc1", outcome_index=0, outcome_name="Natus Vincere", sport="esports",
                             sharp_book="polymarket_mid", sharp_source="polymarket", sharp_odds=1 / 0.51, fair_prob=0.51,
                             signal_ask=0.48, fill_price=0.48, depth_contracts=40, depth_dollars=19.2, contracts=5,
                             stake=2.40, fee=0.09, total_cost=2.49, edge=0.024, size_reason="kelly"))


def test_lag_tab_shows_board_opportunities_and_fills(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    at = app(monkeypatch, path)
    assert not at.exception
    assert at.tabs[0].label == "Lag test"
    m = {x.label: x.value for x in at.metric}
    assert m["Markets on the board"] == "2" and m["Quotes logged"] == "80"
    assert m["Would-buy stretches"] == "1" and m["Paper fills (since rules)"] == "1"
    assert any("is running" in s.value for s in at.success)
    board = next(d.value for d in at.dataframe if "gap" in d.value.columns)
    assert set(board["status"]) == {"No edge"}             # the dip is over by the last quote
    ep = next(d.value for d in at.dataframe if "filled" in d.value.columns)
    assert len(ep) == 1 and bool(ep["filled"].iloc[0]) and ep["side"].iloc[0] == "Natus Vincere"
    assert ep["result"].iloc[0] == "Open" and ep["game"].iloc[0] == "CS2"
    assert set(board["game"]) == {"CS2"}
    assert any("**Trading now:** CS2 (1 match)" in md.value for md in at.markdown)


def test_lag_tab_shows_real_money_orders(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    import time as _time
    with TradeDB(path) as db:
        db.insert_live_order(dict(live_id="l1", run_id="lag-1", created_ts=_time.time() - 30, ticker="KXCS2GAME-X-NAVI",
                                  event_id="poly:0xc1", price=0.48, count=5, status="accepted", fill_count=5,
                                  avg_fill_price=0.48, fee=0.09, cost=2.49, result="no", pnl=-2.49,
                                  settled_ts=_time.time()))
        db.insert_live_order(dict(live_id="l2", run_id="lag-1", created_ts=_time.time() - 10, ticker="KXCS2GAME-X-FUR",
                                  event_id="poly:0xc1", price=0.50, count=2, status="stopped", error="daily loss $2.49"))
    at = app(monkeypatch, path)
    assert not at.exception
    assert any(s.value == "Real money (tiny live stage)" for s in at.subheader)
    m = {x.label: x.value for x in at.metric}
    assert m["Orders sent"] == "1" and m["Filled"] == "100%" and m["Settled P&L"].startswith("-")

def test_lag_tab_pnl_monitor_marks_open_fills(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    at = app(monkeypatch, path)
    m = {x.label: x.value for x in at.metric}
    assert m["Settled P&L"] == "–" and m["Open positions"] == "1"
    assert m["Open, valued at Polymarket"] == "+$0.06"          # 5 × 0.51 − 2.49
    assert m["Expected at fill"] == "+$0.06"                     # 2.4% × $2.49
    bid = 0.52 - 0.02                                            # NAVI's last quote: ask 0.52, bid 0.50
    pos = next(d.value for d in at.dataframe if "exit_now" in d.value.columns)
    assert pos["exit_now"].iloc[0] == pytest.approx(5 * (bid - 0.07 * bid * (1 - bid)) - 2.49)
    assert pos["fill_price"].iloc[0] == 0.48 and pos["fair_prob"].iloc[0] == 0.51      # Kalshi / Polymarket at purchase
    assert pos["ev_now"].iloc[0] == pytest.approx(5 * 0.51 - 2.49) and pd.isna(pos["settled_pnl"].iloc[0])
    games = next(d.value for d in at.dataframe if "live_matches" in d.value.columns)
    assert list(games["game"]) == ["CS2"] and games["fills"].iloc[0] == 1


def test_lag_tab_pnl_uses_real_pnl_once_settled(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    with TradeDB(path) as db:
        db.settle(db.trades_df().trade_id.iloc[0], True, datetime.now(timezone.utc))
    at = app(monkeypatch, path)
    m = {x.label: x.value for x in at.metric}
    assert m["Settled P&L"] == "+$2.51" and m["Open positions"] == "0"


def test_lag_tab_game_filter(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    at = app(monkeypatch, path)
    games = next(ms for ms in at.multiselect if ms.label == "Games")
    games.set_value([]).run()
    assert not at.exception and any("No quotes for the selected games" in i.value for i in at.info)


def test_lag_tab_band_inputs_change_what_counts(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    at = app(monkeypatch, path)
    lag_inputs = [n for n in at.number_input if n.label == "Min edge"]
    lag_inputs[0].set_value(5.0).run()                     # 5% min: the 2.5% dip no longer qualifies
    assert not at.exception
    assert {x.label: x.value for x in at.metric}["Would-buy stretches"] == "0"


def test_lag_tab_explains_how_to_start_when_no_session_exists(monkeypatch, tmp_path):
    at = app(monkeypatch, str(tmp_path / "plain.db"))
    assert not at.exception and at.tabs[0].label == "Lag test"
    assert any("No lag-test sessions found" in i.value for i in at.info)


def test_lag_tab_finds_lag_trades_db_when_another_db_is_selected(monkeypatch, tmp_path):
    lag_db(str(tmp_path / "lag_trades.db"))
    at = app(monkeypatch, str(tmp_path / "paper_trades.db"))
    assert not at.exception
    assert any("Reading `lag_trades.db`" in c.value for c in at.caption)
    m = {x.label: x.value for x in at.metric}
    assert m["Would-buy stretches"] == "1" and m["Paper fills (since rules)"] == "1"


def test_lag_tab_counts_only_what_the_bot_could_trade(monkeypatch, tmp_path):
    import time as _time
    path = str(tmp_path / "lag.db")
    lag_db(path)
    now = _time.time()
    extra = [dict(run_id="lag-1", ts=now - 5 + k, ticker="KXDOTA2GAME-Y-TS", event_id="poly:pre", outcome_index=0,
                  in_play=0, fair_prob=0.51, poly_spread=0.01, kalshi_ask=0.48, ask_size=50, kalshi_bid=0.46, edge=0.025,
                  match_title="Team Spirit vs Tundra", side="Team Spirit") for k in range(3)]
    extra += [dict(r, ticker="KXDOTA2GAME-Z-OG", event_id="poly:wide", in_play=1, poly_spread=0.10, side="OG")
              for r in extra]
    with TradeDB(path) as db:
        db.insert_lag_quotes(extra)
    at = app(monkeypatch, path)
    assert not at.exception
    assert {x.label: x.value for x in at.metric}["Would-buy stretches"] == "1"     # only the in-play, tight-book dip
    board = next(d.value for d in at.dataframe if "gap" in d.value.columns).set_index("side")
    assert board.loc["Team Spirit", "status"] == "Pre-match (logged only)"
    assert board.loc["OG", "status"] == "Polymarket too wide"


def test_lag_tab_marks_underdogs_as_skipped(monkeypatch, tmp_path):
    import time as _time
    path = str(tmp_path / "lag.db")
    lag_db(path)
    now = _time.time()
    dog = [dict(run_id="lag-1", ts=now - 5 + k, ticker="KXCS2GAME-Z-DOG", event_id="poly:dog", outcome_index=0, in_play=1,
                fair_prob=0.20, poly_spread=0.01, kalshi_ask=0.18, ask_size=50, kalshi_bid=0.16, edge=0.02,
                match_title="Dog vs Top", side="Dog") for k in range(3)]  # inside the 1-4% band, but an underdog
    with TradeDB(path) as db:
        db.insert_lag_quotes(dog)
    at = app(monkeypatch, path)
    assert not at.exception
    board = next(d.value for d in at.dataframe if "gap" in d.value.columns).set_index("side")
    assert board.loc["Dog", "status"] == "Underdog (skipped)"
    assert {x.label: x.value for x in at.metric}["Would-buy stretches"] == "1"   # only the original favourite dip


def test_lag_tab_reads_the_db_with_the_newest_quotes(monkeypatch, tmp_path):
    lag_db(str(tmp_path / "lag_trades.db"), run="old-local")
    with TradeDB(str(tmp_path / "lag_trades.db")) as db:      # push the local session an hour back
        db.conn.execute("UPDATE lag_quotes SET ts = ts - 3600")
        db.conn.commit()
        db.rebuild_lag_sessions()
    lag_db(str(tmp_path / "lag_trades_server.db"), run="server-1")
    at = app(monkeypatch, str(tmp_path / "paper_trades.db"))
    assert not at.exception
    assert any("Reading `lag_trades_server.db`" in c.value for c in at.caption)


def test_read_only_mode_hides_tools_that_write(monkeypatch, tmp_path):
    monkeypatch.setenv("DASHBOARD_READONLY", "1")
    path = str(tmp_path / "lag.db")
    lag_db(path)
    at = app(monkeypatch, path)
    assert not at.exception
    labels = {e.label for e in at.sidebar.expander}
    assert "Run simulation" not in labels and "Coverage scan" not in labels
    assert at.tabs[0].label == "Lag test"


def test_lag_tab_totals_every_session(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path, run="day-1")
    with TradeDB(path) as db:                                  # day 1 an hour earlier, its fill settled (won)
        db.conn.execute("UPDATE lag_quotes SET ts = ts - 3600")
        db.conn.commit()
        db.rebuild_lag_sessions()
        db.settle(db.trades_df().trade_id.iloc[0], True, datetime.now(timezone.utc))
    lag_db(path, run="day-2")
    at = app(monkeypatch, path)
    assert not at.exception
    session = next(sb for sb in at.selectbox if sb.label == "Session")
    session.set_value("All sessions").run()
    m = {x.label: x.value for x in at.metric}
    assert m["Paper fills (all sessions)"] == "2" and m["Settled P&L"] == "+$2.51" and m["Open positions"] == "1"
    pos = next(d.value for d in at.dataframe if "exit_now" in d.value.columns)
    assert len(pos) == 2 and pos["fair_now"].notna().all()     # the older fill is marked from its own last quote
    session.set_value("day-1").run()
    assert not at.exception
    m = {x.label: x.value for x in at.metric}
    assert m["Paper fills"] == "1"
    line = next(md.value for md in at.markdown if md.value.startswith("**All 2 sessions"))
    assert "2 fills" in line and "settled 1: +$2.51" in line and "1 still open" in line
    assert any("ended at" in i.value for i in at.info)


def test_default_view_counts_only_sessions_since_the_rule_change(monkeypatch, tmp_path):
    RULES_SINCE = datetime(2026, 11, 12, 4, tzinfo=timezone.utc).timestamp()   # dashboard.RULES_SINCE
    path = str(tmp_path / "lag.db")
    lag_db(path, run="old-rules")
    with TradeDB(path) as db:                                  # move the old session to before the rule change
        db.conn.execute("UPDATE lag_quotes SET ts = ts - (? - ?) - 86400", (db.conn.execute(
            "SELECT MAX(ts) FROM lag_quotes").fetchone()[0], RULES_SINCE))
        db.conn.commit()
        db.rebuild_lag_sessions()
        db.settle(db.trades_df().trade_id.iloc[0], False, datetime.now(timezone.utc))   # lost under the old rules
    lag_db(path, run="new-rules")
    at = app(monkeypatch, path)
    assert not at.exception
    session = next(sb for sb in at.selectbox if sb.label == "Session")
    assert session.value == "Since current rules"
    m = {x.label: x.value for x in at.metric}
    assert m["Paper fills (since rules)"] == "1" and m["Settled P&L"] == "–"   # the old loss isn't counted
    session.set_value("All sessions").run()
    m = {x.label: x.value for x in at.metric}
    assert m["Paper fills (all sessions)"] == "2" and m["Settled P&L"].startswith("-$")


def test_games_filter_lists_every_covered_game(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)                                               # only CS2 quotes in the window
    at = app(monkeypatch, path)
    games = next(ms for ms in at.multiselect if ms.label == "Games")
    assert set(games.options) >= {"CS2", "Dota 2", "LoL", "Valorant"} and set(games.value) == set(games.options)


def _age_quotes(path, minutes):
    with TradeDB(path) as db:
        db.conn.execute("UPDATE lag_quotes SET ts = ts - ?", (minutes * 60,))
        db.conn.commit()
        db.rebuild_lag_sessions()


def test_quiet_period_with_a_live_heartbeat_says_running(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    _age_quotes(path, 40)                                       # no quotes for 40 min...
    with TradeDB(path) as db:                                   # ...but the bot checked in just now
        db.upsert_feed_status({"source": "lagtrader", "updated_ts": datetime.now(timezone.utc).isoformat(), "halted": 0,
                               "fetches": 0, "errors": 0, "cached_markets": 0, "linked_markets": 0,
                               "target_fixtures": 4, "run_id": "lag-1"})
    at = app(monkeypatch, path)
    assert not at.exception
    assert any("Bot running" in i.value and "4 Polymarket matches in the window" in i.value for i in at.info)
    assert not any("isn't writing" in w.value for w in at.warning)


def test_no_quotes_and_no_heartbeat_warns(monkeypatch, tmp_path):
    path = str(tmp_path / "lag.db")
    lag_db(path)
    _age_quotes(path, 40)
    at = app(monkeypatch, path)
    assert any("isn't writing" in w.value and "may have stopped" in w.value for w in at.warning)


# --------------------------------------------------------------------------
# Tennis tab
# --------------------------------------------------------------------------

def tennis_db(path):
    """One in-play WTA match for 3 minutes: the favourite (Kalshi 0.70) won. One fill per strategy."""
    import time as _time
    from database import PaperTrade
    t0 = _time.time() - 180
    fav, dog = "KXWTAMATCH-26NOV14NOSSVI-SVI", "KXWTAMATCH-26NOV14NOSSVI-NOS"
    rows = []
    for k in range(120):
        for ticker, side, fair, ask in ((fav, "Elina Svitolina", 0.72, 0.70), (dog, "Linda Noskova", 0.28, 0.31)):
            fee = 0.07 * ask * (1 - ask)
            rows.append(dict(run_id="ten-1", ts=t0 + 1.5 * k, ticker=ticker, event_id="poly:0xt", in_play=1,
                             outcome_index=0 if side == "Linda Noskova" else 1, fair_prob=fair, poly_spread=0.01,
                             kalshi_ask=ask, ask_size=40, kalshi_bid=ask - 0.02, edge=fair / (ask + fee) - 1,
                             match_title="Linda Noskova vs Elina Svitolina", side=side))
    when = datetime.fromtimestamp(t0 + 10, timezone.utc)
    with TradeDB(path) as db:
        db.insert_lag_quotes(rows)
        db.upsert_results({fav: "yes", dog: "no"}, t0)
        for run, src, price, n in (("ten-1", "polymarket", 0.70, 10), ("fav-1", "kalshi_fav", 0.70, 6)):
            db.insert(PaperTrade(run_id=run, signal_ts=when, fill_ts=when, latency_s=0.7, ticker=fav,
                                 event_id="poly:0xt", outcome_index=1, outcome_name="Elina Svitolina", sport="tennis",
                                 sharp_book=src, sharp_source=src, sharp_odds=1 / 0.72, fair_prob=0.72,
                                 signal_ask=price, fill_price=price, depth_contracts=40, depth_dollars=28.0,
                                 contracts=n, stake=n * price, fee=0.15, total_cost=n * price + 0.15, edge=0.01,
                                 size_reason="max_stake"))


def test_tennis_tab_shows_both_strategies_and_the_every_ask_tests(monkeypatch, tmp_path):
    main, ten = str(tmp_path / "lag.db"), str(tmp_path / "lag_tennis.db")
    lag_db(main)
    tennis_db(ten)
    at = app(monkeypatch, main)
    assert not at.exception
    assert at.tabs[1].label == "Tennis"
    strat = next(d.value for d in at.dataframe if "kind" in d.value.columns).set_index("strategy")
    assert strat.loc["Kalshi favourites (flat $5)", "fills"] == 1
    assert strat.loc["Polymarket gap (1-4%, fav 65%+)", "fills"] == 1
    fav_every = strat.loc["Kalshi ask 65%-95% (any gap)"]
    assert fav_every["fills"] in (3, 4) and fav_every["roi"] > 0     # 3 minutes, one ask per clock minute, it won
    board = next(d.value for d in at.dataframe if "fav" in d.value.columns)
    assert set(board["fav"]) == {"Buys (every 5 min)", "—"} and set(board["tour"]) == {"WTA"}
    fills = next(d.value for d in at.dataframe if "strategy" in d.value.columns and "outcome_name" in d.value.columns)
    assert set(fills["strategy"]) == {"Kalshi favourites (flat $5)", "Polymarket gap (1-4%, fav 65%+)"}
    # the esports Lag test tab still reads lag.db, not the tennis DB
    m = {x.label: x.value for x in at.metric}
    assert m["Quotes logged"] == "80"


def test_quote_window_tops_up_and_trims(tmp_path):
    import dashboard
    path = str(tmp_path / "w.db")
    row = lambda ts: dict(run_id="r", ts=ts, ticker="T", event_id="e", outcome_index=0, in_play=1, fair_prob=0.5,
                          poly_spread=0.01, kalshi_ask=0.48, ask_size=1, kalshi_bid=0.46, edge=0.01)
    with TradeDB(path) as db:
        db.insert_lag_quotes([row(t) for t in (0, 10, 20)])
    w = dashboard.QuoteWindow()
    assert w.get(path, "r", 5)["ts"].tolist() == [10, 20]
    with TradeDB(path) as db:
        db.insert_lag_quotes([row(30)])
    assert w.get(path, "r", 15)["ts"].tolist() == [20, 30]       # only the new row was read; older ones trimmed
    assert w.get(path, "r", 0)["ts"].tolist() == [0, 10, 20, 30]  # a longer window reloads

