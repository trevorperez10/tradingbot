"""Does the in-play esports MATCH-winner price lag the MAP results / MAP prices? (Kalshi and Polymarket global)

    python research/maps_collect.py DIR --days 90 --until 2026-11-08    # maps.parquet, kalshi_map_trades, poly_map_fills
    python research/maps_vs_match.py DIR LAG_DIR                          # LAG_DIR = /var/tmp/lag_esports (match data)

Inputs: DIR/maps.parquet, DIR/kalshi_map_trades.parquet, DIR/poly_map_fills.parquet (maps_collect.py),
DIR/poly_match_taker.parquet (fills2's Polymarket match taker rows with BUY/SELL from copytrade.db's poly_trades),
LAG_DIR/links.parquet, LAG_DIR/kalshi_trades.parquet (match prints), LAG_DIR/fills2.parquet.

RULES, FIXED BEFORE ANY RESULT WAS LOOKED AT (Dec 1 2026)
---------------------------------------------------------
Matches. Linked Kalshi / Polymarket matches (links.agree), BO3 or BO5 only (format = "(BOk)" in the Polymarket title,
copytrade.db poly_matches; BO1 / BO2 / unknown excluded). Every played map (1 .. n, n = the map where the winner reached
W = 2 / 3 wins) must be in maps.parquet with both venues agreeing on its winner, and the map winners must add up to the
match winner; otherwise the whole match is dropped (count reported).

Map end. Per played map, a winner-oriented tape of both venues' map prints (Kalshi map prints, Polymarket map taker
fills). end_ts = the first print >= 0.97 for the map winner after which no print of that map goes below 0.90. This is the
moment the map result is treated as public (a viewer knows it from the stream at about that time). Ex-post trailing
condition only picks the final crossing.

Implied match fair (team 0), as of a time T:
  * s = per-map strength of team 0: solves P_BOk(s) = pre-match match price (last Polymarket match taker print of team 0
    before the scheduled start; if none, the last Kalshi match print). Maps are treated as iid with prob s.
  * score (a, b) = map wins of each team among maps with end_ts <= T. Current map c = a + b + 1.
  * q = the current map's price for team 0 on the SOURCE venue: last print at or before T and at most 60s old
    (Kalshi map prints oriented to team 0; Polymarket map taker fills oriented to team 0).
  * If q is missing and T is within 600s after a non-deciding map end (or c = 1 is not yet started), q = s.
    Otherwise no fair.
  * fair0 = q * P(a+1, b; s) + (1 - q) * P(a, b+1; s), P(x, y; s) = chance team 0 reaches W first, maps iid s.
Two sources: "kmap" (q from Kalshi map prints) and "pmap" (q from Polymarket map fills).

Trades (match venue). Every match-market print is an ask someone took, oriented to the side bought j at price a:
  * Kalshi match: taker YES on ticker i -> bought i at yes_price; taker NO -> bought 1-i at 1 - yes_price.
    Fee 0.07 a (1 - a).
  * Polymarket match: taker BUY outcome j at p -> bought j at p; taker SELL j at p -> bought 1-j at 1-p (complementary
    book). Fee assumption: Polymarket esports taker fee bounded at 0.03 * min(a, 1 - a) (sports_fees_v2, rate 0.03),
    applied to every date, which is conservative for dates before the fee existed.
  * Latency L in {2, 15}s: the fair is computed at T = print ts - L, i.e. the signal is seen L seconds before the fill.
  * Only in-play prints (ts >= the scheduled start) and before the deciding map's end_ts.
  * cost = a + fee; edge = fair_j / cost - 1; buy if edge >= X, X in {2, 4, 6}%; side fair 0.35 <= fair_j <= 0.95;
    price a in [0.03, 0.97]; at most one buy per (match, side, UTC minute) = the first qualifying print; at most 100
    contracts of that print; held to the match result.
  * Window: "post" = only prints within 300s after a non-deciding map end (the pure "lags a map result" test);
    "all" = every in-play print with a fair.
Grid per venue: 2 sources x 2 windows x 3 thresholds x 2 latencies = 24 variants.

Scoring. Pooled ROI = sum P&L / sum cost; SE clustered by match (ratio estimator). Never one vote per match.
Train / test: eligible matches sorted by scheduled start, first 60% train, last 40% test; test halves by start.
PASS (per venue, Kalshi and Polymarket separately): among that venue's variants with >= 100 train matches with a buy,
pick the best train t. It passes only if train t >= 3, test t >= 2 with test ROI > 0, both test halves ROI > 0, and
>= 60 test matches with a buy. Anything else is NOT SUPPORTED. All 24 variants' train / test rows are printed.

Descriptive, no verdict: (1) speed: after each non-deciding map end, the match price on each venue (last print, team 0)
vs the implied fair with q = s, at end_ts - 60 / 0 / +10 / +30 / +60 / +120 / +300s: mean |gap| and the share of the
move (implied - match price at end - 120s) done; (2) overlap with the live lag bot on Kalshi: share of picked buys where
the last Polymarket MATCH taker print >= L earlier (<= 60s old) gives the bot's signal (edge 1-4%, side >= 35%), and the
ROI of the picked buys with and without those.

CORRECTION AFTER THE FIRST RUN (Dec 2 2026; the signal, grid and pass rule are unchanged). The first run required a
listed market for every played map. Neither venue usually lists the deciding map (BO3 1-1: no "Game 3 Winner" on
Polymarket, no Kalshi "-3" event), so 664 of 698 BO3s that stood 1-1 were dropped and the sample was almost only 2-0
sweeps. There, the map-1 winner always wins the match: outcome-correlated selection, every variant "passed" with +25-38%
ROI. That run is VOID. Now an unlisted map is allowed only when it is the decider (score w-1 : w-1): its winner is the
match winner (known only at settlement, used for nothing but the score after the match is over) and its end is the
match market's decided time (same 0.97 / 0.90 rule on Kalshi + Polymarket match prints), used only to stop trading.
No q exists during an unlisted decider, so only the 600s between-maps window (q = s) prices it.

Caveat: prints are asks someone already took, so returns may include that taker's own information.
"""

from __future__ import annotations

import sys
from math import comb
from pathlib import Path

import numpy as np
import pandas as pd

pd.set_option("display.width", 230)
pd.set_option("display.max_columns", 30)
KFEE = 0.07
PFEE = 0.03
THRESH = (0.02, 0.04, 0.06)
LATS = (2.0, 15.0)
WINDOWS = ("post", "all")
SOURCES = ("kmap", "pmap")
POST_S = 300.0
BETWEEN_S = 600.0
FRESH_S = 60.0
TRAIN_FRAC = 0.6
DB = "copytrade.db"


# ---------------------------------------------------------------------------------------------------- BO model
def p_reach(x: int, y: int, s: float, w: int) -> float:
    """Chance team 0 (map prob s) reaches w wins first from score (x, y)."""
    if x >= w:
        return 1.0
    if y >= w:
        return 0.0
    need, other = w - x, w - y
    # team 0 wins `need` maps before losing `other`: negative binomial
    return sum(comb(need - 1 + k, k) * s ** need * (1 - s) ** k for k in range(other))


def solve_s(m: float, w: int) -> float:
    lo, hi = 1e-4, 1 - 1e-4
    for _ in range(60):
        mid = (lo + hi) / 2
        if p_reach(0, 0, mid, w) < m:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


# ---------------------------------------------------------------------------------------------------- loading
def load(D: Path, LAG: Path):
    M = pd.read_parquet(D / "maps.parquet")
    L = pd.read_parquet(LAG / "links.parquet")
    L = L[L.agree].set_index("condition_id")
    import re
    import sqlite3
    t = pd.read_sql("select condition_id, title from poly_matches", sqlite3.connect(DB))
    fmt = t.set_index("condition_id").title.map(lambda x: int(m.group(1)) if (m := re.search(r"\(BO(\d)\)", x)) else 0)
    km = pd.read_parquet(D / "kalshi_map_trades.parquet")
    pmf = pd.read_parquet(D / "poly_map_fills.parquet")
    kt = pd.read_parquet(LAG / "kalshi_trades.parquet")
    pt = pd.read_parquet(D / "poly_match_taker.parquet")
    pre = pd.read_parquet(LAG / "fills2.parquet", columns=["condition_id", "outcome_index", "price", "ts", "taker",
                                                           "start_ts"])
    return M, L, fmt, km, pmf, kt, pt, pre


def build_matches(M, L, fmt, km, pmf, kt, pt, pre):
    """Per eligible match: format, start, s, map ends, winner, map tapes per source (team-0 prices)."""
    drop = {"format": 0, "maps": 0, "end": 0, "pre": 0}
    starts = pre.groupby("condition_id").start_ts.first()
    pre = pre[pre.taker]
    pre = pre.assign(p0=np.where(pre.outcome_index == 0, pre.price, 1 - pre.price))
    pre_last = pre[pre.ts < pre.condition_id.map(starts)].sort_values("ts").groupby("condition_id").p0.last()
    # kalshi map prints -> team 0 price per map
    side = pd.concat([M[["ticker0", "map_event"]].rename(columns={"ticker0": "ticker"}).assign(i=0),
                      M[["ticker1", "map_event"]].rename(columns={"ticker1": "ticker"}).assign(i=1)])
    km = km.merge(side, on="ticker")
    km["p0"] = np.where(km.i == 0, km.yes_price, 1 - km.yes_price)
    kmt = {k: g.sort_values("ts")[["ts", "p0"]].to_numpy() for k, g in km.groupby("map_event")}
    pmf = pmf.merge(M[["map_condition", "map_event", "flip"]], on="map_condition")
    team = np.where(pmf.flip, 1 - pmf.outcome_index, pmf.outcome_index)
    # a taker fill's price is for its own outcome token; orient to team 0
    pmf["p0"] = np.where(team == 0, pmf.price, 1 - pmf.price)
    pmt = {k: g.sort_values("ts")[["ts", "p0"]].to_numpy().astype(float) for k, g in pmf.groupby("map_event")}
    # kalshi pre-match fallback for s
    ks = pd.concat([L.reset_index()[["condition_id", "ticker0"]].rename(columns={"ticker0": "ticker"}).assign(i=0),
                    L.reset_index()[["condition_id", "ticker1"]].rename(columns={"ticker1": "ticker"}).assign(i=1)])
    kpre = kt.merge(ks, on="ticker")
    kpre = kpre.assign(p0=np.where(kpre.i == 0, kpre.yes_price, 1 - kpre.yes_price))
    mtape = {c: x.to_numpy(float) for c, x in
             pd.concat([kpre[["condition_id", "ts", "p0"]], pre[["condition_id", "ts", "p0"]]]).groupby("condition_id")[["ts", "p0"]]}
    kpre = kpre[kpre.ts < kpre.condition_id.map(starts)].sort_values("ts").groupby("condition_id").p0.last()

    out, n_decider_missing = {}, 0
    for cid, g in M.groupby("condition_id"):
        if cid not in L.index or cid not in starts.index:
            continue
        nmax = int(fmt.get(cid, 0))
        if nmax not in (3, 5):
            drop["format"] += 1
            continue
        w = (nmax + 1) // 2
        g = g.set_index("map").sort_index()
        winner = int(L.loc[cid, "poly_winner"])
        wins, ok, ends, mw, evs = [0, 0], True, [], [], []
        for n in range(1, nmax + 1):
            if max(wins) >= w:
                break
            if n not in g.index and wins == [w - 1, w - 1]:
                # unlisted decider (the usual case): its winner is the match winner, its end the match market's
                mwin, tapes, ev = winner, [mtape.get(cid)], None
                n_decider_missing += 1
            elif n not in g.index or not bool(g.loc[n, "agree"]):
                ok = False
                break
            else:
                r = g.loc[n]
                mwin, ev = int(r.kalshi_winner), r.map_event
                tapes = [kmt.get(ev), pmt.get(ev)]
            wins[mwin] += 1
            mw.append(mwin)
            evs.append(ev)
            tapes = [t for t in tapes if t is not None and len(t)]
            ends.append(decided_at(np.concatenate(tapes), mwin) if tapes else np.nan)
        if not ok or max(wins) != w or (wins[0] == w) != (winner == 0):
            drop["maps"] += 1
            continue
        if np.isnan(ends).any() or np.any(np.diff(ends) <= 0):
            drop["end"] += 1
            continue
        m0 = pre_last.get(cid, kpre.get(cid, np.nan))
        if not (0.02 < m0 < 0.98):
            drop["pre"] += 1
            continue
        out[cid] = {"w": w, "start": float(starts[cid]), "s": solve_s(m0, w), "m0": m0, "winner": winner,
                    "ends": np.array(ends, float), "mw": np.array(mw), "events": evs,
                    "nmax": nmax}
    drop["decider_unlisted_kept"] = n_decider_missing
    return out, drop, kmt, pmt


def decided_at(t: np.ndarray, mwin: int) -> float:
    """First print >= 0.97 for the winner after which none goes below 0.90 (team-0 tape t)."""
    t = t[np.argsort(t[:, 0], kind="stable")]
    pw = t[:, 1] if mwin == 0 else 1 - t[:, 1]
    low = np.where(pw < 0.90)[0]
    after = low[-1] + 1 if len(low) else 0
    hit = np.where(pw[after:] >= 0.97)[0]
    return t[after + hit[0], 0] if len(hit) else np.nan


# ---------------------------------------------------------------------------------------------------- fair
def fair0(info: dict, T: np.ndarray, tapes: dict) -> tuple[np.ndarray, np.ndarray]:
    """Implied team-0 match fair at times T (nan where undefined), and seconds since the last non-deciding map end."""
    ends, mw, w, s = info["ends"], info["mw"], info["w"], info["s"]
    done = np.searchsorted(ends, T, side="right")           # maps finished by T
    a = np.concatenate([[0], np.cumsum(mw == 0)])[done]
    b = np.concatenate([[0], np.cumsum(mw == 1)])[done]
    since = np.where(done > 0, T - ends[np.maximum(done - 1, 0)], np.nan)
    since = np.where(done >= len(ends), np.nan, since)    # match over
    q = np.full(len(T), np.nan)
    for c in np.unique(done):
        if c >= len(ends):
            continue
        idx = np.where(done == c)[0]
        tape = tapes.get(info["events"][c])
        if tape is None or not len(tape):
            continue
        j = np.searchsorted(tape[:, 0], T[idx], side="right") - 1
        okk = j >= 0
        jj = np.maximum(j, 0)
        fresh = okk & (T[idx] - tape[jj, 0] <= FRESH_S)
        q[idx[fresh]] = tape[jj[fresh], 1]
    between = (done < len(ends)) & ((done == 0) & (T < info["start"]) | (since <= BETWEEN_S))
    q = np.where(np.isnan(q) & between, s, q)
    q = np.where(done >= len(ends), np.nan, q)
    cache = {}
    f = np.full(len(T), np.nan)
    for k in np.where(~np.isnan(q))[0]:
        key = (a[k], b[k])
        if key not in cache:
            cache[key] = (p_reach(a[k] + 1, b[k], s, w), p_reach(a[k], b[k] + 1, s, w))
        hi, lo = cache[key]
        f[k] = q[k] * hi + (1 - q[k]) * lo
    return f, since


# ---------------------------------------------------------------------------------------------------- prints
def match_prints(L, kt, pt, matches):
    ids = set(matches)
    Lr = L.reset_index()
    Lr = Lr[Lr.condition_id.isin(ids)]
    side = pd.concat([Lr[["condition_id", "ticker0"]].rename(columns={"ticker0": "ticker"}).assign(i=0),
                      Lr[["condition_id", "ticker1"]].rename(columns={"ticker1": "ticker"}).assign(i=1)])
    k = kt.merge(side, on="ticker")
    yes = k.taker_side == "yes"
    K = pd.DataFrame({"cid": k.condition_id, "ts": k.ts.astype(float), "j": np.where(yes, k.i, 1 - k.i),
                      "a": np.where(yes, k.yes_price, 1 - k.yes_price), "count": k["count"]})
    K["fee"] = KFEE * K.a * (1 - K.a)
    p = pt[pt.condition_id.isin(ids) & pt.side.notna()]
    buy = p.side == "BUY"
    P = pd.DataFrame({"cid": p.condition_id, "ts": p.ts.astype(float),
                      "j": np.where(buy, p.outcome_index, 1 - p.outcome_index),
                      "a": np.where(buy, p.price, 1 - p.price), "count": p["size"]})
    P["fee"] = PFEE * np.minimum(P.a, 1 - P.a)
    return {"kalshi": K, "poly": P}


def poly_match_tape(pt, ids):
    p = pt[pt.condition_id.isin(ids)]
    p = p.assign(p0=np.where(p.outcome_index == 0, p.price, 1 - p.price))
    return {c: g.sort_values("ts")[["ts", "p0"]].to_numpy().astype(float) for c, g in p.groupby("condition_id")}


def last_at(tape, T, fresh=FRESH_S):
    if tape is None or not len(tape):
        return np.full(len(T), np.nan)
    j = np.searchsorted(tape[:, 0], T, side="right") - 1
    jj = np.maximum(j, 0)
    v = tape[jj, 1]
    return np.where((j >= 0) & (T - tape[jj, 0] <= fresh), v, np.nan)


def signals(P: pd.DataFrame, matches: dict, tapes: dict, lat: float, mtape: dict) -> pd.DataFrame:
    """Every in-play match print with its implied fair as of ts - lat."""
    rows = []
    for cid, g in P.groupby("cid"):
        info = matches[cid]
        g = g[(g.ts >= info["start"]) & (g.ts < info["ends"][-1]) & (g.a >= 0.03) & (g.a <= 0.97)]
        if g.empty:
            continue
        T = g.ts.to_numpy() - lat
        f, since = fair0(info, T, tapes)
        bot = last_at(mtape.get(cid), T)
        g = g.assign(f0=f, since=since, bot0=bot)
        rows.append(g[~np.isnan(f)])
    X = pd.concat(rows)
    X["fair"] = np.where(X.j == 0, X.f0, 1 - X.f0)
    X["botfair"] = np.where(X.j == 0, X.bot0, 1 - X.bot0)
    X["cost"] = X.a + X.fee
    X["edge"] = X.fair / X.cost - 1
    X["won"] = (X.j == X.cid.map({c: m["winner"] for c, m in matches.items()})).astype(int)
    X["post"] = X.since.notna() & (X.since >= -lat) & (X.since <= POST_S - lat)
    X["minute"] = (X.ts // 60).astype(np.int64)
    return X


def pick_buys(X: pd.DataFrame, th: float, window: str) -> pd.DataFrame:
    b = X[(X.edge >= th) & (X.fair >= 0.35) & (X.fair <= 0.95)]
    if window == "post":
        b = b[b.post]
    b = b.sort_values("ts").drop_duplicates(["cid", "j", "minute"])
    n = b["count"].clip(upper=100)
    return b.assign(usd=n * b.cost, pnl=n * (b.won - b.cost))


def score(b: pd.DataFrame) -> dict:
    g = b.groupby("cid").agg(pnl=("pnl", "sum"), usd=("usd", "sum"))
    n = len(g)
    if n < 3 or g.usd.sum() <= 0:
        return {"buys": len(b), "matches": n, "usd": g.usd.sum(), "ROI": np.nan, "se": np.nan, "t": np.nan}
    roi = g.pnl.sum() / g.usd.sum()
    se = np.sqrt(((g.pnl - roi * g.usd) ** 2).sum() * n / (n - 1)) / g.usd.sum()
    return {"buys": len(b), "matches": n, "usd": g.usd.sum(), "ROI": roi, "se": se, "t": roi / se if se > 0 else np.nan}


# ---------------------------------------------------------------------------------------------------- speed
def speed(matches, kmatch_tape, pmatch_tape):
    offs = (-120, -60, 0, 10, 30, 60, 120, 300)
    rows = []
    for cid, info in matches.items():
        for m in range(len(info["ends"]) - 1):              # non-deciding ends
            e = info["ends"][m]
            sub = dict(info)
            T = np.array([e + 1e-6])
            imp, _ = fair0({**sub}, T, {})                   # q = s right after the end (no tapes)
            imp = imp[0]
            for venue, tp in (("kalshi", kmatch_tape.get(cid)), ("poly", pmatch_tape.get(cid))):
                px = last_at(tp, e + np.array(offs, float), fresh=600)
                rows.append({"cid": cid, "venue": venue, "imp": imp, **{o: v for o, v in zip(offs, px)}})
    S = pd.DataFrame(rows)
    out = []
    for venue, g in S.groupby("venue"):
        base = g[-120]
        move = g.imp - base
        big = move.abs() >= 0.05
        r = {"venue": venue, "map ends": len(g), "big moves (>=5c)": int(big.sum())}
        for o in offs:
            r[f"|gap| {o:+d}s"] = (g[o] - g.imp).abs().mean()
        for o in offs[2:]:
            r[f"done {o:+d}s"] = ((g[o] - base)[big] / move[big]).median()
        out.append(r)
    return pd.DataFrame(out).set_index("venue").T


# ---------------------------------------------------------------------------------------------------- main
def main(D: str, LAG: str) -> int:
    D, LAG = Path(D), Path(LAG)
    M, L, fmt, km, pmf, kt, pt, pre = load(D, LAG)
    matches, drop, kmt, pmt = build_matches(M, L, fmt, km, pmf, kt, pt, pre)
    order = sorted(matches, key=lambda c: matches[c]["start"])
    cut = order[int(len(order) * TRAIN_FRAC)]
    cut_ts = matches[cut]["start"]
    test = [c for c in order if matches[c]["start"] >= cut_ts]
    mid_ts = matches[test[len(test) // 2]]["start"]
    fmts = pd.Series([m["nmax"] for m in matches.values()]).value_counts().to_dict()
    print(f"eligible matches: {len(matches)} (formats {fmts}); dropped {drop}; train/test split at "
          f"{pd.Timestamp(cut_ts, unit='s'):%Y-%m-%d %H:%M} UTC, test halves at {pd.Timestamp(mid_ts, unit='s'):%m-%d %H:%M}")
    print(f"pre-match strength s: median {np.median([m['s'] for m in matches.values()]):.3f}; "
          f"maps played per match: {pd.Series([len(m['ends']) for m in matches.values()]).value_counts().to_dict()}")

    prints = match_prints(L, kt, pt, matches)
    kmatch_tape = {}
    K = prints["kalshi"]
    for cid, g in K.groupby("cid"):
        p0 = np.where(g.j == 0, g.a, 1 - g.a)       # price paid for j -> team 0 price
        kmatch_tape[cid] = np.column_stack([g.ts.to_numpy(), p0])[np.argsort(g.ts.to_numpy(), kind="stable")]
    pmatch_tape = poly_match_tape(pt, set(matches))
    print({v: f"{len(x):,} prints" for v, x in prints.items()})

    rows, keep = [], {}
    for venue, P in prints.items():
        for src, tapes in (("kmap", kmt), ("pmap", pmt)):
            for lat in LATS:
                X = signals(P, matches, tapes, lat, pmatch_tape)
                X["half"] = np.where(X.cid.map(lambda c: matches[c]["start"]) < cut_ts, "train",
                                     np.where(X.cid.map(lambda c: matches[c]["start"]) < mid_ts, "test1", "test2"))
                for window in WINDOWS:
                    for th in THRESH:
                        b = pick_buys(X, th, window)
                        key = (venue, src, window, th, lat)
                        keep[key] = b
                        r = {"venue": venue, "source": src, "window": window, "edge>=": th, "lat": lat}
                        for h, name in (("train", "tr"), (None, "te"), ("test1", "te1"), ("test2", "te2")):
                            bb = b[b.half != "train"] if h is None else b[b.half == h]
                            sc = score(bb)
                            if name in ("tr", "te"):
                                r[f"{name}_n"] = sc["matches"]
                                r[f"{name}_usd"] = sc["usd"]
                                r[f"{name}_t"] = sc["t"]
                            r[f"{name}_ROI"] = sc["ROI"]
                        rows.append(r)
                # descriptive edge bands, all in-play prints with a fair (one buy per side-minute, no window)
                if lat == 2.0:
                    Y = X[(X.fair >= 0.35) & (X.fair <= 0.95)].sort_values("ts").drop_duplicates(["cid", "j", "minute"])
                    n = Y["count"].clip(upper=100)
                    Y = Y.assign(usd=n * Y.cost, pnl=n * (Y.won - Y.cost),
                                 band=pd.cut(Y.edge, [-1, -0.04, -0.02, 0, 0.02, 0.04, 0.06, 0.10, 0.20, 10]))
                    bt = pd.DataFrame({str(k): score(g) for k, g in Y.groupby("band", observed=True)}).T
                    print(f"\n## {venue} match prints vs {src}-implied fair, 2s, in-play, sides 35-95%, "
                          f"first print per side-minute, all periods, by edge band")
                    print(bt[["buys", "matches", "usd", "ROI", "se", "t"]].round(3).to_string())
    R = pd.DataFrame(rows)
    print("\n## Grid (train = first 60% of matches by start; test = last 40%, te1 / te2 its halves)")
    print(R.round(3).to_string(index=False))

    print("\n## Verdict by the fixed rule")
    for venue in ("kalshi", "poly"):
        c = R[(R.venue == venue) & (R.tr_n >= 100)]
        if c.empty:
            print(f"{venue}: no variant with 100+ train matches -> NOT SUPPORTED")
            continue
        p = c.loc[c.tr_t.idxmax()]
        ok = (p.tr_t >= 3) and (p.te_t >= 2) and (p.te_ROI > 0) and (p.te1_ROI > 0) and (p.te2_ROI > 0) and (p.te_n >= 60)
        print(f"{venue}: pick {p.source} / {p.window} / edge >= {p['edge>=']:.0%} / {p.lat:.0f}s: train ROI "
              f"{p.tr_ROI:+.1%} (t {p.tr_t:.2f}, {p.tr_n} matches) -> test {p.te_ROI:+.1%} (t {p.te_t:.2f}, "
              f"{p.te_n} matches; halves {p.te1_ROI:+.1%} / {p.te2_ROI:+.1%}) => {'PASS' if ok else 'NOT SUPPORTED'}")
        print(f"   variants positive in test: {(R[R.venue == venue].te_ROI > 0).sum()} of {(R.venue == venue).sum()}")
        b = keep[(venue, p.source, p.window, p["edge>="], p.lat)]
        if venue == "kalshi":
            botedge = b.botfair / b.cost - 1
            ov = (botedge >= 0.01) & (botedge <= 0.04) & (b.botfair >= 0.35)
            print(f"   overlap with the live lag bot's signal (Polymarket match price, 1-4%, side >= 35%): "
                  f"{ov.mean():.1%} of picked buys ({b.botfair.notna().mean():.0%} had a fresh Polymarket match price); "
                  f"ROI with: {score(b[ov])['ROI']:+.1%} ({score(b[ov])['matches']} matches), without: "
                  f"{score(b[~ov])['ROI']:+.1%} (t {score(b[~ov])['t']:.2f}); "
                  f"Polymarket match price above Kalshi too (bot edge > 0): {(botedge > 0).mean():.1%}")

    print("\n## How fast the match price follows a map end (non-deciding map ends; implied with q = s right after)")
    print("   |gap| = mean |match price - implied| at the offset; done = median share of the move from end-120s")
    print(speed(matches, kmatch_tape, pmatch_tape).round(3).to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
