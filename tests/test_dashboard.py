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


TABS = ["Overview", "Real money", "Lag bot", "Polymarket US", "Arbitrage", "Maker test", "Archive", "Performance", "Trades", "Kalshi vs books", "Live feed",
        "Coverage & matcher"]


def test_dashboard_renders_all_views(monkeypatch, populated_db):
    at = app(monkeypatch, populated_db)
    assert not at.exception
    assert [t.label for t in at.tabs] == TABS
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
    assert any("1 run(s)" in c.value for c in at.caption)                       # the Archive caption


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
    assert at.tabs[2].label == "Lag bot"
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
    assert m["Orders sent"] == "1" and m["Filled"] == "100%" and m["Real P&L"].startswith("-")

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
    assert not at.exception and at.tabs[2].label == "Lag bot"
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
    assert at.tabs[2].label == "Lag bot"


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
# Overview, Polymarket US, and what was removed
# --------------------------------------------------------------------------

def pmus_file(path, now, gaps=3):
    import pmus_logger
    with pmus_logger.PmusDB(path) as db:
        db.set_status(updated_ts=now - 3600, linked=0, live=0, polls=0, errors=0, limited=0, note="")
        db.set_status(updated_ts=now - 4, linked=2, live=1, polls=900, errors=1, limited=0, note="")
        for k in range(gaps):
            db.upsert_match(dict(cid=f"c{k}", slug=f"aec-cs2-{k}", game="cs2", title=f"Alpha{k} vs Beta{k}", name0=f"Alpha{k}", name1=f"Beta{k}",
                                 side0=0, start_ts=now - 3000 + k))
            base = now - 400 + k
            db.add_quotes([(base + dt, base + dt, f"c{k}", 1, .59, .60, .69, .71) for dt in (0, 1.5, 63)])
            db.add_quotes([(base + dt, base + dt, f"c{k}", 1, .66, .67, .69, .71) for dt in (183, 250, 310)])
            db.score(f"c{k}", now)
        db.add_quotes([(now - 2, now - 2, "c0", 1, .66, .67, .69, .71)])
        db.add_size((now - 60, "c0", "2026-11-25T18:34:42Z", .59, 10, .60, 25, 40, 80))
        if gaps:
            db.set_result("c0", 0, now - 30)
            db.set_result("c1", 1, now - 20)
        db.rebuild_paper()
        if gaps:
            db.quick_start(now - 4000)
            db.rebuild_quick()
            db.cut_start(now - 4000)
            db.rebuild_cut()


def test_polymarket_us_tab_shows_progress_board_and_gaps(monkeypatch, tmp_path):
    import time as _time
    lag_db(str(tmp_path / "lag.db"))
    pmus_file(str(tmp_path / "pmus.db"), _time.time())
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception
    m = {x.label: x.value for x in at.metric}
    assert m["Gaps seen"] == "3" and m["Still there 1s+ later"] == "100%" and m["Polymarket US logger"] == "Running"
    cost = .60 + 0.0695 * .30 * .60 * .40
    assert m["Value left after 60s"] == f"{.70 / cost - 1:+.1%}"
    assert any("Logging" in s.value and "2 matches linked" in s.value for s in at.success)
    assert any("**Collecting.**" in i.value and "3 of 100 matches" in i.value for i in at.info)
    board = next(d.value for d in at.dataframe if "us_spread" in d.value.columns)
    assert len(board) == 1 and board["gap"].iloc[0] == pytest.approx(.665 - .70)
    gaps = next(d.value for d in at.dataframe if "left300" in d.value.columns)
    assert len(gaps) == 3 and gaps["got"].all() and set(gaps["buy"]) == {"Alpha0", "Alpha1", "Alpha2"}
    exp = next(d.value for d in at.table if "Where it stands" in d.value.columns)
    assert exp.loc["Polymarket US gap: does the price last?", "State"] == "Running"
    assert "3 of 100" in exp.loc["Polymarket US gap: does the price last?", "Where it stands"]
    assert "on 2 matches" in exp.loc["Polymarket US gap: hold to the end", "Where it stands"]
    assert m["Paper trades"] == "3" and m["Typical trade"] == "3 contracts"                  # no fresh book reading: 3 contracts each
    each = .60 + 0.0695 * .30 * .24
    assert m["Paper P&L (settled)"] == f"-${3 * (2 * each - 1):.2f}"                         # one won, one lost, one still open
    net = .65 - 0.0695 * .30 * .65 * .35                                                     # bid .66, no size reading: 1c lower
    assert m["Quick-sell trades"] == "3" and m["Quick-sell P&L"] == f"+${9 * (net - each):.2f}"
    assert "on 3 matches" in exp.loc["Polymarket US gap: sell after 3 minutes", "Where it stands"]
    assert any("3 of 100 matches bought" in i.value for i in at.info) and any("3 of 150 matches bought" in i.value for i in at.info)
    assert m["Cut-losers trades"] == "3" and "0 cut, 2 held to the result, 1 open" in next(x.delta for x in at.metric if x.label == "Cut-losers trades")   # bid .66 > cost: all held
    assert "closed on 2 matches" in exp.loc["Polymarket US gap: cut losers at 3 min, hold winners", "Where it stands"]   # the third is still open
    assert m["Open"] == f"${3 * each:.2f}" and any("2 of 300 settled matches" in i.value for i in at.info)
    assert {Path(o).name for o in at.sidebar.selectbox[0].options} == {"lag.db"}                                    # the logger's file isn't a trade database


def test_earlier_matches_are_not_shown(monkeypatch, tmp_path):
    import time as _time

    import pmus_logger
    now = _time.time()
    lag_db(str(tmp_path / "lag.db"))
    pmus_file(str(tmp_path / "pmus.db"), now)
    with pmus_logger.PmusDB(str(tmp_path / "pmus.db")) as db:
        with db.conn:
            db.conn.execute("UPDATE pmus_meta SET value = ?", (now - 10,))            # both accounts start after these matches
        db.rebuild_quick()
        db.rebuild_cut()
        assert len(db.quick(preview=True)) == 3                                       # still computed, just not shown
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception
    labels = {x.label for x in at.metric}
    assert not any("not counted" in l.lower() for l in labels) and "Quick-sell trades" not in labels and "Cut-losers trades" not in labels
    assert not any("not counted" in x.value.lower() for x in at.markdown)
    assert sum("No counted trade yet" in c.value for c in at.caption) == 2


def test_polymarket_us_tab_without_a_log_or_with_a_stale_one(monkeypatch, tmp_path):
    import os
    import time as _time
    lag_db(str(tmp_path / "lag.db"))
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception and any("No Polymarket US log here" in i.value for i in at.info)
    pmus_file(str(tmp_path / "pmus.db"), _time.time() - 1800, gaps=0)
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception and any("logger last checked in 30 min ago" in w.value for w in at.warning)
    assert next(x.value for x in at.metric if x.label == "Polymarket US logger") == "Not reporting"


def test_overview_shows_health_real_money_and_room_to_the_stops(monkeypatch, tmp_path):
    import time as _time
    path, now = str(tmp_path / "lag.db"), _time.time()
    lag_db(path)
    with TradeDB(path) as db:
        for k, (pnl, ago) in enumerate([(0.50, 3 * 86400), (-2.00, 5), (0.25, 4)]):
            db.insert_live_order(dict(live_id=f"l{k}", run_id="lag-1", created_ts=now - ago - 60, ticker="KXCS2GAME-X-NAVI", event_id=f"poly:{k}",
                                      price=0.48, count=5, status="accepted", fill_count=5, avg_fill_price=0.48, fee=0.09, cost=2.5, result="no",
                                      pnl=pnl, settled_ts=now - ago))
        db.insert_live_order(dict(live_id="open", run_id="lag-1", created_ts=now - 30, ticker="KXCS2GAME-X-FUR", event_id="poly:9", price=0.5, count=2,
                                  status="accepted", fill_count=2, avg_fill_price=0.5, fee=0.04, cost=1.04))
    at = app(monkeypatch, path)
    assert not at.exception
    m = {x.label: x for x in at.metric}
    assert m["Kalshi lag bot"].value == "Running" and m["Real-money orders"].value == "On" and m["Polymarket US logger"].value == "–"
    assert m["Open now"].value == "$1.04" and m["Left before the final stop"].value == "$0.00"       # settled P&L -1.25 is below the starting balance
    assert "on 3 matches" in next(x.delta for x in at.metric if x.label == "Real P&L")
    assert len([d for d in at.table if "Where it stands" in d.value.columns]) == 1
    day = next(d.value for d in at.dataframe if list(d.value.columns)[:2] == ["day", "orders"])
    assert day["pnl"].sum() == pytest.approx(-1.25)


def test_overview_says_when_real_money_is_paused(monkeypatch, tmp_path):
    import time as _time

    import executor
    path, stop = str(tmp_path / "lag.db"), tmp_path / "LIVE_STOP"
    lag_db(path)
    with TradeDB(path) as db:
        db.insert_live_order(dict(live_id="l1", run_id="lag-1", created_ts=_time.time() - 30, ticker="KXCS2GAME-X-NAVI", event_id="poly:1",
                                  price=0.48, count=5, status="accepted", fill_count=0))
    stop.touch()
    real = executor.LiveLimits
    monkeypatch.setattr(executor, "LiveLimits", lambda **k: real(stop_file=str(stop), **k))
    at = app(monkeypatch, path)
    assert not at.exception and next(x.value for x in at.metric if x.label == "Real-money orders") == "Paused (stop file)"
    assert any("no real orders are sent" in w.value for w in at.warning)


def test_tennis_is_gone_and_its_database_is_ignored(monkeypatch, tmp_path):
    lag_db(str(tmp_path / "lag.db"))
    with TradeDB(str(tmp_path / "lag_tennis.db")):
        pass
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception and "Tennis" not in [t.label for t in at.tabs] and {Path(o).name for o in at.sidebar.selectbox[0].options} == {"lag.db"}


def test_polymarket_us_tab_shows_the_traders_real_and_shadow_orders(monkeypatch, tmp_path):
    import time as _time

    import pmus_logger
    import pmus_trader
    now = _time.time()
    lag_db(str(tmp_path / "lag.db"))
    pmus_file(str(tmp_path / "pmus.db"), now)
    with pmus_logger.PmusDB(str(tmp_path / "pmus.db")) as db:
        od = pmus_trader.OrderDB(db.conn)
        for mode in ("shadow", "live"):
            od.insert(dict(mode=mode, ts=now - 600, cid="c1", slug="aec-cs2-a-b", game="cs2", status="filled", fill_qty=9, fill_px=0.5,
                           fee=0.16, cost=4.66, pnl=4.34, settled_ts=now - 60))
            od.insert(dict(mode=mode, ts=now - 300, cid="c2", slug="aec-cs2-c-d", game="cs2", status="filled", fill_qty=9, fill_px=0.5,
                           fee=0.16, cost=4.66))
        od.insert(dict(mode="live", ts=now - 30, cid="c3", slug="aec-cs2-e-f", game="cs2", status="error"))
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception
    labels = [x.label for x in at.metric]
    assert labels.count("Settled P&L") >= 2 and "Room to the final stop" in labels and "Polymarket US real money" in labels
    assert any("1 order(s) with no final answer yet" in c.value for c in at.caption)
    tables = [d.value for d in at.dataframe if "limit_cost" in d.value.columns]
    assert [set(t["mode"]) for t in tables] == [{"live"}, {"shadow"}] and [len(t) for t in tables] == [3, 2]   # real money first
    tests = next(t.value for t in at.table if "Verdict" in t.value.columns)
    assert {"Price test (the fixed rule)", "Hold to the end (paper, verdict of record)", "Shadow trader"} <= set(tests.index)
    assert "on 2 matches" in tests.loc["Shadow trader", "So far"] or "on 1 matches" in tests.loc["Shadow trader", "So far"]
    assert not any("Nothing is bought" in c.value for c in at.caption)

def test_real_money_counts_only_the_current_stage(monkeypatch, tmp_path):
    import time as _time

    import pmus_logger
    import pmus_trader
    now, t0 = _time.time(), pmus_trader.PmusLimits().stage_start
    lag_db(str(tmp_path / "lag.db"))
    pmus_file(str(tmp_path / "pmus.db"), now)
    with pmus_logger.PmusDB(str(tmp_path / "pmus.db")) as db:
        od = pmus_trader.OrderDB(db.conn)
        od.insert(dict(mode="live", ts=t0 - 3600, cid="old", slug="aec-cs2-old", game="cs2", status="filled", fill_qty=30, cost=15.0,
                       pnl=-15.0, settled_ts=t0 - 60))
        od.insert(dict(mode="live", ts=max(now - 300, t0 + 1), cid="new", slug="aec-cs2-new", game="cs2", status="filled", fill_qty=4,
                       cost=2.0, pnl=2.0, settled_ts=now))
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception
    m = {x.label: x for x in at.metric}
    assert m["Settled P&L"].value == "+$2.00"                                   # stage 1's -$15 isn't in it
    assert any("stage 1" in c.value and "-$15.00" in c.value for c in at.caption)
    live = next(d.value for d in at.dataframe if "limit_cost" in d.value.columns)
    assert list(live["slug"]) == ["aec-cs2-new"]

def arb_file(path, now):
    import sqlite3
    import arb_logger
    con = sqlite3.connect(path)
    con.executescript(arb_logger.SCHEMA)
    rows = [  # (ts, grp, phase, k_side, read_status, margin_reb, margin_full, n_best, profit_best_reb, profit_best_full, n_walk, profit_walk_reb, profit_walk_full)
        (now - 7200, "esports", "in_play", "yes", "ok", .010, .005, 50, .50, .25, 300, 2.40, 1.20),   # best 50 x .01; walk capped at $100: 100 x .008 = $0.80
        (now - 7200, "esports", "in_play", "no", "ok", .009, .004, 20, .18, .08, 300, 2.10, 1.00),    # same US leg and time: deduped away
        (now - 3600, "tennis", "pre_match", "yes", "ok", .004, -.001, 5, -.01, -.03, 5, -.01, -.03),  # gone by the read: nothing
        (now - 600, "nba", "in_play", "yes", "rate", .006, .002, None, None, None, None, None, None),  # unread: 3 x .006 guess
    ]
    for i, (ts, grp, phase, side, st_, mr, mf, nb, pb, pbf, nw, pw, pf) in enumerate(rows):
        ev = "ev0" if i < 2 else f"ev{i}"
        con.execute("INSERT INTO arb_eps (grp, us_event, title, k_ticker, k_side, us_market, us_leg, phase, first_ts, ts, last_ts, ticks, "
                    "margin_reb, margin_full, read_status, n_best, profit_best_reb, profit_best_full, n_walk, profit_walk_reb, profit_walk_full) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (grp, ev, f"A{i} vs B{i}", f"K-{i}", side, f"m-{ev}", "long_ask", phase, ts - 2, ts, ts + 10, 5, mr, mf, st_, nb, pb, pbf, nw, pw, pf))
    con.executemany("INSERT INTO arb_status (k, v) VALUES (?, ?)", [("updated_ts", now), ("linked", 4)])
    con.commit()
    con.close()


def test_arbitrage_tab_simulates_a_bot(monkeypatch, tmp_path):
    import time as _time
    lag_db(str(tmp_path / "lag.db"))
    arb_file(str(tmp_path / "arb.db"), _time.time())
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception and "Arbitrage" in [t.label for t in at.tabs]
    m = {x.label: x.value for x in at.metric}
    # best 50 x .01 = .50; walk: those 50, then 50 more at the deeper average (2.40 - .50) / 250 = .0076 -> .88
    assert m["Conservative (best prices only)"] == "+$0.50" and m["Walking the books (≤ $100 an episode)"] == "+$0.88"
    assert m["Unread episodes (3-contract guess)"] == "+$0.02" and m["Episodes"] == "3"                # 4 rows, 1 deduped
    by = next(d.value for d in at.dataframe if "conservative" in d.value.columns and "grp" in d.value.columns and "day" not in d.value.columns)
    assert set(by["grp"]) == {"esports", "tennis", "nba"}
    at.select_slider(key="arb_cap").set_value(25).run()                                       # $25 an episode caps both estimates
    m = {x.label: x.value for x in at.metric}
    assert m["Conservative (best prices only)"] == "+$0.25" and m["Walking the books (≤ $25 an episode)"] == "+$0.25"
    assert any("Logging" in s.value and "4 matches linked" in s.value for s in at.success)
    assert {Path(o).name for o in at.sidebar.selectbox[0].options} == {"lag.db"}          # the arb log isn't a trade database

def test_arbitrage_tab_warns_when_the_logger_fails(monkeypatch, tmp_path):
    import sqlite3
    import time as _time
    lag_db(str(tmp_path / "lag.db"))
    arb_file(str(tmp_path / "arb.db"), _time.time())
    con = sqlite3.connect(str(tmp_path / "arb.db"))
    con.executemany("INSERT INTO arb_status (k, v) VALUES (?, ?)", [("ticks", 1258), ("errors", 6527)])
    con.commit(); con.close()
    at = app(monkeypatch, str(tmp_path / "lag.db"))
    assert not at.exception and any("failing" in e.value for e in at.error)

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

def test_dashboard_metrics_for_the_trader():
    import dashboard as D
    import pmus_trader as T
    NOW = 1_795_800_000.0
    o = pd.DataFrame([dict(mode="live", ts=NOW, cid="c1", status="filled", cost=5.0, fee=0.1, pnl=4.0, settled_ts=NOW, block_reason=None),
                      dict(mode="live", ts=NOW, cid="c2", status="filled", cost=5.0, fee=0.1, pnl=-5.0, settled_ts=NOW, block_reason=None),
                      dict(mode="live", ts=NOW, cid="c3", status="unfilled", cost=0.0, fee=0.0, pnl=None, settled_ts=None, block_reason=None),
                      dict(mode="live", ts=NOW, cid="c3", status="blocked", cost=None, fee=None, pnl=None, settled_ts=None, block_reason="match cap")])
    m = D.pmus_trader_metrics(o, "live", now=NOW + 60)
    assert m["orders"] == 3 and m["filled"] == 2 and m["total"] == -1.0 and m["roi"] == pytest.approx(-0.1)
    assert m["to_stop"] == pytest.approx(T.PmusLimits().max_total_loss) and m["blocked"] == {"match cap": 1}   # sent before the stage: not counted
    assert D.pmus_trader_metrics(o, "shadow") is None



def test_rows_since_matches_a_full_count():
    """The rowid binary search that replaced `COUNT(*) WHERE ts >= ?` on the multi-GB logs gives the same answer."""
    import sqlite3
    import dashboard as D
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE t (ts REAL)")
    assert D.rows_since(con, "t", 0) == 0 and D.first_rowid_since(con, "t", 0) is None
    con.executemany("INSERT INTO t VALUES (?)", [(float(x),) for x in range(1000, 2000, 3)])
    for since in (0, 999.5, 1000, 1001, 1500, 1998, 1999, 5000):
        assert D.rows_since(con, "t", since) == con.execute("SELECT COUNT(*) FROM t WHERE ts >= ?", (since,)).fetchone()[0], since
