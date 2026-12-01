"""Why does the Polymarket US vs global gap pay in esports and not in other sports? (Nov 30 2026). Diagnostic, no pass
rule: it explains a result already known (research/pmus_sports_backtest.py: esports +3.5% t 3.75; tennis +0.5%; NBA,
NHL, MLB, college sports, UFC negative).

    .venv/bin/python research/pmus_why_esports.py /var/tmp/pmus_sports

Hypotheses, written before any of these numbers were computed:
  H1 leadership: the trade uses global Polymarket as the fair price. It can only pay where global moves first and US
     catches up. Prediction: after a gap, esports' gap closes mostly by the US price moving toward global; in sports
     where it fails, mostly by global moving toward US (global was the stale one).
  H2 accuracy: where US prices are at least as accurate as global (US market makers quote off sportsbook feeds), a gap
     means global is wrong. Prediction: in-play Brier score of US mid vs global relative to esports.
  H3 noise: elsewhere, gaps are wide or bouncing US quotes. Prediction: wider US spreads and more gaps gone a minute later.

Data and signals exactly as pmus_sports_backtest.py (60s offset, fill I, US 1-minute prices, global CLOB 1-minute
history, gap >= 4% after the rebated fee, side fair 35-95%, in-play, one buy per side per 5 min). Everything is pooled
over signals with match-clustered standard errors.
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P
import pmus_sports_backtest as B

HORIZONS = (60, 300, 900)


def clustered(v, m):
    """Mean of v with a match-clustered SE."""
    d = pd.DataFrame({"v": v, "m": m}).dropna()
    if d.m.nunique() < 10:
        return np.nan, np.nan
    g = d.groupby("m").v.agg(["sum", "size"])
    mu = g["sum"].sum() / g["size"].sum()
    se = math.sqrt(((g["sum"] - mu * g["size"]) ** 2).sum()) / g["size"].sum()
    return mu, se


def after(x, y, dt):
    """For each signal, the same (match, side) row at the first US minute >= t + dt."""
    x = x[["m", "j", "t", "ask", "width", "fair"]].copy()
    x["k"] = x.m.astype(str) + "|" + x.j.astype(str)
    q = y[["m", "j", "t"]].copy()
    q["k"] = q.m.astype(str) + "|" + q.j.astype(str)
    q["tt"] = (q.t + dt).astype(float)
    q = q.reset_index().sort_values("tt", kind="stable")
    x = x.assign(t=x.t.astype(float)).sort_values("t", kind="stable").rename(columns={"t": "t2"})
    r = pd.merge_asof(q, x[["k", "t2", "ask", "width", "fair"]], left_on="tt", right_on="t2", by="k", direction="forward",
                      tolerance=180.0)
    return r.set_index("index").reindex(y.index)


def main(D):
    pd.set_option("display.width", 250)
    K = pd.read_parquet(f"{D}/links.parquet")
    if "grp" not in K.columns:                                     # pmus_niche links already carry their group
        K["grp"] = K.game.map(lambda g: B.GROUP.get(g, g))
    x = B.build(K, pd.read_parquet(f"{D}/hist.parquet"), pd.read_parquet(f"{D}/glob.parquet"), 60)
    x = x[x.fair.notna()]
    x["mid"] = x.ask - (x.width - 1) / 2
    lead, acc, noise = [], [], []
    for grp, xg in x.groupby("grp"):
        y = P.trades(xg, .04, .35, "I")
        if y.m.nunique() < 20:
            continue
        y = y.copy()
        y["mid"] = y.ask - (y.width - 1) / 2
        gap0 = y.fair - y.mid
        row = {"group": grp, "matches": y.m.nunique(), "signals": len(y), "gap at signal (c)": 100 * gap0.mean()}
        for dt in HORIZONS:
            a = after(xg, y, dt)
            dus = (a.ask - (a.width - 1) / 2) - y.mid             # + = US moved up, toward global
            dg = a.fair - y.fair                                  # - = global moved down, toward US
            mu_us, se_us = clustered(100 * dus, y.m)
            mu_g, se_g = clustered(100 * dg, y.m)
            share = mu_us / (mu_us - mu_g) if (mu_us - mu_g) else np.nan
            row[f"US move {dt // 60}m (c)"] = f"{mu_us:+.2f}±{se_us:.2f}"
            row[f"global move {dt // 60}m (c)"] = f"{mu_g:+.2f}±{se_g:.2f}"
            row[f"US share {dt // 60}m"] = f"{share:.0%}" if share == share else "–"
        r = B.st(y)
        row["hold ROI"] = f"{r['roi']:+.1f}% (t {r['t']:.1f})"
        lead.append(row)

        # H2: accuracy of each venue in play, one point per match-side per 5 minutes, side j = 0 only (avoid double counting)
        s = xg[(xg.j == 0) & xg.mid.between(0.01, 0.99)].copy()
        s = s[(s.t // 300).ne(s.groupby("m").t.shift() // 300)]
        bu, bg = (s.mid - s.won) ** 2, (s.fair - s.won) ** 2
        mu, se = clustered(bu - bg, s.m)
        acc.append({"group": grp, "matches": s.m.nunique(), "points": len(s), "Brier US": bu.mean(), "Brier global": bg.mean(),
                    "US - global": f"{mu:+.4f}±{se:.4f}", "more accurate": ("US" if mu + 2 * se < 0 else "global" if mu - 2 * se > 0 else "tie"),
                    "mean |US - global| (c)": 100 * (s.mid - s.fair).abs().mean()})

        # H3: spreads and whether the gap is still there a minute later
        a1 = after(xg, y, 60)
        still = (a1.fair / (a1.ask + 0.0695 * .3 * a1.ask * (1 - a1.ask)) - 1) >= 0.04
        noise.append({"group": grp, "US spread at signal (c)": 100 * (y.width - 1).mean(),
                      "median US spread in play (c)": 100 * (xg.width - 1).median(),
                      "gap still >= 4% 1m later": f"{still.mean():.0%}",
                      "US ask back up >= 2c in 1m": f"{((a1.ask - y.ask) >= .02).mean():.0%}"})
    for title, rows in (("H1: who moves after a gap (cents toward closing it; share = US part of the total)", lead),
                        ("H2: in-play accuracy (Brier; lower is better; difference clustered by match)", acc),
                        ("H3: spread and persistence", noise)):
        print(f"\n== {title}")
        print(pd.DataFrame(rows).set_index("group").round(4).to_string())


if __name__ == "__main__":
    main(sys.argv[1])
