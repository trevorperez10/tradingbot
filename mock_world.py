"""Shared simulated "truth" behind MockOddsClient and MockKalshiClient.

Each event has a true win probability that follows a random walk in log-odds
space, plus occasional jumps (a service break, a map win). The sharp book quotes
the truth with vig on top. Kalshi's crowd follows the truth with a lag: an
Ornstein-Uhlenbeck pull toward it plus its own noise. That lag is the edge
the bot hunts for, so the mock produces opportunities that open and decay
the way they do on thin Kalshi books.

Time comes from an injectable clock and the state advances lazily on read, so
tests can drive it with a fake clock and both clients always see the same state.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np

# Fictional names only.
TENNIS_PLAYERS = [
    "A. Varga", "M. Okafor", "L. Brandt", "T. Ishikawa", "R. Moreau", "D. Petrov",
    "S. Lindqvist", "J. Castillo", "K. Nowak", "E. Haddad", "P. Rossi", "N. Adeyemi",
]
ESPORTS_TEAMS = [
    "Iron Lotus", "Night Harbor", "Velocity Five", "Crimson Static", "Polar Wolves",
    "Echo Syndicate", "Ghost Relay", "Solar Drift", "Basalt Gaming", "Neon Tide",
]
LEAGUES = {
    "tennis": ["Mock Challenger Tour", "Mock ITF Futures"],
    "esports": ["Mock CS2 League", "Mock LoL Series", "Mock Valorant Cup"],
}
SPORT_PARTICIPANTS = {"tennis": TENNIS_PLAYERS, "esports": ESPORTS_TEAMS}

# |log-odds| <= 2.75 keeps p in [0.06, 0.94]. Multiplicative vig on a heavier
# favorite would push its implied probability past 1 (decimal odds < 1.0).
MAX_LOGIT = 2.75


def sigmoid(x: float) -> float:
    return 1.0 / (1.0 + math.exp(-x))


@dataclass
class MockEvent:
    event_id: str
    sport: str
    league: str
    outcomes: tuple[str, str]
    logit: float                  # true log-odds that outcomes[0] wins
    margin: float                 # sharp book overround, e.g. 0.03
    kalshi_logits: list[float]    # lagged Kalshi belief, one per outcome

    @property
    def true_probs(self) -> tuple[float, float]:
        p = sigmoid(self.logit)
        return p, 1.0 - p


class MockWorld:
    def __init__(
        self,
        seed: int = 0,
        sports: Sequence[str] = ("tennis", "esports"),
        events_per_sport: int = 4,
        *,
        volatility: float = 0.03,          # log-odds per sqrt(second)
        jump_rate: float = 0.01,           # expected jumps per second per event
        jump_sd: float = 0.5,              # log-odds size of a jump
        kalshi_lag_seconds: float = 30.0,  # OU time constant toward the truth
        kalshi_noise: float = 0.02,        # Kalshi log-odds noise per sqrt(second)
        initial_mispricing_sd: float = 0.25,
        margin_range: tuple[float, float] = (0.02, 0.045),
        clock: Callable[[], float] = time.monotonic,
    ):
        self.rng = np.random.default_rng(seed)
        self.volatility = volatility
        self.jump_rate = jump_rate
        self.jump_sd = jump_sd
        self.kalshi_lag_seconds = kalshi_lag_seconds
        self.kalshi_noise = kalshi_noise
        self.clock = clock
        self._t = clock()
        self.events: dict[str, MockEvent] = {}

        for sport in sports:
            names = list(SPORT_PARTICIPANTS[sport])
            self.rng.shuffle(names)
            for i in range(events_per_sport):
                a, b = names[(2 * i) % len(names)], names[(2 * i + 1) % len(names)]
                logit = float(np.clip(self.rng.normal(0.0, 1.0), -MAX_LOGIT, MAX_LOGIT))
                event_id = f"{sport[:3].upper()}{i + 1:03d}"
                self.events[event_id] = MockEvent(
                    event_id=event_id,
                    sport=sport,
                    league=str(self.rng.choice(LEAGUES[sport])),
                    outcomes=(a, b),
                    logit=logit,
                    margin=float(self.rng.uniform(*margin_range)),
                    kalshi_logits=[
                        logit + float(self.rng.normal(0.0, initial_mispricing_sd)),
                        -logit + float(self.rng.normal(0.0, initial_mispricing_sd)),
                    ],
                )

    def get(self, event_id: str) -> MockEvent:
        return self.events[event_id]

    def advance_to(self, now: float | None = None) -> None:
        """Evolve every event from the last update to `now` (default: clock())."""
        now = self.clock() if now is None else now
        dt = now - self._t
        if dt <= 0:
            return
        self._t = now
        decay = math.exp(-dt / self.kalshi_lag_seconds)
        for ev in self.events.values():
            shock = self.rng.normal(0.0, self.volatility * math.sqrt(dt))
            n_jumps = self.rng.poisson(self.jump_rate * dt)
            if n_jumps:
                shock += self.rng.normal(0.0, self.jump_sd * math.sqrt(n_jumps))
            ev.logit = float(np.clip(ev.logit + shock, -MAX_LOGIT, MAX_LOGIT))

            targets = (ev.logit, -ev.logit)
            for i, target in enumerate(targets):
                k = target + (ev.kalshi_logits[i] - target) * decay
                k += self.rng.normal(0.0, self.kalshi_noise * math.sqrt(dt))
                ev.kalshi_logits[i] = float(np.clip(k, -4.5, 4.5))

    def settle(self, event_id: str) -> int:
        """Draw the winner (outcome index) from the current true probability."""
        self.advance_to()
        p0 = self.events[event_id].true_probs[0]
        return 0 if self.rng.random() < p0 else 1
