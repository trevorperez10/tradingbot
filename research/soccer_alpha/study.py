"""Two resting-order ideas on Kalshi soccer, checked on matches they were not found on.

    arch -x86_64 .venv/bin/python research/soccer_alpha/study.py OUT explore|check|test       # panels and fair prices first: build.py, fair.py with the same NAME

RULE (fixed Dec 29 2026, about 21:30 PST, before any price or result of the CHECK bars was built or looked at, and before any TEST bar was downloaded. Seen before fixing: all 1,483 EXPLORE matches,
kick-offs Nov 24 - Dec 10. Both ideas are the best of tens of thousands of cells there, so their EXPLORE numbers are too good by an unknown amount. From
the CHECK dates only one related number was seen: trade tapes of 56 other-purpose matches, where buyers of a team's YES at 5 - 15c kept -0.4c +/- 4 at the result, which says nothing either way):
- Data: Kalshi soccer, 1-minute bars (build.py), one row per market and minute. Everything an order uses is known at the close of a minute.
- Execution, both rules: the order is set from the quote at the close of a minute, stands for the whole next minute, can't be pulled inside it, and fills only if somebody traded PAST its price in that minute
  (trade low under a bid, trade high over an offer), up to 10 contracts and that minute's volume, OR if the other side's best price reached our price at any point in that minute (a buyer bidding at our offer would have
  taken it), then for the full 10. A new order every minute. The series' own maker fee applies.
- A, LONGSHOT OFFER: from kick-off on, in a match's two team markets of the winner event (not the draw), when the mid is 5 - 15c and the spread at least 2c: offer YES at the best ask. Held to the result.
  Main measure: cents kept a contract at the result. Second measure: value 15 minutes after the fill minute.
- B, GOAL-SAFE DIP: from minute 1, where the goals model fits the match's prices within 2.5c (fair.py) and no winner market jumped 5c in a minute during the last 5: on the side the model says no single goal can hurt by more
  than half a cent, an order 5c behind the best price and at least 2c better than the model's fair price. Main measure: value 5 minutes after the fill minute, at the mid. Second measure: the result.
- Errors by match, contracts pooled (never one vote per match).
- CHECK (random matches, kick-offs Oct 1 - Nov 20): a rule goes on only if its main measure has t >= 2.0 and its second measure is above 0.
- TEST (kick-offs Dec 11 - 28) is downloaded and opened once, only for rules that passed CHECK. PASS: main measure significant one-sided at 5% after a Holm correction over both rules (a rule that failed CHECK counts as p = 1),
  second measure above 0, both halves by kick-off above 0, 60+ matches with a fill, and still above 0 without the five best matches. Otherwise FAIL.
- Informational, never the verdict: 1 and 2c worse, trades 1c and 2c past the price, neighbours of every number, the other side, caps a match, splits, real trades behind the fills.
- A PASS is simulated fills on one-minute bars: it earns a discussion, not an order.
END RULE
"""
import sys
from math import erfc, sqrt
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dips as D  # noqa: E402
import ledger as G  # noqa: E402
import quote as Q  # noqa: E402
import tape as T  # noqa: E402
from build import LIST, deep  # noqa: E402

LOW, HIGH, WIDE, SIZE = .05, .15, 2, 10.0
BEHIND, EDGE = .05, .02
DAYS = dict(explore=17, check=51, test=18)
MAIN = dict(A=("p_pay", "p_m15"), B=("p_m5", "p_pay"))
NAMES = dict(A="A, longshot offer", B="B, goal-safe dip")


def longshot(d, low=LOW, high=HIGH, wide=WIDE, back=0.0, tick=0.0, cap=SIZE, side=-1, kind="team", cross=True):
    """rule A's fills; back = cents behind the best price, side = +1 buys at the bid instead (the placebo)."""
    x = d[(d["g"] == kind) & (d["minute"] >= 0) & d["mid"].between(low - 1e-6, high + 1e-6) & (d["spr"] >= wide)]
    p = (x["ask"] + back if side < 0 else x["bid"] - back).round(4)
    ok = p.between(.01, .99)
    hit = ok & ((x["hi1"] > p + tick + 1e-4) if side < 0 else (x["lo1"] < p - tick - 1e-4)) & (x["nv"] > 0)
    met = ok & ~hit & ((x["bh1"] >= p - 1e-4) if side < 0 else (x["al1"] <= p + 1e-4)) if cross else hit & False
    hit = hit | met
    x, p = x[hit], p[hit]
    x = x.assign(side=side, px=p, cost=1 - p if side < 0 else p, qty=np.where(met[hit], cap, np.minimum(x["nv"], cap)), mf=x["fee"] * p * (1 - p))
    for h in ("m1", "m5", "m15", "m60", "pay"):
        x["p_" + h] = side * (x[h] - p) - x["mf"]
    return x


def dip(d, **k):
    return D.orders(d[(d["minute"] >= 1) & d["fair"].notna() & (d["fit"] <= D.FIT)], k.pop("k", BEHIND), k.pop("e", EDGE), **(dict(cross=True) | k))


def trades(f, ends):
    """ledger.py's view of the fills."""
    pay = np.where(f["side"] > 0, f["pay"], 1 - f["pay"])
    return pd.DataFrame(dict(match=f["match"].astype(str), ticker=f["ticker"].astype(str), league=f["league"].astype(str), kind=f["g"].astype(str), minute=f["minute"], ko=f["ko"], side=f["side"], cost=f["cost"], qty=f["qty"],
                             fees=f["mf"], payout=pay, spr=f["spr"], end=f["match"].astype(str).map(ends)))


def halves(f, c):
    m = f.drop_duplicates("match")["ko"].median()
    return [Q.stat(f[f["ko"] <= m], c, "qty")[0], Q.stat(f[f["ko"] > m], c, "qty")[0]]


def numbers(f, r):
    a, b = MAIN[r]
    m, t = Q.stat(f, a, "qty")
    top = (f["qty"] * f[a]).groupby(f["m"]).sum().sort_values()
    return dict(main=m, t=t, p=.5 * erfc(t / sqrt(2)), second=Q.stat(f, b, "qty")[0], halves=halves(f, a), matches=f["m"].nunique(), rest=top[:-5].sum())


def holm(p):
    """{rule: adjusted p}"""
    out, last = {}, 0.0
    for i, (k, v) in enumerate(sorted(p.items(), key=lambda x: x[1])):
        last = out[k] = min(max(last, v * (len(p) - i)), 1.0)
    return out


def info(d, f, r, days, ends):
    L = lambda x: Q.line(x, "qty") if len(x) and x["m"].nunique() >= 5 else "too few"
    z = trades(f, ends)
    print("  Held to the result")
    print(G.show(G.summary(z, days)))
    z["price"], z["when"] = pd.cut(z["cost"], [0, .1, .25, .5, .75, .9, 1]), pd.cut(z["minute"], [-1, 48, 63, 96, 200], labels=["first half", "half time", "to minute 80", "late"])
    print("  Return on money spent by market, price, minute, league (t by match)")
    for by in ("kind", "price", "when", "league"):
        s = G.split(z, by)
        print("    " + by + ": " + "; ".join(f"{x.cell} {100 * x.roi:+.1f}% (t {x.t:+.1f}, {x.matches} m)" for x in s.sort_values("matches", ascending=False).head(9).itertuples()))
    go = (lambda **k: longshot(d, **k)) if r == "A" else (lambda **k: dip(d, **k))
    print("  Stress")
    for w in (.01, .02):
        print(f"    {f'{100 * w:.0f}c worse':44}", L(f.assign(**{h: f[h] - w for h in ("p_m1", "p_m5", "p_m15", "p_pay")})))
        print(f"    {f'only trades more than {100 * w:.0f}c past the price':44}", L(go(tick=w)))
    print(f"    {'50 contracts':44}", L(go(cap=50.0)))
    print(f"    {'only fills with a trade past the price':44}", L(go(cross=False)))
    s = f.sort_values(["ko", "minute"])
    print(f"    {'first fill of a match only':44}", L(s.drop_duplicates("match")))
    print(f"    {'at most three fills a match':44}", L(s[s.groupby("match", observed=True).cumcount() < 3]))
    print("  Neighbours")
    if r == "A":
        for n, k in {"mid 3 - 15c": dict(low=.03), "mid 3 - 8c": dict(low=.03, high=.08), "mid 8 - 15c": dict(low=.08), "mid 5 - 20c": dict(high=.2), "mid 15 - 30c": dict(low=.15, high=.3), "spread 1c": dict(wide=1), "spread 3c+": dict(wide=3), "spread 5c+": dict(wide=5), "1c behind": dict(back=.01),
                     "2c behind": dict(back=.02), "the draw instead": dict(kind="draw"), "placebo: buy YES at the bid": dict(side=1)}.items():
            print(f"    {n:44}", L(go(**k)))
    else:
        for n, k in {"3c behind": dict(k=.03), "4c behind": dict(k=.04), "6c behind": dict(k=.06), "8c behind": dict(k=.08), "no quiet time": dict(quiet=0), "quiet 10 min": dict(quiet=10), "quiet 20 min": dict(quiet=20), "no model edge asked": dict(e=-1), "4c better than fair": dict(e=.04),
                     "placebo: the side a goal can hurt": dict(unsafe=True)}.items():
            print(f"    {n:44}", L(go(**k)))
    x = np.bincount(np.unique(f["m"], return_inverse=True)[1], f[MAIN[r][0]].to_numpy() * f["qty"].to_numpy())
    g = np.random.default_rng(0)
    fake = np.concatenate([(g.choice([-1, 1], (2000, len(x))) * x).sum(1) for _ in range(10)])
    print(f"    each match's sign flipped at random: a main measure this large in {100 * (fake >= x.sum()).mean():.2f}% of 20,000 draws")


def main(o, part, rules="AB"):
    d = Q.panel(o, part)
    ends = deep.table(LIST).drop_duplicates("match").set_index("match")["end"]
    print(f"{part}: {d.m.nunique()} matches")
    fills, num = {}, {}
    for r in rules:
        f = fills[r] = longshot(d) if r == "A" else dip(d)
        f.to_parquet(o / f"fills_{r}_{part}.parquet")
        n = num[r] = numbers(f, r)
        a, b = ("result", "15 minutes") if r == "A" else ("5 minutes", "result")
        print(f"\n{NAMES[r]}: {a} {n['main']:+.2f}c a contract (t {n['t']:+.2f}), {b} {n['second']:+.2f}c, halves {n['halves'][0]:+.1f} / {n['halves'][1]:+.1f}c, {n['matches']} matches, without the best five ${n['rest']:+.0f}")
        if part == "check":
            print("  CHECK:", "goes on to TEST" if n["t"] >= 2 and n["second"] > 0 else "STOPS HERE")
    if part == "test":
        h = holm({r: num[r]["p"] if r in num else 1.0 for r in "AB"})
        print()
        for r, n in num.items():
            ok = {"Holm p < 5%": h[r] < .05, "second measure > 0": n["second"] > 0, "both halves > 0": min(n["halves"]) > 0, "60+ matches": n["matches"] >= 60, "without the best five > 0": n["rest"] > 0}
            print(f"{NAMES[r]}: Holm p {h[r]:.4f}; " + "; ".join(f"{k}: {'yes' if v else 'NO'}" for k, v in ok.items()) + "  VERDICT:", "PASS" if all(ok.values()) else "FAIL")
    for r, f in fills.items():
        print(f"\n{NAMES[r]}, information")
        print("  all fills", Q.line(f, "qty"))
        info(d, f, r, DAYS[part], ends)
    return fills


def real(o, part, r, n=250):
    """how many of a random sample of simulated fills had a real trade past the price on our side"""
    f = pd.read_parquet(o / f"fills_{r}_{part}.parquet")
    f = T.fetch(f.sample(min(n, len(f)), random_state=0).reset_index(drop=True), o / f"tape_{part}.json")
    print(f"{NAMES[r]}, {part}: {len(f)} fills looked up; a taker traded past our price on our side in {100 * (f['past'] > 0).mean():.0f}%, for 10+ contracts in {100 * (f['past'] >= SIZE).mean():.0f}%; median {f['past'].median():.0f} contracts, {f['first'].median():.0f}s into the minute")
    print("  all", Q.line(f)), print("  10+", Q.line(f[f["past"] >= SIZE]))


if __name__ == "__main__":
    out, what = Path(sys.argv[1]), sys.argv[2]
    if what == "real":
        real(out, sys.argv[3], sys.argv[4])
    else:
        main(out, what, sys.argv[3] if len(sys.argv) > 3 else "AB")
