"""VERDICT VOID: the equal-per-match average used here is biased upward (+2.7% on no-edge simulations; see CLAUDE.md).

Why does the 90-day history say +4.5% a match for the live rules while live says ~0? Criteria fixed Nov 25 2026
before any of this data was downloaded.

    .venv/bin/python research/prints_vs_quotes.py HISTORY_DIR LIVE_DIR SIG_CSV

Same method as the history (lag_filter90.build, LAT 2s, live rules: in-play, edge 1-4%, fair >= 35%), run on the
matches the bot logged since Nov 9. A print counts only if the bot had logged that market in the 10s before it.
P = print-based return (history's method). Q = what the bot's own quotes give: first tick of each signal episode, bought
one tick later if the ask is still there. One vote per match, compared on matches that have both.
  NOT REACHABLE  P - Q > 0 with paired match-bootstrap p < 0.05
  FADED / LUCK   P <= half the history's equal-match return, and P - Q not significant
  INCONCLUSIVE   anything else
Descriptive: for each live-rule print, did the bot's last quote (<= 10s before) show that price or better, and did the
bot's own Polymarket mid give an edge of 1-4% there?
"""
import math, sys
import numpy as np, pandas as pd
import lag_filter90 as F


def equal(x):
    g = x.assign(r=x.won / x.cost - 1).groupby("m").r.mean()
    return g, 100 * g.mean(), 100 * g.std() / math.sqrt(len(g))


def capped(x, usd):
    g = x.groupby("m")[["u", "p"]].sum(); f = np.minimum(1, usd / g.u); u, p = g.u * f, g.p * f; r = p.sum() / u.sum()
    return 100 * r, 100 * math.sqrt(((p - r * u) ** 2).sum()) / u.sum()


def load(d):
    q = pd.read_parquet(f"{d}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "start_ts"], filters=[("taker", "==", True)])
    starts = q.groupby("condition_id").start_ts.first(); q["p0"] = np.where(q.outcome_index == 0, q.price, 1 - q.price)
    links = pd.read_parquet(f"{d}/links.parquet"); links = links[links.agree].reset_index(drop=True)
    return F.build(pd.read_parquet(f"{d}/kalshi_trades.parquet"), q, links, starts, 2.0), links


def show(n, x):
    g, e, se = equal(x); c = {u: capped(x, u) for u in (20, 100)}; s = F.stat(x)
    print(f"{n}: {len(g)} matches, {len(x):,} prints | equal per match {e:+.2f}% +/- {se:.2f} (t {e/se:.2f}) | $20 cap {c[20][0]:+.2f}% +/- {c[20][1]:.2f} | "
          f"$100 cap {c[100][0]:+.2f}% +/- {c[100][1]:.2f} | by dollars {s['ROI%']:+.2f}% +/- {s['se']:.2f}")
    return g, e


def main(H, V, SIG):
    h, _ = load(H); _, he = show("HISTORY Aug 10 - Nov 7", h)
    med = h.groupby("m").start.first().median(); show("  first half", h[h.start < med]); show("  second half", h[h.start >= med])
    late = h.groupby("m").start.first().quantile(.8); show("  last fifth", h[h.start >= late])
    x, L = load(V); n0 = len(x); x = x[x.seen10].copy() if "seen10" in x else x
    tk = {**{(i, 0): t for i, t in enumerate(L.ticker0)}, **{(i, 1): t for i, t in enumerate(L.ticker1)}}
    x["ticker"] = [tk[a] for a in zip(x.m, x.j)]; look = pd.read_parquet(f"{V}/lookup.parquet")   # ticker, ts -> the bot's last quote
    x["kts"] = x.ts.round(3); x = x.merge(look.assign(kts=look.ts.round(3)).drop(columns="ts").drop_duplicates(["ticker", "kts"]), on=["ticker", "kts"], how="left")
    x = x[x.q_ts.notna()]
    print(f"\nlive-rule prints {n0:,}; with a bot quote in the 10s before {len(x):,}")
    pg, pe = show("LIVE prints (history's method)", x)
    s = pd.read_csv(SIG); s = s[(s.edge <= .04) & (s.ep_tick == 1)]; s["won"] = s.result.map({"yes": 1., "no": 0.}); s = s[s.won.notna() & (s["aa1.2"] <= s.ask + 1e-9)]
    cid = {f"poly:{c}": i for i, c in enumerate(L.condition_id)}; s["m"] = s.event.map(cid); s = s[s.m.notna()]
    a = s["aa1.2"]; s["cost"] = a + F.FEE * a * (1 - a); s["u"] = s.cost; s["p"] = s.won - s.cost; s["count"] = 1.
    qg, qe = show("LIVE quotes (what the bot sees)", s)
    ix = sorted(set(pg.index) & set(qg.index)); d = (pg.loc[ix].to_numpy() - qg.loc[ix].to_numpy()); k = np.random.default_rng(0).integers(0, len(ix), (10000, len(ix))); b = d[k].mean(1)
    P, Q, p = 100 * pg.loc[ix].mean(), 100 * qg.loc[ix].mean(), float((b <= 0).mean())
    print(f"\nPAIRED on {len(ix)} matches: P {P:+.2f}%  Q {Q:+.2f}%  P - Q {100*d.mean():+.2f} +/- {100*b.std():.2f}, one-sided p {p:.3f}; history equal-match {he:+.2f}%")
    print("VERDICT:", "NOT REACHABLE" if d.mean() > 0 and p < .05 else "FADED / LUCK" if pe <= he / 2 else "INCONCLUSIVE")
    x["shown"] = x.q_ask <= x.a + 1e-9; x["mid_edge"] = x.q_fair / x.cost - 1
    x["kind"] = np.where(x.shown & x.mid_edge.between(.01, .04) & (x.q_spread <= .04), "price shown, bot edge 1-4%", np.where(x.shown & (x.mid_edge > .04), "price shown, bot edge >4%", np.where(x.shown, "price shown, bot edge <1%", "price not shown")))
    print("\nreachability of the live-rule prints"); print("share of prints by kind:", (100 * x.kind.value_counts(normalize=True)).round(1).to_dict())
    for n, y in x.groupby("kind"):
        show("  " + n, y)
    print("bot's Polymarket mid minus last Polymarket print, cents: mean %.2f median %.2f" % (100 * (x.q_fair - x.fair).mean(), 100 * (x.q_fair - x.fair).median()))


if __name__ == "__main__":
    sys.path.insert(0, "research"); pd.set_option("display.width", 220); main(*sys.argv[1:4])
