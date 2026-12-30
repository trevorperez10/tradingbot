"""Idea 7 (from the exploration): rest orders inside the wide in-play spreads of side markets, priced from the same match's winner and totals markets. Simulated fills.

    arch -x86_64 .venv/bin/python research/soccer_deep/side_quotes.py fetch OUT explore|test N     # all in-play trades of N random matches (side markets and the winner)
    arch -x86_64 .venv/bin/python research/soccer_deep/side_quotes.py explore OUT explore

Once a minute the goals model (model.py) is fitted to the winner and totals quotes. In each side market we then offer YES and bid YES `e` away from its fair price, but only at a price better
than everyone else's by a cent or more, so we are first in line; 10 contracts a side. For the next minute any trade at our price or worse for the taker fills us, up to its size.
We pull everything `react` seconds after a winner-market trade 3c+ from where that market traded when we quoted (a goal), and never quote when no winner trade was seen in the last minute."""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[1] / "soccer")]
import build as B  # noqa: E402
import kalshi_fetch as F  # noqa: E402
import model as M  # noqa: E402

SIDE = ["SCORE", "TEAMTOTAL", "SPREAD", "BTTS"]


def fetch(o, part, n):
    d = B.table(o)
    a, z = B.PART[part]
    d = d[(d["ko"] >= a) & (d["ko"] < z) & d["result"].isin(["yes", "no"])]
    have = d[d["kind"] == "SCORE"]["match"].unique()
    m = np.random.default_rng(1).permutation(np.sort(have))[:n]
    d = d[d["match"].isin(m) & (d["kind"].isin(SIDE) & (d["volume"] >= 300) | (d["kind"] == "GAME"))]
    f, t0, bad = o / "side_tape", time.time(), []
    f.mkdir(exist_ok=True)
    print(len(m), "matches", len(d), "markets", flush=True)

    def one(r):
        p = f / f"{r.ticker}.json"
        try:
            if not p.exists():
                p.write_text(json.dumps(F.tape(r.ticker, r.ko, r.end)))
        except Exception as e:  # noqa: BLE001
            bad.append((r.ticker, str(e)))

    with ThreadPoolExecutor(6) as ex:
        for i, _ in enumerate(ex.map(one, sorted(d.itertuples(), key=lambda r: list(m).index(r.match))), 1):
            if i % 250 == 0:
                print(i, "failed", len(bad), f"{time.time() - t0:.0f}s", flush=True)
    print("DONE failed", len(bad), flush=True)


def tape(p):
    x = json.loads(p.read_text()) if p.exists() else []
    if not x:
        return np.empty((0, 4))
    t = pd.DataFrame(x, columns=["time", "p", "q", "buy"])
    t["ts"] = (pd.to_datetime(t["time"], format="ISO8601", utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    return t.sort_values("ts", kind="stable")[["ts", "p", "q", "buy"]].to_numpy(float)


def one(a):
    """Every possible fill of one match, for all margins and reaction times at once."""
    o, g, margins, reacts = a
    f = o / "c" / f"{g['match'].iloc[0]}.parquet"
    if not f.exists():
        return pd.DataFrame()
    c = pd.read_parquet(f).sort_values(["ticker", "t"])
    c = {k: x[["t", "bid", "ask"]].to_numpy(float) for k, x in c.groupby("ticker")}
    g = g.sort_values("ticker").reset_index(drop=True)
    ko, end = g["ko"].iloc[0], g["end"].iloc[0]
    mins = np.arange(1, int((end - ko) // 60))
    b, k = B.grid(c, g["ticker"], ko + 60 * np.arange(0, mins[-1] + 7))
    tot = g[(g["kind"] == "TOTAL") & g["strike"].notna()].sort_values("strike").index
    win = g[(g["kind"] == "GAME") & ~g["ticker"].str.endswith("-TIE")].index
    side = [g["ticker"][i].rsplit("-", 1)[1] for i in win]
    edge = [np.vstack([((b + k) / 2)[win[j]], *(B.filled(b[i], k[i]) for i in g[(g["kind"] == "SPREAD") & g["ticker"].str.contains(rf"-{B.re.escape(side[j])}\d+$")].index)]).sum(0) for j in (0, 1)]
    goals, lead = B.score(b[tot], k[tot], np.array(edge), b.shape[1])
    rows = [dict(match=g["match"][i], minute=m, kind=g["kind"][i], ticker=g["ticker"][i], strike=g["strike"][i], first={win[0]: 1.0, win[1]: 0.0}.get(i), bid=b[i, m], ask=k[i, m], goals=goals[m], lead=lead[m])
            for m in range(1, b.shape[1]) for i in g[g["kind"].isin([*SIDE, "GAME", "TOTAL"])].index if np.isfinite(b[i, m])]
    d = pd.DataFrame(rows)
    d = M.fair(d, M.terms(d))
    d = d[(d["fit"] <= .025) & d["kind"].isin(SIDE)]
    later = d.set_index(["ticker", "minute"])["fair"]
    W = [tape(o / "side_tape" / f"{t}.json") for t in g.loc[g["kind"] == "GAME", "ticker"]]
    T = {t: tape(o / "side_tape" / f"{t}.json") for t in d["ticker"].unique()}
    alarm, seen = {}, {}
    for m in mins:                                                   # first winner trade 3c+ away from that market's last price at quoting time
        s, first = ko + 60 * m, np.inf
        ok = False
        for w in W:
            i = np.searchsorted(w[:, 0], s, side="right")
            if i and s - w[i - 1, 0] <= 60:
                ok = True
            if i:
                j = np.searchsorted(w[:, 0], s + 60, side="right")
                h = np.flatnonzero(np.abs(w[i:j, 1] - w[i - 1, 1]) >= .03 - 1e-9)
                first = min(first, w[i + h[0], 0]) if len(h) else first
        alarm[m], seen[m] = first, ok
    pay, out = g.set_index("ticker")["result"].eq("yes").astype(float), []
    for r in d.itertuples():
        if not seen.get(r.minute) or r.fair != r.fair:
            continue
        t, s = T[r.ticker], ko + 60 * r.minute
        x = t[np.searchsorted(t[:, 0], s + 1):np.searchsorted(t[:, 0], s + 61)]
        if not len(x):
            continue
        for e in margins:
            offer, bid = np.ceil((r.fair + e) * 100 - 1e-6) / 100, np.floor((r.fair - e) * 100 + 1e-6) / 100
            offer, bid = min(offer, .99), max(bid, .01)
            for sell, px, better in ((1, offer, offer <= r.ask - .01 + 1e-6 and offer > r.bid + 1e-6), (0, bid, bid >= r.bid + .01 - 1e-6 and bid < r.ask - 1e-6)):
                if not better:
                    continue
                h = x[(x[:, 3] == sell) & ((x[:, 1] >= px - 1e-9) if sell else (x[:, 1] <= px + 1e-9))]
                for u in reacts:
                    y = h[h[:, 0] < alarm[r.minute] + u]
                    if len(y):
                        q, l5 = min(10.0, y[:, 2].sum()), later.get((r.ticker, r.minute + 5), np.nan)
                        l5 = pay[r.ticker] if r.minute + 5 > mins[-1] else l5
                        out.append((r.match, ko, r.kind, r.ticker, r.minute, e, u, sell, px, q, r.fair, l5, pay[r.ticker], r.ask - r.bid, y[0, 0] >= alarm[r.minute]))
    return pd.DataFrame(out, columns=["match", "ko", "kind", "ticker", "minute", "e", "react", "sell", "px", "q", "fair", "fair5", "pay", "spread", "after_alarm"])


def run(o, part, margins=(.01, .02, .03, .05), reacts=(-1e-6, .5, 2.0, 60.0)):
    d = B.table(o)
    a, z = B.PART[part]
    d = d[(d["ko"] >= a) & (d["ko"] < z) & d["result"].isin(["yes", "no"])]
    got = {p.stem.split("-", 1)[1].rsplit("-", 1)[0] for p in (o / "side_tape").glob("*.json")}
    J = [(o, g, margins, reacts) for m, g in d[d["match"].isin(got)].groupby("match")]
    with ProcessPoolExecutor(8) as ex:
        f = pd.concat(ex.map(one, J), ignore_index=True)
    s = np.where(f["sell"] == 1, -1, 1)
    f["pnl"], f["pnl5"] = s * (f["pay"] - f["px"]), s * (f["fair5"] - f["px"])
    return f, len(J)


def line(x):
    out = ""
    for c in ("pnl5", "pnl"):
        y = x[x[c].notna()]
        r = (y["q"] * y[c]).sum() / y["q"].sum()
        s = np.sqrt((((y["q"] * (y[c] - r)).groupby(y["match"]).sum()) ** 2).sum()) / y["q"].sum()
        out += f"{'5 min' if c == 'pnl5' else 'result'} {100 * r:+5.2f}c (t {r / s if s else 0:+4.1f})  "
    return out + f"{x['q'].sum() / x['match'].nunique():6.0f} contracts a match, {x['match'].nunique()} matches"


if __name__ == "__main__":
    o = Path(sys.argv[2])
    if sys.argv[1] == "fetch":
        fetch(o, sys.argv[3], int(sys.argv[4]))
    else:
        f, n = run(o, sys.argv[3])
        f.to_parquet(o / f"side_fills_{sys.argv[3]}.parquet")
        print(n, "matches")
        for (e, u), x in f.groupby(["e", "react"]):
            print(f"{100 * e:.0f}c from fair, pulled {'before the move' if u < 0 else f'{u:g}s after it' if u < 60 else 'never'}".ljust(40), line(x))
        for k, x in f[(f["react"] == .5)].groupby(["kind", "e", "sell"]):
            if x["match"].nunique() >= 15:
                print(f"  0.5s {k[0]:10}{100 * k[1]:.0f}c {'sell yes' if k[2] else 'buy yes ':9}", line(x))
