"""Kalshi vs Polymarket US, non-sports: linking, snapshot arbitrage, history lead/lag (research only).

    python research/kalshi_pmus_nonsports.py OUT link        # links.parquet from us_open.json + k_events.json
    python research/kalshi_pmus_nonsports.py OUT snapshot    # pair costs from the newest books_<ts>.json
    python research/kalshi_pmus_nonsports.py OUT histlinks   # hist_links.parquet: settled linked pairs (us_closed.json)
    python research/kalshi_pmus_nonsports.py OUT history     # the fixed test below, on OUT/hist/

Data come from research/kalshi_pmus_nonsports_fetch.py (same OUT, /var/tmp/kalshi_pmus_nonsports).

Linking (same question, same deadline, same strike):
- Event candidates: US event title vs Kalshi event title + sub_title (rapidfuzz token_set_ratio >= 60), top 8, plus
  close-time distance. Markets inside a candidate pair link either by strike (each label / Kalshi strike_type, floor,
  cap turned into a canonical interval [lo, hi], exclusive bounds moved by one step: 1 for integer ladders such as
  temperatures, 0.01 otherwise; intervals must be equal) or by name (US market title vs Kalshi yes_sub_title,
  token_sort_ratio >= 90, best match both ways). The candidate with the most market links wins; ties go to the
  nearest close time. A Kalshi market claimed twice rejects both links.
- Every link keeps both venues' rules text (US `description`, Kalshi rules_primary / secondary) and end / close times.
  Resolution sources and deadlines are compared afterwards (report), never used to drop a link silently.

Fees: Kalshi taker 0.07 x fee_multiplier x C x p(1-p) (series fee_multiplier; 0 means free), rounded up to $0.0001.
Polymarket US API taker 0.0695 x C x p(1-p); 70% rebated through Dec 31 2026 (report rebated and full). The
market-level `feeCoefficient` 0.11 is the retail tier-1 rate, not the API rate (docs.polymarket.us/fees).

HISTORY RULE (fixed Dec 1 2026 before any history was fetched; hash in report.txt):
- Data: settled linked pairs (both venues resolved, same outcome required; disagreements reported separately and
  excluded from P&L). US /v1/price-history 1-minute rows (longPrice / shortPrice; the timestamp labels the START of
  the minute, so the row labelled t is known at t + 60s). Kalshi 1-minute candlesticks (yes_bid / yes_ask close; the
  candle with end_period_ts = T closes at T). Rows with no change are omitted by both: carry the last value forward,
  at most 60 minutes.
- Time grid: one decision a minute at T (UTC minute boundary). US price known at T = longPrice of the row labelled
  T - 60 (its close). Kalshi ask / bid at T = candle with end_period_ts = T. Mid = (bid + ask) / 2, Kalshi used only
  when bid >= 0.01 and ask - bid <= 0.06. US price only when 0.02 <= longPrice <= 0.98.
- Gap: g = US price - Kalshi mid. Signal when |g| >= 0.04 and the market has more than 60 minutes left before its
  earliest close on either venue.
- Who moves: for each signal, change of each venue's price over 1, 5, 15, 60 minutes, signed so that positive closes
  the gap; US share = US part / (US part + Kalshi part). Clustered by event.
- Trade (buy the cheaper venue, hold to settlement), one buy a market per 30 minutes at most:
  - g >= +0.04 (Kalshi cheaper): buy Kalshi YES at the ask at T + 60s (next candle end), if ask <= US price - 0.02
    after the Kalshi fee. Payout 1 if YES.
  - g <= -0.04 (US cheaper): buy US YES at longPrice of the row labelled T (known T + 60s), if that price + full US fee
    <= Kalshi mid - 0.02. Payout 1 if YES. (US history has one price, not an ask: fills are assumed, as in the sports
    backtests.)
  - P&L per $1 contract = payout - price - fee (Kalshi fee; US at the full 0.0695 fee). ROI = sum P&L / sum cost.
  - Errors clustered by Kalshi event. Train = events whose earliest close is in the first 60% (by time) of the
    sample, test = the rest. Report all signals and by category.
- PASS needs: test ROI > 0 with t >= 3, both halves of the test positive, and at least 30 test events with trades.
  Anything else: NOT SUPPORTED. A PASS only earns a live log; nothing trades.
- Accuracy: Brier of each venue's price (US longPrice, Kalshi mid) against the outcome, one point per market per hour
  while both prices exist and > 60 min before close, clustered by event; paired difference.
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

K_FEE, US_FEE, REBATE = 0.07, 0.0695, 0.70
NUM = r"-?\$?[\d,]*\.?\d+"


def _num(s: str) -> float:
    return float(s.replace("$", "").replace(",", ""))


def parse_cond(label: str):
    """Label -> (lo, lo_incl, hi, hi_incl) or None. Units are stripped (%, $, °, F, bps)."""
    if not label:
        return None
    t = label.lower().replace("°", "").replace("º", "")
    t = re.sub(r"(\d[\d,]*\.?\d*)\s*(m|b)(?=\W|$)",
               lambda m: repr(float(m.group(1).replace(",", "")) * (1e6 if m.group(2) == "m" else 1e9)), t)
    t = re.sub(r"(?<=\d)\s*(f|%|bps|k)(?=\W|$)", lambda m: "000" if m.group(1) == "k" else "", t)
    t = t.replace("–", "-").replace("—", "-").strip()
    m = re.fullmatch(rf"(?:between\s+)?({NUM})\s*(?:to|-|and)\s*({NUM})", t)
    if m:
        return (_num(m.group(1)), True, _num(m.group(2)), True)
    m = re.fullmatch(rf"({NUM})\s*(?:or (?:above|more|higher|greater)|\+)", t)
    if m:
        return (_num(m.group(1)), True, math.inf, False)
    m = re.fullmatch(rf"({NUM})\s*or (?:below|less|lower|fewer)", t)
    if m:
        return (-math.inf, False, _num(m.group(1)), True)
    m = re.fullmatch(rf"(?:above|over|greater than|more than|higher than|>)\s*({NUM})", t)
    if m:
        return (_num(m.group(1)), False, math.inf, False)
    m = re.fullmatch(rf"(?:below|under|less than|lower than|fewer than|<)\s*({NUM})", t)
    if m:
        return (-math.inf, False, _num(m.group(1)), False)
    m = re.fullmatch(rf"(?:at least|>=)\s*({NUM})", t)
    if m:
        return (_num(m.group(1)), True, math.inf, False)
    return None


def k_cond(row):
    st, f, c = row.stype, row.floor, row.cap
    if st == "greater" and pd.notna(f):
        return (float(f), False, math.inf, False)
    if st == "greater_or_equal" and pd.notna(f):
        return (float(f), True, math.inf, False)
    if st == "less" and pd.notna(c):
        return (-math.inf, False, float(c), False)
    if st == "less_or_equal" and pd.notna(c):
        return (-math.inf, False, float(c), True)
    if st == "between" and pd.notna(f) and pd.notna(c):
        return (float(f), True, float(c), True)
    return parse_cond(row.ysub)


def canon(c, step):
    if c is None:
        return None
    lo, li, hi, hi_i = c
    if not li and math.isfinite(lo):
        lo = lo + step
    if not hi_i and math.isfinite(hi):
        hi = hi - step
    # Kalshi writes "above 48,999.99" for ">= 49,000": +0.01 makes them equal; no other snapping
    r = lambda x: x if not math.isfinite(x) else round(x, 6)
    return (r(lo), r(hi))


def is_int_ladder(conds):
    vals = [v for c in conds if c for v in (c[0], c[2]) if math.isfinite(v)]
    return bool(vals) and all(abs(v - round(v)) < 1e-9 for v in vals)


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", str(s).lower())).strip()


def link(O: Path) -> None:
    us = pd.read_parquet(O / "us_markets.parquet") if (O / "us_markets.parquet").exists() else build_us(O)
    k = pd.read_parquet(O / "k_markets.parquet") if (O / "k_markets.parquet").exists() else build_k(O)
    k = k[(k.cat != "Sports") & (k.status == "active")].reset_index(drop=True)
    us = us[us.status == "MARKET_STATUS_OPEN"].reset_index(drop=True)
    now = pd.Timestamp.now(tz="UTC")
    L = link_core(us, k, lambda ue: pd.to_datetime(ue.eend, utc=True) < now + pd.Timedelta(days=8))
    finish_links(O, L, "links.parquet")


def histlinks(O: Path) -> None:
    """Settled pairs: closed US events (us_closed.json) x settled Kalshi events (k_settled.json), same linker.
    A dated series here is an event whose US markets lived under 8 days."""
    us = build_us(O, "us_closed.json", None)
    k = build_k(O, "k_settled.json", None)
    us = us[us.status == "MARKET_STATUS_RESOLVED"].reset_index(drop=True)
    k = k[k.result.isin(["yes", "no"])].reset_index(drop=True)
    us["life"] = (pd.to_datetime(us.eend, utc=True) - pd.to_datetime(us.mstart, utc=True)).dt.total_seconds()

    def short(ue):
        life = us.groupby("us_event").life.max().reindex(ue.us_event).values
        return pd.Series(life < 8 * 86400)
    L = link_core(us, k, short)
    finish_links(O, L, "hist_links_all.parquet")
    L = pd.read_parquet(O / "hist_links_all.parquet")
    L["agree"] = L.us_result == L.k_result
    L.to_parquet(O / "hist_links_all.parquet")
    H = L[L.agree].copy()
    ts = lambda x: (pd.to_datetime(x, utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    H["t1"] = np.minimum(ts(H.k_close), ts(H.us_eend))
    H["t0"] = np.maximum.reduce([ts(H.us_mstart).fillna(0), ts(H.k_open).fillna(0), H.t1 - 14 * 86400])
    H["pair"] = [f"{i:05d}" for i in range(len(H))]
    H["cat"] = H.us_cat
    H = H[H.t1 > H.t0 + 3600]
    H.to_parquet(O / "hist_links.parquet")
    print(H.groupby("cat").agg(pairs=("pair", "size"), events=("k_event", "nunique"),
                               days=("t1", lambda x: ((H.loc[x.index, "t1"] - H.loc[x.index, "t0"]) / 86400).sum())))
    print(f"settled pairs: {len(L)}; outcome disagreements {(~L.agree).sum()} on {L[~L.agree].us_event.nunique()} events")


def link_core(us: pd.DataFrame, k: pd.DataFrame, short_fn) -> pd.DataFrame:
    from rapidfuzz import fuzz, process
    ue = us.groupby("us_event").agg(etitle=("etitle", "first"), eend=("eend", "first")).reset_index()
    ke = k.groupby("event").agg(etitle=("etitle", "first"), esub=("esub", "first"), close=("close", "max")).reset_index()
    ktxt = [norm(a) + " " + norm(b) for a, b in zip(ke.etitle, ke.esub)]
    sc = process.cdist([norm(t) for t in ue.etitle], ktxt, scorer=fuzz.token_set_ratio, workers=-1)
    ue_end = pd.to_datetime(ue.eend, utc=True)
    ke_close = pd.to_datetime(ke.close, utc=True)
    shorts = np.asarray(short_fn(ue), dtype=bool)
    kg = {e: g for e, g in k.groupby("event")}
    ug = {e: g for e, g in us.groupby("us_event")}
    out = []
    for i, ev in enumerate(ue.us_event):
        short = shorts[i]
        ddv = np.abs((ke_close - ue_end[i]).dt.total_seconds().values) / 3600
        ok = (sc[i] >= 75) & (~short | (ddv <= 20))
        idx = np.flatnonzero(ok)
        # dated series (closing within 8 days) are told apart by close time first, everything else by title
        idx = idx[np.lexsort((-sc[i][idx], np.round(ddv[idx], 1)) if short else (ddv[idx], -np.round(sc[i][idx])))][:40]
        cands = []
        for j in idx:
            yrs = " ".join(sorted(set(re.findall(r"20[2-3]\d", ev))))  # the slug's year counts too
            if sc[i][j] < 75 or not guards_agree(norm(ue.etitle[i]) + " " + yrs, ktxt[j]):
                continue
            dd = ddv[j]
            links = link_markets(ug[ev], kg[ke.event[j]])
            n_u, n_k = len(ug[ev]), len(kg[ke.event[j]])
            need = 1 if links and links[0][2] == "strike" else max(1, math.ceil(0.5 * min(n_u, n_k)))
            if len(links) >= need:
                cands.append((sc[i][j], dd, len(links), ke.event[j], links))
        if not cands:
            continue
        top = max(c[0] for c in cands)
        best = (min([c for c in cands if c[0] >= top - 10], key=lambda c: (round(c[1], 1), -c[0])) if short
                else min([c for c in cands if c[0] >= top - 3], key=lambda c: (c[1], -c[2])))
        for u, kk, how in best[4]:
            out.append(dict(us_event=ev, k_event=best[3], us_slug=u, k_ticker=kk, how=how,
                            ev_score=best[0], close_gap_h=best[1]))
    L = pd.DataFrame(out)
    # a Kalshi event claimed by several US events goes to the one scoring 2+ points above the rest, else to none
    cl = L.groupby(["k_event", "us_event"]).ev_score.first().reset_index()
    keep = set()
    for ke_, g in cl.groupby("k_event"):
        s_ = g.ev_score.sort_values(ascending=False).values
        if len(s_) == 1 or s_[0] >= s_[1] + 2:
            keep.add((ke_, g.loc[g.ev_score.idxmax(), "us_event"]))
    n_ev = len(cl)
    for ke_, g in cl.groupby("k_event"):
        if len(g) > 1:
            print("  contested:", ke_, list(zip(g.us_event, g.ev_score.round(1))))
    L = L[[(a, b) in keep for a, b in zip(L.k_event, L.us_event)]]
    print(f"contested Kalshi events: {n_ev - len(keep)} US event claims dropped")
    return L


def finish_links(O: Path, L: pd.DataFrame, name: str) -> None:
    us = pd.read_parquet(O / ("us_markets.parquet" if name == "links.parquet" else "us_closed_markets.parquet"))
    k = pd.read_parquet(O / ("k_markets.parquet" if name == "links.parquet" else "k_settled_markets.parquet"))
    L = L.drop(columns=[c for c in L.columns if c.startswith(("us_", "k_")) and c not in
                        ("us_event", "k_event", "us_slug", "k_ticker")])
    # a Kalshi market claimed by two US markets rejects both
    dup = L.k_ticker.duplicated(keep=False)
    L = L[~dup].copy()
    L = L.merge(us.add_prefix("us_").rename(columns={"us_slug": "us_slug", "us_us_event": "us_event"}),
                on=["us_slug", "us_event"], how="left")
    L = L.merge(k.add_prefix("k_").rename(columns={"k_ticker": "k_ticker", "k_event": "k_event"}),
                on=["k_ticker", "k_event"], how="left")
    ser = {s["ticker"]: s for s in json.loads((O / "k_series.json").read_text())}
    L["k_fee_mult"] = [float((ser.get(s) or {}).get("fee_multiplier") or 0) for s in L.k_series]
    L["k_fee_type"] = [(ser.get(s) or {}).get("fee_type") for s in L.k_series]
    L["k_sources"] = [json.dumps((ser.get(s) or {}).get("settlement_sources")) for s in L.k_series]
    L.to_parquet(O / name)
    print(f"links: {len(L)} markets on {L.us_event.nunique()} US events / {L.k_event.nunique()} Kalshi events "
          f"({dup.sum()} rejected as double claims)")
    print(L.groupby("us_cat").agg(markets=("us_slug", "size"), events=("us_event", "nunique")).to_string())


GUARDS = [r"nomin", r"\b(low|lowest|min|minimum)\b", r"\b(high|highest|max|maximum)\b", r"runner|second place|\b2nd place|#2\b",
          r"margin", r"turnout", r"\b(range|between)\b", r"\bweek|weekly\b", r"\bmonth|monthly\b", r"\bhour|hourly\b",
          r"\byoy\b|year over year", r"\bcore\b", r"\bdemocrat|\bdem\b",
          r"\brepublican|\brep\b|\bgop\b", r"\bnet worth\b", r"\bbitcoin|\bbtc\b", r"\bethereum|\beth\b",
          r"\bsolana|\bsol\b", r"\bxrp\b", r"\bsilver\b", r"\bgold\b", r"top\s*\d+|#\s*\d", r"\bsong", r"\balbum", r"\bartist",
          r"average|\bavg\b", r"hormuz", r"mandeb", r"suez", r"panama", r"malacca", r"\bgoods\b", r"auditor",
          r"lieutenant|\blt\b", r"governor", r"ifpi", r"spotify", r"billboard", r"\bglobal\b", r"single day",
          r"new york|\bnyc\b|\bny\b", r"chicago", r"los angeles|\bla\b", r"austin", r"miami", r"philadelphia",
          r"seattle", r"san francisco", r"denver", r"boston", r"atlanta", r"houston", r"dallas", r"phoenix",
          r"las vegas", r"minneapolis", r"new orleans", r"oklahoma", r"san antonio", r"washington|\bdc\b",
          r"san jose", r"speaker", r"majority leader", r"endorse", r"first round|1st round|\b1r\b", r"runoff", r"west virginia", r"non english", r"\b2 ?(y|yr|year)\b", r"\b5 ?(y|yr|year)\b",
          r"\b7 ?(y|yr|year)\b", r"\b10 ?(y|yr|year)\b", r"\b20 ?(y|yr|year)\b", r"\b30 ?(y|yr|year)\b", r"\bcore\b", r"\bsenate\b", r"\bhouse\b"]


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov",
                                      "dec"], 1)}


def _dates(t: str) -> set:
    return {(MONTHS[m[:3]], int(d)) for m, d in re.findall(
        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.? (\d{1,2})(?:st|nd|rd|th)?\b", t)}


def guards_agree(a: str, b: str) -> bool:
    da, db = _dates(a), _dates(b)
    if da and db and not da & db:
        return False
    ya, yb = set(re.findall(r"\b20[2-3]\d\b", a)), set(re.findall(r"\b20[2-3]\d\b", b))
    if ya and yb and not ya & yb:
        return False
    return all(bool(re.search(g, a)) == bool(re.search(g, b)) for g in GUARDS)


def link_markets(u: pd.DataFrame, kk: pd.DataFrame):
    from rapidfuzz import fuzz
    uc = [parse_cond(x) for x in u.label]
    kc = [k_cond(r) for r in kk.itertuples()]
    links = []
    if sum(c is not None for c in uc) >= max(1, len(uc) // 2) and any(kc):
        step = 1.0 if is_int_ladder(uc + kc) else 0.01
        kmap = {}
        for t, c in zip(kk.ticker, kc):
            kmap.setdefault(canon(c, step), []).append(t)
        for s, c in zip(u.slug, uc):
            cc = canon(c, step)
            if cc is not None and len(kmap.get(cc, [])) == 1:
                links.append((s, kmap[cc][0], "strike"))
        return links
    ul, kl = [fed_label(x) for x in u.label], [fed_label(x) for x in kk.ysub]
    if not kl or not ul:
        return links
    M = np.array([[fuzz.token_sort_ratio(a, b) for b in kl] for a in ul])
    for a in range(len(ul)):
        b = int(M[a].argmax())
        if re.findall(r"\d+(?:\.\d+)?", u.label.iloc[a] or "") != re.findall(r"\d+(?:\.\d+)?", kk.ysub.iloc[b] or ""):
            continue
        if M[a, b] >= 90 and int(M[:, b].argmax()) == a and (M[a] >= M[a, b]).sum() == 1:
            links.append((u.slug.iloc[a], kk.ticker.iloc[b], "name"))
    return links


def fed_label(raw: str) -> str:
    """Rate-decision labels: 'Hike 25bps' == '25 bps Increase', 'Hike >25bps' == '50+ bps Increase', hold == no change.
    Anything else is returned normalised, unchanged."""
    t = str(raw).lower().strip()
    if re.fullmatch(r"(fed )?(maintains rate|no change|hold|holds|unchanged)", t):
        return "rate hold"
    d = "hike" if re.search(r"hike|increase|raise", t) else "cut" if re.search(r"cut|decrease|lower", t) else None
    m = re.search(r"(>\s*25|50\s*\+|\d+)\s*bps", t)
    if d and m:
        n = "big" if not m.group(1).isdigit() else m.group(1)
        return f"rate {d} {n}"
    return norm(t)


def _us_result(m):
    """Result from marketSides (long = Yes). The `outcomes` labels are not reliably in `outcomePrices` order
    (["No","Yes"] next to Yes-first prices); marketSides agrees with /v1/markets/{slug}/settlement."""
    try:
        y = float(next(s_["price"] for s_ in m.get("marketSides") or [] if s_.get("long")))
    except (StopIteration, ValueError, TypeError, KeyError):
        return None
    return "yes" if y == 1 else "no" if y == 0 else f"other:{y}"


def build_us(O: Path, src: str = "us_open.json", dst: str | None = "us_markets.parquet") -> pd.DataFrame:
    rows = []
    q = lambda m, key: float(m[key]["value"]) if m.get(key) else None
    for e in json.loads((O / src).read_text()):
        for m in e.get("markets") or []:
            rows.append(dict(us_event=e["slug"], cat=e["category"], etitle=e["title"], eend=e.get("endDate"), slug=m["slug"],
                             label=m.get("title"), question=m.get("question"), end=m.get("endDate"),
                             start=m.get("gameStartTime"), status=m.get("status"), bid=q(m, "bestBidQuote"),
                             ask=q(m, "bestAskQuote"), desc=m.get("description"), terms=m.get("contractTermsUrl"),
                             mstart=m.get("startDate"), result=_us_result(m)))
    df = pd.DataFrame(rows)
    df.to_parquet(O / (dst or "us_closed_markets.parquet"))
    return df


def build_k(O: Path, src: str = "k_events.json", dst: str | None = "k_markets.parquet") -> pd.DataFrame:
    rows = []
    for e in json.loads((O / src).read_text()):
        for m in e.get("markets") or []:
            rows.append(dict(event=e["event_ticker"], series=e["series_ticker"], cat=e.get("category"),
                             etitle=e.get("title"), esub=e.get("sub_title"), ticker=m["ticker"],
                             ysub=m.get("yes_sub_title"), title=m.get("title"), floor=m.get("floor_strike"),
                             cap=m.get("cap_strike"), stype=m.get("strike_type"), close=m.get("close_time"),
                             exp=m.get("expected_expiration_time"), status=m.get("status"),
                             bid=m.get("yes_bid_dollars"), ask=m.get("yes_ask_dollars"), vol=m.get("volume_fp"),
                             vol24=m.get("volume_24h_fp"), oi=m.get("open_interest_fp"),
                             rules=m.get("rules_primary"), rules2=m.get("rules_secondary"), result=m.get("result"),
                             open=m.get("open_time"), settle_value=m.get("settlement_value_dollars")))
    df = pd.DataFrame(rows)
    df.to_parquet(O / (dst or "k_settled_markets.parquet"))
    return df


def _kbook(b):
    """Kalshi orderbook -> (yes_bids, yes_asks) as [(price, size)], best first."""
    ob = (b or {}).get("orderbook_fp") or {}
    yb = [(float(p), float(q)) for p, q in ob.get("yes_dollars") or []]
    nb = [(float(p), float(q)) for p, q in ob.get("no_dollars") or []]
    yes_bids = sorted(yb, key=lambda x: -x[0])
    yes_asks = sorted([(round(1 - p, 4), q) for p, q in nb], key=lambda x: x[0])
    return yes_bids, yes_asks


def _ubook(b):
    d = (b or {}).get("marketData") or b or {}
    bids = sorted([(float(r["px"]["value"]), float(r["qty"])) for r in d.get("bids") or []], key=lambda x: -x[0])
    asks = sorted([(float(r["px"]["value"]), float(r["qty"])) for r in d.get("offers") or []], key=lambda x: x[0])
    st = d.get("stats") or {}
    return bids, asks, float((st.get("notionalTraded") or {}).get("value") or 0), float(st.get("openInterest") or 0)


def kfee(p, mult=1.0):
    return K_FEE * mult * p * (1 - p)


def ufee(p, rebated):
    return US_FEE * (1 - (REBATE if rebated else 0)) * p * (1 - p)


def walk_pair(a_levels, b_levels, fa, fb, cap=None):
    """Buy YES on venue A at its asks and the other side on venue B at its asks ([(price, size)], cheapest first),
    while the next contract of the pair still costs < $1 after fees. Returns (contracts, profit $, first margin)."""
    a, b = [list(x) for x in a_levels], [list(x) for x in b_levels]
    n = prof = 0.0
    first = None
    while a and b:
        pa, pb = a[0][0], b[0][0]
        m = 1 - pa - pb - fa(pa) - fb(pb)
        if first is None:
            first = m
        if m <= 0:
            break
        q = min(a[0][1], b[0][1])
        if cap is not None:
            q = min(q, cap - n)
        n += q
        prof += q * m
        a[0][1] -= q
        b[0][1] -= q
        if a[0][1] <= 1e-9:
            a.pop(0)
        if b[0][1] <= 1e-9:
            b.pop(0)
        if cap is not None and n >= cap:
            break
    return n, prof, first


def snapshot(O: Path) -> None:
    L = pd.read_parquet(O / "links.parquet")
    f = sorted(O.glob("books_*.json"))[-1]
    B = json.loads(f.read_text())
    rows = []
    for r in L.itertuples():
        kb, ub = B["k"].get(r.k_ticker), B["us"].get(r.us_slug)
        if not kb or not ub or not ub.get("book"):
            continue
        kyb, kya = _kbook(kb["book"])
        uyb, uya, unot, uoi = _ubook(ub["book"])
        kno = [(round(1 - p, 4), q) for p, q in kyb]   # Kalshi NO asks from YES bids
        uno = [(round(1 - p, 4), q) for p, q in uyb]   # US NO (short) asks from long bids
        mult = r.k_fee_mult if r.k_fee_mult else 0.0
        row = dict(us_event=r.us_event, k_event=r.k_event, us_slug=r.us_slug, k_ticker=r.k_ticker, cat=r.us_cat,
                   dt=abs(ub["t"] - kb["t"]), k_bid=kyb[0][0] if kyb else np.nan, k_ask=kya[0][0] if kya else np.nan,
                   u_bid=uyb[0][0] if uyb else np.nan, u_ask=uya[0][0] if uya else np.nan,
                   k_ask_sz=kya[0][1] if kya else 0, u_ask_sz=uya[0][1] if uya else 0,
                   k_bid_sz=kyb[0][1] if kyb else 0, u_bid_sz=uyb[0][1] if uyb else 0,
                   k_vol=float(r.k_vol or 0), k_vol24=float(r.k_vol24 or 0), u_notional=unot, u_oi=uoi, k_mult=mult)
        for reb in (True, False):
            tag = "reb" if reb else "full"
            fk, fu = (lambda p: kfee(p, mult)), (lambda p, reb=reb: ufee(p, reb))
            n1, p1, m1 = walk_pair(kya, uno, fk, fu)      # Kalshi YES + US NO
            n2, p2, m2 = walk_pair(uya, kno, fu, fk)      # US YES + Kalshi NO
            row.update({f"m_kyes_{tag}": m1, f"n_kyes_{tag}": n1, f"p_kyes_{tag}": p1,
                        f"m_uyes_{tag}": m2, f"n_uyes_{tag}": n2, f"p_uyes_{tag}": p2})
        rows.append(row)
    S = pd.DataFrame(rows)
    S.to_parquet(O / "snapshot.parquet")
    two = S.k_bid.notna() & S.k_ask.notna() & S.u_bid.notna() & S.u_ask.notna()
    S["gap"] = ((S.u_bid + S.u_ask) / 2 - (S.k_bid + S.k_ask) / 2)
    out = [f"== Snapshot {f.name}: {len(S)} linked markets with both books read "
           f"(read gap median {S.dt.median():.1f}s, p90 {S.dt.quantile(.9):.1f}s)",
           f"two-sided on both venues: {two.sum()} markets on {S[two].us_event.nunique()} US events"]
    g = S[two]
    out.append("by category (two-sided): markets, events, median spread K / US (c), median |mid gap| (c), "
               "share |gap| >= 4c, K volume (contracts, all time), US notional ($, all time)")
    for c, x in g.groupby("cat"):
        out.append(f"  {c:12s} {len(x):5d} {x.us_event.nunique():4d}  {100*(x.k_ask-x.k_bid).median():5.1f} / "
                   f"{100*(x.u_ask-x.u_bid).median():5.1f}  {100*x.gap.abs().median():5.2f}  "
                   f"{(x.gap.abs() >= .04).mean():6.1%}  {x.k_vol.sum():14,.0f}  {x.u_notional.sum():14,.0f}")
    for tag in ("reb", "full"):
        m = np.fmax(S[f"m_kyes_{tag}"].fillna(-9), S[f"m_uyes_{tag}"].fillna(-9))
        pos = S[(S[f"p_kyes_{tag}"] > 0) | (S[f"p_uyes_{tag}"] > 0)]
        out.append(f"-- {tag} US fee: best pair margin per market: max {100*m.max():.2f}c, "
                   f"markets with a pair < $1 after fees: {len(pos)} on {pos.us_event.nunique()} events, "
                   f"contracts {(pos[f'n_kyes_{tag}'] + pos[f'n_uyes_{tag}']).sum():,.0f}, "
                   f"profit ${(pos[f'p_kyes_{tag}'] + pos[f'p_uyes_{tag}']).sum():,.2f}")
        top = S.assign(m=m).sort_values("m", ascending=False).head(15)
        for t in top.itertuples():
            out.append(f"    {t.m*100:6.2f}c  {t.us_slug[:48]:48s} {t.k_ticker[:34]:34s} K {t.k_bid:.3f}/{t.k_ask:.3f} "
                       f"US {t.u_bid:.3f}/{t.u_ask:.3f}  n {t[S.columns.get_loc(f'n_kyes_{tag}')+1] + t[S.columns.get_loc(f'n_uyes_{tag}')+1]:,.0f}")
    txt = "\n".join(out)
    print(txt)
    (O / "snapshot.txt").write_text(txt)


def _load_pair(f: Path):
    d = json.loads(f.read_text())
    u = pd.DataFrame(d.get("us") or [])
    if len(u):
        u = pd.DataFrame({"t": u.timestamp.astype(int) + 60, "us": u.longPrice.astype(float)})  # known at label + 60s
        u = u.drop_duplicates("t", keep="last").set_index("t").us
    kr = []
    for c in d.get("k") or []:
        g = lambda o, key: (o or {}).get(key + "_dollars", (o or {}).get(key))
        b, a = g(c.get("yes_bid"), "close"), g(c.get("yes_ask"), "close")
        kr.append((int(c["end_period_ts"]), float(b) if b is not None else np.nan, float(a) if a is not None else np.nan))
    k = pd.DataFrame(kr, columns=["t", "kb", "ka"]).drop_duplicates("t", keep="last").set_index("t")
    return u, k


def _grid(u, k, t0, t1):
    """Minute grid T in [t0, t1]: US price (row labelled T - 60), Kalshi bid / ask (candle ending at T), each
    carried forward at most 60 minutes."""
    T = np.arange(int(t0) // 60 * 60 + 60, int(t1) // 60 * 60 + 1, 60)
    G = pd.DataFrame(index=T)
    if len(u):
        G["us"] = u.reindex(u.index.union(T)).sort_index().ffill(limit=60).reindex(T)
    else:
        G["us"] = np.nan
    if len(k):
        kk = k.reindex(k.index.union(T)).sort_index().ffill(limit=60).reindex(T)
        G["kb"], G["ka"] = kk.kb, kk.ka
    else:
        G["kb"] = G["ka"] = np.nan
    G.loc[~((G.us >= 0.02) & (G.us <= 0.98)), "us"] = np.nan
    okk = (G.kb >= 0.01) & (G.ka - G.kb <= 0.06) & (G.ka > G.kb)
    G["km"] = np.where(okk, (G.kb + G.ka) / 2, np.nan)
    G.loc[~okk, ["kb", "ka"]] = np.nan
    return G


def _cl_ratio(pnl, cost, grp):
    """Pooled ROI = sum pnl / sum cost with an error clustered by grp."""
    d = pd.DataFrame({"p": pnl, "c": cost, "g": grp}).groupby("g").sum()
    n = len(d)
    if n < 2 or d.c.sum() <= 0:
        return np.nan, np.nan, n
    R = d.p.sum() / d.c.sum()
    se = np.sqrt(n / (n - 1) * ((d.p - R * d.c) ** 2).sum()) / d.c.sum()
    return R, se, n


def _cl_mean(x, grp):
    d = pd.DataFrame({"x": x, "g": grp}).dropna()
    if len(d) < 2:
        return np.nan, np.nan
    s = d.groupby("g").x.agg(["sum", "size"])
    m = s["sum"].sum() / s["size"].sum()
    n = len(s)
    se = np.sqrt(n / (n - 1) * ((s["sum"] - m * s["size"]) ** 2).sum()) / s["size"].sum() if n > 1 else np.nan
    return m, se


def history_test(O: Path) -> None:
    L = pd.read_parquet(O / "hist_links.parquet")
    H = O / "hist"
    trades, moves, brier, cover = [], [], [], []
    for r in L.itertuples():
        f = H / f"{r.pair}.json"
        if not f.exists():
            continue
        u, k = _load_pair(f)
        y = 1.0 if r.k_result == "yes" else 0.0
        stop = r.t1 - 3600                      # more than 60 min before the earliest close
        G = _grid(u, k, r.t0, r.t1)
        G["g"] = G.us - G.km
        both = G.us.notna() & G.km.notna() & (G.index <= stop)
        cover.append((r.pair, r.cat, int(both.sum()), float((G.g[both].abs() >= .04).mean()) if both.any() else np.nan))
        # accuracy: one point an hour
        hr = G[both & (G.index % 3600 == 0)]
        for t, x in hr.iterrows():
            brier.append((r.k_event, r.cat, (x.us - y) ** 2, (x.km - y) ** 2))
        last = -1e18
        for t in G.index[both & (G.g.abs() >= .04)]:
            g = G.at[t, "g"]
            sgn = np.sign(g)
            mv = {"k_event": r.k_event, "cat": r.cat, "gap": abs(g)}
            for h in (1, 5, 15, 60):
                th = t + 60 * h
                if th in G.index:
                    mv[f"us{h}"] = -sgn * (G.at[th, "us"] - G.at[t, "us"])
                    mv[f"k{h}"] = sgn * (G.at[th, "km"] - G.at[t, "km"])
            moves.append(mv)
            if t - last < 1800:
                continue
            if g > 0:   # Kalshi cheaper: Kalshi YES at the ask of the candle ending T + 60
                if t + 60 not in G.index or np.isnan(G.at[t + 60, "ka"]):
                    continue
                pa = G.at[t + 60, "ka"]
                fee = kfee(pa, r.k_fee_mult or 1.0)
                if pa + fee > G.at[t, "us"] - 0.02:
                    continue
                venue = "kalshi"
            else:       # US cheaper: US YES at the row labelled T (known T + 60)
                if len(u) == 0 or (t + 60) not in u.index:
                    continue
                pa = float(u.loc[t + 60])
                fee = ufee(pa, False)
                if not 0.02 <= pa <= 0.98 or pa + fee > G.at[t, "km"] - 0.02:
                    continue
                venue = "us"
            last = t
            trades.append(dict(k_event=r.k_event, cat=r.cat, t=t, close=r.t1, venue=venue, gap=g, price=pa, fee=fee,
                               cost=pa + fee, pnl=y - pa - fee))
    T = pd.DataFrame(trades)
    M = pd.DataFrame(moves)
    B = pd.DataFrame(brier, columns=["k_event", "cat", "b_us", "b_k"])
    C = pd.DataFrame(cover, columns=["pair", "cat", "minutes", "gap4"])
    T.to_parquet(O / "hist_trades.parquet")
    out = [f"== History test (rule hash in rule_hash.txt), {len(L)} settled linked pairs, "
           f"{(C.minutes > 0).sum()} with overlapping usable minutes ({C.minutes.sum():,} minutes)"]
    out.append("pairs / minutes / share of minutes with |gap| >= 4c, by category:")
    for c, x in C.groupby("cat"):
        out.append(f"  {c:12s} {(x.minutes > 0).sum():5d} {x.minutes.sum():9,d} {np.nanmean(x.gap4):6.1%}")
    if len(M):
        out.append(f"-- Who moves after a 4c+ gap ({len(M)} signal minutes, {M.k_event.nunique()} events; cents toward "
                   f"closing, clustered by event):")
        for h in (1, 5, 15, 60):
            a, sa = _cl_mean(100 * M[f"us{h}"], M.k_event)
            b, sb = _cl_mean(100 * M[f"k{h}"], M.k_event)
            out.append(f"  {h:3d} min: US {a:+.2f} +/- {sa:.2f}   Kalshi {b:+.2f} +/- {sb:.2f}   US share "
                       f"{a / (a + b) if (a + b) else np.nan:.0%}")
        for c, x in M.groupby("cat"):
            a, _ = _cl_mean(100 * x["us15"], x.k_event)
            b, _ = _cl_mean(100 * x["k15"], x.k_event)
            out.append(f"     {c:12s} 15 min: US {a:+.2f}  Kalshi {b:+.2f}  (n {len(x)}, events {x.k_event.nunique()}, "
                       f"mean gap {100 * x.gap.mean():.1f}c)")
    if len(B):
        d, sd = _cl_mean(B.b_us - B.b_k, B.k_event)
        out.append(f"-- Brier (hourly, > 60 min before close): US {B.b_us.mean():.4f}  Kalshi {B.b_k.mean():.4f}  "
                   f"US - Kalshi {d:+.4f} +/- {sd:.4f} ({len(B)} points, {B.k_event.nunique()} events)")
        for c, x in B.groupby("cat"):
            d, sd = _cl_mean(x.b_us - x.b_k, x.k_event)
            out.append(f"     {c:12s} US {x.b_us.mean():.4f} K {x.b_k.mean():.4f}  diff {d:+.4f} +/- {sd:.4f}  "
                       f"({len(x)} pts, {x.k_event.nunique()} ev)")
    verdict = "NOT SUPPORTED"
    if len(T):
        ev_close = T.groupby("k_event").close.min().sort_values()
        cut = ev_close.iloc[int(0.6 * len(ev_close))] if len(ev_close) > 1 else ev_close.iloc[0]
        T["test"] = T.k_event.map(ev_close) >= cut
        te = T[T.test]
        tc = te.groupby("k_event").close.min().sort_values()
        mid = tc.iloc[len(tc) // 2] if len(tc) else 0
        te_a, te_b = te[te.k_event.map(tc) < mid], te[te.k_event.map(tc) >= mid]
        out.append(f"-- Trades: {len(T)} on {T.k_event.nunique()} events (one a market per 30 min)")
        for name, x in [("all", T), ("train", T[~T.test]), ("test", te), ("test half 1", te_a), ("test half 2", te_b)]:
            R, se, n = _cl_ratio(x.pnl, x.cost, x.k_event)
            out.append(f"  {name:12s} {len(x):6d} trades {n:5d} events  ROI {100 * R:+.2f}% +/- {100 * se:.2f}  "
                       f"t {R / se if se else np.nan:+.2f}  cost ${x.cost.sum():,.0f}")
        for (c, v), x in T.groupby(["cat", "venue"]):
            R, se, n = _cl_ratio(x.pnl, x.cost, x.k_event)
            out.append(f"     {c:12s} buy {v:6s} {len(x):6d} trades {n:5d} ev  ROI {100 * R:+.2f}% +/- {100 * se:.2f}")
        R, se, n = _cl_ratio(te.pnl, te.cost, te.k_event)
        ra = _cl_ratio(te_a.pnl, te_a.cost, te_a.k_event)[0]
        rb = _cl_ratio(te_b.pnl, te_b.cost, te_b.k_event)[0]
        if R > 0 and se and R / se >= 3 and ra > 0 and rb > 0 and n >= 30:
            verdict = "PASS"
    out.append(f"VERDICT (fixed rule): {verdict}")
    txt = "\n".join(out)
    print(txt)
    (O / "history.txt").write_text(txt)


if __name__ == "__main__":
    O = Path(sys.argv[1])
    {"link": link, "histlinks": histlinks, "snapshot": snapshot, "history": history_test}[sys.argv[2]](O)
