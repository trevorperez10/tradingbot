"""Follow-up on the one lead of study.py's second test (Polymarket US esports with global Polymarket's price). POST HOC: written
after seeing that result, on the same matches, so nothing here can pass a test. It asks what drives the lead.

    arch -x86_64 .venv/bin/python research/orderflow/lead.py OUT

Models are fitted on esports Dec 7 - 15 and scored on Dec 15 - 26, 10-contract taker orders 0.7s after the signal, full fee unless said."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow as F  # noqa: E402
import study as S  # noqa: E402

GAP = F.BASE + ["gap", "xret10", "xret60"]
SETS = {"GAP only": GAP, "GAP + book": GAP + F.BOOK, "GAP + flow": GAP + F.OFI + F.TRADE, "book only": S.OWN, "everything": S.ALL}


def diff(a, b):
    """Return of a minus return of b, clustered by event over both."""
    x, y = (f.assign(c=f["n"] * (f["price"] + f["fee"]), p=lambda z: z["n"] * z["v"] - z["n"] * (z["price"] + z["fee"])).groupby("g")[["p", "c"]].sum() for f in (a, b))
    j = x.merge(y, how="outer", left_index=True, right_index=True, suffixes=("a", "b")).fillna(0)
    ra, rb = j["pa"].sum() / j["ca"].sum(), j["pb"].sum() / j["cb"].sum()
    e = (j["pa"] - ra * j["ca"]) / j["ca"].sum() - (j["pb"] - rb * j["cb"]) / j["cb"].sum()
    return ra - rb, np.sqrt((e ** 2).sum())


def main():
    out = Path(sys.argv[1])
    d = pd.read_parquet(out / "table_esports.parquet").sort_values(["market", "t"], kind="stable").reset_index(drop=True)
    d["g"] = pd.factorize(d["event"])[0]
    tr, te = d[d["start_ts"] < S.SECOND0], d[d["start_ts"] >= S.SECOND0].reset_index(drop=True)
    days = (te["t"].max() - te["t"].min()) / 86400
    S.say(f"train {tr['g'].nunique()} matches, scored {te['g'].nunique()} matches over {days:.1f} days")
    P = {k: S.Ridge(tr, c, "y300")(te) for k, c in SETS.items()}
    y = te["y300"].to_numpy(float)
    for k, p in P.items():
        q = S.cl((y - tr["y300"].mean()) ** 2 - (y - p) ** 2, (y - tr["y300"].mean()) ** 2, te["g"].to_numpy())
        S.say(f"\n{k}: out-of-sample R2 at 300s {100 * q['r']:.2f}% (t {q['t']:.1f})")
        for thr in (0.005, 0.01, 0.015):
            f = S.taker(te, p, thr, "us")
            h = S.pnl(f, "res")
            S.say(f"  thr {100 * thr:.1f}c {S.line(S.pnl(f))}  held {100 * h['r']:+.1f}% (t {h['t']:+.1f}); ${S.pnl(f)['pnl'] / days:+.2f} a day")
    e = P["everything"]
    keep = S.taker(te, e, 0.01, "us")
    S.say("\n'everything', thr 1.0c")
    ok, q, h, hv, rest, per = S.judge(keep, days)
    S.say(f"  halves {100 * hv[0]:+.2f}% / {100 * hv[1]:+.2f}%; without best 5 matches ${rest:+.1f} of ${q['pnl']:+.1f}; held {S.line(h)}; 900s {S.line(S.pnl(keep, 'v900'))}")
    reb = keep.assign(fee=0.3 * keep["fee"])
    S.say(f"  with the 70% rebate (ends Dec 31 2026) {S.line(S.pnl(reb))}")
    S.say(f"  1c worse price {S.line(S.pnl(keep.assign(price=keep['price'] + .01)))}")
    for lat in F.LATS:
        S.say(f"  latency {lat}s {S.line(S.pnl(S.taker(te, e, 0.01, 'us', lat)))}")
    x = te.loc[keep["i"]].reset_index(drop=True)
    k = keep.reset_index(drop=True)
    side = np.where(np.abs(k["price"] - x["ask"]) < np.abs(k["price"] - (1 - x["bid"])), 1, -1)
    p = np.where(side > 0, x["mid"], 1 - x["mid"])
    raw = side * x["gap"] - x["spread"] / 2 - .3 * k["fee"]                       # global fair - cost at the rebated fee
    frozen = (raw / k["price"] >= 0.04) & (p + side * x["gap"] >= 0.35)
    S.say(f"  also a gap of the live trader's rule (4% after the rebated fee, side >= 35%): {frozen.mean():.0%} of fills")
    for lab, m in (("  in the live rule", frozen), ("  not in it", ~frozen)):
        S.say(f"    {lab:22}{S.line(S.pnl(k[m.to_numpy()]))}")
    S.say(f"  size: median {k['n'].median():.1f} contracts, ${(k['n'] * k['price']).median():.2f}; mean fair gap {100 * (side * x['gap']).mean():.1f}c, price {k['price'].mean():.2f}")

    for a, b in ((0, 1), (1, 5), (5, 10), (10, 11)):
        w = k["n"].between(a, b, inclusive="left")
        S.say(f"    {a}-{b} contracts filled   {S.line(S.pnl(k[w]))}" if b < 11 else f"    all 10 filled           {S.line(S.pnl(k[w]))}")
    S.say(f"  matches with a fill of $2 or more: {k[k['n'] * k['price'] >= 2]['g'].nunique()} of {te['g'].nunique()}")

    S.say("\nDoes the US book help choose among the live rule's own gaps? Grid times where the frozen gap rule holds, best price 0.7s later")
    par = []
    for s in (1, -1):
        px = te["ask"].to_numpy(float) if s > 0 else 1 - te["bid"].to_numpy(float)
        fair = (te["mid"] + te["gap"]).to_numpy(float) if s > 0 else 1 - (te["mid"] + te["gap"]).to_numpy(float)
        fee = 0.02085 * px * (1 - px)
        with np.errstate(invalid="ignore"):
            i = S.cooldown(te, np.flatnonzero((fair / (px + fee) - 1 >= 0.04) & (fair >= 0.35)), 300)
        ax = te["x_ask_0.7"].to_numpy(float)[i] if s > 0 else 1 - te["x_bid_0.7"].to_numpy(float)[i]
        n = np.where(ax <= px[i] + .02, np.minimum(te["x_qa_0.7" if s > 0 else "x_qb_0.7"].to_numpy(float)[i], 10), 0)
        z = S.frame(te, i, s, n, ax, 0.0695 * ax * (1 - ax), fair[i] * 0 + (te["mid"].to_numpy(float)[i] if s > 0 else 1 - te["mid"].to_numpy(float)[i]) + s * y[i], ax * np.nan)
        z["own"], z["gapm"] = s * P["book only"][i], s * P["GAP only"][i]
        par.append(z[n > 0])
    z = pd.concat(par)
    S.say(f"  all          {S.line(S.pnl(z))}; rebated fee {S.line(S.pnl(z.assign(fee=.3 * z['fee'])))}")
    a, b = z[z["own"] > 0], z[z["own"] <= 0]
    S.say(f"  book agrees  {S.line(S.pnl(a))}; held {S.line(S.pnl(a, 'res'))}\n  book against {S.line(S.pnl(b))}; held {S.line(S.pnl(b, 'res'))}")
    r, se = diff(a, b)
    S.say(f"  difference {100 * r:+.2f} points +/- {100 * se:.2f} (t {r / se:+.2f})")
    (out / "report_lead.txt").write_text("\n".join(S.OUT_LINES) + "\n")


if __name__ == "__main__":
    main()
