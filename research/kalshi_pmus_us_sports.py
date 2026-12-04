"""Does Polymarket US lag Kalshi in US sports, the way it lags global Polymarket in esports? Rules fixed Nov 30 2026
before any Kalshi price in this data was looked at.

    .venv/bin/python research/kalshi_pmus_fetch.py /var/tmp/pmus_sports     # Kalshi events, links, 1-minute candles
    .venv/bin/python research/kalshi_pmus_us_sports.py /var/tmp/pmus_sports

Background: research/pmus_why_esports.py found Polymarket US is MORE accurate than global Polymarket in US sports and
doesn't move toward it, so global is the wrong leader there. Kalshi dominates US sports volume (venue_volume.py), so
the hypothesis is that Kalshi leads and Polymarket US catches up.

Data: Polymarket US 1-minute price histories (hist.parquet: cid, t = label at the start of the minute, lp / sp = long /
short price) for the US-sports markets research/pmus_sports_fetch.py linked to global (nba, nhl, nfl, cfb, cbb, wcbb,
mlb; Aug 28 - Nov 26 2026). Kalshi game-winner events (KXNBAGAME, KXNHLGAME, KXNFLGAME, KXNCAAFGAME, KXNCAAMBGAME,
KXNCAAWBGAME, KXMLBGAME), linked to the US markets with matcher.EventResolver (default threshold 85, both teams,
orientation check, one candidate, contested claims rejected) on team locations (US team name minus its nickname, as
Kalshi labels them) and start time; links whose Kalshi result disagrees with the US winner are dropped and counted.
Kalshi 1-minute candlesticks (yes bid / ask close at end_period_ts) for the YES market of the US long team. Every
linked market is fetched (no sample); fetch failures are reported.

Fair: Kalshi mid = (bid + ask) / 2 of the last candle with end_period_ts <= the US minute's real time - 2s, at most 300s
old (candles are omitted in minutes with no change), only when the Kalshi spread is <= 4c and 0 < bid < ask < 1.
US real time = label + offset, offsets 60s (primary) and 70s, as in pmus_sports_backtest.py.
Signal and fills exactly as research/pmus_backtest.trades: gap >= 4% after the rebated US fee (0.0695 x 30% x p(1-p)),
side fair 35-95%, ask 5-95c, US long + short <= 1.06, in-play (US minute >= scheduled start), one buy per side per 5 min,
at most 20 per side; fill I (that minute's price) or W (next point, no worse, within 90s). Held to the result.
Pooled ROI over buys with match-clustered errors; halves split at the median start of matches with a fair.
Groups: each league and "all" (every league pooled).

Diagnostic (as pmus_why_esports.py, 60s, fill I signals): after a gap, cents the US mid moved toward Kalshi and the
Kalshi fair moved toward US at 1 / 5 / 15 min, and the US share of the total close; in-play Brier score of US mid vs
Kalshi mid (one point per match per 5 min, long side), difference clustered by match.

PASS RULE for a league (and for "all"), all at 60s fill I unless stated:
  ROI > 0 with t >= 3 on 100+ matches with buys, both halves positive, fill W ROI > 0, and the US price moving toward
  Kalshi after a gap: US move at 5 min > 0 with t >= 2 and US share of the 5-min close >= 25%.
Several leagues are tested, so a single league passing at t just above 3 is weaker evidence than it looks. A PASS only
means "worth logging live" (Polymarket US vs Kalshi quotes), never trading.
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P
import pmus_sports_backtest as B
import pmus_why_esports as W

LEAGUES = ["nba", "nhl", "nfl", "cfb", "cbb", "wcbb", "mlb"]
FEE = 0.0695 * .3


def build(K, hist, kc, off):
    """One row per US minute and side, with the Kalshi fair for that side."""
    h = hist.merge(K[["cid", "us_winner", "start_ts", "grp"]], on="cid")
    h = h[h.lp.notna() & h.sp.notna()].sort_values(["cid", "t"], kind="stable").drop_duplicates(["cid", "t"])
    for c in ("t", "lp", "sp"):
        h["n" + c] = h.groupby("cid")[c].shift(-1)
    h["key"] = (h.t + off - 2.0).astype(float)
    h = h.sort_values("key", kind="stable")
    k = kc.copy()
    k["kt"] = k.end_ts.astype(float)
    ok = (k.bid > 0) & (k.ask < 1) & (k.ask > k.bid) & (k.ask - k.bid <= 0.04 + 1e-9)
    k["p0"] = np.where(ok, (k.bid + k.ask) / 2, np.nan)
    k = k[["cid", "kt", "p0"]].sort_values("kt", kind="stable")
    h = pd.merge_asof(h, k, left_on="key", right_on="kt", by="cid", direction="backward", tolerance=300.0)
    out = []
    for s, a, na in ((0, "lp", "nlp"), (1, "sp", "nsp")):
        f = h.p0 if s == 0 else 1 - h.p0
        out.append(pd.DataFrame(dict(m=h.cid, t=h.t, j=s, ask=h[a], nask=h[na], gap=h.nt - h.t, width=h.lp + h.sp,
                                     fair=f, won=(h.us_winner == s).astype(float), start=h.start_ts, grp=h.grp)))
    x = pd.concat(out)
    return x[x.t >= x.start].sort_values("t", kind="stable").reset_index(drop=True)


def diag(xg, y):
    """Who moves after a gap, and in-play accuracy, for one group (pmus_why_esports.py with Kalshi as the fair)."""
    y = y.copy()
    y["mid"] = y.ask - (y.width - 1) / 2
    row = {"gap (c)": 100 * (y.fair - y.mid).mean()}
    for dt in (60, 300, 900):
        a = W.after(xg, y, dt)
        dus = (a.ask - (a.width - 1) / 2) - y.mid
        dk = a.fair - y.fair
        mu_us, se_us = W.clustered(100 * dus, y.m)
        mu_k, se_k = W.clustered(100 * dk, y.m)
        share = mu_us / (mu_us - mu_k) if (mu_us - mu_k) else np.nan
        row[f"US {dt // 60}m"] = f"{mu_us:+.2f}±{se_us:.2f}"
        row[f"Kalshi {dt // 60}m"] = f"{mu_k:+.2f}±{se_k:.2f}"
        row[f"US share {dt // 60}m"] = share
        if dt == 300:
            row["_us5"], row["_us5t"], row["_share5"] = mu_us, mu_us / se_us if se_us else np.nan, share
    s = xg[(xg.j == 0) & xg.fair.notna()].copy()
    s["mid"] = s.ask - (s.width - 1) / 2
    s = s[s.mid.between(0.01, 0.99)]
    s = s[(s.t // 300).ne(s.groupby("m").t.shift() // 300)]
    bu, bk = (s.mid - s.won) ** 2, (s.fair - s.won) ** 2
    mu, se = W.clustered(bu - bk, s.m)
    acc = {"matches": s.m.nunique(), "points": len(s), "Brier US": bu.mean(), "Brier Kalshi": bk.mean(),
           "US - Kalshi": f"{mu:+.4f}±{se:.4f}",
           "more accurate": "US" if mu + 2 * se < 0 else "Kalshi" if mu - 2 * se > 0 else "tie",
           "mean |US - Kalshi| (c)": 100 * (s.mid - s.fair).abs().mean(),
           "US spread (c)": 100 * (xg.width - 1).median()}
    return row, acc


def main(D):
    pd.set_option("display.width", 260)
    K = pd.read_parquet(f"{D}/kalshi_links.parquet")
    kc = pd.read_parquet(f"{D}/kalshi_candles.parquet")
    hist = pd.read_parquet(f"{D}/hist.parquet")
    K = K[K.cid.isin(kc.cid.unique())]
    print("linked US markets with Kalshi candles:", K.grp.value_counts().to_dict())
    rows, drows, arows, verdict = [], [], [], {}
    for off in (60, 70):
        x = build(K, hist, kc, off)
        x = pd.concat([x, x.assign(grp="all")])
        for grp in LEAGUES + ["all"]:
            xg = x[x.grp == grp]
            if xg.empty:
                continue
            cut = K[K.cid.isin(xg[xg.fair.notna()].m.unique())].start_ts.median()
            r = {}
            for mode in "IW":
                y = P.trades(xg, .04, .35, mode, FEE)
                a, b, c = B.st(y[y.start < cut]), B.st(y[y.start >= cut]), B.st(y)
                r[mode] = (a, b, c, y)
                rows.append(dict(offset=off, group=grp, fill=mode, linked=xg.m.nunique(),
                                 with_fair=xg[xg.fair.notna()].m.nunique(), buys=c["buys"], matches=c["matches"],
                                 roi=c["roi"], se=c["se"], t=c["t"], first_half=a["roi"], second_half=b["roi"]))
            if off == 60:
                a, b, I, y = r["I"]
                Wr = r["W"][2]
                d = a_ = None
                if y.m.nunique() >= 10:
                    d, a_ = diag(xg, y)
                    drows.append({"group": grp, "matches": y.m.nunique(), "signals": len(y),
                                  **{k: v for k, v in d.items() if not k.startswith("_")}})
                    arows.append({"group": grp, **a_})
                ok = (I["matches"] >= 100 and I["roi"] > 0 and I["t"] >= 3 and a["roi"] > 0 and b["roi"] > 0
                      and Wr["roi"] > 0 and d is not None and d["_us5"] > 0 and d["_us5t"] >= 2 and d["_share5"] >= .25)
                verdict[grp] = "PASS" if ok else "no"
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    print("\n== Who moves after a gap (60s, fill I signals; cents toward closing it; share = US part of the close)")
    print(pd.DataFrame(drows).set_index("group").round(2).to_string())
    print("\n== In-play accuracy (Brier, lower is better; long side, one point per match per 5 min)")
    print(pd.DataFrame(arows).set_index("group").round(4).to_string())
    print("\nVERDICT (60s I: t >= 3 on 100+ matches, ROI > 0, both halves > 0, W > 0, US moves toward Kalshi t >= 2,"
          " US share >= 25%):")
    print("  ", ", ".join(f"{g} {v}" for g, v in verdict.items()))


if __name__ == "__main__":
    main(sys.argv[1])
