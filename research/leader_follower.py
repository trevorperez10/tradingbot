"""Leader / follower screen across every linkable Kalshi / global Polymarket / Polymarket US market pair (Dec 1 2026).
Research only: reads data already on disk, no network, no orders.

    .venv/bin/python research/leader_follower.py /var/tmp/leader_follower      # writes report.txt + rows.csv there

Generalizes research/pmus_why_esports.py (which found the Polymarket US vs global esports edge: US moves toward global
after a gap, and global is the more accurate venue only in esports) into one test run on every group x venue pair.

RULE (fixed Dec 1 2026 before this module was run on any data; sha256 of the text between the RULE and END RULE lines
is printed in report.txt):

Prices, on a UTC minute grid T (value known at T):
- Polymarket US: 1-minute price-history row labelled T - 60 (the label is the start of the minute). Mid of long price
  and 1 - short price when long + short - 1 <= 0.06, else missing; non-sports (one price) uses the long price.
  Carried forward at most 10 minutes (non-sports: 60, as research/kalshi_pmus_nonsports.py).
- Global Polymarket: last CLOB price-history point at or before T, at most 120s old.
- Kalshi quotes (US sports, non-sports): mid of the 1-minute candle ending at T (candles are omitted when nothing
  changed: carried forward at most 60 minutes), only when yes bid >= 0.01 and ask - bid <= 0.06.
- Kalshi prints (esports, tennis; no candles on disk): volume-weighted price of the prints in (T - 60, T], team 0
  implied (ticker1 prints as 1 - price), carried forward at most 10 minutes.
- All prices are for the same side of one market (the Polymarket US long side, or the Kalshi YES market).

Phase: sports, esports, tennis, soccer, niche: in play (T >= scheduled start), at most 12 h after it. Non-sports:
pre-resolution (more than 60 minutes before the earliest close, as kalshi_pmus_nonsports.py).
A price is usable at T only inside [0.02, 0.98].

Who moves (per venue pair A, B in a group):
- Signal: both prices usable at T and |p_A - p_B| >= 0.04; at most one signal per market per 5-minute clock bucket.
- Skip one minute: moves are measured from T + 1 min to T + 1 + h, h = 1, 15, 60 min, signed so that positive closes
  the gap seen at T. The skip makes independent minute-to-minute noise (print bounce, a stale or misaligned sample,
  the up-to-120s-old global point) cancel in expectation; without it, a noisy venue's own reversion looks like
  following (global's last-trade history "reverts" 5c in the first minute in every sport, pmus_why_esports.py).
  Both prices must exist at T + 1 and T + 1 + h and be usable at T + 1 + h. Raw moves from T are reported too.
- Share of venue V at h = sum of V's moves / sum of both venues' moves (pooled over signals; ratio standard error
  clustered by match / event via the delta method). Never one vote per match.
- Follower F = the venue with share >= 50% at 15 min; leader L = the other.

Accuracy: Brier score of each venue's price against the market's result, one point per market per 5 minutes in play
(non-sports: per 60 minutes), both prices usable; two-outcome matches use one market (the long side) per match, soccer
each of its three markets. Paired difference Brier_L - Brier_F, clustered by match / event.

CANDIDATE (all of):
  1. at least 30 clusters with signals and 30 with Brier points;
  2. the follower's 15-minute move toward the leader is > 0 with clustered t >= 3 (and its share >= 50%, by definition);
  3. the leader is no less accurate: Brier_L - Brier_F < 2 standard errors above 0 (better or tie);
  4. the follower is a venue a US person can trade: Kalshi or Polymarket US (global Polymarket is not available to US
     persons, so "global follows" is reported but never a candidate).
Labels otherwise: "few data", "no follower move" (2 fails), "leader less accurate" (3 fails), "global follows (not
tradable)" (4 fails).

CONTROLS (studied before; the method is VALID only if all three hold):
  - esports, global vs Polymarket US: candidate, follower Polymarket US.
  - every US-sports league (nba, nhl, nfl, cfb, cbb, wcbb, mlb) and soccer, global vs Polymarket US: not a candidate.
Also expected from earlier studies (reported, not part of validity): non-sports Kalshi vs US candidate with follower US
(kalshi_pmus_nonsports.py: US does 96% of the closing, Kalshi more accurate); esports Kalshi vs global candidate with
follower Kalshi (lag_diagnostics.py: Kalshi closes 60-75% of the gap).

A NEW candidate is only a lead for a fixed-rule trade backtest or a read-only logger. Nothing here trades.
END RULE
"""
from __future__ import annotations

import hashlib
import math
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "research"))

SPORTS = Path("/var/tmp/pmus_sports")
NICHE = Path("/var/tmp/pmus_niche")
SOCCER = Path("/var/tmp/pmus_soccer")
PMHIST = Path("/var/tmp/pmus_hist")
LAG_E = Path("/var/tmp/lag_esports")
LAG_T = Path("/var/tmp/lag_tennis")
NONSP = Path("/var/tmp/kalshi_pmus_nonsports")

GAP, LO, HI = 0.04, 0.02, 0.98
HORIZONS = (1, 15, 60)
US_LEAGUES = ["nba", "nhl", "nfl", "cfb", "cbb", "wcbb", "mlb"]
TRADABLE = {"kalshi", "us"}
NAME = {"kalshi": "Kalshi", "global": "global", "us": "PM US"}


def rule_hash() -> str:
    d = __doc__
    return hashlib.sha256(d[d.index("RULE (fixed"):d.index("END RULE")].encode()).hexdigest()[:8]


# ---------------------------------------------------------------------------------------------- price builders
def us_mid(h: pd.DataFrame) -> pd.DataFrame:
    """US price-history rows -> (m, T, us): known at label + 60, mid when the long / short pair is tight."""
    h = h[h.lp.notna() & h.sp.notna()]
    ok = (h.lp + h.sp - 1) <= 0.06 + 1e-9
    return pd.DataFrame({"mk": h.cid.values, "T": h.t.values.astype(np.int64) + 60,
                         "us": np.where(ok, (h.lp + 1 - h.sp) / 2, np.nan)})


def grid(mk_spans: pd.DataFrame) -> pd.DataFrame:
    """Full minute grid per market: mk_spans has mk, t0, t1 (epoch s)."""
    out = []
    for r in mk_spans.itertuples():
        T = np.arange(int(math.ceil(r.t0 / 60) * 60), int(r.t1 // 60 * 60) + 1, 60, dtype=np.int64)
        if len(T):
            out.append(pd.DataFrame({"mk": r.mk, "T": T}))
    return pd.concat(out, ignore_index=True)


def put_ffill(G: pd.DataFrame, src: pd.DataFrame, col: str, limit_min: int) -> pd.DataFrame:
    """Attach src (mk, T, col) at exact grid minutes, carried forward at most limit_min minutes. An observation that is
    NaN (an unusable quote) is carried too, so it stops the previous value."""
    s = src[["mk", "T", col]].copy()
    s["T"] = (s["T"] // 60) * 60
    s = s.drop_duplicates(["mk", "T"], keep="last").assign(_o=True)
    G = G.merge(s, on=["mk", "T"], how="left").sort_values(["mk", "T"], kind="stable").reset_index(drop=True)
    obs = G._o.fillna(False).astype(bool).values
    newmk = G.mk.ne(G.mk.shift()).values
    grp = np.cumsum(obs | newmk)
    filled = G[col].groupby(grp).transform("first")
    age = G.groupby(grp).cumcount().values
    first_obs = pd.Series(obs).groupby(grp).transform("first").values
    G[col] = np.where(first_obs & (age <= limit_min), filled, np.nan)
    return G.drop(columns="_o")


def put_asof(G: pd.DataFrame, src: pd.DataFrame, col: str, tol: int) -> pd.DataFrame:
    """Last src point at or before T, at most tol seconds old."""
    s = src[["mk", "t", col]].astype({"t": float}).sort_values("t", kind="stable")
    g = G.assign(_k=G["T"].astype(float)).sort_values("_k", kind="stable")
    g = pd.merge_asof(g, s, left_on="_k", right_on="t", by="mk", direction="backward", tolerance=float(tol))
    return g.drop(columns=["_k", "t"]).sort_values(["mk", "T"], kind="stable").reset_index(drop=True)


def kalshi_prints(trades: pd.DataFrame, tick: pd.DataFrame) -> pd.DataFrame:
    """Kalshi prints -> per-minute VWAP of team 0's YES price. tick: ticker, mk, flip (1 if ticker is team 1)."""
    t = trades.merge(tick, on="ticker")
    t["p"] = np.where(t.flip == 1, 1 - t.yes_price, t.yes_price)
    t["T"] = (np.ceil(t.ts / 60) * 60).astype(np.int64)
    t["pv"] = t.p * t["count"]
    g = t.groupby(["mk", "T"]).agg(pv=("pv", "sum"), c=("count", "sum")).reset_index()
    return pd.DataFrame({"mk": g.mk, "T": g["T"], "kalshi": g.pv / g.c})


# ---------------------------------------------------------------------------------------------- the test
def events(G: pd.DataFrame, a: str, b: str, step_min: int):
    """G: full minute grid per market (mk, m, T, y, ok, a, b), sorted by mk, T. Returns signal rows and Brier rows."""
    G = G[["mk", "m", "T", "y", "ok", a, b]].sort_values(["mk", "T"], kind="stable").reset_index(drop=True)
    pa, pb = G[a].values, G[b].values
    use = G.ok.values & (pa >= LO) & (pa <= HI) & (pb >= LO) & (pb <= HI)
    # Brier points
    bp = G[use & (G["T"].values % (60 * step_min) == 0)]
    B = pd.DataFrame({"m": bp.m.astype(str).values, "ba": (bp[a] - bp.y) ** 2, "bb": (bp[b] - bp.y) ** 2})
    # signals: first usable 4c+ gap per market per 5-minute bucket
    gap = pa - pb
    sig = use & (np.abs(gap) >= GAP)
    S = G[sig].assign(gap=gap[sig], bucket=G["T"][sig] // 300).drop_duplicates(["mk", "bucket"])
    idx = S.index.values
    s = np.sign(S.gap.values)
    out = pd.DataFrame({"m": S.m.astype(str).values, "gap": np.abs(S.gap.values)})
    # grid is complete per market, so row offsets are minute offsets; guard the market boundary
    mk = G.mk.values
    n = len(G)

    def at(i, col):
        ok = (i < n)
        i2 = np.minimum(i, n - 1)
        same = ok & (mk[i2] == mk[idx])
        return np.where(same, G[col].values[i2], np.nan)

    a1, b1 = at(idx + 1, a), at(idx + 1, b)
    for h in HORIZONS:
        ah, bh = at(idx + 1 + h, a), at(idx + 1 + h, b)
        good = ~np.isnan(a1) & ~np.isnan(b1) & (ah >= LO) & (ah <= HI) & (bh >= LO) & (bh <= HI)
        out[f"a{h}"] = np.where(good, -s * (ah - a1), np.nan)
        out[f"b{h}"] = np.where(good, s * (bh - b1), np.nan)
        ar, br = at(idx + h, a), at(idx + h, b)
        good_r = (ar >= LO) & (ar <= HI) & (br >= LO) & (br <= HI)
        out[f"ra{h}"] = np.where(good_r, -s * (ar - pa[idx]), np.nan)
        out[f"rb{h}"] = np.where(good_r, s * (br - pb[idx]), np.nan)
    return out, B


def cl_mean(x, g):
    d = pd.DataFrame({"x": x, "g": g}).dropna()
    s = d.groupby("g").x.agg(["sum", "size"])
    n = len(s)
    if n < 2:
        return np.nan, np.nan, n
    mu = s["sum"].sum() / s["size"].sum()
    se = math.sqrt(n / (n - 1) * ((s["sum"] - mu * s["size"]) ** 2).sum()) / s["size"].sum()
    return mu, se, n


def cl_share(num, other, g):
    """share = sum num / sum (num + other), delta-method SE clustered by g."""
    d = pd.DataFrame({"n": num, "d": num + other, "g": g}).dropna().groupby("g").sum()
    k = len(d)
    if k < 2 or d.d.sum() == 0:
        return np.nan, np.nan
    r = d.n.sum() / d.d.sum()
    se = math.sqrt(k / (k - 1) * ((d.n - r * d.d) ** 2).sum()) / abs(d.d.sum())
    return r, se


def summarize(S: pd.DataFrame, B: pd.DataFrame, a: str, b: str) -> dict:
    row = {"pair": f"{NAME[a]} - {NAME[b]}", "matches": S.m.nunique(), "signals": len(S),
           "median gap (c)": 100 * S.gap.median() if len(S) else np.nan}
    shares = {}
    for h in HORIZONS:
        sa, se_a = cl_share(S[f"a{h}"], S[f"b{h}"], S.m) if len(S) else (np.nan, np.nan)
        shares[h] = (sa, se_a)
        mra, _, _ = cl_mean(100 * S[f"ra{h}"], S.m) if len(S) else (np.nan, 0, 0)
        mrb, _, _ = cl_mean(100 * S[f"rb{h}"], S.m) if len(S) else (np.nan, 0, 0)
        row[f"raw {NAME[a]} share {h}m"] = mra / (mra + mrb) if (mra + mrb) else np.nan
    sa15, se15 = shares[15]
    if not np.isfinite(sa15):
        F, L, sf, sef = None, None, np.nan, np.nan
    elif sa15 >= 0.5:
        F, L, sf, sef = a, b, sa15, se15
    else:
        F, L, sf, sef = b, a, 1 - sa15, se15
    row["follower"] = NAME[F] if F else "-"
    row["follower share 15m"] = sf
    row["se"] = sef
    for h in (1, 60):
        s_, e_ = shares[h]
        row[f"follower share {h}m"] = (s_ if F == a else 1 - s_) if F else np.nan
    if F:
        fm, fse, _ = cl_mean(100 * S[("a" if F == a else "b") + "15"], S.m)
        lm, lse, _ = cl_mean(100 * S[("b" if F == a else "a") + "15"], S.m)
    else:
        fm = fse = lm = lse = np.nan
    row["follower move 15m (c)"], row["f se"] = fm, fse
    row["leader move 15m (c)"] = lm
    row["brier points"] = len(B)
    row["brier matches"] = B.m.nunique()
    if F and len(B):
        bl, bf = (B.bb, B.ba) if F == a else (B.ba, B.bb)
        d, dse, _ = cl_mean(bl - bf, B.m)
    else:
        d = dse = np.nan
    row["Brier L - F"], row["b se"] = d, dse
    # verdict
    if row["matches"] < 30 or row["brier matches"] < 30 or F is None:
        v = "few data"
    elif not (fm > 0 and fse > 0 and fm / fse >= 3):
        v = "no follower move"
    elif not (d - 2 * dse < 0):
        v = "leader less accurate"
    elif F not in TRADABLE:
        v = "global follows (not tradable)"
    else:
        v = "CANDIDATE"
    row["verdict"] = v
    return row


def run_pairs(G, group, pairs, step, studied, rows, sink):
    for a, b in pairs:
        if G[a].notna().sum() == 0 or G[b].notna().sum() == 0:
            continue
        S, B = events(G, a, b, step)
        r = summarize(S, B, a, b)
        r = {"group": group, "studied": studied.get((a, b), "new"), **r}
        rows.append(r)
        sink.append((group, a, b, S, B))
        print(f"  {group:24s} {r['pair']:18s} n {r['matches']:5d}  F {r['follower']:7s} {r['follower share 15m']:.0%}"
              f"  move {r['follower move 15m (c)']:+.2f}±{r['f se']:.2f}  Brier L-F {r['Brier L - F']:+.4f}±{r['b se']:.4f}"
              f"  -> {r['verdict']}", flush=True)


# ---------------------------------------------------------------------------------------------- group loaders
def finish_sports(G: pd.DataFrame, meta: pd.DataFrame) -> pd.DataFrame:
    """meta: mk, m, y, start. Adds ok (in play, <= 12h)."""
    G = G.merge(meta[["mk", "m", "y", "start"]], on="mk")
    G["ok"] = (G["T"] >= G.start) & (G["T"] <= G.start + 12 * 3600)
    return G


def spans(meta: pd.DataFrame, *srcs) -> pd.DataFrame:
    last = pd.concat([s[["mk", "T"]] for s in srcs]).groupby("mk")["T"].max()
    sp = meta[["mk", "start"]].assign(t0=lambda d: d.start, t1=lambda d: d.mk.map(last))
    sp["t1"] = np.minimum(sp.t1, sp.t0 + 12 * 3600)
    return sp[sp.t1 > sp.t0]


def glob_long(K: pd.DataFrame, glob: pd.DataFrame) -> pd.DataFrame:
    """Global price-history of outcome 0 -> price of the US long side."""
    g = glob.merge(K[["cid", "side0"]], on="cid")
    return pd.DataFrame({"mk": g.cid.values, "t": g.t.values,
                         "global": np.where(g.side0 == 0, g.p0, 1 - g.p0)})


def load_sports(rows, sink):
    """pmus_sports: global vs US for every group; Kalshi candles for US sports (all three pairs)."""
    K = pd.read_parquet(SPORTS / "links.parquet")
    K["grp"] = K.game.map(lambda g: {"cs2": "esports", "lol": "esports", "dota2": "esports", "valorant": "esports",
                                     "atp": "tennis", "wta": "tennis"}.get(g, g))
    hist, glob = pd.read_parquet(SPORTS / "hist.parquet"), pd.read_parquet(SPORTS / "glob.parquet")
    KL = pd.read_parquet(SPORTS / "kalshi_links.parquet")
    kc = pd.read_parquet(SPORTS / "kalshi_candles.parquet")
    meta = pd.DataFrame({"mk": K.cid, "m": K.cid, "y": (K.poly_winner == K.side0).astype(float), "start": K.start_ts,
                         "grp": K.grp})
    U = us_mid(hist)
    Gl = glob_long(K, glob)
    ok = (kc.bid >= 0.01) & (kc.ask - kc.bid <= 0.06 + 1e-9) & (kc.ask > kc.bid)
    KC = pd.DataFrame({"mk": kc.cid, "T": kc.end_ts.astype(np.int64), "kalshi": np.where(ok, (kc.bid + kc.ask) / 2, np.nan)})
    # Kalshi result must agree with the US / global result
    kagree = KL.merge(meta, left_on="cid", right_on="mk")
    bad = kagree[(kagree.us_winner == 0).astype(float) != kagree.y].cid
    print(f"sports: {len(K)} US-global links, {len(KL)} Kalshi links, {len(bad)} Kalshi results disagree (dropped)")
    KC = KC[KC.mk.isin(KL.cid) & ~KC.mk.isin(bad)]
    G = grid(spans(meta, U, Gl.rename(columns={"t": "T"})))
    G = put_ffill(G, U, "us", 10)
    G = put_asof(G, Gl, "global", 120)
    G = put_ffill(G, KC, "kalshi", 60)
    G = finish_sports(G, meta)
    G = G.merge(meta[["mk", "grp"]], on="mk")
    studied_gu = {("global", "us"): "control"}
    for grp in ["esports", "tennis", "ufc"] + US_LEAGUES:
        Gg = G[G.grp == grp]
        if Gg.empty:
            continue
        st = {("global", "us"): "control" if grp in US_LEAGUES + ["esports"] else "studied (why_esports)"}
        if grp in US_LEAGUES:
            st[("kalshi", "us")] = "studied (60s offset)"
        run_pairs(Gg, grp, [("global", "us"), ("kalshi", "us"), ("kalshi", "global")], 5, st, rows, sink)
    Gu = G[G.grp.isin(US_LEAGUES)]
    run_pairs(Gu, "US sports (all leagues)", [("global", "us"), ("kalshi", "us"), ("kalshi", "global")], 5,
              {("global", "us"): "studied", ("kalshi", "us"): "studied (60s offset)"}, rows, sink)
    del studied_gu
    return K


def load_triple(rows, sink, K, which):
    """Esports / tennis: US + global price-history from pmus_sports, Kalshi prints via the global condition id."""
    hist, glob = pd.read_parquet(SPORTS / "hist.parquet"), pd.read_parquet(SPORTS / "glob.parquet")
    if which == "esports":
        P = pd.read_parquet(PMHIST / "links.parquet")[["cid", "slug"]].rename(columns={"cid": "condition_id", "slug": "mk"})
        L = pd.read_parquet(LAG_E / "links.parquet")
        tr_path = LAG_E / "kalshi_trades.parquet"
        Kx = K[K.grp == "esports"]
    else:
        con = sqlite3.connect(str(ROOT / "copytrade_tennis.db"))
        pm = pd.read_sql("select condition_id, token0 from poly_matches", con)
        Kx = K[K.grp == "tennis"]
        P = Kx[["cid", "tok0"]].merge(pm, left_on="tok0", right_on="token0").rename(columns={"cid": "mk"})[["condition_id", "mk"]]
        L = pd.read_parquet(LAG_T / "links.parquet")
        tr_path = LAG_T / "kalshi_trades.parquet"
    L = L[L.agree] if "agree" in L.columns else L
    J = P.merge(L[["condition_id", "ticker0", "ticker1", "poly_winner"]], on="condition_id").merge(
        Kx[["cid", "side0", "poly_winner", "start_ts"]].rename(columns={"cid": "mk", "poly_winner": "pw_us"}), on="mk")
    J = J[J.poly_winner == J.pw_us].drop_duplicates("mk")
    print(f"{which}: {len(J)} markets linked on all three venues")
    # Kalshi team 0 = global outcome 0; US long = global outcome side0
    tick = pd.concat([pd.DataFrame({"ticker": J.ticker0, "mk": J.mk, "flip": np.where(J.side0 == 0, 0, 1)}),
                      pd.DataFrame({"ticker": J.ticker1, "mk": J.mk, "flip": np.where(J.side0 == 0, 1, 0)})])
    trades = pd.read_parquet(tr_path, columns=["ticker", "yes_price", "count", "ts"], filters=[("ticker", "in", list(tick.ticker))])
    KP = kalshi_prints(trades, tick)
    meta = pd.DataFrame({"mk": J.mk, "m": J.mk, "y": (J.poly_winner == J.side0).astype(float), "start": J.start_ts})
    U = us_mid(hist[hist.cid.isin(J.mk)])
    Gl = glob_long(Kx[Kx.cid.isin(J.mk)], glob[glob.cid.isin(J.mk)])
    G = grid(spans(meta, U, Gl.rename(columns={"t": "T"}), KP))
    G = put_ffill(G, U, "us", 10)
    G = put_asof(G, Gl, "global", 120)
    G = put_ffill(G, KP, "kalshi", 10)
    G = finish_sports(G, meta)
    st = {("kalshi", "global"): "studied (lag backtest)", ("global", "us"): "control" if which == "esports" else "studied"}
    run_pairs(G, f"{which} (3-venue links)", [("global", "us"), ("kalshi", "us"), ("kalshi", "global")], 5, st, rows, sink)


def load_us_global(D: Path, rows, sink, label, studied, by="grp"):
    """pmus_niche / pmus_soccer: global vs US only."""
    K = pd.read_parquet(D / "links.parquet")
    K = K[K.cid.notna() & K.side0.notna() & K.poly_winner.notna()]
    if "grp" not in K.columns:
        K["grp"] = label
    hist, glob = pd.read_parquet(D / "hist.parquet"), pd.read_parquet(D / "glob.parquet")
    m = K["match"] if "match" in K.columns else K.cid
    meta = pd.DataFrame({"mk": K.cid, "m": m, "y": (K.poly_winner == K.side0).astype(float), "start": K.start_ts,
                         "grp": K[by]})
    U = us_mid(hist[hist.cid.isin(K.cid)])
    Gl = glob_long(K, glob[glob.cid.isin(K.cid)])
    G = grid(spans(meta, U, Gl.rename(columns={"t": "T"})))
    G = put_ffill(G, U, "us", 10)
    G = put_asof(G, Gl, "global", 120)
    G = finish_sports(G, meta).merge(meta[["mk", "grp"]], on="mk")
    for grp, Gg in G.groupby("grp"):
        run_pairs(Gg, grp, [("global", "us")], 5, {("global", "us"): studied}, rows, sink)
    if G.grp.nunique() > 1:
        run_pairs(G, f"{label} (all)", [("global", "us")], 5, {("global", "us"): studied}, rows, sink)


def load_nonsports(rows, sink):
    """Kalshi vs Polymarket US, settled non-sports pairs (research/kalshi_pmus_nonsports.py history data)."""
    import kalshi_pmus_nonsports as N
    L = pd.read_parquet(NONSP / "hist_links.parquet")
    parts = []
    for r in L.itertuples():
        f = NONSP / "hist" / f"{r.pair}.json"
        if not f.exists():
            continue
        u, k = N._load_pair(f)
        if len(u) == 0 or len(k) == 0:
            continue
        G = N._grid(u, k, r.t0, r.t1)
        G = pd.DataFrame({"mk": r.pair, "m": r.k_event, "T": G.index.values.astype(np.int64), "us": G.us.values,
                          "kalshi": G.km.values, "y": 1.0 if r.k_result == "yes" else 0.0, "cat": r.cat})
        G["ok"] = G["T"] <= r.t1 - 3600
        both = G.us.notna() & G.kalshi.notna()
        if not both.any():
            continue
        # keep only what the test reads: from the first minute with both prices to 62 minutes after the phase ends
        G = G[(G["T"] >= G["T"][both].min()) & (G["T"] <= r.t1 - 3600 + 62 * 60)]
        parts.append(G)
    G = pd.concat(parts, ignore_index=True)
    for c in ("mk", "m", "cat"):
        G[c] = G[c].astype("category")
    print(f"non-sports: {G.mk.nunique()} pairs, {len(G):,} grid minutes")
    for cat, Gg in G.groupby("cat", observed=True):
        run_pairs(Gg, f"non-sports: {cat}", [("kalshi", "us")], 60, {("kalshi", "us"): "studied (pooled)"}, rows, sink)
    run_pairs(G, "non-sports (all)", [("kalshi", "us")], 60, {("kalshi", "us"): "control (expected)"}, rows, sink)


# ---------------------------------------------------------------------------------------------- report
def fmt_table(R: pd.DataFrame) -> str:
    t = pd.DataFrame({
        "group": R.group, "pair": R.pair, "status": R.studied, "matches": R.matches, "signals": R.signals,
        "median gap c": R["median gap (c)"].map(lambda v: f"{v:.1f}"),
        "follower": R.follower,
        "F share 1/15/60m": [f"{a:.0%} / {b:.0%}±{s:.0%} / {c:.0%}" if np.isfinite(b) else "-" for a, b, s, c in
                             zip(R["follower share 1m"], R["follower share 15m"], R.se, R["follower share 60m"])],
        "F move 15m c": [f"{m:+.2f}±{s:.2f}" for m, s in zip(R["follower move 15m (c)"], R["f se"])],
        "L move 15m c": R["leader move 15m (c)"].map(lambda v: f"{v:+.2f}"),
        "Brier L-F": [f"{d:+.4f}±{s:.4f}" for d, s in zip(R["Brier L - F"], R["b se"])],
        "verdict": R.verdict})
    return t.to_string(index=False)


def main(out: Path):
    out.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 300)
    rows, sink = [], []
    print("rule hash", rule_hash())
    K = load_sports(rows, sink)
    load_triple(rows, sink, K, "esports")
    load_triple(rows, sink, K, "tennis")
    load_us_global(SOCCER, rows, sink, "soccer", "control", by="game")
    load_us_global(NICHE, rows, sink, "niche", "studied (why_esports)")
    load_nonsports(rows, sink)
    R = pd.DataFrame(rows)
    # soccer rows are by league; the soccer control is the pooled row
    R.to_csv(out / "rows.csv", index=False)

    def verdict_of(group, pair):
        x = R[(R.group == group) & (R.pair == pair)]
        return x.verdict.iloc[0] if len(x) else "missing"

    gu = "global - PM US"
    checks = [("esports, global vs US is a candidate (follower US)",
               verdict_of("esports", gu) == "CANDIDATE" and R[(R.group == "esports") & (R.pair == gu)].follower.iloc[0] == "PM US")]
    for lg in US_LEAGUES:
        checks.append((f"{lg}, global vs US is not a candidate", verdict_of(lg, gu) not in ("CANDIDATE", "missing")))
    checks.append(("soccer (all), global vs US is not a candidate", verdict_of("soccer (all)", gu) not in ("CANDIDATE", "missing")))
    valid = all(ok for _, ok in checks)
    new = R[(R.verdict == "CANDIDATE") & ~R.studied.str.startswith("control")]
    lines = [f"Leader / follower screen (research/leader_follower.py), rule hash {rule_hash()}",
             "Moves from T+1 to T+1+h after a 4c+ gap at T (one-minute skip); share = follower's part of the close, "
             "pooled over signals, SE clustered by match / event. Brier: paired, clustered.",
             "", "== Controls"]
    lines += [f"  [{'ok' if ok else 'FAIL'}] {name}" for name, ok in checks]
    lines += [f"METHOD: {'VALID' if valid else 'NOT VALID'}", "", "== Table", fmt_table(R), "",
              "== Raw shares (moves from T, no skip; information only): share of the first-named venue at 1 / 15 / 60 min"]
    for r in rows:
        first = r["pair"].split(" - ")[0]
        lines.append(f"  {r['group']:28s} {r['pair']:18s} " + " / ".join(
            f"{r[f'raw {first} share {h}m']:.0%}" for h in HORIZONS))
    lines += ["", "== Candidates outside the controls: " + (", ".join(f"{g} ({p}, follower {f})" for g, p, f in
                                                                   zip(new.group, new.pair, new.follower)) or "none")]
    txt = "\n".join(lines)
    (out / "report.txt").write_text(txt)
    print("\n" + txt)


if __name__ == "__main__":
    main(Path(sys.argv[1] if len(sys.argv) > 1 else "/var/tmp/leader_follower"))
