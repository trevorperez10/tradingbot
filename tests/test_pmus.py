import math
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import requests

import pmus_cut as C
import pmus_logger as L
import pmus_paper as P
import pmus_quick as Q
import pmus_score as S
from lagtrader import PolyQuote
from polymarket_client import PolyMatch

T = 1_795_700_000.0


def q(rows):
    """rows: (t, us_bid, us_ask, g_bid, g_ask[, live])"""
    return pd.DataFrame([dict(ts=T + r[0], live=r[5] if len(r) > 5 else 1, us_bid=r[1], us_ask=r[2], g_bid=r[3], g_ask=r[4]) for r in rows])


# -- the fixed rule ----------------------------------------------------------------------

def test_rule_constants_are_frozen():
    assert (S.MIN_EDGE, S.MIN_FAIR, S.MAX_G_SPREAD, S.MAX_US_SPREAD) == (0.04, 0.35, 0.04, 0.06)
    assert (S.ARRIVE_S, S.ARRIVE_MAX_S, S.COOLDOWN_S, S.MAX_FILLS) == (1.0, 8.0, 300.0, 20)
    assert (S.MIN_DAYS, S.MIN_MATCHES, S.MAX_DAYS, S.MIN_LEFT, S.MIN_T) == (5.0, 100, 14.0, 0.01, 3.0)
    assert S.FEE == pytest.approx(0.02085)


def test_a_gap_that_lasts_fills_and_is_valued_60s_later():
    s = S.match_signals(q([(0, .59, .60, .69, .71), (1.5, .59, .60, .69, .71), (65, .66, .67, .66, .68)]), 0, 0, T)
    (r,) = s.to_dict("records")
    cost = .60 + S.FEE * .60 * .40
    assert r["side"] == 0 and r["filled"] == 1 and r["fill_ts"] == T + 1.5 and r["fill_cost"] == pytest.approx(cost)
    assert r["edge"] == pytest.approx(.70 / cost - 1) and r["left60"] == pytest.approx(.67 / cost - 1)
    assert r["result_ret"] == pytest.approx(1 / cost - 1)


def test_a_gap_gone_a_second_later_is_an_unfilled_attempt():
    s = S.match_signals(q([(0, .59, .60, .69, .71), (1.5, .69, .70, .69, .71), (65, .69, .70, .69, .71)]), 0, 0, T)
    assert s["filled"].tolist() == [0] and s["left60"].isna().all()


def test_the_poll_under_a_second_later_does_not_count_and_a_late_one_is_too_late():
    s = S.match_signals(q([(0, .59, .60, .69, .71), (.5, .59, .60, .69, .71), (1.6, .69, .70, .69, .71)]), 0, 0, T)
    assert s["filled"].tolist() == [0]
    s = S.match_signals(q([(0, .59, .60, .69, .71), (9, .59, .60, .69, .71)]), 0, 0, T)
    assert s["filled"].tolist() == [0]


def test_side_mapping_when_the_us_long_side_is_global_outcome_1():
    # US long = global outcome 1. Global outcome 0 is at 30%, so outcome 1 is worth 70%; US long asks 0.60.
    s = S.match_signals(q([(0, .59, .60, .29, .31), (1.5, .59, .60, .29, .31)]), 1, 1, T)
    (r,) = s.to_dict("records")
    assert r["side"] == 1 and r["fair"] == pytest.approx(.70) and r["ask"] == pytest.approx(.60) and r["result_ret"] > 0
    # ... and the same prices with the normal mapping make the short side (1 - long bid) of no interest
    assert S.match_signals(q([(0, .59, .60, .59, .61), (1.5, .59, .60, .59, .61)]), 0, 1, T).empty


def test_signals_need_live_tight_books_and_a_likely_side():
    ok = (.59, .60, .69, .71)
    assert len(S.match_signals(q([(0, *ok), (1.5, *ok)]), 0, 0, T)) == 1
    assert S.match_signals(q([(0, *ok, 0), (1.5, *ok, 0)]), 0, 0, T).empty                       # not live
    assert S.match_signals(q([(0, .59, .60, .66, .74)]), 0, 0, T).empty                          # global spread 8c
    assert S.match_signals(q([(0, .50, .60, .69, .71)]), 0, 0, T).empty                          # US spread 10c
    assert S.match_signals(q([(0, .19, .20, .29, .31)]), 0, 0, T).empty                          # a 30% side
    assert S.match_signals(q([(0, .59, .60, .61, .63)]), 0, 0, T).empty                          # gap under 4%


def test_one_attempt_per_side_per_five_minutes():
    rows = [(t * 1.5, .59, .60, .69, .71) for t in range(300)]                                   # 450s of the same gap
    s = S.match_signals(q(rows), 0, 0, T)
    assert len(s) == 2 and s["ts"].diff().iloc[1] >= S.COOLDOWN_S


def test_decided_and_finished_matches_are_valued_not_dropped():
    nan = math.nan
    base = [(0, .59, .60, .69, .71), (1.5, .59, .60, .69, .71)]
    s = S.match_signals(q(base + [(65, .98, .99, .99, nan)]), 0, 0, T)                           # no global ask left
    assert s["left60"].iloc[0] == pytest.approx(.995 / s["fill_cost"].iloc[0] - 1)
    s = S.match_signals(q(base + [(20, .02, .03, .01, .02)]), 0, 1, T)                           # over before 60s: the result
    assert s["left60"].iloc[0] == -1.0
    s = S.match_signals(q(base + [(20, .02, .03, .01, .02)]), 0, None, T)                        # over, result unknown yet
    assert math.isnan(s["left60"].iloc[0])


def test_no_edge_world_scores_about_zero():
    """US asks cost exactly the true chance after the fee; the global feed is the truth plus noise. Every signal is
    global noise, so what is left 60s later must average about zero: the estimator adds nothing of its own."""
    rng, out = np.random.default_rng(3), []
    for m in range(150):
        p, rows = .6, []
        for t in range(400):
            if not .42 < p < .80:
                break
            p += rng.choice([-1, 1]) * .004
            a = p - S.FEE * p * (1 - p)
            g = p + .02 * rng.normal()
            rows.append((t * 2, a - .01, a, g - .005, g + .005))
        e = S.match_signals(q(rows), 0, None, T + m)
        e["cid"] = str(m)
        out.append(e[e["side"] == 0])
    r = S.pooled(pd.concat(out), "left60")
    assert r["buys"] > 150 and abs(r["mean"]) < 3 * r["se"] + .002


def signals(n, left, t0=T, per=1, spread=0.0, start=None):
    rng = np.random.default_rng(1)
    return pd.DataFrame([dict(cid=f"m{i}", side=0, ts=t0 + i * 1000, fair=.7, ask=.6, cost=.605, edge=.15, filled=1, fill_ts=t0 + i * 1000 + 2,
                              fill_ask=.6, fill_cost=.605, left10=left, left60=left + spread * rng.normal(), left300=left, result_ret=0.0,
                              start_ts=t0 + i * 1000) for i in range(n) for _ in range(per)])


def test_verdict_waits_then_passes_or_fails_at_fixed_looks():
    day = 86400
    assert S.verdict(signals(50, .03, spread=.05), T, T + 6 * day)["verdict"] == "collecting"             # too few matches
    good, flat = signals(200, .03, spread=.05), signals(200, .0, spread=.05)
    assert S.verdict(good, T, T + 2 * day)["verdict"] == "collecting"                                     # under 5 days
    v = S.verdict(good, T, T + 6 * day)
    assert v["verdict"] == "PASS" and v["look"] == 1
    assert S.verdict(flat, T, T + 6 * day)["verdict"] == "FAIL"                                           # upper bound under 1%
    noisy = signals(200, .015, spread=.15)                                                                # can't tell yet
    assert S.verdict(noisy, T, T + 6 * day)["verdict"] == "collecting"
    last = S.verdict(noisy, T, T + 15 * day)
    assert last["look"] == 2 and last["verdict"] in ("PASS", "FAIL")


def test_look_1_uses_only_data_up_to_that_moment():
    early = signals(120, .0, spread=.05)                                                                  # flat through look 1 ...
    late = signals(400, .10, t0=T + 6 * 86400).assign(cid=lambda d: "late" + d.cid)                       # ... great afterwards
    v = S.verdict(pd.concat([early, late]), T, T + 12 * 86400)
    assert (v["verdict"], v["look"]) == ("FAIL", 1)


def test_pooled_is_by_buy_not_one_vote_per_match():
    s = pd.concat([signals(1, .40), signals(1, -.04, per=10).assign(cid="b")])                            # +0.40 once, -0.04 ten times
    assert S.pooled(s, "left60")["mean"] == pytest.approx(0.0, abs=1e-12)


def test_both_halves_must_be_positive():
    a, b = signals(150, .10, spread=.01), signals(150, -.02, t0=T + 200_000, spread=.01).assign(cid=lambda d: "b" + d.cid)
    s = pd.concat([a, b])
    assert S.pooled(s, "left60")["t"] > 3 and not S._passes(s)[0]


# -- the logger -------------------------------------------------------------------------------

def us_event(slug, live, a, b, bid="0.6000", ask="0.6200", start="2026-11-25T18:00:00Z", ended=False, kind="esports_match_winner"):
    return {"slug": slug, "title": f"{a} vs. {b}", "live": live, "ended": ended, "startTime": start, "markets": [
        {"slug": "aec-" + slug, "sportsMarketType": kind, "closed": False, "gameStartTime": start,
         "bestBidQuote": {"value": bid, "currency": "USD"} if bid else None, "bestAskQuote": {"value": ask, "currency": "USD"} if ask else None,
         "marketSides": [{"long": True, "team": {"name": a}}, {"long": False, "team": {"name": b}}]}]}


class Resp:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        return self.body


class FakeSession:
    def __init__(self, events):
        self.events, self.calls, self.next = events, [], []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        if self.next:
            return self.next.pop(0)
        if url.endswith("/book"):
            return Resp({"marketData": {"transactTime": "2026-11-25T18:34:42Z", "bids": [{"px": {"value": "0.60"}, "qty": "10"}, {"px": {"value": "0.55"}, "qty": "99"}],
                                        "offers": [{"px": {"value": "0.62"}, "qty": "7.5"}, {"px": {"value": "0.63"}, "qty": "20"}]}})
        darts = "/sports/darts/" in url                    # the gateway lists darts on its own path
        ev = [e for e in self.events if (e["markets"][0]["sportsMarketType"] == "darts_match_winner") == darts]
        return Resp({"events": ev[:params["limit"]]})


class FakePoly:
    def __init__(self, matches):
        self.m, self.result = matches, None

    def upcoming(self, games, now, ahead, back):
        return [m for m in self.m if m.game in games]            # like the real client: only the games asked for

    def _get(self, url, _retries=None, **params):
        return [] if self.result is None else [{"closed": True, "outcomePrices": self.result}]


class FakeClob:
    def __init__(self, books):
        self.b = books

    def books(self, tokens):
        return {t: self.b[t] for t in tokens if t in self.b}


NOW = datetime(2026, 11, 25, 18, 30, tzinfo=timezone.utc)


def pm(cid, a, b, game="cs2"):
    return PolyMatch(condition_id=cid, event_id="e" + cid, slug=cid, title=f"{a} vs {b}", game=game, league="", outcomes=(a, b),
                     token_ids=(cid + "0", cid + "1"), start_time=NOW - timedelta(minutes=30), closed=False, winner=None, volume=0.0)


@pytest.fixture
def setup():
    clock = [NOW.timestamp()]
    events = [us_event("cs2-a-b-2026-11-25", True, "Beta Squad", "Alpha Team"), us_event("cs2-c-d-2026-11-25", False, "Gamma Five", "Delta Six", start="2026-11-25T18:40:00Z")]
    sess = FakeSession(events)
    poly = FakePoly([pm("c1", "Alpha Team", "Beta Squad")])
    clob = FakeClob({"c10": PolyQuote(.40, .42, 1.0), "c11": PolyQuote(.58, .60, 1.0)})
    with L.PmusDB(":memory:") as db:
        lg = L.PmusLogger(db, poly, clob, session=sess, wall=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        yield lg, db, sess, poly, clock


def test_refresh_links_with_the_sides_the_right_way_round(setup):
    lg, db, *_ = setup
    lg.refresh()
    m = db.matches().iloc[0]
    assert m.cid == "c1" and m.slug == "aec-cs2-a-b-2026-11-25" and m.side0 == 1      # US long = Beta Squad = global outcome 1


def test_poll_writes_both_venues_for_live_linked_matches_only(setup):
    lg, db, sess, *_ = setup
    lg.refresh()
    assert lg.poll() == 1
    r = db.quotes("c1").iloc[0]
    assert (r.us_bid, r.us_ask, r.g_bid, r.g_ask, r.live) == (.60, .62, .40, .42, 1)
    assert all("/book" not in u for u, _ in sess.calls)                                # prices never come from the cached book


def test_a_missing_side_is_null_and_outcome_1_fills_in_outcome_0(setup):
    lg, db, sess, *_ = setup
    lg.refresh()
    sess.events[0] = us_event("cs2-a-b-2026-11-25", True, "Beta Squad", "Alpha Team", bid=None, ask="0.0000")
    lg.clob.b["c10"] = PolyQuote(None, None, 1.0)
    lg.poll()
    r = db.quotes("c1").iloc[0]
    assert math.isnan(r.us_bid) and math.isnan(r.us_ask) and r.g_bid == pytest.approx(.40) and r.g_ask == pytest.approx(.42)


def test_a_429_pauses_polling_for_retry_after(setup):
    lg, db, sess, _, clock = setup
    lg.refresh()
    sess.next = [Resp({}, 429, {"Retry-After": "7"})]
    lg._try(lg.poll, "poll")
    assert lg.limited == 1 and lg.errors == 1 and lg.pause_until == clock[0] + 7


def test_the_page_grows_when_live_matches_fill_it(setup):
    lg, db, sess, *_ = setup
    lg.page = 1
    lg.refresh(); lg.poll()
    assert lg.page == 2


def test_run_survives_errors_and_records_status(setup):
    lg, db, sess, poly, clock = setup
    real = poly.upcoming
    poly.upcoming = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
    lg.run(20)
    assert lg.errors >= 1 and db.status()["errors"] >= 1
    poly.upcoming, lg._refreshed = real, -1e18
    lg.run(30)
    st = db.status()
    assert st["polls"] >= 15 and st["linked"] == 1 and st["started_ts"] < clock[0] - 45   # day 0 isn't reset by a restart


def test_sizes_come_from_the_book_with_its_own_time(setup):
    lg, db, *_ = setup
    lg.refresh(); lg.poll(); lg.sample_size()
    r = db.sizes().iloc[0]
    assert (r.bid, r.bid_size, r.ask, r.ask_size, r.ask_2c, r.bid_2c) == (.60, 10, .62, 7.5, 27.5, 10) and r.book_ts.startswith("2026-11-25T18:34")


def test_housekeeping_scores_and_settles(setup):
    lg, db, sess, poly, clock = setup
    lg.refresh()
    db.add_quotes([(clock[0] + t, clock[0] + t, "c1", 1, .49, .50, .39, .41) for t in (0, 1.5, 3)])   # outcome 1 worth .60, US long asks .50
    lg.housekeeping()
    s = db.signals()
    assert len(s) == 1 and s.side.iloc[0] == 1 and s.filled.iloc[0] == 1 and math.isnan(s.result_ret.iloc[0])
    clock[0] += 5 * 3600
    poly.result = '["0", "1"]'
    lg.housekeeping()
    assert db.matches().result.iloc[0] == 1 and db.signals().result_ret.iloc[0] > 0.9 and len(db.signals()) == 1
    assert db.due_for_scoring(clock[0]) == []


def test_gamma_result_reads_winner_void_and_open():
    g = L.gamma_result
    assert g({"closed": True, "outcomePrices": '["1", "0"]'}) == 0 and g({"closed": True, "outcomePrices": '["0.5", "0.5"]'}) == -1
    assert g({"closed": False, "outcomePrices": '["1", "0"]'}) is None and g({"closed": True}) is None


def test_report_reads_the_database(setup):
    lg, db, _, _, clock = setup
    assert "hasn't run" in L.report(db, clock[0])
    lg.refresh(); lg.poll(); lg.status()
    assert "verdict: collecting" in L.report(db, clock[0])


def test_the_logger_cannot_trade():
    src = "".join(Path(m.__file__).read_text() for m in (L, S, P, Q, C))
    assert ".post(" not in src and "portfolio" not in src and "/orders" not in src and "KALSHI" not in src


# -- the paper account --------------------------------------------------------------------------

def fills(rows):
    """rows: (cid, side, t, price)"""
    return pd.DataFrame([dict(cid=c, side=s, ts=T + t, fair=.7, ask=p, cost=S.cost_of(p), edge=.1, filled=1, fill_ts=T + t, fill_ask=p, fill_cost=S.cost_of(p),
                              left10=0., left60=0., left300=0., result_ret=0., start_ts=T) for c, s, t, p in rows])


def book(rows):
    """rows: (cid, t, bid, bid_size, ask, ask_size[, seconds the book was old when read])"""
    return pd.DataFrame([dict(ts=T + r[1], cid=r[0], book_ts=datetime.fromtimestamp(T + r[1] - (r[6] if len(r) > 6 else 2), timezone.utc).isoformat(), bid=r[2], bid_size=r[3],
                              ask=r[4], ask_size=r[5], bid_2c=0., ask_2c=0.) for r in rows], columns=["ts", "cid", "book_ts", "bid", "bid_size", "ask", "ask_size", "bid_2c", "ask_2c"])


def games(*rows):
    return pd.DataFrame([dict(cid=c, side0=s, result=r, result_ts=None if t is None else T + t) for c, s, r, t in rows])


def test_paper_rules_are_frozen():
    assert (P.BANKROLL, P.MATCH_CAP, P.MAX_CONTRACTS, P.FALLBACK) == (1000.0, 50.0, 25, 3)
    assert (P.SIZE_BEFORE_S, P.SIZE_AFTER_S, P.MAX_BOOK_AGE_S) == (60.0, 15.0, 60.0)
    assert (P.LOOKS, P.MAX_DAYS, P.T_EARLY, P.T_LAST) == ((300, 600, 1000), 60.0, 3.0, 2.5)


def test_a_paper_trade_buys_what_was_on_offer_and_settles():
    t = P.ledger(fills([("a", 0, 0, .60)]), book([("a", 1, .55, 99, .60, 7.8)]), games(("a", 0, 0, 5000)))
    (r,) = t.to_dict("records")
    each = .60 + 0.0695 * .3 * .6 * .4
    assert r["contracts"] == 7 and r["cost"] == pytest.approx(7 * each) and r["size_seen"] == 7.8      # whole contracts only
    assert r["status"] == "settled" and r["pnl"] == pytest.approx(7 - 7 * each) and r["pnl_full"] == pytest.approx(7 - 7 * (.60 + 0.0695 * .24))
    lost = P.ledger(fills([("a", 0, 0, .60)]), book([("a", 1, .55, 99, .60, 7)]), games(("a", 0, 1, 5000)))
    assert lost.pnl.iloc[0] == pytest.approx(-7 * each)
    void = P.ledger(fills([("a", 0, 0, .60)]), book([("a", 1, .55, 99, .60, 7)]), games(("a", 0, -1, 5000)))
    assert void.payout.iloc[0] == pytest.approx(3.5)
    assert P.ledger(fills([("a", 0, 0, .60)]), book([]), games(("a", 0, None, None))).status.tolist() == ["open"]


def test_the_other_side_takes_the_long_bids():
    # side 1 with side0 = 0 buys the US short side: price .40 = 1 - long bid .60, size = the bid's size
    assert P.ledger(fills([("a", 1, 0, .40)]), book([("a", 1, .60, 9, .63, 50)]), games(("a", 0, 1, 99))).contracts.iloc[0] == 9
    assert P.ledger(fills([("a", 1, 0, .63)]), book([("a", 1, .60, 9, .63, 12)]), games(("a", 1, 1, 99))).contracts.iloc[0] == 12   # side0 = 1


def test_size_fallbacks():
    f, g = fills([("a", 0, 0, .60)]), games(("a", 0, 0, 99))
    n = lambda b: (lambda t: 0 if t.empty else int(t.contracts.iloc[0]))(P.ledger(f, book(b), g))
    assert n([]) == 3                                                   # nothing read
    assert n([("a", -61, .5, 9, .60, 9)]) == 3 and n([("a", 16, .5, 9, .60, 9)]) == 3       # too early / too late
    assert n([("a", 1, .5, 9, .60, 9, 90)]) == 3                        # a stale cached book
    assert n([("a", 1, .5, 9, .62, 9)]) == 0                            # the book says that price was gone
    assert n([("a", 1, .5, 9, .60, 400)]) == 25                         # never more than 25
    assert n([("a", -20, .5, 9, .60, 5), ("a", 2, .5, 9, .60, 8)]) == 8 # the nearest reading
    assert n([("b", 1, .5, 9, .60, 9)]) == 3                            # another match's book doesn't count


def test_match_cap_counts_both_sides_and_frees_at_the_result():
    rows = [("a", 0, i * 400, .60) for i in range(4)] + [("a", 1, 1700, .50)]
    t = P.ledger(fills(rows), book([("a", r[2] + 1, .50, 25, .60, 25) for r in rows]), games(("a", 0, 0, 90000)))
    assert t.cost.sum() <= 50 + 1e-9 and t.cost.sum() > 47
    late = P.ledger(fills(rows + [("a", 0, 5000, .60)]), book([("a", r[2] + 1, .50, 25, .60, 25) for r in rows + [("a", 0, 5000, .60)]]), games(("a", 0, 0, 4000)))
    assert late.ts.max() == T + 5000                                    # the result at 4000s freed the cap


def test_cash_never_goes_negative_and_comes_back_only_when_results_are_known():
    cids = [f"m{i}" for i in range(80)]
    f = fills([(c, 0, i * 10, .60) for i, c in enumerate(cids)])
    b = book([(c, i * 10 + 1, .5, 25, .60, 25) for i, c in enumerate(cids)])
    none = P.ledger(f, b, games(*[(c, 0, 0, 1e6) for c in cids]))
    assert none.cost.sum() <= 1000 + 1e-6 and none.cost.sum() > 980
    back = P.ledger(f, b, games(*[(c, 0, 0, 100.0) for c in cids]))     # results known early: cash recycles
    assert len(back) == 80
    run = back.sort_values("ts")
    assert (1000 - run.cost.cumsum() + run.payout.cumsum()).min() > 0


def test_no_look_ahead_a_later_result_never_changes_earlier_trades():
    rows = [(f"m{i}", 0, i * 100, .60) for i in range(30)]
    b = book([(r[0], r[2] + 1, .5, 25, .60, 25) for r in rows])
    known = games(*[(r[0], 0, 0, r[2] + 50) if i < 10 else (r[0], 0, None, None) for i, r in enumerate(rows)])
    more = games(*[(r[0], 0, i % 2, r[2] + 50) if i < 10 else (r[0], 0, i % 2, 9e5) for i, r in enumerate(rows)])
    a, c = P.ledger(fills(rows), b, known), P.ledger(fills(rows), b, more)
    assert a.contracts.tolist()[:11] == c.contracts.tolist()[:11]


def paper(n, roi, sd=.3, t0=T):
    rng = np.random.default_rng(2)
    return pd.DataFrame([dict(cid=f"m{i}", side=0, ts=t0 + i, price=.6, contracts=10, cost=6., fee=.03, full_cost=6.1, size_seen=10., size_age=1., status="settled",
                              result_ts=t0 + i + 100, payout=0., pnl=6 * (roi + sd * rng.normal()), pnl_full=0., start_ts=t0 + i) for i in range(n)])


def test_paper_verdict_looks():
    assert P.verdict(paper(299, .2), T, T + 86400)["verdict"] == "collecting"
    v = P.verdict(paper(300, .2), T, T + 86400)
    assert (v["verdict"], v["look"]) == ("PASS", 300)
    assert P.verdict(paper(300, -.2), T, T + 86400)["verdict"] == "FAIL"
    assert P.verdict(paper(700, .0), T, T + 86400)["verdict"] == "collecting"
    assert P.verdict(paper(1000, .0), T, T + 86400)["verdict"] == "FAIL"                    # the last look must pass
    assert P.verdict(paper(150, .0), T, T + 61 * 86400)["verdict"] == "FAIL"                # ... or the clock runs out
    early_fail = pd.concat([paper(300, -.2), paper(900, .9, t0=T + 5000).assign(cid=lambda d: "z" + d.cid)])
    assert P.verdict(early_fail, T, T + 86400)["verdict"] == "FAIL"                         # look 1 is not redone with later data


def test_paper_stats_are_pooled_by_dollars():
    t = paper(2, 0., sd=0.).assign(cost=[10., 1000.], pnl=[10., -10.])
    assert P.stats(t)["roi"] == pytest.approx(0.0)


def test_a_gap_reads_the_book_once_and_the_account_trades_it(setup):
    lg, db, sess, poly, clock = setup
    lg.refresh()
    lg.clob.b = {"c10": PolyQuote(.29, .31, 1.0), "c11": PolyQuote(.69, .71, 1.0)}     # global outcome 1 is worth 70%; US long (outcome 1) asks 62c
    for _ in range(4):
        lg.poll()
        clock[0] += 1.5
    assert sum("/book" in u for u, _ in sess.calls) == 1                               # one read for the gap, not one per poll
    clock[0] += 10
    lg.housekeeping()
    t = db.paper()
    assert len(t) == 1 and t.side.iloc[0] == 1 and t.price.iloc[0] == pytest.approx(.62) and t.status.iloc[0] == "open"
    clock[0] += 5 * 3600
    poly.result = '["0", "1"]'
    lg.housekeeping()
    t = db.paper()
    assert t.status.iloc[0] == "settled" and t.pnl.iloc[0] > 0 and "paper account: 1 trades" in L.report(db, clock[0])


def test_no_book_read_without_a_gap_or_right_after_another(setup):
    lg, db, sess, _, clock = setup
    lg.refresh(); lg.poll()
    assert not any("/book" in u for u, _ in sess.calls)
    lg.clob.b = {"c10": PolyQuote(.29, .31, 1.0), "c11": PolyQuote(.69, .71, 1.0)}
    lg._sized = clock[0] - 1
    lg.poll()
    assert not any("/book" in u for u, _ in sess.calls)


def test_an_old_database_gains_the_result_time_column(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE pmus_matches (cid TEXT PRIMARY KEY, slug TEXT NOT NULL, game TEXT NOT NULL, title TEXT, name0 TEXT, name1 TEXT, side0 INTEGER NOT NULL, start_ts REAL, result INTEGER, scored_ts REAL)")
    con.commit(); con.close()
    with L.PmusDB(path) as db:
        assert "result_ts" in db.matches().columns


# -- the quick-sell account ---------------------------------------------------------------------

def test_quick_rules_are_frozen():
    assert (Q.HOLD_S, Q.ORDER_S, Q.GIVE_UP_S, Q.SETTLE_S) == (180.0, 1.0, 240.0, 21600.0) and (Q.THIN, Q.BLIND) == (0.02, 0.01)
    assert (Q.LOOKS, Q.MIN_DAYS, Q.MAX_DAYS, Q.MIN_ROI, Q.T_EARLY, Q.T_LAST) == ((100, 200), 3.0, 14.0, 0.01, 3.0, 2.5)


def polls(*rows):
    return q([(t, b, a, .7, .71, *live) for t, b, a, *live in rows])


def test_sells_at_the_first_bid_181s_after_the_buy():
    f = fills([("a", 0, 2, .60)])
    e = Q.exits(polls((0, .59, .60), (2, .59, .60), (182, .63, .64), (183.5, .64, .65), (300, .7, .71)), 0, f)
    assert e.sell_ts.tolist() == [T + 183.5] and e.bid.tolist() == [.64]             # 182 is under 181s after 2
    short = Q.exits(polls((0, .59, .60), (183.5, .36, .37), (300, .3, .31)), 0, fills([("a", 1, 2, .41)]))
    assert short.bid.iloc[0] == pytest.approx(.63)                                   # selling the US short side: 1 - long ask
    flip = Q.exits(polls((0, .59, .60), (183.5, .36, .37), (300, .3, .31)), 1, fills([("a", 1, 2, .41)]))
    assert flip.bid.iloc[0] == pytest.approx(.36)                                    # side0 = 1: outcome 1 is the US long side


def test_waits_for_a_bid_then_holds():
    nan, f = math.nan, fills([("a", 0, 0, .60)])
    later = Q.exits(polls((0, .59, .60), (182, nan, .64), (190, .62, .63), (300, .6, .61)), 0, f)
    assert later.sell_ts.tolist() == [T + 190]
    dead = Q.exits(polls((0, .59, .60), (182, .62, .63, 0), (200, nan, .64), (400, .62, .63)), 0, f)
    assert len(dead) == 1 and math.isnan(dead.bid.iloc[0])                           # not live, then no bid: held
    assert Q.exits(polls((0, .59, .60), (100, .59, .60)), 0, f).empty                # too early to say


def quick(f, b, g, e, start=T - 1):
    ex = pd.DataFrame([dict(cid=c, side=s, fill_ts=T + t, sell_ts=T + st, bid=bd) for c, s, t, st, bd in e], columns=Q.EXIT_COLS)
    return Q.ledger(f, b, g, ex, start)


def test_a_quick_trade_pays_both_fees():
    t = quick(fills([("a", 0, 0, .60)]), book([("a", 1, .55, 9, .60, 10), ("a", 182, .65, 40, .67, 9)]), games(("a", 0, None, None)), [("a", 0, 0, 182, .65)])
    (r,) = t.to_dict("records")
    buy, sell = .60 + S.FEE * .24, .65 - S.FEE * .65 * .35
    assert r["status"] == "sold" and r["contracts"] == 10 and r["pnl"] == pytest.approx(10 * (sell - buy))
    assert r["pnl_full"] == pytest.approx(10 * ((.65 - S.FULL_FEE * .65 * .35) - (.60 + S.FULL_FEE * .24)))


def test_thin_or_unknown_bids_cost_more():
    f, g, e = fills([("a", 0, 0, .60)]), games(("a", 0, None, None)), [("a", 0, 0, 182, .65)]
    net = lambda p: p - S.FEE * p * (1 - p)
    thin = quick(f, book([("a", 1, .55, 9, .60, 10), ("a", 182, .65, 4, .67, 9)]), g, e)
    assert thin.payout.iloc[0] == pytest.approx(4 * net(.65) + 6 * net(.63)) and thin.bid_seen.iloc[0] == 4
    blind = quick(f, book([("a", 1, .55, 9, .60, 10)]), g, e)
    assert blind.payout.iloc[0] == pytest.approx(10 * net(.64))
    gone = quick(f, book([("a", 1, .55, 9, .60, 10), ("a", 182, .62, 40, .67, 9)]), g, e)            # the book's bid is under ours
    assert gone.payout.iloc[0] == pytest.approx(10 * net(.63))


def test_selling_the_short_side_reads_the_long_asks_size():
    t = quick(fills([("a", 1, 0, .40)]), book([("a", 1, .60, 10, .63, 9), ("a", 182, .50, 3, .54, 6)]), games(("a", 0, None, None)), [("a", 1, 0, 182, .46)])
    assert t.contracts.iloc[0] == 10 and t.bid_seen.iloc[0] == 6                      # 1 - .54 = .46, 6 contracts


def test_no_bid_or_an_early_end_is_held_to_the_result_and_counted():
    f, b = fills([("a", 0, 0, .60)]), book([("a", 1, .55, 9, .60, 10)])
    lost = quick(f, b, games(("a", 0, 1, 5000)), [("a", 0, 0, 240, math.nan)])
    assert lost.status.tolist() == ["held"] and lost.pnl.iloc[0] == pytest.approx(-10 * (.60 + S.FEE * .24))
    ended = quick(f, b, games(("a", 0, 1, 5000)), [])                                 # the match ended before the sale: no exit row at all
    assert ended.status.tolist() == ["held"] and ended.pnl.iloc[0] < 0
    assert quick(f, b, games(("a", 0, None, None)), []).status.tolist() == ["open"]


def test_only_matches_starting_after_setup_count():
    f = pd.concat([fills([("old", 0, 0, .60)]), fills([("new", 0, 0, .60)]).assign(start_ts=T + 100)])
    t = quick(f, book([]), games(("old", 0, 0, 9), ("new", 0, 0, 9)), [], start=T + 50)
    assert t.cid.tolist() == ["new"]


def test_selling_frees_the_cap_and_cash():
    rows = [("a", 0, i * 400, .60) for i in range(6)]
    b = book([("a", r[2] + 1, .59, 99, .60, 25) for r in rows])
    t = quick(fills(rows), b, games(("a", 0, None, None)), [("a", 0, r[2], r[2] + 182, .62) for r in rows])
    assert len(t) == 6 and (t.contracts == 25).all()                                  # each sold before the next buy
    held = quick(fills(rows), b, games(("a", 0, 0, 9e6)), [])
    assert held.cost.sum() <= 50 + 1e-9


def qt(n, roi, sd=.1, t0=T):
    rng = np.random.default_rng(4)
    return pd.DataFrame([dict(cid=f"m{i}", side=0, ts=t0 + i, price=.6, contracts=10, cost=6., full_cost=6.1, size_seen=10., status="sold", exit_ts=t0 + i + 182, bid=.6, bid_seen=9.,
                              payout=6., payout_full=6., pnl=6 * (roi + sd * rng.normal()), pnl_full=0., start_ts=t0 + i) for i in range(n)])


def test_quick_verdict_looks():
    day = 86400
    assert Q.verdict(qt(99, .05), T, T + 10 * day)["verdict"] == "collecting"
    assert Q.verdict(qt(150, .05), T, T + 2 * day)["verdict"] == "collecting"                       # under 3 days
    assert Q.verdict(qt(150, .05), T, T + 3 * day + 3600)["verdict"] == "collecting"                # trades still settling
    v = Q.verdict(qt(150, .05), T, T + 3 * day + 7 * 3600)
    assert (v["verdict"], v["look"]) == ("PASS", 100)
    assert Q.verdict(qt(150, -.05), T, T + 4 * day)["verdict"] == "FAIL"
    assert Q.verdict(qt(150, .008, sd=.2), T, T + 4 * day)["verdict"] == "collecting"
    assert Q.verdict(qt(250, .008, sd=.2), T, T + 4 * day)["verdict"] == "FAIL"                     # the last look must pass
    assert Q.verdict(qt(60, .001, sd=.2), T, T + 15 * day)["verdict"] == "FAIL"                     # ... or time runs out


def test_a_losing_held_trade_is_in_the_look_even_though_it_settled_later():
    t = qt(150, .05)
    t.loc[:60, ["status", "pnl"]] = ["held", -6.0]
    t.loc[:60, "exit_ts"] = t.loc[:60, "ts"] + 4 * 3600
    v = Q.verdict(t, T, T + 4 * 86400)
    assert v["verdict"] == "FAIL"


def test_logger_records_exits_reads_the_book_for_the_sale_and_ignores_old_matches(setup):
    lg, db, sess, poly, clock = setup
    db.quick_start(clock[0] - 3600)                                                   # the match (started 30 min ago, not logged yet) counts
    db.quick_start(clock[0])                                                          # set once only
    assert db.quick_start() == clock[0] - 3600
    lg.refresh()
    lg.clob.b = {"c10": PolyQuote(.29, .31, 1.0), "c11": PolyQuote(.69, .71, 1.0)}
    for _ in range(200):
        lg.poll()
        clock[0] += 1.5
    assert sum("/book" in u for u, _ in sess.calls) >= 2                              # at the gap and for the sale
    lg.housekeeping()
    assert len(db.exits()) >= 1 and db.exits().bid.iloc[0] == pytest.approx(.60)
    t = db.quick()
    assert t.status.iloc[0] == "sold" and t.bid.iloc[0] == pytest.approx(.60) and "quick-sell account" in L.report(db, clock[0])
    with L.PmusDB(":memory:") as fresh:
        assert fresh.rebuild_quick().empty and fresh.quick_start() is None


def test_a_rescheduled_match_that_was_already_logged_does_not_count():
    f = pd.concat([fills([("moved", 0, 0, .60)]), fills([("new", 0, 0, .60)])]).assign(start_ts=T + 100)   # both now scheduled after setup
    g, seen = games(("moved", 0, 0, 9), ("new", 0, 0, 9)), {"moved": T - 600, "new": T + 60}
    ex = pd.DataFrame(columns=Q.EXIT_COLS)
    assert Q.ledger(f, book([]), g, ex, T + 50, first_seen=seen).cid.tolist() == ["new"]
    assert Q.preview(f, book([]), g, ex, T + 50, first_seen=seen).cid.tolist() == ["moved"]
    assert Q.ledger(f, book([]), g, ex, T + 50, first_seen={}).empty                                      # never seen: doesn't count


def test_preview_and_counted_never_overlap_and_the_preview_has_its_own_money(setup):
    lg, db, sess, poly, clock = setup
    lg.refresh()
    lg.clob.b = {"c10": PolyQuote(.29, .31, 1.0), "c11": PolyQuote(.69, .71, 1.0)}
    for _ in range(200):
        lg.poll()
        clock[0] += 1.5
    db.quick_start(clock[0])                                      # set up after the match was logged
    lg.housekeeping()
    assert db.quick().empty and len(db.quick(preview=True)) >= 1 and db.quick(preview=True).status.iloc[0] == "sold"
    assert "quick-sell account (3 min): 0 trades" in L.report(db, clock[0])
    assert Q.verdict(db.quick(), db.quick_start(), clock[0])["matches"] == 0


# -- the cut-losers account ---------------------------------------------------------------------

def test_cut_rules_are_frozen():
    assert (C.LOOKS, C.MIN_DAYS, C.MAX_DAYS, C.MIN_ROI, C.T_EARLY, C.T_LAST) == ((150, 300), 7.0, 30.0, 0.0, 3.0, 2.5)


def cut(f, b, g, e, start=T - 1):
    ex = pd.DataFrame([dict(cid=c, side=s, fill_ts=T + t, sell_ts=T + st, bid=bd) for c, s, t, st, bd in e], columns=Q.EXIT_COLS)
    return C.ledger(f, b, g, ex, start)


def test_a_loser_at_3_minutes_is_sold_and_a_winner_is_held():
    f, b = fills([("a", 0, 0, .60)]), book([("a", 1, .55, 9, .60, 10), ("a", 182, .55, 40, .70, 9)])
    lose = cut(f, b, games(("a", 0, 0, 9000)), [("a", 0, 0, 182, .55)])                 # bid .55 < cost: cut, even though it won later
    net = .55 - S.FEE * .55 * .45
    assert lose.status.tolist() == ["sold"] and lose.pnl.iloc[0] == pytest.approx(10 * (net - (.60 + S.FEE * .24)))
    win = cut(f, book([("a", 1, .55, 9, .60, 10)]), games(("a", 0, 1, 9000)), [("a", 0, 0, 182, .66)])   # in profit: held, and it lost
    assert win.status.tolist() == ["held"] and win.pnl.iloc[0] == pytest.approx(-10 * (.60 + S.FEE * .24))
    assert cut(f, b, games(("a", 0, None, None)), [("a", 0, 0, 182, .66)]).status.tolist() == ["open"]
    nobid = cut(f, b, games(("a", 0, 0, 9000)), [("a", 0, 0, 240, math.nan)])
    assert nobid.status.tolist() == ["held"] and nobid.pnl.iloc[0] > 0


def test_cut_decision_uses_the_bid_after_fee_against_the_cost():
    f = fills([("a", 0, 0, .60)])
    each = .60 + S.FEE * .24
    held = cut(f, book([]), games(("a", 0, 1, 9000)), [("a", 0, 0, 182, .62)])        # .62 - fee > cost: held
    sold = cut(f, book([]), games(("a", 0, 1, 9000)), [("a", 0, 0, 182, .60)])        # .60 - fee < cost: cut
    assert held.status.tolist() == ["held"] and sold.status.tolist() == ["sold"]


def test_cut_counts_only_new_matches_and_previews_the_rest():
    f = pd.concat([fills([("old", 0, 0, .60)]), fills([("new", 0, 0, .60)]).assign(start_ts=T + 100)])
    g, ex = games(("old", 0, 0, 9), ("new", 0, 0, 9)), pd.DataFrame(columns=Q.EXIT_COLS)
    assert C.ledger(f, book([]), g, ex, T + 50, first_seen={"old": T - 9, "new": T + 60}).cid.tolist() == ["new"]
    assert C.preview(f, book([]), g, ex, T + 50, first_seen={"old": T - 9, "new": T + 60}).cid.tolist() == ["old"]


def test_cut_verdict_looks():
    day = 86400
    assert C.verdict(qt(149, .2), T, T + 10 * day)["verdict"] == "collecting"
    assert C.verdict(qt(200, .2), T, T + 6 * day)["verdict"] == "collecting"                        # under 7 days
    v = C.verdict(qt(200, .2), T, T + 8 * day)
    assert (v["verdict"], v["look"]) == ("PASS", 150)
    assert C.verdict(qt(200, -.2), T, T + 8 * day)["verdict"] == "FAIL"
    assert C.verdict(qt(320, .0, sd=.2), T, T + 8 * day)["verdict"] == "FAIL"                       # the last look must pass
    assert C.verdict(qt(100, .01, sd=.3), T, T + 31 * day)["verdict"] == "FAIL"


def test_quick_sell_is_unchanged_by_the_cut_option():
    f, b = fills([("a", 0, 0, .60)]), book([("a", 1, .55, 9, .60, 10)])
    assert quick(f, b, games(("a", 0, 1, 9000)), [("a", 0, 0, 182, .66)]).status.tolist() == ["sold"]


def test_logger_sets_up_and_reports_the_cut_account(setup):
    lg, db, sess, poly, clock = setup
    db.cut_start(clock[0] - 3600)
    lg.refresh()
    lg.clob.b = {"c10": PolyQuote(.29, .31, 1.0), "c11": PolyQuote(.69, .71, 1.0)}
    for _ in range(200):
        lg.poll()
        clock[0] += 1.5
    lg.housekeeping()
    t = db.cut()                                                                      # bought at .62, bid .60 three minutes later: cut
    assert len(t) >= 1 and t.status.iloc[0] == "sold" and "cut-losers account" in L.report(db, clock[0])
    db.cut_start(clock[0])
    assert db.cut_start() < clock[0] - 3000                                            # set once


def test_minor_esports_are_logged_but_kept_out_of_every_verdict():
    clock = [NOW.timestamp()]
    events = [us_event("cs2-a-b-2026-11-25", True, "Beta Squad", "Alpha Team"), us_event("r6-e-f-2026-11-25", True, "Foxtrot Gaming", "Echo Esports")]
    poly = FakePoly([pm("c1", "Alpha Team", "Beta Squad"), pm("r1", "Echo Esports", "Foxtrot Gaming", game="r6")])
    clob = FakeClob({"c10": PolyQuote(.40, .42, 1.0), "c11": PolyQuote(.58, .60, 1.0), "r10": PolyQuote(.40, .42, 1.0), "r11": PolyQuote(.58, .60, 1.0)})
    with L.PmusDB(":memory:") as db:
        lg = L.PmusLogger(db, poly, clob, session=FakeSession(events), wall=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        lg.refresh()
        assert {m["game"] for m in lg.links.values()} == {"cs2", "r6"}
        for cid in ("c1", "r1"):
            db.add_quotes([(clock[0] + t, clock[0] + t, cid, 1, .49, .50, .39, .41) for t in (0, 1.5, 3)])
        lg.housekeeping()
        assert set(db.signals().cid) == {"c1"} and set(db.signals(extra=True).cid) == {"r1"}
        assert set(db.paper().cid) <= {"c1"}
        assert "minor esports" in L.report(db, clock[0]) and "1 signals on 1 matches" in L.report(db, clock[0])



def test_one_side_account_skips_the_other_team_until_the_result():
    sig = fills([("m", 0, 0, .50), ("m", 1, 10, .40), ("m", 0, 20, .50), ("n", 1, 5, .40)])
    g = games(("m", 0, 0, 100), ("n", 0, 1, 100))
    both, one = P.ledger(sig, book([]), g), P.ledger(sig, book([]), g, one_side=True)
    assert list(both["side"]) == [0, 1, 1, 0] and list(one.sort_values("ts")["side"]) == [0, 1, 0]
    assert set(zip(one.cid, one.side)) == {("m", 0), ("n", 1)}
    later = fills([("m", 0, 0, .50), ("m", 1, 200, .40)])            # the first result is known by then
    assert list(P.ledger(later, book([]), g, one_side=True)["side"]) == [0, 1]


def test_darts_are_logged_from_their_own_us_path_and_kept_out_of_verdicts():
    clock = [NOW.timestamp()]
    events = [us_event("cs2-a-b-2026-11-25", True, "Beta Squad", "Alpha Team"),
              us_event("modus-gw-kw-2026-11-25", True, "Keane Barry", "Gian van Veen", kind="darts_match_winner")]
    poly = FakePoly([pm("c1", "Alpha Team", "Beta Squad"), pm("d1", "Gian van Veen", "Keane Barry", game="modus")])
    clob = FakeClob({"c10": PolyQuote(.40, .42, 1.0), "c11": PolyQuote(.58, .60, 1.0), "d10": PolyQuote(.40, .42, 1.0), "d11": PolyQuote(.58, .60, 1.0)})
    with L.PmusDB(":memory:") as db:
        sess = FakeSession(events)
        lg = L.PmusLogger(db, poly, clob, session=sess, wall=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        lg.refresh()
        assert {m["game"] for m in lg.links.values()} == {"cs2", "modus"} and "modus" in L.EXTRA_GAMES
        assert lg.poll() == 2 and any("/sports/darts/" in u for u, _ in sess.calls)
        for cid in ("c1", "d1"):
            db.add_quotes([(clock[0] + t, clock[0] + t, cid, 1, .49, .50, .39, .41) for t in (0, 1.5, 3)])
        lg.housekeeping()
        assert set(db.signals().cid) == {"c1"} and set(db.signals(extra=True).cid) == {"d1"}
        assert "darts (modus/pdcdarts; in no verdict): 1 signals on 1 matches" in L.report(db, clock[0])


def test_pre_match_rows_go_to_their_own_tables_and_never_into_the_frozen_log():
    clock = [NOW.timestamp()]
    later = NOW + timedelta(hours=6)
    events = [us_event("cs2-a-b-2026-11-25", True, "Beta Squad", "Alpha Team"),
              us_event("cs2-e-f-2026-11-26", False, "Foxtrot Gaming", "Echo Esports", bid="0.3400", ask="0.3600",
                       start=later.strftime("%Y-%m-%dT%H:%M:%SZ"))]
    future = PolyMatch(condition_id="p1", event_id="ep1", slug="p1", title="Echo Esports vs Foxtrot Gaming", game="cs2", league="",
                       outcomes=("Echo Esports", "Foxtrot Gaming"), token_ids=("p10", "p11"), start_time=later, closed=False, winner=None, volume=0.0)
    poly = FakePoly([pm("c1", "Alpha Team", "Beta Squad"), future])
    # global: Echo 0.40/0.42 -> Foxtrot (US long) 0.59 fair vs US ask 0.36: a pre-match gap
    clob = FakeClob({"c10": PolyQuote(.40, .42, 1.0), "c11": PolyQuote(.58, .60, 1.0), "p10": PolyQuote(.40, .42, 1.0), "p11": PolyQuote(.58, .60, 1.0)})
    with L.PmusDB(":memory:") as db:
        sess = FakeSession(events)
        lg = L.PmusLogger(db, poly, clob, session=sess, wall=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
        lg.refresh()
        assert lg.poll() == 1 and set(db.recent(0).cid) == {"c1"}                 # the in-play log is unchanged
        assert lg.poll_pre() == 1
        q = db.pre_quotes()
        assert list(q.cid) == ["p1"] and (q.us_bid.iloc[0], q.us_ask.iloc[0], q.g_bid.iloc[0]) == (.34, .36, .40)
        assert db.conn.execute("SELECT COUNT(*) FROM pmus_pre_sizes WHERE cid = 'p1'").fetchone()[0] == 1
        assert db.conn.execute("SELECT COUNT(*) FROM pmus_sizes WHERE cid = 'p1'").fetchone()[0] == 0
        clock[0] += 20
        lg.poll_pre()
        assert db.conn.execute("SELECT COUNT(*) FROM pmus_pre_sizes").fetchone()[0] == 1      # one book read per match per 10 min
        lg.housekeeping()
        assert "p1" not in set(db.signals().cid) and "pre-match log" in L.report(db, clock[0])


def test_pre_match_rule_constants_are_frozen():
    import pmus_pre_paper as PP
    assert (PP.MIN_EDGE, PP.MIN_FAIR, PP.MAX_G_SPREAD, PP.MAX_US_SPREAD) == (0.04, 0.35, 0.04, 0.06)
    assert (PP.ARRIVE_S, PP.ARRIVE_MAX_S, PP.COOLDOWN_S, PP.MAX_FILLS) == (5.0, 40.0, 300.0, 20)
    assert (PP.LOOKS, PP.MAX_DAYS, PP.T_EARLY, PP.T_LAST) == ((150, 300, 500), 45.0, 3.0, 2.5)
    assert PP.REBATE_UNTIL == datetime(2027, 1, 1, tzinfo=timezone.utc).timestamp()


def test_pre_match_signal_fills_on_the_next_row_and_the_fee_rises_in_january():
    import pmus_pre_paper as PP
    def rows(t0):
        return pd.DataFrame([dict(ts=t0 + t, us_bid=.59, us_ask=.60, g_bid=.69, g_ask=.71) for t in (0, 15, 30)])
    s = PP.pre_signals(rows(T), 0, T + 3600)
    (r,) = s[s.filled == 1].to_dict("records")
    assert r["side"] == 0 and r["fill_ts"] == T + 15 and r["fill_ask"] == .60
    assert PP.fee_at(PP.REBATE_UNTIL - 1) == pytest.approx(0.02085) and PP.fee_at(PP.REBATE_UNTIL) == 0.0695
    slow = pd.DataFrame([dict(ts=T + t, us_bid=.59, us_ask=.60, g_bid=.69, g_ask=.71) for t in (0, 60)])
    assert PP.pre_signals(slow, 0, T + 3600).filled.sum() == 0                       # no row within 40s: no fill
    wide = rows(T).assign(us_bid=.50)
    assert PP.pre_signals(wide, 0, T + 3600).empty                                     # US spread over 6c: no signal


def test_pre_match_paper_account_scores_once_the_match_starts_and_settles():
    import pmus_pre_paper as PP
    with L.PmusDB(":memory:") as db:
        start = T + 3600
        db.upsert_match({"cid": "p1", "slug": "aec-cs2-x", "game": "cs2", "title": "X vs Y", "name0": "X", "name1": "Y", "side0": 0, "start_ts": start})
        db.add_pre_quotes([(T + t, T + t, "p1", .59, .60, .69, .71) for t in (0, 15, 30)])
        assert db.score_pre(T + 100) == 0                                               # not started: not final yet
        assert db.score_pre(start + 120) == 1 and db.score_pre(start + 200) == 0       # scored once
        t = db.rebuild_pre_paper()
        assert len(t) == 1 and t.contracts.iloc[0] == 3 and t.status.iloc[0] == "open"
        db.set_result("p1", 0, start + 7200)
        t = db.rebuild_pre_paper()
        assert t.status.iloc[0] == "settled" and t.pnl.iloc[0] == pytest.approx(3 - t.cost.iloc[0])
        assert PP.verdict(t, T, start + 7200)["verdict"] == "collecting"
        db.set_status(updated_ts=T, linked=1, live=0, polls=1, errors=0, limited=0, note="")
        assert "pre-match paper account: 1 trades" in L.report(db, start + 7200)


def test_pre_match_live_sized_copy_buys_one_percent_once_per_match_and_one_team():
    import pmus_pre_paper as PP
    sig = pd.DataFrame([dict(cid="m", side=0, ts=T, filled=1, fill_ts=T + 15, fill_ask=.50, start_ts=T + 3600),
                        dict(cid="m", side=1, ts=T + 400, filled=1, fill_ts=T + 415, fill_ask=.40, start_ts=T + 3600),
                        dict(cid="m", side=0, ts=T + 800, filled=1, fill_ts=T + 815, fill_ask=.50, start_ts=T + 3600)])
    ms = pd.DataFrame([dict(cid="m", side0=0, result=0, result_ts=T + 9000)])
    t = PP.ledger_live(sig, pd.DataFrame(), ms)
    # 1% of $200 = $2: 3 contracts at ~.52 (full fee) is $1.55, under $2; the top-up wants $0.45, under one contract
    assert list(t.side) == [0] and t.contracts.iloc[0] == 3 and t.cost.sum() <= 2.0
    assert t.pnl.iloc[0] == pytest.approx(3 - t.cost.iloc[0]) and PP.max_drawdown(t) == 0.0


def test_cancelled_matches_cannot_block_the_results_of_later_ones():
    now = 1_798_480_000.0
    with L.PmusDB(":memory:") as db:
        for i in range(14):                                                 # the ten oldest were cancelled: no result will ever come
            db.upsert_match(dict(cid=f"m{i:02}", slug=f"s{i}", game="cs2", title="", name0="a", name1="b", side0=0, start_ts=now - 86400 + i))
            db.conn.execute("INSERT INTO pmus_quotes (ts, g_ts, cid, live) VALUES (?, ?, ?, 0)", (now - 86400, now - 86400, f"m{i:02}"))
        assert db.awaiting_result(now) == [f"m{i:02}" for i in range(10)]
        second = db.awaiting_result(now + 60)
        assert second[:4] == ["m10", "m11", "m12", "m13"] and len(second) == 10
        db.set_result("m10", 1, now + 60)
        later = [c for k in range(2, 5) for c in db.awaiting_result(now + 60 * k)]
        assert "m10" not in later and {f"m{i:02}" for i in range(14)} - {"m10"} == set(later)
