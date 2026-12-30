"""One row per market per snapshot: quote, result, minute, and the score read from prices.

    arch -x86_64 .venv/bin/python research/soccer_deep/build.py OUT explore|test       # OUT/snap_<part>.parquet

Snapshots: 24 h, 6 h, 1 h and 5 min before kick-off, then every 5 minutes of real time (half time = about 47-62) until the winner market closes. A quote is the last candle close, carried
forward (Kalshi leaves out unchanged minutes); a market not yet quoted has no row. Buying waits one minute: `ask1` / `bid1` are the quotes a minute after the snapshot.
Score: read from prices alone, see score(). `ok` marks matches whose reading ends at the true winner and total."""
import re
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch import table, tm  # noqa: E402

PART = dict(explore=(tm("2026-11-21T00:00Z"), tm("2026-12-11T00:00Z")), test=(tm("2026-12-11T00:00Z"), tm("2026-12-29T00:00Z")))
PRE = {-1440: "h", -360: "h", -60: "m", -5: "m"}


def grid(c, tickers, t):
    """last close at or before each time t, per ticker: arrays bid, ask [ticker, time]."""
    b, a = np.full((len(tickers), len(t)), np.nan), np.full((len(tickers), len(t)), np.nan)
    for i, (_, g) in enumerate((k, c.get(k)) for k in tickers):
        if g is None:
            continue
        j = np.searchsorted(g[:, 0], t, side="right") - 1
        ok = j >= 0
        b[i, ok], a[i, ok] = g[j[ok], 1], g[j[ok], 2]
    return b, a


def filled(bid, ask):
    """mid, or the last one seen while the book is empty or wide; 0 before the first."""
    return pd.Series(np.where(ask - bid <= .15 + 1e-6, (ask + bid) / 2, np.nan)).ffill().fillna(0).to_numpy()


def score(bid, ask, win_mid, n):
    """Totals ladder quotes [k, minute] and each team's winner price plus its winning-margin ladder [2, minute] -> goals, lead (first team minus second), using only what was visible by each minute.
    Expected total = the ladder's prices added up (last price seen while a book is empty or wide). A rise of 0.5+ within 3 minutes is a goal, a fall of 0.5+ a goal taken back."""
    v = np.where(ask - bid <= .15 + 1e-6, (ask + bid) / 2, np.nan)
    v = pd.DataFrame(v.T).ffill().fillna(0).to_numpy().T
    e, w = v.sum(0) if len(v) else np.zeros(n), win_mid[0] - win_mid[1]
    goals, lead, g, d, free = np.zeros(n, int), np.zeros(n, int), 0, 0, 0
    teams = []
    for m in range(1, n):
        lo = max(m - 3, free)
        if m > free and e[m] - e[lo:m].min() >= .5:
            i = lo + int(np.argmin(e[lo:m]))
            who = 1 if w[m] - w[i] >= 0 else -1
            g, d, free = g + 1, d + who, m + 1
            teams.append(who)
        elif m > free and teams and e[m] - e[lo:m].max() <= -.5:
            g, d, free = g - 1, d - teams.pop(), m + 1
        goals[m], lead[m] = g, d
    return goals, lead


def one(a):
    f, g = a
    c = pd.read_parquet(f)
    f0 = f.parent.parent / "c0" / f.name
    c = (pd.concat([c, pd.read_parquet(f0)]) if f0.exists() else c).sort_values(["ticker", "t"])
    c = {k: x[["t", "bid", "ask"]].to_numpy(float) for k, x in c.groupby("ticker")}
    ko, end = g["ko"].iloc[0], g["end"].iloc[0]
    g = g.sort_values("ticker").reset_index(drop=True)
    last = int((end - ko) // 60)
    M = np.arange(0, last + 1)
    b, x = grid(c, g["ticker"], ko + 60 * M)
    ov = g[(g["kind"] == "TOTAL")].sort_values("strike")
    ov = ov[ov["strike"].notna()]
    win = g[(g["kind"] == "GAME") & ~g["ticker"].str.endswith("-TIE")].index
    side = [g["ticker"][i].rsplit("-", 1)[1] for i in win]
    edge = [np.vstack([((b + x) / 2)[win[k]], *(filled(b[i], x[i]) for i in g[(g["kind"] == "SPREAD") & g["ticker"].str.contains(rf"-{re.escape(side[k])}\d+$")].index)]).sum(0) for k in (0, 1)]
    goals, lead = score(b[ov.index], x[ov.index], np.array(edge), len(M))
    snaps = [(m, ko + 60 * m) for m in PRE] + [(m, ko + 60 * m) for m in range(5, last - 1, 5)]
    t = np.array([s for _, s in snaps], float)
    b0, a0 = grid(c, g["ticker"], t)
    b1, a1 = grid(c, g["ticker"], t + 60)
    i, j = np.nonzero(np.isfinite(b0) & np.isfinite(a0))
    mm = np.array([m for m, _ in snaps])[j]
    s = np.where(mm > 0, mm, 0)
    r = pd.DataFrame(dict(ix=i, minute=mm, bid=b0[i, j], ask=a0[i, j], bid1=b1[i, j], ask1=a1[i, j], goals=goals[s], lead=lead[s]))
    r = g[["match", "league", "series", "kind", "fee", "ticker", "label", "strike", "result", "volume", "ko"]].iloc[r["ix"]].reset_index(drop=True).join(r.drop(columns="ix"))
    w = g.loc[win, "result"].tolist()
    return r.assign(first=r["ticker"].map({g.loc[win[0], "ticker"]: 1.0, g.loc[win[1], "ticker"]: 0.0}), final=np.sign((w[0] == "yes") * 1 - (w[1] == "yes") * 1), final_lead=lead[-1], final_goals=goals[-1], total=(ov['result'] == 'yes').sum(), length=last)


def main(o, part):
    t0, d = time.time(), table(o)
    a, z = PART[part]
    d = d[(d["ko"] >= a) & (d["ko"] < z)]
    jobs = [(o / "c" / f"{m}.parquet", g) for m, g in d.groupby("match") if (o / "c" / f"{m}.parquet").exists()]
    with ProcessPoolExecutor(8) as ex:
        r = pd.concat(ex.map(one, jobs, chunksize=4), ignore_index=True)
    r["ok"] = (np.sign(r["final_lead"]) == r["final"]) & (r["final_goals"] == r["total"])
    r.to_parquet(o / f"snap_{part}.parquet")
    q = r.drop_duplicates("match")
    print(f"{len(jobs)} matches, {len(r):,} rows, score reading gives the right winner in {(np.sign(q.final_lead) == q.final).mean():.1%}, the right total too in {q.ok.mean():.1%}; {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
