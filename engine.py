"""Core pricing math: odds conversion, devigging, fees, edge and Kelly sizing.

Conventions
-----------
* Kalshi prices are dollars per contract on a $0.01 grid, 0.01..0.99. A YES
  contract pays $1.00 if the event happens, $0 otherwise. (Kalshi quotes cents;
  divide by 100 before calling into this module.)
* "Edge" is expected return on capital: fair_prob / cost - 1, where cost is
  price plus the per-contract fee. An edge of 0.04 means +4% EV per dollar.
* Everything here is pure (no I/O, no clocks, no randomness) so it can be
  tested in isolation and reused unchanged by the live and paper loops.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

# Kalshi general taker fee: 0.07 * C * P * (1 - P) per fill, rounded up to $0.0001 (direct-member balances keep 4
# decimals). Checked Nov 28 2026 against 1,155 real taker fills: every one within $0.0001 of the unrounded formula,
# 1,080 exactly the $0.0001 round-up; only 10 matched the cent round-up this used before ($45.24 modelled vs $40.03
# charged). Some series use a different multiplier.
KALSHI_TAKER_FEE_RATE = 0.07
FEE_TICK = 0.0001
MIN_PRICE_CENTS = 1
MAX_PRICE_CENTS = 99
_EPS = 1e-9


# --------------------------------------------------------------------------
# Odds conversion and devigging
# --------------------------------------------------------------------------

def american_to_decimal(american: float) -> float:
    """Convert American odds (+150, -120) to decimal odds (2.50, 1.833...)."""
    if -100 < american < 100:
        raise ValueError(f"American odds must be <= -100 or >= +100, got {american}")
    if american > 0:
        return 1.0 + american / 100.0
    return 1.0 + 100.0 / -american


def implied_probability(decimal_odds: float) -> float:
    """Raw (vigged) implied probability of decimal odds."""
    if decimal_odds <= 1.0:
        raise ValueError(f"Decimal odds must be > 1.0, got {decimal_odds}")
    return 1.0 / decimal_odds


def overround(decimal_odds: Sequence[float]) -> float:
    """Bookmaker margin: sum of implied probabilities minus 1 (0.02 = 2% vig)."""
    return sum(implied_probability(o) for o in decimal_odds) - 1.0


def devig_multiplicative(decimal_odds: Sequence[float]) -> list[float]:
    """Fair probabilities via multiplicative (proportional) devigging.

    Each outcome's implied probability is divided by the book total, so the
    vig is removed in proportion to each price. Works for 2-way (tennis,
    most esports) and n-way (esports with draws) markets.
    """
    if len(decimal_odds) < 2:
        raise ValueError("Need at least two outcomes to devig")
    raw = [implied_probability(o) for o in decimal_odds]
    total = sum(raw)
    return [p / total for p in raw]


def devig_american(american_odds: Sequence[float]) -> list[float]:
    """Convenience wrapper: devig a market quoted in American odds."""
    return devig_multiplicative([american_to_decimal(a) for a in american_odds])


# --------------------------------------------------------------------------
# Fees, edge and Kelly
# --------------------------------------------------------------------------

def kalshi_taker_fee(price: float, contracts: int, rate: float = KALSHI_TAKER_FEE_RATE) -> float:
    """Total taker fee in dollars for one fill, rounded up to the next $0.0001 (FEE_TICK)."""
    _check_price(price)
    if contracts < 0:
        raise ValueError(f"contracts must be >= 0, got {contracts}")
    if contracts == 0 or rate == 0:
        return 0.0
    # round() first so float noise (17500.000000000003) doesn't ceil an extra tick
    ticks = round(rate * contracts * price * (1.0 - price) / FEE_TICK, 6)
    return round(math.ceil(ticks) * FEE_TICK, 4)


def fee_per_contract(price: float, rate: float = KALSHI_TAKER_FEE_RATE) -> float:
    """Unrounded marginal fee per contract; used for sizing before rounding."""
    _check_price(price)
    return rate * price * (1.0 - price)


def edge(fair_prob: float, cost: float) -> float:
    """Expected return per dollar spent buying a $1 contract at `cost`."""
    _check_prob(fair_prob)
    if cost <= 0:
        raise ValueError(f"cost must be > 0, got {cost}")
    return fair_prob / cost - 1.0


def kelly_fraction(fair_prob: float, cost: float) -> float:
    """Full-Kelly bankroll fraction for a $1 binary bought at `cost`.

    Net odds are b = (1 - c) / c, so f* = (b*q - (1 - q)) / b = (q - c) / (1 - c).
    Clamped to 0 when there is no edge (we never size a short from here).
    """
    _check_prob(fair_prob)
    if not 0.0 < cost < 1.0:
        raise ValueError(f"cost must be in (0, 1), got {cost}")
    return max(0.0, (fair_prob - cost) / (1.0 - cost))


def limit_price_for_edge(
    fair_prob: float, min_edge: float, fee_rate: float = KALSHI_TAKER_FEE_RATE
) -> float | None:
    """Highest tick price whose fee-inclusive edge is still >= min_edge.

    Returns None if even the minimum price fails the threshold.
    """
    _check_prob(fair_prob)
    for cents in range(MAX_PRICE_CENTS, MIN_PRICE_CENTS - 1, -1):
        price = cents / 100.0
        if edge(fair_prob, price + fee_per_contract(price, fee_rate)) >= min_edge - _EPS:
            return price
    return None


# --------------------------------------------------------------------------
# Order sizing against a book
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class BookLevel:
    """One resting ask level: `size` contracts offered at `price` dollars."""
    price: float
    size: int


@dataclass(frozen=True)
class SizingConfig:
    kelly_multiplier: float = 0.25   # fractional Kelly
    max_stake: float = 50.0          # hard cap on dollars (incl. fees) per bet
    min_edge: float = 0.04           # minimum fee-inclusive edge per contract taken
    fee_rate: float = KALSHI_TAKER_FEE_RATE


@dataclass(frozen=True)
class SizingResult:
    contracts: int
    fills: tuple[tuple[float, int], ...]  # (price, contracts) per level walked
    stake: float          # dollars paid for contracts, excluding fees
    fee: float            # dollars of fees, rounded per fill
    total_cost: float     # stake + fee; never exceeds max_stake or bankroll
    avg_price: float      # stake / contracts (0 when no trade)
    edge: float           # realized fee-inclusive edge on the whole order
    full_kelly: float     # full-Kelly fraction at the best ask
    reason: str           # what bound the size: kelly | max_stake | depth | no_edge | ...

    @property
    def should_trade(self) -> bool:
        return self.contracts > 0


def size_order(
    fair_prob: float,
    asks: Sequence[BookLevel],
    bankroll: float,
    config: SizingConfig = SizingConfig(),
    existing_cost: float = 0.0,
) -> SizingResult:
    """Size a YES buy by fractional Kelly, capped by max stake and book depth.

    Walks ask levels from cheapest up. At each level the *cumulative* spend is
    capped at bankroll * kelly_multiplier * f*(that level's cost), so worse
    prices deeper in the book shrink the allowed position rather than riding
    on the best ask's Kelly. Levels below min_edge are never taken. Finally,
    rounded fees are applied and contracts trimmed so total_cost respects the
    hard caps.

    `existing_cost` is what this market's open position already cost. Kelly sizes the
    whole position, not each order, so an edge that persists across scans can't keep
    adding to it. That money still counts as bankroll for the Kelly calculation.
    """
    _check_prob(fair_prob)
    levels = sorted((lvl for lvl in asks if lvl.size > 0), key=lambda lvl: lvl.price)
    for lvl in levels:
        _check_price(lvl.price)

    if bankroll <= 0:
        return _no_trade("no_bankroll")
    if not levels:
        return _no_trade("no_depth")

    best = levels[0].price
    full_kelly = kelly_fraction(fair_prob, best + fee_per_contract(best, config.fee_rate))
    limit = limit_price_for_edge(fair_prob, config.min_edge, config.fee_rate)
    if limit is None or best > limit + _EPS:
        return _no_trade("no_edge", full_kelly)

    hard_cap = min(config.max_stake, bankroll)
    fills: list[tuple[float, int]] = []
    spent = 0.0
    reason = "depth"  # if we run out of qualifying levels, depth was the binding limit
    for lvl in levels:
        if lvl.price > limit + _EPS:
            break
        cost = lvl.price + fee_per_contract(lvl.price, config.fee_rate)
        kelly_cap = ((bankroll + existing_cost) * config.kelly_multiplier * kelly_fraction(fair_prob, cost)
                     - existing_cost)
        cap = min(kelly_cap, hard_cap)
        cap_reason = "kelly" if kelly_cap <= hard_cap else "max_stake"
        affordable = math.floor((cap - spent) / cost + _EPS)
        if affordable <= 0:
            reason = cap_reason
            break
        take = min(lvl.size, affordable)
        fills.append((lvl.price, take))
        spent += take * cost
        if take < lvl.size:
            reason = cap_reason
            break

    fills = _trim_to_cap(fills, hard_cap, config.fee_rate)
    contracts = sum(n for _, n in fills)
    if contracts == 0:
        return _no_trade(reason, full_kelly)

    stake = sum(p * n for p, n in fills)
    fee = sum(kalshi_taker_fee(p, n, config.fee_rate) for p, n in fills)
    total = stake + fee
    realized = edge(fair_prob, total / contracts)
    if realized < config.min_edge - _EPS:
        # Per-fill fee rounding ate the edge (rare since fees round to $0.0001, not the cent).
        return _no_trade("fee_rounding", full_kelly)

    return SizingResult(
        contracts=contracts,
        fills=tuple(fills),
        stake=round(stake, 4),
        fee=round(fee, 4),
        total_cost=round(total, 4),
        avg_price=stake / contracts,
        edge=realized,
        full_kelly=full_kelly,
        reason=reason,
    )


def _trim_to_cap(fills: list[tuple[float, int]], cap: float, fee_rate: float) -> list[tuple[float, int]]:
    """Drop contracts from the most expensive fill until rounded cost <= cap."""
    fills = list(fills)

    def total() -> float:
        return sum(p * n + kalshi_taker_fee(p, n, fee_rate) for p, n in fills)

    while fills and total() > cap + _EPS:
        price, n = fills[-1]
        fills[-1] = (price, n - 1)
        if n - 1 == 0:
            fills.pop()
    return fills


def _no_trade(reason: str, full_kelly: float = 0.0) -> SizingResult:
    return SizingResult(
        contracts=0, fills=(), stake=0.0, fee=0.0, total_cost=0.0,
        avg_price=0.0, edge=0.0, full_kelly=full_kelly, reason=reason,
    )


def _check_prob(p: float) -> None:
    if not 0.0 < p < 1.0:
        raise ValueError(f"probability must be in (0, 1), got {p}")


def _check_price(price: float) -> None:
    if not MIN_PRICE_CENTS / 100.0 - _EPS <= price <= MAX_PRICE_CENTS / 100.0 + _EPS:
        raise ValueError(f"Kalshi price must be in [0.01, 0.99], got {price}")
