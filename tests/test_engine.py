import math

import numpy as np
import pytest

import engine
from engine import BookLevel, SizingConfig, size_order

NO_FEE = dict(fee_rate=0.0)


# --------------------------------------------------------------------------
# Odds conversion
# --------------------------------------------------------------------------

@pytest.mark.parametrize("american, decimal", [
    (150, 2.5), (-200, 1.5), (100, 2.0), (-100, 2.0), (-110, 1 + 100 / 110), (400, 5.0),
])
def test_american_to_decimal(american, decimal):
    assert engine.american_to_decimal(american) == pytest.approx(decimal)


@pytest.mark.parametrize("bad", [0, 50, -99.9])
def test_american_to_decimal_rejects_invalid(bad):
    with pytest.raises(ValueError):
        engine.american_to_decimal(bad)


def test_implied_probability_rejects_odds_at_or_below_one():
    with pytest.raises(ValueError):
        engine.implied_probability(1.0)


def test_overround_standard_minus_110_market():
    d = engine.american_to_decimal(-110)
    assert engine.overround([d, d]) == pytest.approx(2 * 110 / 210 - 1)  # ~4.76%


# --------------------------------------------------------------------------
# Devigging
# --------------------------------------------------------------------------

def test_devig_symmetric_market_is_fifty_fifty():
    assert engine.devig_american([-110, -110]) == pytest.approx([0.5, 0.5])


def test_devig_two_way_known_values():
    # raw 0.5556 + 0.4762 = 1.0317 -> 0.5385 / 0.4615
    fair = engine.devig_multiplicative([1.80, 2.10])
    assert fair == pytest.approx([(1 / 1.8) / (1 / 1.8 + 1 / 2.1), (1 / 2.1) / (1 / 1.8 + 1 / 2.1)])
    assert fair[0] == pytest.approx(0.538462, abs=1e-6)


def test_devig_three_way_sums_to_one_and_keeps_ratios():
    odds = [2.2, 3.4, 3.6]
    fair = engine.devig_multiplicative(odds)
    assert sum(fair) == pytest.approx(1.0)
    raw = [1 / o for o in odds]
    # Multiplicative devig scales every outcome by the same factor.
    assert fair[0] / fair[1] == pytest.approx(raw[0] / raw[1])
    assert fair[1] / fair[2] == pytest.approx(raw[1] / raw[2])


def test_devig_no_vig_market_unchanged():
    assert engine.devig_multiplicative([2.0, 2.0]) == pytest.approx([0.5, 0.5])
    assert engine.devig_multiplicative([1.25, 5.0]) == pytest.approx([0.8, 0.2])


def test_devig_fair_probs_are_below_raw_implied_when_vigged():
    odds = [1.65, 2.35]
    for fair, o in zip(engine.devig_multiplicative(odds), odds):
        assert fair < 1 / o


def test_devig_requires_two_outcomes():
    with pytest.raises(ValueError):
        engine.devig_multiplicative([1.9])


def test_devig_random_markets_always_normalize():
    rng = np.random.default_rng(7)
    for _ in range(500):
        n = int(rng.integers(2, 5))
        odds = rng.uniform(1.01, 30.0, size=n).tolist()
        fair = engine.devig_multiplicative(odds)
        assert sum(fair) == pytest.approx(1.0)
        assert all(0 < p < 1 for p in fair)


# --------------------------------------------------------------------------
# Fees and edge
# --------------------------------------------------------------------------

@pytest.mark.parametrize("price, contracts, fee", [
    (0.50, 100, 1.75),   # exact; guards against float noise ceiling an extra tick
    (0.50, 1, 0.0175),   # exact at $0.0001 (was 0.02 under the old cent round-up)
    (0.99, 1, 0.0007),   # 0.000693 rounds up to the next $0.0001
    (0.30, 10, 0.147),
    (0.61, 15, 0.2498),  # 0.24979 -> 0.2498
    (0.39, 8, 0.1333),   # a real fill: 8 @ 0.39 was charged $0.1333 (0.133224)
    (0.50, 0, 0.0),
])
def test_kalshi_taker_fee(price, contracts, fee):
    assert engine.kalshi_taker_fee(price, contracts) == pytest.approx(fee)


def test_fee_is_symmetric_and_peaks_at_fifty_cents():
    assert engine.fee_per_contract(0.2) == pytest.approx(engine.fee_per_contract(0.8))
    assert engine.fee_per_contract(0.5) > engine.fee_per_contract(0.4) > engine.fee_per_contract(0.1)


def test_fee_rejects_out_of_range_price():
    with pytest.raises(ValueError):
        engine.kalshi_taker_fee(1.0, 10)
    with pytest.raises(ValueError):
        engine.kalshi_taker_fee(0.5, -1)


def test_edge():
    assert engine.edge(0.55, 0.50) == pytest.approx(0.10)
    assert engine.edge(0.50, 0.50) == pytest.approx(0.0)
    assert engine.edge(0.45, 0.50) == pytest.approx(-0.10)


def test_limit_price_without_fees():
    # 0.60 / p - 1 >= 0.04  ->  p <= 0.5769  ->  0.57
    assert engine.limit_price_for_edge(0.60, 0.04, fee_rate=0.0) == pytest.approx(0.57)


def test_limit_price_with_fees():
    # 0.55 + 0.07*0.55*0.45 = 0.5673 passes; 0.56 -> 0.5772 > 0.5769 fails
    assert engine.limit_price_for_edge(0.60, 0.04) == pytest.approx(0.55)


def test_limit_price_none_when_unreachable():
    assert engine.limit_price_for_edge(0.0101, 0.04) is None


# --------------------------------------------------------------------------
# Kelly
# --------------------------------------------------------------------------

def test_kelly_known_value():
    # q=0.6 at c=0.5: even money, f* = 2q - 1 = 0.2
    assert engine.kelly_fraction(0.60, 0.50) == pytest.approx(0.20)


def test_kelly_formula_matches_classic_b_form():
    q, c = 0.35, 0.25
    b = (1 - c) / c
    assert engine.kelly_fraction(q, c) == pytest.approx((b * q - (1 - q)) / b)


@pytest.mark.parametrize("q, c", [(0.5, 0.5), (0.4, 0.5), (0.1, 0.9)])
def test_kelly_zero_without_edge(q, c):
    assert engine.kelly_fraction(q, c) == 0.0


@pytest.mark.parametrize("q, c", [(0.6, 0.5), (0.3, 0.2), (0.85, 0.75), (0.12, 0.08)])
def test_kelly_maximizes_log_growth(q, c):
    b = (1 - c) / c
    grid = np.linspace(0.0, 0.999, 200_001)
    growth = q * np.log1p(grid * b) + (1 - q) * np.log1p(-grid)
    assert engine.kelly_fraction(q, c) == pytest.approx(grid[np.argmax(growth)], abs=1e-4)


@pytest.mark.parametrize("q, c", [(0.0, 0.5), (1.0, 0.5), (0.5, 0.0), (0.5, 1.0)])
def test_kelly_rejects_degenerate_inputs(q, c):
    with pytest.raises(ValueError):
        engine.kelly_fraction(q, c)


# --------------------------------------------------------------------------
# size_order
# --------------------------------------------------------------------------

def test_size_kelly_bound_no_fees():
    # 0.25 * 0.2 * $1000 = $50 -> 100 contracts at $0.50
    r = size_order(0.60, [BookLevel(0.50, 1000)], 1000, SizingConfig(max_stake=500, **NO_FEE))
    assert r.contracts == 100
    assert r.total_cost == pytest.approx(50.0)
    assert r.reason == "kelly"
    assert r.full_kelly == pytest.approx(0.20)
    assert r.edge == pytest.approx(0.20)
    assert r.should_trade


def test_size_kelly_bound_with_fees():
    # cost 0.5175, f* = 0.0825/0.4825, quarter Kelly * 1000 = $42.75 -> 82 contracts
    r = size_order(0.60, [BookLevel(0.50, 1000)], 1000, SizingConfig(max_stake=500))
    assert r.contracts == 82
    assert r.stake == pytest.approx(41.00)
    assert r.fee == pytest.approx(1.435)       # 0.07 * 82 * 0.25, exact at $0.0001
    assert r.total_cost == pytest.approx(42.435)
    assert r.edge == pytest.approx(0.60 * 82 / 42.435 - 1)


def test_size_max_stake_bound():
    r = size_order(0.60, [BookLevel(0.50, 1000)], 1000, SizingConfig(max_stake=20, **NO_FEE))
    assert r.contracts == 40
    assert r.total_cost == pytest.approx(20.0)
    assert r.reason == "max_stake"


def test_size_depth_bound():
    r = size_order(0.60, [BookLevel(0.50, 30)], 1000, SizingConfig(max_stake=500, **NO_FEE))
    assert r.contracts == 30
    assert r.reason == "depth"


def test_size_never_takes_levels_below_min_edge():
    # Limit price is 0.57, so the 0.60 level is ignored even though Kelly has room.
    asks = [BookLevel(0.50, 20), BookLevel(0.52, 20), BookLevel(0.60, 100)]
    r = size_order(0.60, asks, 1000, SizingConfig(max_stake=500, **NO_FEE))
    assert r.fills == ((0.50, 20), (0.52, 20))
    assert r.contracts == 40
    assert r.reason == "depth"
    assert r.avg_price == pytest.approx(0.51)


def test_size_kelly_shrinks_with_deeper_worse_prices():
    # $25 spent at 0.50; Kelly at 0.55 allows only $27.78 total -> 5 more contracts
    asks = [BookLevel(0.50, 50), BookLevel(0.55, 1000)]
    r = size_order(0.60, asks, 1000, SizingConfig(max_stake=500, min_edge=0.0, **NO_FEE))
    assert r.fills == ((0.50, 50), (0.55, 5))
    assert r.reason == "kelly"


def test_size_unsorted_book_and_empty_levels_are_handled():
    asks = [BookLevel(0.55, 0), BookLevel(0.52, 10), BookLevel(0.50, 10)]
    r = size_order(0.60, asks, 1000, SizingConfig(max_stake=500, **NO_FEE))
    assert r.fills == ((0.50, 10), (0.52, 10))


def test_size_exact_threshold_edge_trades():
    r = size_order(0.52, [BookLevel(0.50, 1000)], 1000, SizingConfig(**NO_FEE))
    assert r.should_trade
    assert r.edge == pytest.approx(0.04)


def test_size_fees_remove_thin_edge():
    # 4% before fees, ~0.5% after
    r = size_order(0.52, [BookLevel(0.50, 1000)], 1000)
    assert not r.should_trade
    assert r.reason == "no_edge"


def test_size_one_lot_trade_survives_exact_fees():
    # Unrounded fee gives 4.3% edge. The old cent round-up (0.0175 -> 0.02) left 3.8% and blocked it as
    # fee_rounding; Kalshi charges 0.0175, so it trades.
    r = size_order(0.54, [BookLevel(0.50, 1000)], 60)
    assert r.should_trade and r.fee == pytest.approx(0.0175 * r.contracts)


def test_size_fee_rounding_still_guards_the_threshold():
    # Edge exactly at the minimum before rounding: a $0.0001 round-up can still push it under.
    fair = 1.04 * (0.50 + 0.07 * 0.25) + 1e-7
    r = size_order(fair, [BookLevel(0.50, 3)], 60, SizingConfig(min_edge=0.04))
    assert r.reason in ("fee_rounding", "kelly", "depth")
    if r.should_trade:
        assert r.edge >= 0.04 - 1e-9


def test_size_kelly_too_small_for_one_contract():
    r = size_order(0.60, [BookLevel(0.50, 1000)], 5, SizingConfig(**NO_FEE))  # $0.25 budget
    assert not r.should_trade
    assert r.reason == "kelly"


@pytest.mark.parametrize("asks, bankroll, reason", [
    ([], 1000, "no_depth"),
    ([BookLevel(0.50, 0)], 1000, "no_depth"),
    ([BookLevel(0.50, 100)], 0, "no_bankroll"),
    ([BookLevel(0.70, 100)], 1000, "no_edge"),
])
def test_size_no_trade_cases(asks, bankroll, reason):
    r = size_order(0.60, asks, bankroll)
    assert r.contracts == 0 and r.total_cost == 0 and r.reason == reason


def test_size_rejects_bad_book_price():
    with pytest.raises(ValueError):
        size_order(0.60, [BookLevel(1.00, 10)], 1000)


def test_trim_to_cap_drops_from_most_expensive_fill():
    # 20 @ 0.50 = $10.00 + $0.35 fee; a $10.34 cap forces one contract off.
    assert engine._trim_to_cap([(0.50, 20)], 10.35, 0.07) == [(0.50, 20)]
    assert engine._trim_to_cap([(0.50, 20)], 10.34, 0.07) == [(0.50, 19)]
    assert engine._trim_to_cap([(0.40, 5), (0.45, 1)], 2.10, 0.07) == [(0.40, 5)]


def test_size_invariants_on_random_books():
    rng = np.random.default_rng(42)
    for _ in range(2000):
        fair = float(rng.uniform(0.05, 0.95))
        n_levels = int(rng.integers(0, 6))
        asks = [BookLevel(int(rng.integers(1, 100)) / 100, int(rng.integers(0, 300)))
                for _ in range(n_levels)]
        bankroll = float(rng.uniform(0, 5000))
        cfg = SizingConfig(max_stake=float(rng.uniform(1, 200)), min_edge=float(rng.uniform(0, 0.1)))

        r = size_order(fair, asks, bankroll, cfg)

        # Hard caps: dollars, bankroll, and depth.
        assert r.total_cost <= min(cfg.max_stake, bankroll) + 1e-9
        assert r.contracts <= sum(lvl.size for lvl in asks)
        assert r.contracts == sum(n for _, n in r.fills)
        if not r.should_trade:
            assert r.total_cost == 0
            continue
        # Cost bookkeeping is consistent with rounded per-fill fees.
        assert r.fee == pytest.approx(sum(engine.kalshi_taker_fee(p, n) for p, n in r.fills))
        assert r.total_cost == pytest.approx(r.stake + r.fee)
        # Every fill respects its level's size and the edge threshold.
        limit = engine.limit_price_for_edge(fair, cfg.min_edge)
        for price, n in r.fills:
            assert n <= sum(lvl.size for lvl in asks if math.isclose(lvl.price, price))
            assert price <= limit + 1e-9
        assert r.edge >= cfg.min_edge - 1e-9
        # Quarter Kelly never exceeds a quarter of the bankroll.
        assert r.total_cost <= 0.25 * bankroll + 0.01 * len(r.fills)


def test_kelly_sizes_the_position_not_each_order():
    # Quarter Kelly on $1000 at 0.50 vs 0.60 fair is $50 for the whole position.
    cfg = SizingConfig(max_stake=500, **NO_FEE)
    first = size_order(0.60, [BookLevel(0.50, 40)], 1000, cfg)
    assert first.total_cost == pytest.approx(20.0)
    second = size_order(0.60, [BookLevel(0.50, 1000)], 980, cfg, existing_cost=20.0)
    assert second.total_cost == pytest.approx(30.0) and second.reason == "kelly"
    third = size_order(0.60, [BookLevel(0.50, 1000)], 950, cfg, existing_cost=50.0)
    assert not third.should_trade and third.reason == "kelly"


def test_existing_position_above_kelly_blocks_more_buying():
    r = size_order(0.5603, [BookLevel(0.52, 500)], 950, SizingConfig(), existing_cost=49.65)
    assert not r.should_trade and r.reason == "kelly"
