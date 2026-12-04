"""Polymarket US vs global gap BEFORE esports matches start (Nov 30 2026). Rules fixed before any pre-match price was
analysed; everything until now (pmus_backtest, pmus_sports_backtest, the live logger) was in-play only.

    .venv/bin/python research/pmus_prematch.py fetch /var/tmp/pmus_sports /var/tmp/pmus_prematch   # ~30-40 min, free
    .venv/bin/python research/pmus_prematch.py run   /var/tmp/pmus_prematch /var/tmp/pmus_sports

Question: do Polymarket US's few market makers post stale esports prices before the start (especially right after
the match is listed), so that buying a side 4%+ cheaper than global and holding it to the result pays?

Data (fetch): the esports links of research/pmus_sports_fetch.py (cs2, lol, dota2, valorant; US slug -> global token,
side0, winner; Aug 28 - Nov 26 2026). For each, US /v1/price-history (1 minute, labels = START of the minute, so real
time = label + offset) and global CLOB /prices-history for outcome 0 from start - 10 days to start + 15 min, plus the
global Gamma gameStartTime. start = min(US gameStartTime, global gameStartTime) (the venues sometimes differ).
listing = the first US price-history point with both prices (the market's first quote on US).

Signal, exactly as research/pmus_sports_backtest.py (and pmus_backtest.trades): fair = last global price-history point at
or before real time - 2s, at most 120s old; buy side j when fair / (ask + fee) - 1 >= 4%, fee = 0.0695 x 30% x p(1-p)
(rebated); side fair 35-95%; ask 5-95c; US long + short <= 1.06; one buy per side per 5 min, at most 20 per side; $1 a
buy, held to the result. PRE-MATCH ONLY: real time (label + offset) < start. Fills: I = that minute's price; W = the
next point's price, only if no worse and within 90s. Offsets 60s (primary) and 70s.
Statistics: pooled ROI (sum P&L / sum cost) with match-clustered SE; never one vote per match. Halves split at the
median match start of the matches with buys.

PASS (pre-match is a lead worth logging live), at 60s: fill I ROI > 0 with t >= 3 on 100+ matches with buys, both
halves positive, and fill W ROI > 0. Anything else: NOT SUPPORTED.

Descriptive only (not part of the verdict): the same by hours before start (> 6h, 1-6h, < 1h) and hours since listing
(< 1h, 1-6h, 6-24h, > 24h); the in-play control on the same matches (pmus_sports data); overlap with in-play buys
(same matches, same sides); and the pmus_why_esports diagnostic restricted to pre-match rows (does US move toward
global after a gap; Brier of US mid vs global pre-match, one point per match per hour, and at the last pre-match
minute).
"""
import json, math, sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import numpy as np, pandas as pd, requests
sys.path.insert(0, "research")

G, GAMMA, CLOB = "https://gateway.polymarket.us", "https://gamma-api.polymarket.com", "https://clob.polymarket.com"
GAMES = ("cs2", "lol", "dota2", "valorant")
FEE = 0.0695 * 0.3
DAY = 86400


def get(s, url, q):
    for _ in range(8):
        try:
            r = s.get(url, params=q, timeout=60)
            if r.status_code == 429: time.sleep(float(r.headers.get("Retry-After") or 10)); continue
            if r.status_code >= 500: time.sleep(3); continue
            r.raise_for_status(); return r.json()
        except requests.RequestException:
            time.sleep(3)
    return None


def one(r):
    s = requests.Session()
    g = get(s, f"{GAMMA}/events", {"slug": r.gslug}) or []
    gm = [k for k in (g[0].get("markets") or []) if k.get("sportsMarketType") == "moneyline"] if g else []
    gst = pd.Timestamp(gm[0]["gameStartTime"]).timestamp() if len(gm) == 1 and gm[0].get("gameStartTime") else np.nan
    st = np.nanmin([r.start_ts, gst]); a, b = int(st - 10 * DAY), int(max(r.start_ts, st) + 900)
    u = get(s, f"{G}/v1/price-history", {"symbol": r.cid, "fidelity": 1, "timestamp.startTimestamp": a, "timestamp.endTimestamp": b})
    p = get(s, f"{CLOB}/prices-history", {"market": r.tok0, "startTs": a, "endTs": b, "fidelity": 1})
    time.sleep(.15)
    return (r.cid, gst, u is not None, p is not None,
            [(r.cid, x["timestamp"], x["longPrice"], x["shortPrice"]) for x in (u or {}).get("history") or []],
            [(r.cid, x["t"], x["p"]) for x in (p or {}).get("history") or []])


def fetch(S, O):
    O = Path(O); O.mkdir(parents=True, exist_ok=True)
    K = pd.concat([pd.read_parquet(f"{S}/links_{g}.parquet") for g in GAMES]).reset_index(drop=True)
    meta, H, P, t0 = [], [], [], time.time()
    with ThreadPoolExecutor(3) as ex:
        for i, (cid, gst, uok, pok, h, p) in enumerate(ex.map(one, list(K.itertuples())), 1):
            meta.append((cid, gst, uok, pok)); H += h; P += p
            if i % 250 == 0: print(i, len(K), len(H), len(P), round(time.time() - t0), "s", flush=True)
    M = pd.DataFrame(meta, columns=["cid", "gstart", "us_ok", "glob_ok"])
    K = K.merge(M, on="cid"); K["start"] = K[["start_ts", "gstart"]].min(axis=1)
    K.to_parquet(O / "links.parquet")
    pd.DataFrame(H, columns=["cid", "t", "lp", "sp"]).to_parquet(O / "hist.parquet")
    pd.DataFrame(P, columns=["cid", "t", "p0"]).to_parquet(O / "glob.parquet")
    print("DONE", len(K), "matches; failed US", (~M.us_ok).sum(), "global", (~M.glob_ok).sum(), "; points", len(H), len(P), flush=True)


def build(K, hist, glob, off, pre=True):
    """One row per US minute and side. pre=True keeps real time < start; False keeps label >= start (as in-play backtests)."""
    h = hist[hist.lp.notna() & hist.sp.notna()].merge(K[["cid", "side0", "poly_winner", "start", "listing", "game"]], on="cid")
    h = h.sort_values(["cid", "t"], kind="stable").drop_duplicates(["cid", "t"])
    for c in ("t", "lp", "sp"): h["n" + c] = h.groupby("cid")[c].shift(-1)
    h["real"] = h.t + off
    h = h[h.real < h.start] if pre else h[h.t >= h.start]
    h["key"] = (h.real - 2.0).astype(float); h = h.sort_values("key", kind="stable")
    g = glob.rename(columns={"t": "gt"}).assign(gt=lambda d: d["gt"].astype(float)).sort_values("gt", kind="stable")
    h = pd.merge_asof(h, g, left_on="key", right_on="gt", by="cid", direction="backward", tolerance=120.0); out = []
    for side, a, na in ((0, "lp", "nlp"), (1, "sp", "nsp")):
        j = np.where(h.side0 == 0, side, 1 - side); f = np.where(j == 0, h.p0, 1 - h.p0)
        out.append(pd.DataFrame(dict(m=h.cid, t=h.t, j=j, ask=h[a], nask=h[na], gap=h.nt - h.t, width=h.lp + h.sp, fair=f,
                                     won=(j == h.poly_winner).astype(float), start=h.start, game=h.game,
                                     hb=(h.start - h.real) / 3600, hl=(h.real - h.listing) / 3600)))
    return pd.concat(out).sort_values("t", kind="stable").reset_index(drop=True)


def trades(x, mode, E=.04, floor=.35):
    c = x.ask + FEE * x.ask * (1 - x.ask)
    ok = x.fair.notna() & (x.fair >= floor) & (x.fair <= .95) & x.ask.between(.05, .95) & (x.width <= 1.06 + 1e-9) & (x.fair / c - 1 >= E)
    if mode == "W": ok &= (x.gap <= 90) & (x.nask <= x.ask + 1e-9)
    y = x[ok].copy(); p = y.nask if mode == "W" else y.ask; y["cost"] = p + FEE * p * (1 - p); last, keep = {}, []
    for i, t, k in zip(y.index, y.t, zip(y.m, y.j)):
        if t - last.get(k, -1e18) >= 300: keep.append(i); last[k] = t
    y = y.loc[keep]; y["ret"] = y.won / y.cost - 1; y["edge"] = y.fair / y.cost - 1
    return y[y.groupby(["m", "j"]).cumcount() < 20]


def clustered(v, m, w=None):
    d = pd.DataFrame({"v": v, "m": m, "w": 1.0 if w is None else w}).dropna()
    if d.m.nunique() < 10: return np.nan, np.nan
    g = d.assign(vw=d.v * d.w).groupby("m").agg(s=("vw", "sum"), n=("w", "sum")); mu = g.s.sum() / g.n.sum()
    return mu, math.sqrt(((g.s - mu * g.n) ** 2).sum()) / g.n.sum()


def st(y, cut=None):
    r = dict(buys=len(y), matches=y.m.nunique())
    if r["matches"] < 10: return {**r, "roi": np.nan, "se": np.nan, "t": np.nan, "edge_at_fill": np.nan}
    g = y.assign(pnl=y.won - y.cost).groupby("m").agg(p=("pnl", "sum"), c=("cost", "sum")); roi = g.p.sum() / g.c.sum()
    se = math.sqrt(((g.p - roi * g.c) ** 2).sum()) / g.c.sum()
    r.update(roi=100 * roi, se=100 * se, t=roi / se, edge_at_fill=100 * (y.edge * y.cost).sum() / y.cost.sum())
    if cut is not None:
        r["half1"] = st(y[y.start < cut])["roi"]; r["half2"] = st(y[y.start >= cut])["roi"]
    return r


def after(x, y, dt):
    """For each signal row in y, the same (match, side) US row at the first minute >= t + dt (within 180s)."""
    xx = x[["m", "j", "t", "ask", "width", "fair"]].assign(k=lambda d: d.m.astype(str) + "|" + d.j.astype(str), t2=lambda d: d.t.astype(float))
    q = y[["m", "j", "t"]].assign(k=lambda d: d.m.astype(str) + "|" + d.j.astype(str), tt=lambda d: (d.t + dt).astype(float)).reset_index()
    r = pd.merge_asof(q.sort_values("tt", kind="stable"), xx.sort_values("t2", kind="stable")[["k", "t2", "ask", "width", "fair"]],
                      left_on="tt", right_on="t2", by="k", direction="forward", tolerance=180.0)
    return r.set_index("index").reindex(y.index)


def run(O, S):
    pd.set_option("display.width", 250); pd.set_option("display.max_columns", 30)
    K = pd.read_parquet(f"{O}/links.parquet"); hist = pd.read_parquet(f"{O}/hist.parquet"); glob = pd.read_parquet(f"{O}/glob.parquet")
    lst = hist[hist.lp.notna() & hist.sp.notna()].groupby("cid").t.min().rename("listing")
    K = K.merge(lst, left_on="cid", right_index=True, how="left")
    lead = (K.start - K.listing) / 3600
    print(f"matches {len(K)} ({K.game.value_counts().to_dict()}); US history {K.listing.notna().sum()}; failed US {(~K.us_ok).sum()} global {(~K.glob_ok).sum()}")
    print("hours from first US quote to start: median", round(lead.median(), 1), "quartiles", lead.quantile([.25, .75]).round(1).tolist(),
          "; US start != global start in", int((K.gstart.notna() & (K.gstart != K.start_ts)).sum()), "matches")
    rows, res = [], {}
    for off in (60, 70):
        x = build(K, hist, glob, off)
        if off == 60:
            xm = x[x.fair.notna()]
            print(f"pre-match rows (60s) {len(x)}, with fair {len(xm)} on {xm.m.nunique()} matches; US width <= 1.06 on "
                  f"{(xm.width <= 1.06 + 1e-9).mean():.0%} of them; median width {xm.width.median():.3f}")
        for mode in "IW":
            y = trades(x, mode); cut = y.groupby("m").start.first().median() if len(y) else 0
            r = st(y, cut); res[(off, mode)] = (r, y); rows.append(dict(offset=off, fill=mode, **r))
    print("\n== Pre-match, gap >= 4% after the rebated fee, side 35-95%, held to the result")
    print(pd.DataFrame(rows).round(2).to_string(index=False))
    I, yI = res[(60, "I")]; W = res[(60, "W")][0]
    ok = I["matches"] >= 100 and I["roi"] > 0 and I["t"] >= 3 and I["half1"] > 0 and I["half2"] > 0 and W["roi"] > 0
    print("\nVERDICT (60s: I ROI > 0, t >= 3, 100+ matches, both halves > 0, W > 0):", "PASS" if ok else "NOT SUPPORTED")

    print("\n== Descriptive (60s): by hours before start and hours since listing")
    for col, bins, labels in (("hb", [0, 1, 6, 1e9], ["< 1h", "1-6h", "> 6h"]), ("hl", [-1e9, 1, 6, 24, 1e9], ["< 1h", "1-6h", "6-24h", "> 24h"])):
        out = []
        for mode in "IW":
            y = res[(60, mode)][1]; b = pd.cut(y[col], bins, labels=labels, right=False)
            for lab in labels: out.append(dict(by=col, bucket=lab, fill=mode, **st(y[b == lab])))
        print(pd.DataFrame(out).round(2).to_string(index=False))
    out = []
    for gm in GAMES:
        for mode in "IW": out.append(dict(game=gm, fill=mode, **st(res[(60, mode)][1].query("game == @gm"))))
    print(pd.DataFrame(out).round(2).to_string(index=False))

    # in-play control and overlap, same links, pmus_sports histories
    Ks = K.assign(listing=K.listing)
    hs = pd.read_parquet(f"{S}/hist.parquet"); gs = pd.read_parquet(f"{S}/glob.parquet")
    hs, gs = hs[hs.cid.isin(K.cid)], gs[gs.cid.isin(K.cid)]
    xi = build(Ks, hs, gs, 60, pre=False); yi = trades(xi, "I"); ci = yi.groupby("m").start.first().median()
    print("\n== In-play control (same links, label >= start, 60s fill I):", {k: round(v, 2) for k, v in st(yi, ci).items()})
    pm, ps = set(yI.m), set(zip(yI.m, yI.j)); im, is_ = set(yi.m), set(zip(yi.m, yi.j))
    print(f"overlap: pre-match buys on {len(pm)} matches, in-play on {len(im)}; both {len(pm & im)}; same side {len(ps & is_)} of {len(ps)} pre-match sides"
          f"; opposite side only {len({m for m, j in ps if (m, 1 - j) in is_ and (m, j) not in is_})}")
    print("pre-match ROI on matches also bought in-play:", {k: round(v, 2) for k, v in st(yI[yI.m.isin(im)]).items()})
    print("pre-match ROI on matches never bought in-play:", {k: round(v, 2) for k, v in st(yI[~yI.m.isin(im)]).items()})
    both = pd.concat([yI.assign(src="pre"), yi.assign(src="in")])
    g = both.assign(p=both.won - both.cost).groupby(["m", "src"]).p.sum().unstack()
    g = g.dropna(); print("per-match P&L correlation pre vs in-play (matches with both):", round(g.pre.corr(g["in"]), 3) if len(g) > 2 else "-")

    # robustness, added AFTER seeing the verdict (descriptive, not part of it)
    print("\n== Robustness (added after the verdict; descriptive)")
    f1 = yI.groupby(["m", "j"]).head(1); print("first buy per side only:", {k: round(v, 2) for k, v in st(f1, f1.groupby('m').start.first().median()).items()})
    fm = yI.sort_values("t", kind="stable").groupby("m").head(1); print("first buy per match only:", {k: round(v, 2) for k, v in st(fm).items()})
    pm_ = yI.assign(p=yI.won - yI.cost).groupby("m").p.sum().sort_values(ascending=False)
    print(f"profit ${pm_.sum():.0f} on $1 buys; top 5 matches ${pm_.head(5).sum():.0f}, top 20 ${pm_.head(20).sum():.0f}; without top 20: "
          f"{100 * pm_.iloc[20:].sum() / yI[yI.m.isin(pm_.index[20:])].cost.sum():+.2f}%")
    cal = yI.assign(b=pd.cut(yI.fair, [.35, .5, .65, .8, .95]))
    print(cal.groupby("b", observed=True).agg(buys=("won", "size"), matches=("m", "nunique"), fair=("fair", "mean"), ask=("ask", "mean"), won=("won", "mean")).round(3).to_string())
    print("by gap at signal:")
    gb = pd.cut(yI.edge, [.04, .06, .1, .2, .5, 10]); print(pd.DataFrame([dict(gap=str(b), **st(yI[gb == b])) for b in gb.cat.categories]).round(2).to_string(index=False))
    print("by match start month:"); mo = pd.to_datetime(yI.start, unit="s").dt.to_period("M")
    print(pd.DataFrame([dict(month=str(p), **st(yI[mo == p])) for p in sorted(mo.unique())]).round(2).to_string(index=False))

    # diagnostic (pmus_why_esports, pre-match)
    x = build(K, hist, glob, 60); x = x[x.fair.notna()].copy(); x["mid"] = x.ask - (x.width - 1) / 2
    y = yI.copy(); y["mid"] = y.ask - (y.width - 1) / 2; row = {"signals": len(y), "matches": y.m.nunique(), "gap at signal (c)": 100 * (y.fair - y.mid).mean()}
    for dt in (60, 300, 900, 3600):
        a = after(x, y, dt); dus = (a.ask - (a.width - 1) / 2) - y.mid; dg = a.fair - y.fair
        mu, se = clustered(100 * dus, y.m); mg, sg = clustered(100 * dg, y.m); sh = mu / (mu - mg) if mu - mg else np.nan
        row[f"US {dt // 60}m"] = f"{mu:+.2f}±{se:.2f}"; row[f"global {dt // 60}m"] = f"{mg:+.2f}±{sg:.2f}"; row[f"US share {dt // 60}m"] = f"{sh:.0%}"
        row[f"seen {dt // 60}m"] = f"{a.ask.notna().mean():.0%}"
    print("\n== H1 pre-match: who moves after a gap (cents toward closing it; share = US part)")
    print(pd.Series(row).to_string())
    acc = []
    s0 = x[(x.j == 0) & x.mid.between(.01, .99)]
    for name, s in (("hourly", s0[(s0.t // 3600).ne(s0.groupby("m").t.shift() // 3600)]),
                    ("last pre-match minute", s0.groupby("m").tail(1)),
                    ("listing hour (< 1h after listing)", s0[s0.hl < 1].pipe(lambda d: d[(d.t // 600).ne(d.groupby("m").t.shift() // 600)]))):
        bu, bg = (s.mid - s.won) ** 2, (s.fair - s.won) ** 2; mu, se = clustered(bu - bg, s.m)
        acc.append({"sample": name, "matches": s.m.nunique(), "points": len(s), "Brier US": bu.mean(), "Brier global": bg.mean(),
                    "US - global": f"{mu:+.4f}±{se:.4f}", "more accurate": "US" if mu + 2 * se < 0 else "global" if mu - 2 * se > 0 else "tie",
                    "mean |US - global| (c)": 100 * (s.mid - s.fair).abs().mean(), "median US width (c)": 100 * (s.width - 1).median()})
    print("\n== H2 pre-match accuracy (Brier, lower is better; side 0, clustered by match)")
    print(pd.DataFrame(acc).set_index("sample").round(4).to_string())


if __name__ == "__main__":
    {"fetch": fetch, "run": run}[sys.argv[1]](*sys.argv[2:4])
