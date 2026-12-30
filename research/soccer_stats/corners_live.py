"""Idea 7: corners still to come, given the corners so far, against Kalshi's in-play corner prices.

    arch -x86_64 .venv/bin/python research/soccer_stats/corners_live.py OUT explore

Remaining corners = expected full-match corners x share of the match left (from every match of the feed) x a pull towards the pace so far, fitted on matches of the leagues WITHOUT corner markets,
so nothing about the priced matches is used. Champions League matches use the league-wide average as their starting forecast; EPL and La Liga use corners.py."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "soccer_deep")]
import corners as C  # noqa: E402
import quotes as Q  # noqa: E402
import versus as V  # noqa: E402
from press import fee, roi  # noqa: E402
from stats import by  # noqa: E402

PRICED = ["KXEPLGAME", "KXLALIGAGAME", "KXUCLGAME"]


def main(out, part, deep=Path("/var/tmp/soccer2")):
    p = pd.read_parquet(out / f"panel_{part}.parquet")
    s = pd.read_parquet(deep / f"snap_{part}.parquet")
    lg = s.drop_duplicates("match").set_index("match")["league"]
    p["league"] = p["match"].map(lg)
    end = p.groupby("match").tail(1).set_index("match")
    full = end.corner_h + end.corner_a
    p["n"], p["left"] = p.corner_h + p.corner_a, p["match"].map(full) - p.corner_h - p.corner_a
    f = p[~p.league.isin(PRICED) & p["match"].map(full).ge(3)]
    avg = f.drop_duplicates("match")["match"].map(full).mean()
    # remaining = exp(a_minute + b x log((n + avg s) / avg s ...)): one slope on pace, one level a minute
    lev = f.groupby("minute")["left"].mean()
    exp_n = f.groupby("minute")["n"].mean()
    z = lambda q: np.log((q["n"] + 3) / (q["minute"].map(exp_n) + 3))
    b, se = C.poisson(f["left"].to_numpy(float), np.column_stack([np.log(f["minute"].map(lev).clip(lower=.05)), z(f), np.ones(len(f))]))
    print(f"fitted on {f.match.nunique()} other matches, {avg:.1f} corners each; pull of the pace so far {b[1]:+.3f} (t {b[1] / se[1] / 4:+.1f} allowing for repeats)")
    c = s[s.kind.isin(["CORNERS", "TCORNERS"]) & (s.minute >= 10)]
    c = c.merge(p, on=["match", "minute"], suffixes=("", "_p"))
    d, M = V.model(out)
    pre = V.link(Q.markets(), d).drop_duplicates("match").set_index("match")
    m0 = (c["match"].map(pre.mh) + c["match"].map(pre.ma)).fillna(avg)
    c = c[c.kind == "CORNERS"].assign(m0=m0)
    lam = np.exp(np.column_stack([np.log(c.minute.map(lev).clip(lower=.05)), z(c), np.ones(len(c))]) @ b) * (c.m0 / avg)
    c["y"], c["mid"] = (c.result == "yes") * 1.0, (c.bid + c.ask) / 2
    c["p"] = [1.0 if k - n <= 0 else C.at_least(k - n, l, .03) for k, n, l in zip(c.strike, c.n, lam)]
    fin = c["match"].map(full)
    print(f"{c.match.nunique()} matches with corner prices in play; final count from the feed agrees with Kalshi on {((fin >= c.strike) == (c.y == 1)).mean():.1%} of rows; median spread {(c.ask - c.bid).median():.3f}")
    u = c[(c.bid > 0) & (c.ask < 1) & (c.ask - c.bid <= .10) & (c.n < c.strike) & c.mid.between(.03, .97)]
    a, e = by((u.mid - u.y) ** 2 - (u.p - u.y) ** 2, u.match)
    print(f"{len(u)} quotes on {u.match.nunique()} matches: squared error price {((u.mid - u.y) ** 2).mean():.4f}, forecast {((u.p - u.y) ** 2).mean():.4f} (forecast better by {a:+.4f} +/- {e:.4f}); average gap {(u.p - u.mid).abs().mean():.3f}")
    for bar in (.02, .05, .10):
        gy, gn = u.p - u.ask1 - fee(u.ask1), 1 - u.p - (1 - u.bid1) - fee(u.bid1)
        y, n = (gy >= bar).to_numpy(), (gn >= bar).to_numpy()
        print(f"  {bar:.0%}+ apart: buy more corners {roi((u.ask1 + fee(u.ask1))[y], u.y[y], u.match[y])}; buy fewer {roi((1 - u.bid1 + fee(u.bid1))[n], 1 - u.y[n], u.match[n])}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
