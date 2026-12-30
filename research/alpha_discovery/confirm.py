"""One look at the held-back data for the patterns found on DEV events (who.py, before.py, our_fills.py).

    arch -x86_64 .venv/bin/python research/alpha_discovery/confirm.py

RULE (fixed Dec 29 2026, before any HOLD event was read with its trader labels.)
HOLD = sports events starting Dec 9-15 2026 and esports matches starting Dec 15-27. Errors by event. Values in cents a contract, at most 10 contracts a print.
 P1 Resting orders keep more than 0 against `open` (retail opening) takers and less than 0 against `pro` takers, by the US mid 5 minutes later, |t| >= 3 each, in both esports and sports.
 P2 Simulated fills of the frozen hedged-quoting rule (audit's BASE run): filled by retail (`open` + `close`) minus filled by `pro`, 30 minutes later, > 0 with t >= 3. Same sign at the result.
 P3 Two gates known before the fill - five-level US book of at least 500 contracts, and pros at most half of the market's taker orders so far (20+ orders seen) - : fills that pass
    minus fills that fail, 30 minutes later, > 0 with t >= 2, same sign at 5 minutes and at the result.
Each part is SUPPORTED only if all of its conditions hold. The hedged rule's fills on these matches were used in earlier work, never with these labels: P2 and P3 are new cuts of
known fills, not a new profit test. A pass earns a forward test of the gates, nothing else.
END RULE
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import cl, kept, load  # noqa: E402
from our_fills import joined  # noqa: E402


def diff(x, k, c):
    """Mean of c (cents a contract) where k minus where not k, errors by match on the difference."""
    n, a, b = x["contracts"].to_numpy(float), k.to_numpy(bool), ~k.to_numpy(bool)
    v = 100 * x[c].to_numpy(float)
    ma, mb = (n * v)[a].sum() / n[a].sum(), (n * v)[b].sum() / n[b].sum()
    inf = np.where(a, n * (v - ma) / n[a].sum(), -n * (v - mb) / n[b].sum())
    s = np.bincount(np.unique(x["cid"], return_inverse=True)[1], inf)
    return ma, mb, ma - mb, (ma - mb) / np.sqrt((s ** 2).sum() * len(s) / (len(s) - 1))


if __name__ == "__main__":
    part = "dev" if "dev" in sys.argv else "hold"
    ok1 = True
    for kind in ("esports", "sports"):
        d = load(kind, part)
        for tc, sign in (("open", 1), ("pro", -1)):
            a, s, n = kept(d[d["tc"] == tc], "u300", 10)
            ok1 &= sign * a / s >= 3
            r, sr, _ = kept(d[d["tc"] == tc], "payout", 10)
            print(f"P1 {kind:8} {tc:5} {a:+.2f} (t {a / s:+.1f}, {n} events); result {r:+.2f} (t {r / sr:+.1f})")
    print("P1", "SUPPORTED" if ok1 else "NOT SUPPORTED")
    j = joined(part)
    j = j[j["tc"].notna()]
    r = {c: diff(j, j["tc"] != "pro", c) for c in ("v300", "v1800", "res")}
    print("P2", len(j), "fills", j["cid"].nunique(), "matches; pro share of contracts", f"{j.loc[j['tc'] == 'pro', 'contracts'].sum() / j['contracts'].sum():.0%}", {c: f"retail {a:+.2f} pro {b:+.2f} diff {e:+.2f} (t {t:+.1f})" for c, (a, b, e, t) in r.items()})
    print("P2", "SUPPORTED" if r["v1800"][3] >= 3 and r["res"][2] > 0 else "NOT SUPPORTED")
    g = ~(j["depth"] < 500) & ~(j["pro_share_sofar"] > 0.5)
    r = {c: diff(j, g, c) for c in ("v300", "v1800", "res")}
    print("P3 passed", f"{j.loc[g, 'contracts'].sum() / j['contracts'].sum():.0%}", {c: f"pass {a:+.2f} fail {b:+.2f} diff {e:+.2f} (t {t:+.1f})" for c, (a, b, e, t) in r.items()})
    print("P3", "SUPPORTED" if r["v1800"][3] >= 2 and r["v300"][2] > 0 and r["res"][2] > 0 else "NOT SUPPORTED")
