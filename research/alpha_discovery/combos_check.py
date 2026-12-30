"""One look at held-back Kalshi combo trades.

    arch -x86_64 .venv/bin/python research/alpha_discovery/combos_check.py [dev]

RULE (fixed Dec 29 2026, after DEV windows (Dec 1-16) were studied and before any HOLD window was compared with a result.)
Sample: every combo trade in random 10-second windows, Dec 17-27 2026 UTC (combos_fetch.py, seed fixed). The taker bought YES, every leg must win, all legs on different games,
price 1c-70c. The seller's money on a trade is capped at $50. P&L = price - what the combo paid. Errors by day of the trade.
 C1 The seller keeps more than 0 of what buyers paid, t >= 3 by day, and the number is at least 5%.
 C2 After a seller's fee of 0.035 p (1 - p) the return on the seller's own money is above 0 with t >= 2, and still above 0 at twice that fee.
 C3 Combos with two or more legs on one game keep a smaller share than different-game combos.
SUPPORTED needs C1 and C2; C3 is reported. This measures what winning quotes earned. It says nothing about whether a small maker can win quotes at these prices, or whether the ones
it would win are the bad ones: a pass earns a read-only recording of quote requests, not a bot.
END RULE
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from combos import CUT, load  # noqa: E402
from common import cl  # noqa: E402


def sample(t, dev):
    t = t[(t["win"] < CUT) if dev else (t["win"] >= CUT)]
    t = t[t["pay"].notna() & (t["taker"] == "yes") & (t["allowed_leg_misses"].fillna(0).astype(float) == 0) & t["yes"].between(.01, .70)].copy()
    t["w"] = np.minimum(t["qty"], 50 / (1 - t["yes"]))
    t["pnl"], t["f"] = t["yes"] - t["pay"], 0.035 * t["yes"] * (1 - t["yes"])
    return t


if __name__ == "__main__":
    a = sample(load(Path("/var/tmp/alpha")), "dev" in sys.argv)
    r = {}
    for n, x in (("different games", a[~a["same"]]), ("same game", a[a["same"]])):
        k = cl(x["w"] * x["pnl"], x["w"] * x["yes"], x["day"])
        o = [cl(x["w"] * (x["pnl"] - m * x["f"]), x["w"] * (1 - x["yes"]), x["day"]) for m in (0, 1, 2)]
        r[n] = k, o
        print(f"{n}: {len(x):,} trades, {k[2]} days, buyers paid ${(x['w'] * x['yes']).sum():,.0f}; seller kept {k[0]:+.1%} +/- {k[1]:.1%} (t {k[0] / k[1]:.1f}); on own money no fee / fee / double "
              + " / ".join(f"{p:+.2%} (t {p / s:.1f})" for p, s, _ in o), f"| average price {x['yes'].mean():.4f}, won {x['pay'].mean():.4f}")
    k, o = r["different games"]
    c1, c2 = k[0] >= .05 and k[0] / k[1] >= 3, o[1][0] / o[1][1] >= 2 and o[2][0] > 0
    print("C1", c1, "C2", c2, "C3", r["same game"][0][0] < k[0], "->", "SUPPORTED" if c1 and c2 else "NOT SUPPORTED")
