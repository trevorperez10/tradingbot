import math

import pandas as pd
import pytest

from trader_scoring import ScoreConfig, copy_entries, decay_curve, match_results, price_tape, score_traders

FEE = 0.07


def fills(*rows):
    """rows: (condition_id, wallet, outcome_index, side, price, size, ts)."""
    return pd.DataFrame(rows, columns=["condition_id", "wallet", "outcome_index", "side", "price", "size", "ts"])


def matches(*rows):
    """rows: (condition_id, start_ts, winner)."""
    return pd.DataFrame(rows, columns=["condition_id", "start_ts", "winner"])


def cost(p):
    return p + FEE * p * (1 - p)


def test_price_tape_maps_outcome1_fills_to_outcome0_price():
    tape = price_tape(fills(("c", "w", 1, "BUY", 0.55, 1, 20), ("c", "w", 0, "SELL", 0.40, 1, 10)))
    assert tape["ts"].tolist() == [10, 20] and tape["p0"].tolist() == pytest.approx([0.40, 0.45])


def test_copy_price_is_first_fill_after_delay_plus_slippage_rounded_up():
    t = fills(("c", "lead", 0, "BUY", 0.40, 100, 1000),
              ("c", "mm", 1, "BUY", 0.55, 10, 1030),      # p0 0.45, before the follower can act
              ("c", "mm", 0, "BUY", 0.472, 10, 1070),     # first fill after ts + 60
              ("c", "mm", 0, "BUY", 0.60, 10, 1200))
    e = copy_entries(t, matches(("c", 5000, 0)), ScoreConfig(delay_s=60, slippage=0.01))
    lead = e[e["wallet"] == "lead"].iloc[0]
    assert lead["copy_price"] == pytest.approx(0.49)      # ceil(0.482) on the cent grid
    assert lead["cost"] == pytest.approx(cost(0.49))
    assert lead["copy_ret"] == pytest.approx(1 / cost(0.49) - 1)
    assert lead["leader_ret"] == pytest.approx(1 / 0.40 - 1)
    assert lead["dollars"] == pytest.approx(40.0) and not lead["in_play"]


def test_skips_out_of_band_unpriceable_and_unresolved():
    t = fills(("c", "sniper", 0, "BUY", 0.99, 100, 1000),   # post-result sniping
              ("c", "late", 0, "BUY", 0.50, 100, 1950),     # no fill after it within max_wait
              ("c", "ok", 0, "BUY", 0.50, 100, 1000),
              ("c", "mm", 0, "SELL", 0.50, 1, 1100),
              ("u", "ok", 0, "BUY", 0.50, 100, 1000),       # unresolved / voided market
              ("u", "mm", 0, "SELL", 0.50, 1, 1100))
    e = copy_entries(t, matches(("c", 5000, 1), ("u", 5000, None)), ScoreConfig(max_wait_s=600))
    assert set(e["wallet"]) == {"ok"} and set(e["condition_id"]) == {"c"}
    assert e.loc[e["wallet"] == "ok", "copy_ret"].iloc[0] == -1.0


def test_clv_uses_last_fill_before_start_and_in_play_has_none():
    t = fills(("c", "lead", 0, "BUY", 0.40, 100, 1000),
              ("c", "mm", 0, "BUY", 0.44, 1, 1100),
              ("c", "mm", 1, "BUY", 0.45, 1, 4900),          # close: p0 0.55
              ("c", "lead", 0, "BUY", 0.55, 100, 5100),      # in play
              ("c", "mm", 0, "BUY", 0.56, 1, 5200))
    e = copy_entries(t, matches(("c", 5000, 0)), ScoreConfig(delay_s=60, slippage=0.0)).set_index("ts")
    assert e.loc[1000, "close_price"] == pytest.approx(0.55)
    assert e.loc[1000, "clv"] == pytest.approx(0.55 - 0.44)
    assert e.loc[5100, "in_play"] and math.isnan(e.loc[5100, "clv"])


def test_match_results_weight_by_leader_dollars_and_flag_both_sides():
    e = pd.DataFrame({
        "wallet": ["w", "w", "w"], "condition_id": ["c", "c", "c"], "start_ts": [5000] * 3, "ts": [1, 2, 3],
        "outcome_index": [0, 0, 1], "dollars": [30.0, 10.0, 0.0001], "copy_ret": [1.0, -1.0, 0.0],
        "leader_ret": [1.0, 1.0, 0.0], "clv": [0.1, float("nan"), float("nan")], "in_play": [False, True, False]})
    pm = match_results(e).iloc[0]
    assert pm["copy_ret"] == pytest.approx((30 - 10) / 40.0001, rel=1e-4)
    assert pm["clv"] == pytest.approx(0.1) and pm["in_play_share"] == pytest.approx(10 / 40.0001, rel=1e-4)
    assert pm["both_sides"] and pm["entries"] == 3


# --------------------------------------------------------------------------
# Qualification on synthetic histories
# --------------------------------------------------------------------------

def history(n=60):
    """n matches. Market maker fills at p0 = 0.50 every 10s around each leader buy.

    good:     buys the winner 7 times in 10 at 0.50, pre-match. Copyable.
    lucky:    loses every match at 0.50 except one win at 0.06.
    scalper:  buys at 0.40 and the price is 0.60 by the time a follower sees it. 6 in 10 win.
    hedger:   buys both teams in every match.
    """
    rows, ms = [], []
    for i in range(n):
        cid, t0 = f"m{i}", 100_000 * i
        start = t0 + 50_000
        winner = i % 2
        ms.append((cid, start, winner))
        for k in range(0, 600, 10):
            rows.append((cid, "mm", 0, "SELL", 0.50, 5, t0 + 1000 + k))
        good_side = winner if i % 10 < 7 else 1 - winner
        rows.append((cid, "good", good_side, "BUY", 0.50, 100, t0 + 1000))
        lucky_price = 0.06 if i == n // 4 else 0.50
        rows.append((cid, "lucky", winner if i == n // 4 else 1 - winner, "BUY", lucky_price, 100, t0 + 1000))
        scalp_side = winner if i % 10 < 6 else 1 - winner
        rows.append((cid, "scalper", scalp_side, "BUY", 0.40, 100, t0 + 20_000))
        p_after = 0.60 if scalp_side == 0 else 0.40   # outcome-0 price moves toward the scalper's side
        rows.append((cid, "mm", 0, "SELL", p_after, 5, t0 + 20_090))
        rows.append((cid, "hedger", 0, "BUY", 0.50, 100, t0 + 1000))
        rows.append((cid, "hedger", 1, "BUY", 0.50, 100, t0 + 1005))
    return fills(*rows), matches(*ms)


@pytest.fixture(scope="module")
def scored():
    t, m = history()
    cfg = ScoreConfig(delay_s=60, min_matches=20)
    return score_traders(match_results(copy_entries(t, m, cfg)), cfg).set_index("wallet"), t, m, cfg


def test_consistent_pre_match_trader_qualifies(scored):
    s = scored[0].loc["good"]
    assert s["qualified"] and s["reasons"] == ""
    exp = 0.7 * (1 / cost(0.51) - 1) - 0.3
    assert s["all_mean_ret"] == pytest.approx(exp, rel=1e-6)
    assert s["copy_edge"] == pytest.approx(exp * 60 / 90, rel=1e-6)   # shrunk with k = 30
    assert s["in_play_share"] == 0 and s["train_matches"] + s["test_matches"] == 60


def test_one_big_payout_does_not_qualify(scored):
    s = scored[0].loc["lucky"]
    assert not s["qualified"] and math.isnan(s["copy_edge"])
    assert "needs_top_matches" in s["reasons"] or "concentrated" in s["reasons"]


def test_edge_that_vanishes_after_the_delay_does_not_qualify(scored):
    s = scored[0].loc["scalper"]
    assert s["all_leader_ret"] > 0.3 and s["all_mean_ret"] < 0    # profitable for the leader, not the copier
    assert s["delay_decay"] > 0.3 and not s["qualified"]


def test_two_sided_wallet_flagged(scored):
    s = scored[0].loc["hedger"]
    assert s["both_sides"] == 1.0 and "both_sides" in s["reasons"] and not s["qualified"]


def test_wallets_below_min_matches_are_not_scored():
    t, m = history(10)
    cfg = ScoreConfig(min_matches=20)
    assert score_traders(match_results(copy_entries(t, m, cfg)), cfg).empty


def test_holdout_failure_disqualifies():
    t, m = history()
    late = m["start_ts"] > m["start_ts"].quantile(0.7)
    t = t[~((t["wallet"] == "good") & t["condition_id"].isin(m.loc[late, "condition_id"]))]
    # good now buys the loser in every test match
    rows = [(c, "good", 1 - w, "BUY", 0.50, 100, s - 49_000) for c, s, w in m.loc[late].itertuples(index=False)]
    t = pd.concat([t, fills(*rows)], ignore_index=True)
    cfg = ScoreConfig(min_matches=20)
    s = score_traders(match_results(copy_entries(t, m, cfg)), cfg).set_index("wallet").loc["good"]
    assert s["train_t_stat"] > 1.5 and s["test_mean_ret"] == -1.0
    assert s["reasons"] == "failed_test" and not s["qualified"]


def test_decay_curve_shows_scalper_edge_disappearing(scored):
    _, t, m, cfg = scored
    curve = decay_curve(t, m, ["good", "scalper"], [0, 60], cfg)
    assert curve.loc["scalper", 0] > 0.3 and curve.loc["scalper", 60] < 0
    assert curve.loc["good", 0] == pytest.approx(curve.loc["good", 60])


def test_walk_forward_selects_on_the_past_and_scores_the_next_period():
    from trader_scoring import walk_forward
    t, m = history(80)
    cfg = ScoreConfig(min_matches=15)
    wf = walk_forward(match_results(copy_entries(t, m, cfg)), cfg, folds=3)
    assert len(wf) == 3 and (wf["matches"] == 20).all()           # 80 matches -> 4 periods of 20
    assert (wf["active_in_test"] == 1).all()                       # only "good" passes on each past window
    exp = 0.7 * (1 / cost(0.51) - 1) - 0.3
    assert wf["selected_ret"].tolist() == pytest.approx([exp] * 3, rel=1e-6)
    assert (wf["selected_ret"] > wf["field_ret"]).all()
