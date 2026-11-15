"""Why does the esports lag strategy work? Two diagnostics (Nov 15 2026).

    python research/lag_diagnostics.py live [--db lag_trades_server.db]   # from the live quote log (every ask)
    python research/lag_diagnostics.py backtest SCRATCH                    # from the 90-day prints (lag.py output)

1. Who moves after a signal? For each in-play signal (the bot's rules: 1-4% edge, Polymarket spread <= 4c, fair
   >= 35%; one per market per minute), the same market's Kalshi ask / bid and Polymarket mid h seconds later. If
   Kalshi lags, Kalshi moves toward Polymarket and the gap closes from Kalshi's side. If Polymarket moves toward
   Kalshi, the "edge" was Polymarket noise. The baseline is every in-play quote (one per market-minute).
2. Do favourites pay at any gap? Every in-play ask (one per market-minute, 1 contract, held to the result, Kalshi
   fee) by Polymarket fair bucket × edge band, including gaps where Kalshi is *dearer* than Polymarket. If favourites
   pay there too, the edge is a favourite bias on Kalshi, not lag.

t-stats are by match (one match = one observation).
"""
import argparse, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np
import pandas as pd
pd.set_option("display.width", 230); pd.set_option("display.max_rows", 200)
FEE = 0.07
HORIZONS = (5, 15, 30, 60, 300)
FAIR_BINS = [0, 0.35, 0.65, 0.85, 1]
EDGE_BINS = [-1, -0.04, -0.02, 0, 0.01, 0.04, 0.10, 10]


def tstat(x: pd.Series) -> float:
    return x.mean() / (x.std() / np.sqrt(len(x))) if len(x) > 2 and x.std() > 0 else np.nan


def by_match(df: pd.DataFrame, col: str, event: str = "event_id") -> tuple[float, float, int]:
    pm = df.groupby(event)[col].mean().dropna()
    return pm.mean(), tstat(pm), len(pm)


def future(q: pd.DataFrame, sig: pd.DataFrame, h: float, cols: list[str], max_wait: float = 10.0) -> pd.DataFrame:
    """For each signal row, the same ticker's first quote at or after ts + h (within max_wait), same session."""
    key = q[["run_id", "ticker", "ts", *cols]].rename(columns={"ts": "fts", **{c: f"{c}_h" for c in cols}})
    s = sig.assign(look=sig.ts + h).sort_values("look")
    out = pd.merge_asof(s, key.sort_values("fts"), left_on="look", right_on="fts", by=["run_id", "ticker"],
                        direction="forward", tolerance=max_wait)
    return out


def converge_table(q, sig, label):
    rows = []
    for h in HORIZONS:
        f = future(q, sig, h, ["kalshi_ask", "kalshi_bid", "fair_prob"]).dropna(subset=["fts"])
        f["d_ask"] = (f.kalshi_ask_h - f.kalshi_ask) * 100
        f["d_bid"] = (f.kalshi_bid_h - f.kalshi_bid) * 100
        f["d_poly"] = (f.fair_prob_h - f.fair_prob) * 100
        f["gap0"] = (f.fair_prob - f.kalshi_ask) * 100
        f["gap_h"] = (f.fair_prob_h - f.kalshi_ask_h) * 100
        f["mark"] = (f.kalshi_bid_h - f.kalshi_ask) * 100           # sell at the bid h later, before fees
        r = {"set": label, "h (s)": h, "n": len(f), "matches": f.event_id.nunique(), "gap at signal c": f.gap0.mean(),
             "gap after c": f.gap_h.mean()}
        for c, name in (("d_ask", "Kalshi ask Δc"), ("d_bid", "Kalshi bid Δc"), ("d_poly", "Polymarket Δc"),
                        ("mark", "bid h later − ask paid c")):
            m, t, _ = by_match(f, c)
            r[name], r[name.split(" Δ")[0] + " t" if "Δ" in name else "mark t"] = m, t
        rows.append(r)
    return pd.DataFrame(rows)


def favourite_table(a: pd.DataFrame, label: str, event: str = "event_id") -> pd.DataFrame:
    a = a.assign(fbin=pd.cut(a.fair, FAIR_BINS), ebin=pd.cut(a.edge, EDGE_BINS, right=False))
    rows = []
    for (fb, eb), d in a.groupby(["fbin", "ebin"], observed=True):
        m, t, n = by_match(d, "ret", event)
        rows.append({"data": label, "Polymarket fair": str(fb), "edge vs Polymarket": str(eb), "matches": n,
                     "asks": len(d), "return": m, "t": t})
    return pd.DataFrame(rows)


def live(db_path: str) -> None:
    from database import TradeDB
    from kalshi_client import KalshiRestClient
    from lagtrader import fetch_results
    cols = ["run_id", "ts", "ticker", "event_id", "in_play", "fair_prob", "poly_spread", "kalshi_ask", "kalshi_bid",
            "edge"]
    with TradeDB(db_path) as db:
        parts = []
        for r in db.lag_sessions_df().run_id:
            x = db.lag_quotes_df(r, columns=cols)
            parts.append(x[(x.in_play == 1) & x.kalshi_ask.notna() & x.fair_prob.notna()])
        q = pd.concat(parts, ignore_index=True).drop(columns="in_play")
        del parts
        for c in ("fair_prob", "poly_spread", "kalshi_ask", "kalshi_bid", "edge"):
            q[c] = q[c].astype(np.float32)
        q = q.sort_values("ts")
        q["minute"] = (q.ts // 60).astype(np.int64)
        per_min = q.drop_duplicates(["ticker", "minute"])
        print(f"{len(q):,} in-play quotes, {q.event_id.nunique()} matches, "
              f"{pd.to_datetime(q.ts.min(), unit='s'):%b %d} - {pd.to_datetime(q.ts.max(), unit='s'):%b %d %H:%M} UTC")
        bot = (per_min.edge.between(0.01, 0.04) & (per_min.poly_spread <= 0.04 + 1e-9) & (per_min.fair_prob >= 0.35))
        print("\n## 1. Who moves after a signal (live quotes; cents; t by match)")
        t1 = pd.concat([converge_table(q, per_min[bot], "bot signals"),
                        converge_table(q, per_min[bot & (per_min.fair_prob >= 0.65)], "bot signals, fair 65%+"),
                        converge_table(q, per_min, "every in-play quote")])
        print(t1.round(2).to_string(index=False), flush=True)

        print("\n## 2. Every in-play ask by fair × gap (live quotes; 1 contract per market-minute)")
        results = fetch_results(db, KalshiRestClient(), list(per_min.ticker.unique()))
    a = per_min[per_min.poly_spread <= 0.04 + 1e-9].assign(result=lambda d: d.ticker.map(results))
    a = a[a.result.isin(["yes", "no"])]
    cost = a.kalshi_ask + FEE * a.kalshi_ask * (1 - a.kalshi_ask)
    a = a.assign(ret=(a.result == "yes") / cost - 1, fair=a.fair_prob)
    print(f"{len(a):,} resolved asks on {a.event_id.nunique()} matches")
    print(favourite_table(a, "live").round(3).to_string(index=False))


def backtest(S: str) -> None:
    k = pd.read_parquet(f"{S}/lag_prints.parquet")
    k = k[k.phase == "in-play"].copy()
    print(f"{len(k):,} in-play Kalshi prints with a fresh Polymarket price, {k.condition_id.nunique():,} matches")
    k["n"] = k["count"].clip(upper=100)
    k["usd"] = k.n * k.cost
    k["pnl"] = k.usd * k.ret
    k = k.assign(fbin=pd.cut(k.fair, FAIR_BINS), ebin=pd.cut(k.edge, EDGE_BINS, right=False))
    rows = []
    for (fb, eb), d in k.groupby(["fbin", "ebin"], observed=True):
        g = d.groupby("condition_id").agg(pnl=("pnl", "sum"), usd=("usd", "sum"), st=("start_ts", "first"))
        g = g.sort_values("st"); h = len(g) // 2
        rows.append({"Polymarket fair": str(fb), "edge vs Polymarket": str(eb), "matches": len(g),
                     "usd_k": g.usd.sum() / 1e3, "ROI": g.pnl.sum() / g.usd.sum(), "t": tstat(g.pnl),
                     "1st half": g.pnl[:h].sum() / g.usd[:h].sum(), "2nd half": g.pnl[h:].sum() / g.usd[h:].sum()})
    print("\n## 2. 90-day backtest: Kalshi prints by fair × gap (dollar-weighted, capped 100, 2s latency)")
    print(pd.DataFrame(rows).round(3).to_string(index=False))

    # 1 on prints: Kalshi and Polymarket moves after a band print
    p = pd.read_parquet(f"{S}/fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker"])
    p = p[p.taker]
    p["p0"] = np.where(p.outcome_index == 0, p.price, 1 - p.price)
    tape_p = p[["condition_id", "ts", "p0"]].rename(columns={"ts": "pts", "p0": "poly0"}).astype({"pts": float}).sort_values("pts")
    tape_k = k[["condition_id", "ts", "j", "a"]].assign(k0=lambda d: np.where(d.j == 0, d.a, 1 - d.a))
    tape_k = tape_k[["condition_id", "ts", "k0"]].rename(columns={"ts": "kts"}).sort_values("kts")
    sig = k[k.edge.between(0.01, 0.04) & (k.fair >= 0.35)].copy()
    sig["k0_now"] = np.where(sig.j == 0, sig.a, 1 - sig.a)
    sig["poly0_now"] = np.where(sig.j == 0, sig.fair, 1 - sig.fair)
    rows = []
    for h in HORIZONS:
        s = sig.assign(look=sig.ts + h).sort_values("look")
        s = pd.merge_asof(s, tape_k, left_on="look", right_on="kts", by="condition_id", direction="backward")
        s = pd.merge_asof(s.sort_values("look"), tape_p, left_on="look", right_on="pts", by="condition_id",
                          direction="backward")
        sgn = np.where(s.j == 0, 1, -1)                         # moves in the bought side's direction
        s["d_k"] = (s.k0 - s.k0_now) * sgn * 100
        s["d_p"] = (s.poly0 - s.poly0_now) * sgn * 100
        mk, tk, n = by_match(s.dropna(subset=["d_k"]), "d_k", "condition_id")
        mp, tp, _ = by_match(s.dropna(subset=["d_p"]), "d_p", "condition_id")
        rows.append({"h (s)": h, "matches": n, "gap at print c": (sig.fair - sig.a).mean() * 100,
                     "Kalshi last print Δc": mk, "Kalshi t": tk, "Polymarket last print Δc": mp, "Polymarket t": tp})
    print("\n## 1. 90-day backtest: price moves after a 1-4% print (bought side's direction, cents)")
    print(pd.DataFrame(rows).round(2).to_string(index=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["live", "backtest"])
    ap.add_argument("scratch", nargs="?")
    ap.add_argument("--db", default=str(ROOT / "lag_trades_server.db"))
    args = ap.parse_args()
    live(args.db) if args.mode == "live" else backtest(args.scratch)
