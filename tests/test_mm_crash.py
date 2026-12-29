import logging

import pytest

from tests import mm_crash as C
import mm_live as M

pytestmark = pytest.mark.filterwarnings("ignore::pytest.PytestUnraisableExceptionWarning")      # a killed run leaves coroutines behind


def problems(name="t", seed=0, hedged=False, **kw):
    logging.disable(logging.CRITICAL)
    try:
        return C.scenario(name, seed, hedged, **kw)
    finally:
        logging.disable(logging.NOTSET)


def test_a_sample_of_every_kind_of_crash_leaves_nothing_lost_or_resting():
    todo = C.battery(1, 60)
    seen, bad = set(), []
    for i, (name, seed, hedged, kw) in enumerate(todo):
        if (name, hedged) in seen and i % 17:
            continue
        seen.add((name, hedged))
        r = problems(name, seed, hedged, **dict(kw))
        bad += [(name, hedged, kw, r["bad"])] if r["bad"] else []
    assert len(seen) > 80 and bad == []


def test_the_harness_trades_and_a_calm_run_books_every_fill():
    r = problems(seed=3, hedged=True, first=60)
    assert r["bad"] == [] and r["fills"] > 20 and r["n"]["move"] > 50 and r["halted"] is None and not r["killed"]


BREAK = {
    "lost": (dict(faults={("place", 2): "silent"}), "settle_unknown", lambda self, facts: []),
    "double": (dict(faults={("place", 1): "silent"}), "reserve", lambda self: None),
    "open": (dict(sigterm=6.4), "cancel_ours", lambda self: 0),
    "stale": (dict(events=[(11, "drop", f, 4) for f in ("global", "us")], snapshot_s=1.5), "conn", lambda self, feed, up, note="": self.engine.feeds.update({feed: up})),
    "twice": (dict(), "_book", lambda self, oid, o, qty, px, trade_id, src: self.store.fill(self.mode, 0, o.key, o.m, px, qty, oid, trade_id, src)),
}


@pytest.mark.parametrize("what", BREAK)
def test_the_harness_notices_a_broken_bot(monkeypatch, what):
    kw, method, broken = BREAK[what]
    monkeypatch.setattr(M.Maker, method, broken)
    if what == "open":
        monkeypatch.setattr(M.Maker, "confirm", lambda self, s=0: 0)
    found = {k for seed in range(4) for h in (False, True) for k, _ in problems(seed=seed, hedged=h, **kw)["bad"]}
    assert any(what in k for k in found), found


def test_the_holders_own_order_is_never_touched():
    w = C.World(1)
    w.touch("user-1")
    assert w.bad == [("foreign", "user-1")]
