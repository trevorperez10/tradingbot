import math

import numpy as np
import pytest

from mock_world import MAX_LOGIT, MockWorld


def test_seeded_worlds_are_identical(clock):
    a, b = MockWorld(seed=5, clock=clock), MockWorld(seed=5, clock=clock)
    clock.tick(30)
    a.advance_to(); b.advance_to()
    assert [e.logit for e in a.events.values()] == [e.logit for e in b.events.values()]


def test_creates_events_per_sport(clock):
    w = MockWorld(sports=("tennis", "esports"), events_per_sport=3, clock=clock)
    assert sorted(e.sport for e in w.events.values()) == ["esports"] * 3 + ["tennis"] * 3
    for ev in w.events.values():
        assert ev.outcomes[0] != ev.outcomes[1]
        assert sum(ev.true_probs) == pytest.approx(1.0)


def test_no_time_no_change(clock):
    w = MockWorld(clock=clock)
    before = [(e.logit, tuple(e.kalshi_logits)) for e in w.events.values()]
    w.advance_to()
    assert [(e.logit, tuple(e.kalshi_logits)) for e in w.events.values()] == before


def test_logits_stay_clipped_under_heavy_volatility(clock):
    w = MockWorld(volatility=2.0, jump_rate=1.0, jump_sd=3.0, clock=clock)
    for _ in range(200):
        clock.tick(1)
        w.advance_to()
        assert all(abs(e.logit) <= MAX_LOGIT for e in w.events.values())


def test_kalshi_lag_decays_exponentially_toward_truth(clock):
    lag = 20.0
    w = MockWorld(volatility=0.0, jump_rate=0.0, kalshi_noise=0.0,
                  kalshi_lag_seconds=lag, initial_mispricing_sd=0.5, clock=clock)
    gap0 = {k: e.kalshi_logits[0] - e.logit for k, e in w.events.items()}
    clock.tick(lag)
    w.advance_to()
    for k, e in w.events.items():
        assert e.kalshi_logits[0] - e.logit == pytest.approx(gap0[k] * math.exp(-1))
    clock.tick(20 * lag)
    w.advance_to()
    for e in w.events.values():
        assert e.kalshi_logits[0] == pytest.approx(e.logit, abs=1e-6)
        assert e.kalshi_logits[1] == pytest.approx(-e.logit, abs=1e-6)


def test_settle_frequency_matches_true_probability(clock):
    w = MockWorld(seed=3, clock=clock)
    ev = next(iter(w.events.values()))
    p0 = ev.true_probs[0]
    n = 4000
    wins = sum(w.settle(ev.event_id) == 0 for _ in range(n))
    assert abs(wins / n - p0) < 4 * math.sqrt(p0 * (1 - p0) / n)
