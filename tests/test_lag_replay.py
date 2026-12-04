import math
from dataclasses import replace

import pandas as pd
import pytest

import engine
from lag_replay import BOT, Variant, candidates, default_grid, extended_grid, report, run_grid, score, simulate

TK, TK2 = "KXCS2GAME-A-NAVI", "KXCS2GAME-B-FUR"


def q(ts, ask, fair=0.51, ticker=TK, event="poly:a", size=100, bid=None, spread=0.01, in_play=1, last=None,
      run="r1", start=None):
    return dict(run_id=run, ts=float(ts), ticker=ticker, event_id=event, outcome_index=0, in_play=in_play,
                fair_prob=fair, poly_spread=spread, kalshi_ask=ask, ask_size=size,
                kalshi_bid=ask - 0.02 if bid is None else bid, poly_last=last, start_ts=start)


def frame(*rows):
    return pd.DataFrame(list(rows))


def cost_of(price, n):
    return price * n + engine.kalshi_taker_fee(price, n)


# -- signals ---------------------------------------------------------------------------

def test_candidates_apply_band_spread_and_phase():
    rows = frame(q(0, 0.48), q(1, 0.40), q(2, 0.48, spread=0.05), q(3, 0.48, in_play=0), q(4, 0.50))
    c = candidates(rows, BOT)                                  # 0.48 vs 0.51 is +2.5%; 0.40 is +23%; 0.50 is -1.4%
    assert list(c["ts"]) == [0.0]
    assert list(candidates(rows, Variant(max_edge=None))["ts"]) == [0.0, 1.0]
    assert list(candidates(rows, Variant(phase="pre-match"))["ts"]) == [3.0]


def test_fair_last_uses_the_last_trade_price():
    rows = frame(q(0, 0.48, fair=0.51, last=0.47))
    assert candidates(rows, Variant(fair="last")).empty         # 0.47 / 0.4975 - 1 < 0
    assert len(candidates(frame(q(0, 0.48, last=0.51)), Variant(fair="last"))) == 1


# -- execution -------------------------------------------------------------------------

def test_fills_at_the_next_quote_after_latency_capped_by_its_depth():
    rows = frame(q(0, 0.48, size=100), q(1.5, 0.47, size=3), q(3, 0.48))
    t = simulate(rows, {TK: "yes"}, Variant(sizing="flat", entry="once"))
    (trade,) = t.to_dict("records")
    assert trade["fill_ts"] == 1.5 and trade["price"] == 0.47 and trade["contracts"] == 3
    assert trade["cost"] == pytest.approx(cost_of(0.47, 3))
    assert trade["pnl"] == pytest.approx(3 - cost_of(0.47, 3)) and trade["exit"] == "settled"


def test_ask_gone_after_latency_means_no_fill():
    rows = frame(q(0, 0.48), q(1.5, 0.50))
    assert simulate(rows, {TK: "yes"}, BOT).empty


def test_no_fill_across_a_logging_gap():
    rows = frame(q(0, 0.48), q(3600, 0.48))                     # laptop slept for an hour after the signal
    assert simulate(rows, {TK: "yes"}, Variant(sizing="flat", entry="once")).empty


def test_unresolved_markets_stay_open_and_out_of_the_score():
    rows = frame(q(0, 0.48), q(1.5, 0.48))
    t = simulate(rows, {}, Variant(sizing="flat", entry="once"))
    assert list(t["exit"]) == ["open"] and math.isnan(t["pnl"].iloc[0])
    assert score(t)["entries"] == 0 and score(t)["open"] == 1


def test_once_enters_one_time_and_topup_adds_only_when_kelly_wants_more():
    same = frame(*[q(1.5 * k, 0.48) for k in range(6)])
    assert len(simulate(same, {TK: "no"}, Variant(sizing="flat", entry="once"))) == 1
    assert len(simulate(same, {TK: "no"}, BOT)) == 1            # persistent edge: target already covered
    grown = frame(q(0, 0.48), q(1.5, 0.48), q(3, 0.46), q(4.5, 0.46))   # edge +2.5%, then +6.8%
    t = simulate(grown, {TK: "no"}, Variant(max_edge=None))
    assert len(t) == 2 and t["price"].tolist() == pytest.approx([0.48, 0.46])   # cheaper ask, bigger edge: tops up


def test_converge_sells_when_the_kalshi_bid_reaches_the_entry_fair():
    rows = frame(q(0, 0.48), q(1.5, 0.48, bid=0.46), q(3, 0.52, bid=0.50), q(4.5, 0.53, bid=0.51), q(6, 0.53, bid=0.52))
    t = simulate(rows, {TK: "no"}, Variant(sizing="flat", entry="once", exit="converge"))
    (trade,) = t.to_dict("records")
    n = trade["contracts"]
    assert trade["exit"] == "sold" and trade["exit_ts"] == 4.5   # first bid >= 0.51
    assert trade["payout"] == pytest.approx(n * 0.51 - engine.kalshi_taker_fee(0.51, n))
    held = simulate(rows, {TK: "no"}, Variant(sizing="flat", entry="once"))
    assert held["pnl"].iloc[0] == pytest.approx(-held["cost"].iloc[0])


def test_converge_never_reached_holds_to_the_result():
    rows = frame(q(0, 0.48), q(1.5, 0.48, bid=0.46), q(3, 0.49, bid=0.47))
    t = simulate(rows, {TK: "yes"}, Variant(sizing="flat", entry="once", exit="converge"))
    assert t["exit"].iloc[0] == "settled" and t["payout"].iloc[0] == t["contracts"].iloc[0]


def test_flat_sizing_spends_the_unit_and_cash_comes_back_after_an_exit():
    a = [q(0, 0.48), q(1.5, 0.48, bid=0.46), q(3, 0.52, bid=0.51)]           # sold at 3.0
    b = [q(4, 0.48, ticker=TK2, event="poly:b"), q(5.5, 0.48, ticker=TK2, event="poly:b")]
    v = Variant(sizing="flat", entry="once", exit="converge", flat_usd=10, bankroll=10)
    t = simulate(frame(*a, *b), {TK: "no", TK2: "yes"}, v)
    assert list(t["ticker"]) == [TK, TK2]                       # second trade only possible with the first's cash back
    assert (t["cost"] <= 10 + 1e-9).all() and t["cost"].iloc[0] > 9


def test_sessions_are_separate_accounts():
    rows = frame(q(0, 0.48), q(1.5, 0.48), q(0, 0.48, run="r2"), q(1.5, 0.48, run="r2"))
    t = simulate(rows, {TK: "yes"}, Variant(sizing="flat", entry="once"))
    assert sorted(t["run_id"]) == ["r1", "r2"]


# -- grid --------------------------------------------------------------------------------

def test_default_grid_is_small_and_fixed():
    g = default_grid()
    assert len(g) == 24 and len({v.name for v in g}) == 24
    assert len(extended_grid()) == 96


def test_run_grid_splits_by_match_start_and_picks_on_train_only():
    rows = []
    for m in range(30):                                          # 30 matches, 100s apart, each with one dip
        t0, ev, tk = 100.0 * m, f"poly:{m}", f"KXCS2GAME-{m}-X"
        rows += [q(t0, 0.48, ticker=tk, event=ev, start=t0), q(t0 + 1.5, 0.48, ticker=tk, event=ev, start=t0)]
    quotes = frame(*rows)
    results = {f"KXCS2GAME-{m}-X": ("yes" if m % 2 == 0 else "no") for m in range(30)}
    grid = [BOT, Variant(name="never", min_edge=0.5)]
    res = run_grid(quotes, results, grid, split_ts=1500.0, min_train_matches=5)
    tab = res["table"].set_index("variant")
    assert res["train_matches"] == 15 and res["test_matches"] == 15
    assert tab.loc["bot", "train_matches"] == 15 and tab.loc["bot", "test_matches"] == 15
    assert tab.loc["never", "train_matches"] == 0 and res["pick"] == "bot"
    text = report(res, grid)
    assert "Pick (best train t): `bot`" in text and "Live bot's rules" in text


def test_no_pick_without_enough_train_matches():
    quotes = frame(q(0, 0.48, start=0), q(1.5, 0.48, start=0))
    res = run_grid(quotes, {TK: "yes"}, [BOT], min_train_matches=10)
    assert res["pick"] is None and "Keep logging" in report(res, [BOT])


# -- follow-up rules (Nov 11 hypotheses) ----------------------------------------------

def steady_then(dip_at, fair_before=0.51, fair_after=0.51, until=40):
    """Quotes every 1.5s; the ask dips to 0.48 at `dip_at`. Polymarket sits at fair_before, then fair_after from dip_at."""
    rows, k = [], 0
    while 1.5 * k <= until:
        ts = 1.5 * k
        rows.append(q(ts, 0.48 if ts >= dip_at else 0.52, fair=fair_after if ts >= dip_at else fair_before))
        k += 1
    return frame(*rows)


def test_hold_rule_skips_a_gap_opened_by_a_fresh_polymarket_jump():
    jump = steady_then(dip_at=33, fair_before=0.47, fair_after=0.51)       # Polymarket jumped 4c as the gap opened
    v = Variant(sizing="flat", entry="once", hold_s=30)
    assert simulate(jump, {TK: "yes"}, Variant(sizing="flat", entry="once")).shape[0] == 1   # without the rule: buys
    assert simulate(jump, {TK: "yes"}, v).empty


def test_hold_rule_trades_when_polymarket_was_steady():
    steady = steady_then(dip_at=33)                                         # Polymarket flat at 0.51 throughout
    assert len(simulate(steady, {TK: "yes"}, Variant(sizing="flat", entry="once", hold_s=30))) == 1


def test_hold_rule_needs_history_and_no_logging_gap():
    v = Variant(sizing="flat", entry="once", hold_s=30)
    young = frame(q(0, 0.48), q(1.5, 0.48))                                # market only just appeared
    assert simulate(young, {TK: "yes"}, v).empty
    gap = frame(q(0, 0.52), q(1.5, 0.52), q(40, 0.48), q(41.5, 0.48))     # 38s with no quotes before the signal
    assert simulate(gap, {TK: "yes"}, v).empty


def test_per_match_cap_limits_both_teams_together():
    rows = [q(1.5 * k, 0.48) for k in range(4)] + [q(1.5 * k, 0.48, ticker=TK2) for k in range(4)]   # same event
    capped = simulate(frame(*rows), {TK: "yes", TK2: "no"}, Variant(sizing="flat", entry="once", flat_usd=20,
                                                                     max_match_usd=25))
    assert capped["cost"].sum() <= 25 + 1e-9 and capped["cost"].iloc[0] > 19


def test_followup_grid_is_small_and_isolates_each_rule():
    from lag_replay import followup_grid
    g = followup_grid()
    assert len(g) == 8 and len({v.name for v in g}) == 8
    assert {v.sizing for v in g} == {"kelly"} and {v.exit for v in g} == {"hold"}
    assert {v.max_edge for v in g} == {0.03, 0.04} and {v.hold_s for v in g} == {0.0, 30.0}


def test_followup_grid_tests_only_matches_after_the_hypotheses(tmp_path, capsys):
    from database import TradeDB
    from lag_replay import main
    path = str(tmp_path / "r.db")
    with TradeDB(path) as db:
        db.insert_lag_quotes([q(1794300000.0 + 1.5 * k, 0.48) for k in range(3)])
    main(["--db", path, "--grid", "followup", "--no-fetch", "--min-train-matches", "1"])
    assert "before 2026-11-11 00:00 UTC" in capsys.readouterr().out


def test_min_side_fair_skips_underdogs():
    dog = frame(q(0, 0.18, fair=0.20), q(1.5, 0.18, fair=0.20))         # +4%-ish edge on a 20% side
    assert len(simulate(dog, {TK: "no"}, Variant(sizing="flat", entry="once", max_edge=None))) == 1
    assert simulate(dog, {TK: "no"}, Variant(sizing="flat", entry="once", max_edge=None, min_side_fair=0.35)).empty


# -- capacity options ------------------------------------------------------------------

def test_consume_stops_refilling_from_the_same_contracts():
    # the same 5 contracts sit at 0.48 for many ticks; a big flat order would "fill" them every tick without consume
    rows = frame(*[q(t * 1.5, 0.48, size=5) for t in range(6)])
    big = Variant(sizing="flat", flat_usd=1000, max_stake=1000, max_ticker_usd=1000)
    assert simulate(rows, {TK: "yes"}, big)["contracts"].sum() > 5
    assert simulate(rows, {TK: "yes"}, replace(big, consume=True))["contracts"].sum() == 5


def test_consume_resets_when_the_ask_moves():
    rows = frame(q(0, 0.48, size=5), q(1.5, 0.48, size=5), q(3, 0.47, size=5), q(4.5, 0.47, size=5))
    v = Variant(sizing="flat", flat_usd=1000, max_stake=1000, max_ticker_usd=1000, consume=True, max_edge=None)
    assert list(simulate(rows, {TK: "yes"}, v)["contracts"]) == [5, 5]


def test_depth_2c_takes_the_rest_of_the_band_at_ask_plus_2c():
    rows = frame(dict(q(0, 0.47, fair=0.55, size=5), ask_size_2c=20), dict(q(1.5, 0.47, fair=0.55, size=5), ask_size_2c=20))
    v = Variant(sizing="flat", entry="once", flat_usd=1000, max_stake=1000, max_ticker_usd=1000, max_edge=None)
    assert simulate(rows, {TK: "yes"}, v)["contracts"].sum() == 5
    (t,) = simulate(rows, {TK: "yes"}, replace(v, depth="2c")).to_dict("records")
    assert t["contracts"] == 20 and t["cost"] == pytest.approx(cost_of(0.47, 5) + cost_of(0.49, 15))


# -- frozen Nov 23 forward test ---------------------------------------------------------

FT = 1795395600.0          # 2026-11-23 01:00 UTC


def fwd_data():
    rows, asks = [], []
    for ev, tk, fair, ask, start in [("poly:a", TK, 0.45, 0.42, FT + 60),        # 35-50% side: A removes it
                                     ("poly:b", TK2, 0.80, 0.76, FT + 60),       # ~3.5% gap: B removes it
                                     ("poly:old", "KXCS2GAME-C-OLD", 0.45, 0.42, FT - 7200)]:   # before the freeze
        rows += [q(start + 1.5 * k, ask, fair=fair, ticker=tk, event=ev, start=start) for k in range(3)]
        cost = ask + engine.KALSHI_TAKER_FEE_RATE * ask * (1 - ask)
        asks.append(dict(event_id=ev, ticker=tk, ts=start, kalshi_ask=ask, fair_prob=fair, poly_spread=0.01,
                         edge=fair / cost - 1, result="no"))
    return frame(*rows), pd.DataFrame(asks), {TK: "no", TK2: "no", "KXCS2GAME-C-OLD": "no"}


def test_forward_candidates_are_frozen():
    from lag_replay import FORWARD_CANDIDATES, FORWARD_FROM, FORWARD_MIN_MATCHES, FWD_A, FWD_B
    assert FORWARD_FROM == "2026-11-23" and FORWARD_MIN_MATCHES == 150
    assert FORWARD_CANDIDATES == (FWD_A, FWD_B)
    assert FWD_A == replace(BOT, name=FWD_A.name, min_side_fair=0.50)
    assert FWD_B == replace(BOT, name=FWD_B.name, max_edge=0.03)


def test_forward_test_counts_only_new_matches_and_applies_the_pass_rule():
    from lag_replay import forward_report, forward_test
    quotes, asks, results = fwd_data()
    res = forward_test(quotes, asks, results, from_ts=FT, min_matches=2)
    assert res["test_matches"] == 2 and res["bot"]["matches"] == 2          # poly:old is left out
    a, b, ab = res["rows"]
    assert a["removed_asks"]["matches"] == 1 and a["removed_replay"]["pnl"] < 0 and a["vs_bot_pnl"] > 0
    assert b["removed_asks"]["matches"] == 1 and b["removed_replay"]["pnl"] < 0
    assert a["verdict"] == b["verdict"] == "PASS" and ab["verdict"] == "info only"
    assert "PASS" in forward_report(res)
    waiting = forward_test(quotes, asks, results, from_ts=FT)               # the real bar: 150 matches
    assert waiting["rows"][0]["verdict"].startswith("keep collecting (2 of 150")


def test_forward_test_fails_when_the_removed_trades_won():
    from lag_replay import forward_test
    quotes, asks, _ = fwd_data()
    won = {TK: "yes", TK2: "yes", "KXCS2GAME-C-OLD": "yes"}
    res = forward_test(quotes, asks.assign(result="yes"), won, from_ts=FT, min_matches=2)
    assert [r["verdict"] for r in res["rows"][:2]] == ["FAIL", "FAIL"]
