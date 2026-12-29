"""The brief's questions, answered descriptively. Run after `study.py final`; nothing here can pass a test.

    arch -x86_64 .venv/bin/python research/breakout/answers.py OUT [kalshi us esports]

"Move" = change of the mid in the direction bet, from the signal bar, in cents, before any cost: positive = continuation for a
break, reversal for a failure. One contract a signal, all periods together, errors by event."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import study as S  # noqa: E402
from study import cl, line, pnl, say  # noqa: E402


def own(x):
    return np.where(x["d"] > 0, x["mid"], 1 - x["mid"])


def move(x, h):
    y = 100 * (x[f"mk{h}"].to_numpy(float) - own(x))
    k = np.isfinite(y)
    return cl(y[k], np.ones(k.sum()), pd.factorize(x["event"][k])[0]) if k.sum() else cl(np.zeros(1), np.zeros(1), np.zeros(1, int))


def cost(x):
    p = np.where(x["d"] > 0, x["mid"] + x["spread"] / 2, 1 - x["mid"] + x["spread"] / 2)
    return 100 * np.nanmean(x["spread"] / 2 + x["rate"] * p * (1 - p))


def moves(name, x, H):
    say(f"  {name:44}{len(x):8,}{x['event'].nunique():6,}  " + "".join(f"{q['r']:+7.2f} ({q['t']:+5.1f})" for q in (move(x, h) for h in H)) + f"{cost(x):8.2f}")


def diff(a, b, h):
    """Mean move of a minus b, clustered by event."""
    z = pd.concat([a.assign(w=1.0), b.assign(w=0.0)])
    y = 100 * (z[f"mk{h}"].to_numpy(float) - own(z))
    k = np.isfinite(y)
    y, w, g = y[k], z["w"].to_numpy()[k], pd.factorize(z["event"][k])[0]
    ma, mb = y[w > 0].mean(), y[w == 0].mean()
    e = np.where(w > 0, (y - ma) / (w > 0).sum(), -(y - mb) / (w == 0).sum())
    se = np.sqrt((np.bincount(g, e) ** 2).sum())
    return f"{ma - mb:+.2f}c +/- {se:.2f} (t {(ma - mb) / se:+.1f})"


def book(out, kind):
    d = S.load(out, kind, True)
    d["rate"] = d["fee"] / (d["price"] * (1 - d["price"]))
    d["rate"] = d["rate"].fillna(d["rate"].median())
    H, h = S.ALLH[kind], S.HS[kind][1]
    K = kind == "kalshi"
    say(f"\n{'=' * 130}\n{kind.upper()}")
    br, fl = d[(d["kind"] == "break") & (d["trig"] == "plain")], d[d["kind"] == "fail"]
    ro, orb = br[br["strat"] == "roll"], br[br["strat"] == "orb"]
    say(f"Moves in the direction bet, cents (t), by minutes after the signal; last column: cost of buying (half spread + fee)\n  {'':44}{'signals':>8}{'events':>6}  " + "".join(f"{str(x) + ' min':>16}" for x in H) + f"{'cost':>8}")
    base = d[d["kind"] == "base"]
    moves("random time and side", base[base["strat"] == "random"], H)
    for W, x in base[base["strat"] == "momentum"].groupby("look"):
        moves(f"momentum: 3c+ move over {W} bars, no range", x, H)
    if not K:
        moves("3c gap to the leading venue", base[base["strat"] == "gap"], H)
    for W, x in ro.groupby("look"):
        moves(f"break of the last {W} bars: all", x, H)
        moves("   range compressed", x[x["compressed"]], H)
        moves("   volatility calm", x[x["calm"]], H)
        moves("   history known, not compressed", x[x["pct"].notna() & ~x["compressed"]], H)
    for a, x in orb.groupby("anchor"):
        moves(f"opening range after {a}", x, H)
    say("  Confirmation, all breaks (rolling + opening)")
    for f in ("volume", "quotes", "big") + (() if K else ("flow", "cross")):
        moves(f"   with {f}", br[br[f]], H)
        moves(f"   without {f}", br[~br[f]], H)
    moves("   held outside the range (entry later)", d[(d["kind"] == "break") & (d["trig"] == "hold")], H)
    say("  Failed breaks: move back against the break, after the failure")
    for n, x in (("all", fl), ("on quiet volume", fl[fl["quiet_vol"]]), ("quotes never outside", fl[~fl["quotes"]]), ("break went 4c+", fl[fl["far"]]), ("second failure at a level", fl[fl["repeat"]])) + (() if K else (("leader did not move", fl[fl["against"]]),)):
        moves(f"   {n}", x, H)
    allb = pd.concat([ro, orb])
    allb["wq"] = pd.cut(allb["width"], [-1, .0051, .0201, .0501, 1], labels=["0-0.5c", "1-2c", "2.5-5c", "over 5c"]).astype(str)
    allb["pq"] = pd.cut(np.minimum(allb["mid"], 1 - allb["mid"]), [0, .1, .25, .5], labels=["3-10c / 90-97c", "10-25c / 75-90c", "25-75c"]).astype(str)
    allb["sq"] = pd.cut(allb["spread"], [0, .0101, .0301, .11], labels=["1c or less", "1.5-3c", "over 3c"]).astype(str)
    if K:
        allb["lq"] = pd.cut(allb["left"] / 3600, [-1, 3, 24, 96, 1e6], labels=["a: last 3h", "b: 3-24h", "c: 1-4 days", "d: over 4 days"]).astype(str)
        allb["vq"] = pd.cut(allb["cumvol"], [0, 5e3, 5e4, 1e12], labels=["a: under 5k traded", "b: 5-50k", "c: over 50k"]).astype(str)
    else:
        allb["lq"] = pd.cut(allb["since"] / 60, [-1e9, 0, 30, 90, 1e9], labels=["a: before start", "b: first 30 min", "c: 30-90 min", "d: later"]).astype(str)
        allb["vq"] = pd.cut(allb["qshown"], [-1, 10, 100, 1e12], labels=["a: under 10 shown", "b: 10-100", "c: over 100"]).astype(str)
    for c, n in (("wq", "range width"), ("pq", "price"), ("sq", "spread"), ("lq", "time"), ("vq", "liquidity"), ("cat", "category")):
        say(f"  All breaks by {n}")
        for v, x in allb.groupby(c):
            moves(f"   {v}", x, H)
    say(f"\nDifferences in the {h}-minute move")
    x = ro[ro["pct"].notna()]
    say(f"  compressed minus not compressed           {diff(x[x['compressed']], x[~x['compressed']], h)}")
    say(f"  calm minus not calm                       {diff(x[x['calm']], x[~x['calm']], h)}")
    say(f"  with volume minus without                 {diff(br[br['volume']], br[~br['volume']], h)}")
    say(f"  with quotes minus without                 {diff(br[br['quotes']], br[~br['quotes']], h)}")
    say(f"  breaks minus same-window momentum         {diff(ro, base[base['strat'] == 'momentum'], h)}")
    if not K:
        say(f"  leader moved our way minus not            {diff(br[br['cross']], br[~br['cross']], h)}")
        leader(br, base, H, h)
    # does compression predict the size of the next move?
    x = x.assign(sz=100 * (x[f"mk{h}"] - own(x)).abs())
    a, b = x[x["compressed"]]["sz"].mean(), x[~x["compressed"]]["sz"].mean()
    say(f"  absolute {h}-minute move after a break: {a:.2f}c compressed, {b:.2f}c not")
    lo = lambda p: np.log(p / (1 - p))
    z = br[(br[f"mk{h}"] > 0.005) & (br[f"mk{h}"] < 0.995)]
    y = lo(z[f"mk{h}"].to_numpy(float)) - lo(own(z))
    q = cl(y, np.ones(len(y)), pd.factorize(z["event"])[0])
    say(f"  log-odds move after a break, markets still open: {q['r']:+.4f} (t {q['t']:+.1f})")
    freq(d)
    say("\nWays in and out, all plain breaks and all failures, return on cost")
    for n, x in (("breaks", br), ("compressed breaks", ro[ro["compressed"]]), ("failures", fl)):
        say(f"  {n}: marketable, value at {h} min     {line(pnl(x, f'mk{h}'))}\n{'':8}round trip at {h} min          {line(pnl(x, f'rt{h}'))}\n{'':8}stop / target exits           {line(pnl(x, 'st'))}\n"
            f"{'':8}held to the result            {line(pnl(x, 'res'))}\n{'':8}resting at the best bid       {line(pnl(x, 'j_mk', price='j_px', fee='j_fee', n='j_n'))}  filled {(x['j_n'] > 0).mean():.0%}")
        if n != "failures":
            say(f"{'':8}resting at the broken edge    {line(pnl(x, 'r_mk', price='r_px', fee='r_fee', n='r_n'))}  filled {(x['r_n'] > 0).mean():.0%}")


def leader(br, base, H, h):
    say("  Breaks by the leading venue's price at that moment (its mid minus ours, our way)")
    for n, a, b in (("leader 2c+ behind the break", -1, -.0199), ("within 2c", -.0199, .0199), ("leader 2c+ ahead", .0199, 1)):
        moves(f"   {n}", br[(br["lead"] > a) & (br["lead"] <= b)], H)
    g = base[base["strat"] == "gap"]
    b = br[br["lead"] >= 0.03 - 1e-9]
    say(f"  3c+ gap WITH a break minus 3c+ gap alone  {diff(b, g, h)}")
    x = br[br["lead"].notna() & br[f"mk{h}"].notna()]
    y = 100 * (x[f"mk{h}"].to_numpy(float) - own(x))
    A = np.column_stack([np.ones(len(x)), 100 * x["lead"].to_numpy(float)])
    c, *_ = np.linalg.lstsq(A, y, rcond=None)
    e, gi = y - A @ c, pd.factorize(x["event"])[0]
    m = np.column_stack([np.bincount(gi, A[:, k] * e) for k in (0, 1)])
    V = np.linalg.inv(A.T @ A)
    se = np.sqrt(np.diag(V @ (m.T @ m) @ V))
    say(f"  {h}-minute move = {c[0]:+.2f}c (t {c[0] / se[0]:+.1f}) for the break itself {c[1]:+.2f} (t {c[1] / se[1]:+.1f}) per cent of gap")


def freq(d):
    o = d[(d["strat"] == "orb") & ((d["kind"] == "none") | ((d["kind"].isin(["break", "fail"])) & (d["trig"] == "plain")))]
    k = o.drop_duplicates(["market", "base", "hi", "lo", "width", "split_ts", "kind"])
    say("  Opening ranges: how often they break, and how often a break fails (back inside by 1c)")
    for b, x in k.groupby("base"):
        n0, nb, nf = ((x["kind"] == v).sum() for v in ("none", "break", "fail"))
        say(f"    {b:18}{n0 + nb:7,} ranges; broke {nb / max(n0 + nb, 1):.0%}; of those failed {min(nf / max(nb, 1), 1):.0%}")


def main():
    out = Path(sys.argv[1])
    kinds = sys.argv[2:] or ["esports", "us", "kalshi"]
    for k in kinds:
        book(out, k)
    (out / f"report_answers{'_' + '_'.join(kinds) if len(sys.argv) > 2 else ''}.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    main()
