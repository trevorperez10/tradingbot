"""Polymarket US vs global hold-to-the-end backtest and diagnostic, SOCCER. Rules fixed Nov 30 2026 before any soccer
history was analysed (the fetch had not finished when this was written).

    .venv/bin/python research/pmus_soccer.py /var/tmp/pmus_soccer /var/tmp/pmus_sports

Question: does the esports gap strategy (buy on Polymarket US when it is 4%+ cheaper than global after the rebated fee)
work in soccer? Soccer was the one major category never tested (three-way). Global's soccer volume is about level with
Kalshi's, unlike US sports, so global might lead Polymarket US here as it does in esports.

Data: research/pmus_soccer_fetch.py (16 main leagues, ~90 days, at most 300 random matches a league; each match's
home / draw / away yes-no markets on both venues, linked exactly by slug; US and global 1-minute price histories,
start - 15 min to start + 3h). Control: esports markets from research/pmus_sports_fetch.py (/var/tmp/pmus_sports),
run through exactly the same code here.

Rules (identical to research/pmus_sports_backtest.py, which used research/pmus_backtest.trades):
- Each soccer market is its own binary. Both sides of each are tradable: YES (team wins / draw) at the US long ask,
  NO at the US short ask; global fair = the Yes token's CLOB price (1 - it for NO), last point at or before the US
  minute's real time minus 2s, at most 120s old. Offsets 60s (primary) and 70s for the US minute label.
- Signal: gap >= 4% after the rebated fee (0.0695 x 30% x p(1-p)), side fair 35-95%, ask 5-95c, US long + short <=
  1.06, in-play (US minute >= scheduled start), one buy per side per 5 min, at most 20 buys per market. Fill I (that
  minute's price) or W (next US point, no worse, within 90s). Held to the result (1 if that side won, else 0).
- Stats: pooled ROI (sum of returns / buys) with errors clustered by MATCH (all three markets of a match together;
  esports: the match). Halves split at the median start of matches with fair data.

METHOD VALID only if the esports control at 60s fill I is positive with t >= 2.
Soccer is a LEAD ("worth logging live") only if, at 60s and with the method valid:
  (1) fill I ROI > 0 with t >= 3 on 100+ matches with buys, (2) both halves positive, (3) fill W ROI > 0, and
  (4) the US price moves toward global after a signal: mean US move at 5 min > 0 with t >= 2 (clustered by match).
Otherwise NOT SUPPORTED. Per league, per market kind (home / draw / away) and YES vs NO are printed for information only
and can't make a lead.

Diagnostic (as research/pmus_why_esports.py, 60s, fill I signals): cents each venue moves toward closing the gap at
1 / 5 / 15 min, and the US share of the close; in-play Brier of the US mid vs global (YES side, one point per market
per 5 min, difference clustered by match).
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_backtest as P
import pmus_sports_backtest as B
import pmus_why_esports as W

ESPORTS = {"cs2", "lol", "dota2", "valorant"}


def st(y):
    """Pooled ROI, clustered by match."""
    if y.empty or y["match"].nunique() < 10: return dict(buys=len(y), matches=y["match"].nunique() if len(y) else 0, roi=np.nan, se=np.nan, t=np.nan)
    g = y.groupby("match").ret.agg(["sum", "size"]); r = g["sum"].sum() / g["size"].sum()
    se = math.sqrt(((g["sum"] - r * g["size"]) ** 2).sum()) / g["size"].sum()
    return dict(buys=len(y), matches=len(g), roi=100 * r, se=100 * se, t=r / se)


def load(SOC, ESP):
    k = pd.read_parquet(f"{SOC}/links.parquet"); k["grp"] = "soccer"
    f = pd.read_parquet(f"{SOC}/fails.parquet")
    print(f"soccer: {k['match'].nunique()} matches / {len(k)} markets linked, {len(f)} matches failed to download")
    e = pd.read_parquet(f"{ESP}/links.parquet"); e = e[e.game.isin(ESPORTS)].copy()
    e["grp"], e["match"], e["kind"] = "esports", e.cid, "match"
    K = pd.concat([k, e], ignore_index=True)
    eh, eg = pd.read_parquet(f"{ESP}/hist.parquet"), pd.read_parquet(f"{ESP}/glob.parquet")
    hist = pd.concat([pd.read_parquet(f"{SOC}/hist.parquet"), eh[eh.cid.isin(e.cid)]])
    glob = pd.concat([pd.read_parquet(f"{SOC}/glob.parquet"), eg[eg.cid.isin(e.cid)]])
    return K, hist, glob


def frame(K, hist, glob, off):
    x = B.build(K, hist, glob, off)
    return x.merge(K[["cid", "match", "kind", "game"]].rename(columns={"cid": "m"}), on="m")


def backtest(K, x60, x70):
    rows, info, res = [], [], {}
    for off, x in ((60, x60), (70, x70)):
        for grp, xg in x.groupby("grp"):
            cut = K[K.cid.isin(xg[xg.fair.notna()].m.unique())].start_ts.median()
            for mode in "IW":
                y = P.trades(xg, .04, .35, mode)
                a, b, c = st(y[y.start < cut]), st(y[y.start >= cut]), st(y)
                res[(off, grp, mode)] = (a, b, c, y)
                rows.append(dict(offset=off, group=grp, fill=mode, linked_matches=K[K.grp == grp]["match"].nunique(),
                                 with_fair=xg[xg.fair.notna()]["match"].nunique(), buys=c["buys"], matches=c["matches"],
                                 roi=c["roi"], se=c["se"], t=c["t"], first_half=a["roi"], second_half=b["roi"]))
    print("\n== Hold to result (pooled ROI %, match-clustered SE)")
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    y = res[(60, "soccer", "I")][3]
    if len(y):
        y = y.assign(side=np.where(y.j == 0, "YES", "NO"))
        for by, title in ((["game"], "league (30+ matches)"), (["kind", "side"], "market kind x side")):
            t = [dict(zip(by, k if isinstance(k, tuple) else (k,)), **st(g)) for k, g in y.groupby(by)]
            t = pd.DataFrame(t); t = t[t.matches >= (30 if by == ["game"] else 0)]
            print(f"\n== Soccer by {title}, 60s fill I (information only)")
            print(t.sort_values("matches", ascending=False).round(2).to_string(index=False) if len(t) else "none")
    return res


def diagnostic(x):
    x = x[x.fair.notna()].copy(); x["mid"] = x.ask - (x.width - 1) / 2
    lead, acc, us5 = [], [], {}
    for grp, xg in x.groupby("grp"):
        y = P.trades(xg, .04, .35, "I").copy()
        if y["match"].nunique() < 20: continue
        y["mid"] = y.ask - (y.width - 1) / 2
        row = {"group": grp, "matches": y["match"].nunique(), "signals": len(y), "gap at signal (c)": 100 * (y.fair - y.mid).mean()}
        for dt in W.HORIZONS:
            a = W.after(xg, y, dt)
            dus = (a.ask - (a.width - 1) / 2) - y.mid; dg = a.fair - y.fair
            mu, se = W.clustered(100 * dus, y["match"]); mg, sg = W.clustered(100 * dg, y["match"])
            if dt == 300: us5[grp] = (mu, se)
            row[f"US move {dt // 60}m (c)"] = f"{mu:+.2f}±{se:.2f}"
            row[f"global move {dt // 60}m (c)"] = f"{mg:+.2f}±{sg:.2f}"
            row[f"US share {dt // 60}m"] = f"{mu / (mu - mg):.0%}" if (mu - mg) else "–"
        lead.append(row)
        s = xg[(xg.j == 0) & xg.mid.between(0.01, 0.99)].copy()
        s = s[(s.t // 300).ne(s.groupby("m").t.shift() // 300)]
        bu, bg = (s.mid - s.won) ** 2, (s.fair - s.won) ** 2
        mu, se = W.clustered(bu - bg, s["match"])
        acc.append({"group": grp, "matches": s["match"].nunique(), "points": len(s), "Brier US": bu.mean(), "Brier global": bg.mean(),
                    "US - global": f"{mu:+.4f}±{se:.4f}",
                    "more accurate": "US" if mu + 2 * se < 0 else "global" if mu - 2 * se > 0 else "tie",
                    "mean |US - global| (c)": 100 * (s.mid - s.fair).abs().mean()})
    print("\n== Who moves after a gap (cents toward closing it; share = US part), 60s fill I signals")
    print(pd.DataFrame(lead).set_index("group").to_string())
    print("\n== In-play accuracy (Brier, lower is better; YES side, one point per market per 5 min)")
    print(pd.DataFrame(acc).set_index("group").round(4).to_string())
    return us5


def main(SOC, ESP):
    pd.set_option("display.width", 250)
    K, hist, glob = load(SOC, ESP)
    x60, x70 = frame(K, hist, glob, 60), frame(K, hist, glob, 70)
    res = backtest(K, x60, x70)
    us5 = diagnostic(x60)
    ci = res[(60, "esports", "I")][2]
    valid = ci["roi"] > 0 and ci["t"] >= 2
    a, b, c, _ = res.get((60, "soccer", "I"), (None, None, dict(matches=0, roi=np.nan, t=np.nan), None))
    w = res.get((60, "soccer", "W"), (None, None, dict(roi=np.nan), None))[2]
    mu, se = us5.get("soccer", (np.nan, np.nan))
    checks = {"I ROI > 0, t >= 3, 100+ matches": c["matches"] >= 100 and c["roi"] > 0 and c["t"] >= 3,
              "both halves > 0": bool(a and a["roi"] > 0 and b["roi"] > 0), "W ROI > 0": w["roi"] > 0,
              "US moves toward global at 5 min (t >= 2)": mu > 0 and mu / se >= 2}
    print(f"\nMETHOD (esports control 60s fill I: {ci['roi']:+.2f}%, t {ci['t']:.2f}):", "VALID" if valid else "NOT VALID")
    for k, v in checks.items(): print(f"  soccer {k}: {'yes' if v else 'no'}")
    print("VERDICT soccer:", "LEAD (worth logging live)" if valid and all(checks.values()) else
          "NOT SUPPORTED" if valid else "NO VERDICT (control failed)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
