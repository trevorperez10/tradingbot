"""Do team ratings built from past results say anything about a CS2 match that Kalshi's pre-match price doesn't, and does betting on it pay?

    arch -x86_64 .venv/bin/python research/cs2_ratings/fetch.py results OUT ; ... fetch.py prices OUT ; ... study.py OUT

RULE (fixed Dec 28 2026, before any CS2 price was stored, printed or computed on for this study. Seen before fixing: results only - counts of matches, and
the ratings' log loss on Jul - Sep results for 32 settings; earlier studies of ours saw esports prices up to Dec 26 2026, never next to a rating):
- Data: Kalshi's settled CS2 match markets (KXCS2GAME; results also from KXCSGOGAME and the map markets). Teams = Kalshi's team ids merged by name.
- Rating: ratings.paired with half-life 480 days, ridge 0.1, map share 0.8, refitted each UTC day on earlier results only. Rating forecast R = logistic(rating
  gap, gap in log games played), no constant, fitted on FIT results.
- Time: everything is known 10 minutes before the scheduled start. Quote = the last 1-minute candle's closing YES bid and ask of the first ticker (team a) in
  the 3.5 hours before that; team b's ask is 1 - bid. Used only if 0 < bid < ask < 1 and ask - bid <= 10c. Both teams need 5 earlier finished matches.
- FIT: 1,200 random matches (seed 1) scheduled Jul 1 - Sep 30 2026. TEST: every match scheduled Oct 1 - Dec 27 2026. TEST is opened once.
- Forecasts: M = logistic(log odds of the mid), P = logistic(log odds of the mid, log odds of R), no constants, fitted on FIT without voids.
- Q1, information: mean of logloss(M) - logloss(P) on TEST without voids, t by UTC day >= 2.
- Q2, money: for each TEST match buy the side with the larger P - ask - fee if it is >= 2c (fee 0.07 p (1 - p)); $1 a bet, held to the result, a void pays
  Kalshi's settlement value. ROI = mean profit per dollar, errors by UTC day. Passes with 100+ bets, ROI > 0, t >= 2.5 and both halves of the period > 0.
- PASS: Q1 and Q2. LEAD: exactly one of them, with ROI > 0. Otherwise NOT SUPPORTED. A PASS earns a paper test, nothing automatic.
- Informational, never the verdict: R alone against the mid (Brier), other bars (0 / 4 / 6 / 10c), 1c worse prices, betting on R alone, the quote 3 hours before,
  leaving out matches that closed within 45 minutes of the scheduled start, splits by price, spread and month.
END RULE
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ratings import MIN_GAMES, D, features, logit, logloss, matches, paired, sig, ts  # noqa: E402

RATING = dict(half=480.0, ridge=0.1, use_maps=0.8)
FIT, TEST = ("2026-07-01", "2026-10-01"), ("2026-10-01", "2026-12-28")
N_FIT, MAX_SPREAD, BAR = 1200, 0.10, 0.02
L = lambda p: np.log(np.asarray(p, float) / (1 - np.asarray(p, float)))
fee = lambda p: 0.07 * p * (1 - p)


def table(out: Path) -> pd.DataFrame:
    """Every FIT / TEST match with both teams known well enough, the rating features, and `part` ('fit' only for the 1,200 drawn)."""
    m = matches(pd.read_parquet(out / "results.parquet"))
    e = paired(m, first=ts(FIT[0]) - D, **RATING)
    m[["gap", "exper"]] = features(e)
    m["games"] = np.minimum(e[:, 1], e[:, 2])
    m = m[m.event.str.startswith("KXCS2GAME") & (m.games >= MIN_GAMES)]
    fit = m[(m.start >= ts(FIT[0])) & (m.start < ts(FIT[1]))].assign(part="fit_results")
    fit.loc[fit.sample(N_FIT, random_state=1).index, "part"] = "fit"
    return pd.concat([fit, m[(m.start >= ts(TEST[0])) & (m.start < ts(TEST[1]))].assign(part="test")])


def by_day(x: np.ndarray, day: np.ndarray) -> tuple[float, float]:
    """Mean and its standard error, clustered by day."""
    x = np.asarray(x, float)
    g = pd.Series(x - x.mean()).groupby(np.asarray(day)).sum().to_numpy()
    n = len(g)
    return x.mean(), np.sqrt((g ** 2).sum() * n / max(n - 1, 1)) / len(x)


def usable(d: pd.DataFrame, bid: str = "bid", ask: str = "ask") -> pd.DataFrame:
    b, a = d[bid], d[ask]
    return d[(b > 0) & (a < 1) & (a > b) & (a - b <= MAX_SPREAD + 1e-9)]


def bets(d: pd.DataFrame, p: np.ndarray, bar: float = BAR, worse: float = 0.0, bid: str = "bid", ask: str = "ask") -> pd.DataFrame:
    """At most one $1 bet a match, on the side with the larger expected gain after the fee."""
    aa, ab = d[ask].to_numpy() + worse, 1 - d[bid].to_numpy() + worse
    ga, gb = p - aa - fee(aa), 1 - p - ab - fee(ab)
    on_a, best = ga >= gb, np.maximum(ga, gb)
    px, pay = np.where(on_a, aa, ab), np.where(on_a, d.pay, 1 - d.pay)
    x = pd.DataFrame(dict(event=d.event.to_numpy(), start=d.start.to_numpy(), day=np.floor(d.start.to_numpy() / D), px=px, claimed=best, won=pay, roi=pay / (px + fee(px)) - 1))
    return x[(best >= bar) & (px < 1)]


def verdict(q1: tuple[float, float], b: pd.DataFrame) -> tuple[str, dict]:
    if not len(b):
        return "NOT SUPPORTED", dict(q1=q1[0] / q1[1] >= 2, bets=0)
    roi, se = by_day(b.roi, b.day)
    mid = (ts(TEST[0]) + ts(TEST[1])) / 2
    h = [b.roi[b.start < mid].mean(), b.roi[b.start >= mid].mean()]
    one = q1[0] / q1[1] >= 2
    two = len(b) >= 100 and roi > 0 and roi / se >= 2.5 and min(h) > 0
    v = "PASS" if one and two else "LEAD" if one != two and roi > 0 else "NOT SUPPORTED"
    return v, dict(q1=one, q2=two, bets=len(b), roi=roi, se=se, halves=h)


def line(name: str, b: pd.DataFrame) -> str:
    if len(b) < 2:
        return f"  {name:<34} {len(b)} bets"
    r, s = by_day(b.roi, b.day)
    return f"  {name:<34} {len(b):5} bets, ROI {r:+7.2%} +/- {s:.2%} (t {r / s:+.1f}), won {b.won.mean():.1%} at {b.px.mean():.3f}, claimed {b.claimed.mean():+.3f}"


def main(out: Path) -> str:
    t = table(out)
    z = t[t.y.notna()]                                                       # rating forecast: fitted on FIT results only
    z = z[z.part != "test"]
    cr, _ = logit(z.y.to_numpy(), z[["gap", "exper"]].to_numpy())
    t["r"] = sig(t[["gap", "exper"]].to_numpy() @ cr).clip(.005, .995)
    d = t.merge(pd.read_parquet(out / "prices.parquet"), on="event")
    d["pay"] = d.y.fillna(d.value)
    n0 = d.part.value_counts().to_dict()
    full = d
    d = usable(d).copy()
    d["mid"] = (d.bid + d.ask) / 2
    f, x = d[(d.part == "fit") & d.y.notna()], d[(d.part == "test") & d.pay.notna()].copy()
    cm, _ = logit(f.y.to_numpy(), L(f.mid)[:, None])
    cp, sp = logit(f.y.to_numpy(), np.column_stack([L(f.mid), L(f.r)]))
    x["M"], x["P"] = sig(L(x.mid) * cm[0]), sig(L(x.mid) * cp[0] + L(x.r) * cp[1])
    k = x[x.y.notna()]
    day = np.floor(k.start / D).to_numpy()
    q1 = by_day(logloss(k.y, k.M) - logloss(k.y, k.P), day)
    b = bets(x, x.P.to_numpy())
    v, info = verdict(q1, b)
    br = lambda p: ((p - k.y) ** 2)
    db = by_day(br(k.r) - br(k.mid), day)
    ct, st = logit(k.y.to_numpy(), np.column_stack([L(k.mid), L(k.r)]))
    o = [f"CS2 ratings against Kalshi's pre-match price. VERDICT: {v}  {info}",
         f"matches with a quote {n0}; used: fit {len(f)}, test {len(x)} ({len(x) - len(k)} void); median spread {(x.ask - x.bid).median():.3f}",
         f"rating forecast: {cr.round(3)} on rating gap, experience gap",
         f"fitted on FIT: market alone {cm[0]:.3f}; both: market {cp[0]:.3f} (t {cp[0] / sp[0]:.1f}), ratings {cp[1]:+.3f} (t {cp[1] / sp[1]:+.1f})",
         f"Q1 log loss saved by adding ratings: {q1[0]:+.5f} +/- {q1[1]:.5f} (t {q1[0] / q1[1]:+.2f}); market {logloss(k.y, k.M).mean():.4f}, both {logloss(k.y, k.P).mean():.4f}, ratings {logloss(k.y, k.r).mean():.4f}, coin 0.6931",
         f"accuracy: market {((k.mid > .5) == (k.y == 1)).mean():.1%}, ratings {((k.r > .5) == (k.y == 1)).mean():.1%}; Brier market {br(k.mid).mean():.4f}, ratings {br(k.r).mean():.4f} (worse by {db[0]:+.4f} +/- {db[1]:.4f})",
         f"refitted on TEST (information): market {ct[0]:.3f} (t {ct[0] / st[0]:.1f}), ratings {ct[1]:+.3f} (t {ct[1] / st[1]:+.1f})",
         "Q2 bets:", line("RULE: market + ratings, 2c", b)]
    o += [line(f"  bar {c:.0%}", bets(x, x.P.to_numpy(), c)) for c in (0, .04, .06, .10)]
    o += [line("  1c worse", bets(x, x.P.to_numpy(), worse=.01)), line("  market alone, 2c", bets(x, x.M.to_numpy()))]
    o += [line(f"  ratings alone, {c:.0%}", bets(x, x.r.to_numpy(), c)) for c in (.02, .05, .10, .20)]
    o += [line("  without closes < 45 min in", b[~b.event.isin(x.event[x.close < x.start + 2700])])]
    e = usable(full[(full.part == "test") & full.pay.notna()], "bid3", "ask3")
    pe = sig(L((e.bid3 + e.ask3) / 2) * cp[0] + L(e.r) * cp[1])
    o += [line("  quote 3 hours before", bets(e, np.asarray(pe), bid="bid3", ask="ask3"))]
    for lab, g in (("price", pd.cut(b.px, [0, .35, .5, .65, 1])), ("month", pd.to_datetime(b.start, unit="s").dt.strftime("%Y-%m"))):
        o += [line(f"  {lab} {i}", y) for i, y in b.groupby(g, observed=True)]
    x.to_parquet(out / "test.parquet")
    return "\n".join(o)


if __name__ == "__main__":
    s = main(Path(sys.argv[1]))
    (Path(sys.argv[1]) / "report.txt").write_text(s + "\n")
    print(s)
