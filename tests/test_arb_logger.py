"""arb_logger.py: Kalshi + Polymarket US arbitrage depth log across sports (read-only)."""
import sqlite3
from datetime import date
from pathlib import Path

import pytest

import arb_logger as A
from engine import kalshi_taker_fee
from tests.conftest import FakeClock

T = 1_796_104_800.0          # 2026-12-01 06:00 UTC


# -- fixtures shaped like the live APIs (checked Nov 30 2026) ---------------------------------------------------------

def q(v):
    return {"value": f"{v:.4f}", "currency": "USD"}


def side(desc, long, name=None, abbr=None, league=None):
    team = {"name": name or desc, "abbreviation": abbr or "", "league": league or ""}
    return {"description": desc, "long": long, "team": team}


def us_two_way(slug, series, mtype, bid, ask, long_side, short_side, start="2026-12-01T08:00:00Z", live=False):
    return {"slug": slug, "seriesSlug": series, "title": "x", "startTime": start, "live": live, "ended": False,
            "markets": [{"slug": "aec-" + slug, "sportsMarketType": mtype, "bestBidQuote": q(bid), "bestAskQuote": q(ask),
                         "marketSides": [long_side, short_side], "description": "rules text"}]}


def us_soccer(slug, prices, start="2026-12-01T08:00:00Z", live=False):
    """prices: {key: (bid, ask)} for the two teams (keys are abbreviations) and 'draw'."""
    ms = []
    for key, (b, a) in prices.items():
        long = {"long": True, "description": "Yes"} if key == "draw" else side("Yes", True, name=key.upper() + " FC", abbr=key)
        ms.append({"slug": f"atc-{slug}-{key}", "sportsMarketType": "soccer_team_full_time_winner", "bestBidQuote": q(b),
                   "bestAskQuote": q(a), "marketSides": [long, {"long": False, "description": "No"}], "description": "90 min"})
    return {"slug": slug, "seriesSlug": "epl-2025", "title": "x", "startTime": start, "live": live, "ended": False, "markets": ms}


def k_market(ticker, label, status="active"):
    return {"ticker": ticker, "event_ticker": ticker.rsplit("-", 1)[0], "yes_sub_title": label, "status": status,
            "occurrence_datetime": "2026-12-01T11:00:00Z", "rules_primary": "If X wins", "rules_secondary": "fair price"}


def k_book(yes_bids, no_bids):
    """Kalshi orderbook_fp payload: YES asks come from NO bids."""
    f = lambda rows: [[f"{p:.4f}", f"{s:.2f}"] for p, s in rows]
    return {"orderbook_fp": {"yes_dollars": f(yes_bids), "no_dollars": f(no_bids)}}


class Resp:
    def __init__(self, status, payload=None, headers=None):
        self.status_code, self._p, self.headers = status, payload or {}, headers or {}

    def json(self):
        return self._p

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"{self.status_code} error")


class FakeUS:
    def __init__(self):
        self.events = {}         # sport -> list of event payloads
        self.book = None
        self.gets = []

    def get(self, url, params=None, timeout=None):
        self.gets.append((url, params))
        if "/book" in url:
            return self.book
        sport = url.split("/v2/sports/")[1].split("/")[0]
        off = (params or {}).get("offset", 0)
        return Resp(200, {"events": self.events.get(sport, [])[off:off + 100]})


class FakeK:
    def __init__(self):
        self.markets = {}        # series -> markets
        self.books = {}          # ticker -> payload
        self.gets = []
        self.headers = {}
        self.trades = {}         # ticker -> ISO times, newest first

    def get(self, url, params=None, timeout=None):
        self.gets.append((url, params))
        if url.endswith("/markets/trades"):
            ts = self.trades.get(params["ticker"], [])[: params.get("limit", 1000)]
            return Resp(200, {"trades": [{"created_time": t} for t in ts], "cursor": ""}, self.headers)
        if url.endswith("/markets"):
            return Resp(200, {"markets": self.markets.get(params["series_ticker"], []), "cursor": ""}, self.headers)
        if url.endswith("/markets/orderbooks"):
            rows = [{"ticker": t, **self.books[t]} for t in params["tickers"] if t in self.books]
            return Resp(200, {"orderbooks": rows}, self.headers)
        raise AssertionError(url)


@pytest.fixture
def world(tmp_path):
    clock, us, k = FakeClock(T), FakeUS(), FakeK()
    db = A.ArbDB(str(tmp_path / "arb.db"))
    lg = A.ArbLogger(db, None, k_session=k, session=us, groups=["nba", "soccer"], wall=clock, sleep=clock.tick)
    return dict(lg=lg, db=db, clock=clock, us=us, k=k, db_path=str(tmp_path / "arb.db"))


def rows(db, table="arb_eps"):
    db.conn.row_factory = sqlite3.Row
    return [dict(r) for r in db.conn.execute(f"SELECT * FROM {table} ORDER BY rowid")]


# -- pricing --------------------------------------------------------------------------------------------------------

def test_pair_margin_and_walk():
    m = A.pair_margin(0.50, 0.45)
    assert m == pytest.approx(1 - 0.95 - 0.07 * .25 - 0.3 * 0.0695 * 0.45 * 0.55)
    n, p = A.walk([(0.50, 10), (0.51, 50)], [(0.45, 4), (0.46, 100)], 0.3, best_only=True)
    assert n == 4 and p == pytest.approx(4 * (1 - 0.50 - 0.45 - 0.3 * 0.0695 * .45 * .55) - kalshi_taker_fee(0.50, 4), abs=1e-4)
    n, _ = A.walk([(0.50, 10), (0.51, 50), (0.53, 100)], [(0.45, 4), (0.46, 100)], 0.3)
    assert n == 60                                          # 0.51 + 0.46 still pays, 0.53 doesn't
    assert A.walk([(0.60, 10)], [(0.45, 10)], 0.3) == (0, 0)


def test_us_legs_and_kalshi_no_side():
    assert A.leg_price("long_ask", 0.40, 0.42) == 0.42
    assert A.leg_price("short_bid", 0.40, 0.42) == pytest.approx(0.60)
    assert A.other_leg("long_ask") == "short_bid"
    ob = A.parse_orderbook("T", k_book(yes_bids=[(0.40, 5), (0.39, 9)], no_bids=[(0.55, 7)]))
    assert A.k_levels(ob, "yes") == [(0.45, 7.0)]               # YES ask = 1 - NO bid
    assert A.k_levels(ob, "no") == [(0.60, 5.0), (0.61, 9.0)]   # NO ask = 1 - YES bid, cheapest first


# -- parsing and linking --------------------------------------------------------------------------------------------

def test_parse_two_way_tennis_names_and_soccer_three_way():
    e = us_two_way("atp-smi-jon-2026-12-01", "atp-2026", "tennis_match_winner", .40, .42,
                   side("Smith, John", True), side("Jones, Bob", False))
    u = A.parse_us_event(e, "tennis")
    assert u.grp == "tennis" and u.day == date(2026, 12, 1)
    assert u.outcomes[0].x_leg == "long_ask" and u.outcomes[1].x_leg == "short_bid"
    assert "John Smith" in u.outcomes[0].names
    assert A.parse_us_event(us_two_way("utr-a-b-2026-12-01", "utr-2026", "tennis_match_winner", .4, .42,
                                       side("A", True), side("B", False)), "tennis") is None   # UTR not in scope
    s = A.parse_us_event(us_soccer("epl-cov-ips-2026-12-01", {"cov": (.40, .41), "draw": (.27, .28), "ips": (.32, .33)}), "soccer")
    assert sorted(o.key for o in s.outcomes) == ["cov", "draw", "ips"] and all(o.x_leg == "long_ask" for o in s.outcomes)


def test_linking_by_abbreviation_or_name_with_the_matcher_rules():
    nba = A.parse_us_event(us_two_way("nba-sa-mil-2026-11-30", "nba-2025", "basketball_team_full_game_winner", .3, .32,
                                      side("Spurs", True, "San Antonio Spurs", "sa", "nba"),
                                      side("Bucks", False, "Milwaukee Bucks", "mil", "nba")), "basketball")
    k = A.parse_k_event({"event_ticker": "KXNBAGAME-26NOV30SASMIL",
                         "markets": [k_market("KXNBAGAME-26NOV30SASMIL-MIL", "Milwaukee"),
                                     k_market("KXNBAGAME-26NOV30SASMIL-SAS", "San Antonio")]}, "KXNBAGAME")
    links, rej = A.link_group([nba], [k])
    assert not rej and len(links) == 1
    pairs = {p.outcome.key: p.k_ticker for p in links[0].pairs}
    assert pairs == {"sa": "KXNBAGAME-26NOV30SASMIL-SAS", "mil": "KXNBAGAME-26NOV30SASMIL-MIL"}   # swapped order resolved
    # a different date (more than a day) never links
    k2 = A.parse_k_event({"event_ticker": "KXNBAGAME-26DEC05SASMIL",
                          "markets": [k_market("KXNBAGAME-26DEC05SASMIL-MIL", "Milwaukee"),
                                      k_market("KXNBAGAME-26DEC05SASMIL-SAS", "San Antonio")]}, "KXNBAGAME")
    assert A.link_group([nba], [k2])[1][nba.slug][0] == "no_match"
    # two Kalshi candidates: ambiguous, nothing linked
    k3 = A.parse_k_event({"event_ticker": "KXNBAGAME-26DEC01SASMIL",
                          "markets": [k_market("KXNBAGAME-26DEC01SASMIL-MIL", "Milwaukee"),
                                      k_market("KXNBAGAME-26DEC01SASMIL-SAS", "San Antonio")]}, "KXNBAGAME")
    links, rej = A.link_group([nba], [k, k3])
    assert not links and rej[nba.slug][0] == "ambiguous"


def test_soccer_links_the_tie_to_the_draw_and_needs_it():
    s = A.parse_us_event(us_soccer("epl-cov-ips-2026-12-01", {"cov": (.40, .41), "draw": (.27, .28), "ips": (.32, .33)}), "soccer")
    k = A.parse_k_event({"event_ticker": "KXEPLGAME-26DEC01COVIPS",
                         "markets": [k_market("KXEPLGAME-26DEC01COVIPS-COV", "Coventry"),
                                     k_market("KXEPLGAME-26DEC01COVIPS-IPS", "Ipswich Town"),
                                     k_market("KXEPLGAME-26DEC01COVIPS-TIE", "Tie")]}, "KXEPLGAME")
    (l,), _ = A.link_group([s], [k])
    assert {p.outcome.key: p.k_ticker.rsplit("-", 1)[1] for p in l.pairs} == {"cov": "COV", "ips": "IPS", "draw": "TIE"}
    two = A.parse_k_event({"event_ticker": "KXEPLGAME-26DEC01COVIPS",
                           "markets": [k_market("KXEPLGAME-26DEC01COVIPS-COV", "Coventry"),
                                       k_market("KXEPLGAME-26DEC01COVIPS-IPS", "Ipswich Town")]}, "KXEPLGAME")
    assert not A.link_group([s], [two])[0]


# -- the loop -------------------------------------------------------------------------------------------------------

def setup_nba(w, bid=.30, ask=.32, live=True):
    w["us"].events["basketball"] = [us_two_way("nba-sa-mil-2026-11-30", "nba-2025", "basketball_team_full_game_winner", bid, ask,
                                               side("Spurs", True, "San Antonio Spurs", "sa", "nba"),
                                               side("Bucks", False, "Milwaukee Bucks", "mil", "nba"),
                                               start="2026-12-01T05:00:00Z", live=live)]
    w["k"].markets["KXNBAGAME"] = [k_market("KXNBAGAME-26NOV30SASMIL-MIL", "Milwaukee"),
                                   k_market("KXNBAGAME-26NOV30SASMIL-SAS", "San Antonio")]


def test_in_play_episode_on_second_round_with_depth(world):
    w, lg, clock = world, world["lg"], world["clock"]
    setup_nba(w)                                            # US: Spurs long 0.30 / 0.32 -> Bucks (short) 0.70
    # Kalshi YES Spurs at 0.60 (NO bid 0.40): + US Bucks 0.70 is dear; Kalshi YES Bucks at 0.62 + US Spurs 0.32 = 0.94
    w["k"].books = {"KXNBAGAME-26NOV30SASMIL-SAS": k_book([(0.58, 50)], [(0.40, 50)]),
                    "KXNBAGAME-26NOV30SASMIL-MIL": k_book([(0.36, 50)], [(0.38, 20), (0.37, 30)])}
    w["us"].book = Resp(200, {"marketData": {"bids": [{"px": {"value": "0.30"}, "qty": "100"}],
                                             "offers": [{"px": {"value": "0.32"}, "qty": "15"}, {"px": {"value": "0.33"}, "qty": "40"}],
                                             "transactTime": "t"}}, {"cf-cache-status": "MISS"})
    lg.relink()
    assert len(lg.links) == 1
    assert lg.cycle("in_play") == 0 and not rows(w["db"])
    clock.tick(3)
    assert lg.cycle("in_play") >= 1
    eps = {(r["outcome"], r["k_side"]): r for r in rows(w["db"])}
    # Kalshi YES Bucks 0.62 and Kalshi NO Spurs 0.42... both pair with the US Spurs long ask 0.32
    r = eps[("mil", "yes")]
    assert (r["k_px"], r["us_px"], r["us_leg"], r["phase"]) == (0.62, 0.32, "long_ask", "in_play")
    assert {e["read_status"] for e in eps.values()} == {"ok", "reused"}     # one US book read serves both
    assert r["us_best_size"] == 15 and r["n_best"] == 15 and r["n_walk"] > 15
    books = [g for g in w["us"].gets if "/book" in g[0]]
    assert len(books) == 1 and books[0][0].endswith("/v1/markets/aec-nba-sa-mil-2026-11-30/book") and "_" in books[0][1]
    link = rows(w["db"], "arb_links")[0]
    assert link["k_mid0"] and link["us_mid0"] and "rules" in link["us_rules"]
    # the gap closes: each episode is closed with its last round
    w["us"].events["basketball"][0]["markets"][0]["bestAskQuote"] = q(.40)
    clock.tick(3)
    lg.cycle("in_play")
    r = {(r["outcome"], r["k_side"]): r for r in rows(w["db"])}[("mil", "yes")]
    assert r["ticks"] == 2 and r["last_ts"] > r["first_ts"]
    assert ("nba-sa-mil-2026-11-30", "mil", "yes") not in lg.streak     # Kalshi NO Spurs 0.42 + 0.40 still pays


def test_pre_match_round_and_scheduler(world):
    w, lg, clock = world, world["lg"], world["clock"]
    setup_nba(w, live=False)
    w["us"].events["basketball"][0]["startTime"] = "2026-12-01T09:00:00Z"     # 3h ahead: inside the 6h window
    w["k"].books = {}
    lg.relink()
    assert lg.due() == "pre_match"
    lg.cycle("pre_match")
    assert lg.due() is None
    clock.tick(A.PRE_EVERY_S)
    assert lg.due() == "pre_match"


def test_kalshi_budget_headers_pause_calls(world):
    w, lg = world, world["lg"]
    setup_nba(w)
    w["k"].headers = {"x-ratelimit-remaining": "100", "x-ratelimit-limit": "600", "x-ratelimit-reset": "4"}
    lg.k_get("/markets", series_ticker="KXNBAGAME")
    assert not lg.k_gate.ready()
    with pytest.raises(RuntimeError):
        lg.k_get("/markets", series_ticker="KXNBAGAME")


def test_us_429_and_price_logger_429s_back_off(world, tmp_path):
    w, lg = world, world["lg"]
    w["us"].events = {}
    lg.us_backoff("10")
    assert not lg.us_gate.ready() and lg.us_gate.gap == pytest.approx(2 * A.US_MIN_GAP_S)
    pm = tmp_path / "pmus.db"
    with sqlite3.connect(pm) as c:
        c.execute("CREATE TABLE pmus_status (limited INTEGER)")
        c.execute("INSERT INTO pmus_status VALUES (6)")
    lg.pmus_path = str(pm)
    lg.us_gate.pause_until = -1e18
    lg.check_pmus_logger()
    assert lg.us_gate.ready()                                # baseline
    with sqlite3.connect(pm) as c:
        c.execute("UPDATE pmus_status SET limited = 7")
    w["clock"].tick(61)
    lg.check_pmus_logger()
    assert not lg.us_gate.ready()                            # the price logger got a 429: we back off


def test_the_arb_logger_cannot_trade():
    src = Path(A.__file__).read_text()
    assert ".post(" not in src and "portfolio" not in src and "/orders" not in src and "/order/" not in src
    assert "executor" not in src and "KALSHI_" not in src.replace("KALSHI_API_BASE", "") and "PMUS_LIVE" not in src
    assert "auth" not in src.lower().replace("author", "")


def test_reading_pmus_db_many_times_opens_no_new_files(world, tmp_path):
    """The first version opened a new read-only connection per check and never closed it: 1,024 fds in about an hour."""
    import os
    pm = tmp_path / "pmus.db"
    with sqlite3.connect(pm) as c:
        c.execute("CREATE TABLE pmus_status (limited INTEGER)")
        c.execute("CREATE TABLE pmus_sizes (ts REAL, cid TEXT)")
        c.execute("INSERT INTO pmus_status VALUES (0)")
    lg = world["lg"]
    lg.pmus_path = str(pm)
    fds = lambda: len(os.listdir("/dev/fd"))
    lg.check_pmus_logger(); lg.us_logger_read_recently()
    before = fds()
    for _ in range(300):
        world["clock"].tick(61)
        lg.check_pmus_logger()
        lg.us_logger_read_recently()
    assert fds() <= before
    lg.close_ro()


def iso(t):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def test_a_frozen_kalshi_book_with_no_trades_is_flagged_and_left_out_of_the_report(world):
    w, lg, clock = world, world["lg"], world["clock"]
    setup_nba(w)
    w["k"].books = {"KXNBAGAME-26NOV30SASMIL-SAS": k_book([(0.58, 50)], [(0.40, 50)]),
                    "KXNBAGAME-26NOV30SASMIL-MIL": k_book([(0.36, 50)], [(0.38, 20), (0.37, 30)])}
    w["us"].book = Resp(200, {"marketData": {"bids": [{"px": {"value": "0.30"}, "qty": "100"}],
                                             "offers": [{"px": {"value": "0.32"}, "qty": "15"}], "transactTime": "t"}})
    w["k"].trades = {"KXNBAGAME-26NOV30SASMIL-MIL": [iso(T - 600)], "KXNBAGAME-26NOV30SASMIL-SAS": [iso(T - 600)]}
    lg.relink()
    lg.cycle("in_play")                                    # first sight of the books
    w["us"].events["basketball"][0]["markets"][0]["bestAskQuote"] = q(.40)   # no gap while the book sits frozen
    for _ in range(25):
        clock.tick(3)
        lg.cycle("in_play")
    w["us"].events["basketball"][0]["markets"][0]["bestAskQuote"] = q(.32)   # gap opens against a 75s-old Kalshi book
    clock.tick(3)
    lg.cycle("in_play")
    clock.tick(3)
    lg.cycle("in_play")
    r = {(x["outcome"], x["k_side"]): x for x in rows(w["db"])}[("mil", "yes")]
    assert r["k_stale"] == 1 and r["k_book_age_s"] >= 60 and r["k_trade_age_s"] >= 60
    assert "left out:" in A.report(str(w["db_path"]))


def test_a_moving_kalshi_book_is_not_flagged(world):
    w, lg, clock = world, world["lg"], world["clock"]
    setup_nba(w)
    w["k"].books = {"KXNBAGAME-26NOV30SASMIL-SAS": k_book([(0.58, 50)], [(0.40, 50)]),
                    "KXNBAGAME-26NOV30SASMIL-MIL": k_book([(0.36, 50)], [(0.38, 20), (0.37, 30)])}
    w["us"].book = Resp(200, {"marketData": {"bids": [{"px": {"value": "0.30"}, "qty": "100"}],
                                             "offers": [{"px": {"value": "0.32"}, "qty": "15"}], "transactTime": "t"}})
    lg.relink()
    lg.cycle("in_play")
    clock.tick(3)
    lg.cycle("in_play")
    r = {(x["outcome"], x["k_side"]): x for x in rows(w["db"])}[("mil", "yes")]
    assert r["k_stale"] == 0 and not any(g[0].endswith("/markets/trades") for g in w["k"].gets)


def test_backfill_flags_old_episodes_from_the_trade_tape(tmp_path):
    db = A.ArbDB(str(tmp_path / "arb.db"))
    for i, (tk, ts) in enumerate((("K-1", T), ("K-2", T))):
        db.insert("arb_eps", dict(grp="tennis", us_event=f"e{i}", k_ticker=tk, phase="in_play", ts=ts))
    db.insert("arb_eps", dict(grp="tennis", us_event="p", k_ticker="K-1", phase="pre_match", ts=T))
    db.close()
    k = FakeK()
    k.trades = {"K-1": [iso(T - 300), iso(T - 900)], "K-2": [iso(T - 5)]}
    assert A.backfill_stale(str(tmp_path / "arb.db"), session=k, sleep=lambda s: None) == 2
    c = sqlite3.connect(str(tmp_path / "arb.db"))
    got = dict(c.execute("SELECT k_ticker, k_stale FROM arb_eps WHERE phase='in_play'").fetchall())
    assert got == {"K-1": 1, "K-2": 0} and c.execute("SELECT k_stale FROM arb_eps WHERE phase='pre_match'").fetchone()[0] is None
