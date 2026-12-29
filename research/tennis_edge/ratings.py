"""Ground truth that isn't a price: Elo ratings from every tennis match Kalshi has settled (results.py), against pre-match prices. DEV + NOV only here.

    arch -x86_64 .venv/bin/python research/tennis_edge/ratings.py OUT
"""
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from look import at, kalshi  # noqa: E402

L = lambda p: np.log(np.clip(p, .01, .99) / (1 - np.clip(p, .01, .99)))
sig = lambda x: 1 / (1 + np.exp(-x))


def matches(o):
    d = pd.read_parquet(o / "results.parquet")
    d["t"] = (pd.to_datetime(d.close, utc=True, format="ISO8601") - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    d["player"] = d.player.str.strip().str.lower()
    d = d.sort_values("ticker")
    g = d.groupby("event")
    m = pd.DataFrame(dict(n=g.size(), a=g.ticker.first(), pa=g.player.first(), pb=g.player.last(), ra=g.result.first(), rb=g.result.last(), t=g.t.max(), series=g.series.first(), vol=g.volume.sum())).reset_index()
    m = m[(m.n == 2) & (m.pa != m.pb)].sort_values("t").reset_index(drop=True)
    m["y"] = np.where(m.ra == "yes", 1.0, np.where(m.rb == "yes", 0.0, np.nan))
    return m


def elo(m, k0, dec, off=5.0):
    """Rating known before each match (k falls with experience). Results count only once the match closed."""
    R, N, last, out = {}, {}, {}, np.empty((len(m), 6))
    for i, r in enumerate(m.itertuples()):
        a, b = R.get(r.pa, 1500.0), R.get(r.pb, 1500.0)
        na, nb = N.get(r.pa, 0), N.get(r.pb, 0)
        p = 1 / (1 + 10 ** ((b - a) / 400))
        out[i] = p, min(na, nb), na, nb, r.t - last.get(r.pa, np.nan), r.t - last.get(r.pb, np.nan)
        if r.y == r.y:
            R[r.pa], R[r.pb] = a + k0 / (na + off) ** dec * (r.y - p), b - k0 / (nb + off) ** dec * (r.y - p)
            N[r.pa], N[r.pb] = na + 1, nb + 1
        last[r.pa] = last[r.pb] = r.t
    return out


def logit(y, X):
    X = np.column_stack([np.ones(len(y))] + X)
    b = np.zeros(X.shape[1])
    for _ in range(30):
        p = sig(X @ b)
        H = X.T @ (X * (p * (1 - p))[:, None])
        b += np.linalg.solve(H, X.T @ (y - p))
    return b, np.sqrt(np.diag(np.linalg.inv(H)))


def prices(o, part):
    """Last Kalshi quote at least 10 min before the listed start, player of the first ticker."""
    out = []
    for f in sorted((o / part).glob("*.pkl")):
        d = pickle.loads(f.read_bytes())
        k = kalshi(d)
        for lead in (600, 3 * 3600):
            i = np.searchsorted(k["ts"], d["start"] - lead) - 1
            if i >= 0:
                out.append((d["slug"], d["names"][0].strip().lower(), d["names"][1].strip().lower(), d["start"], lead, k["bid"][i], k["ask"][i]))
    return pd.DataFrame(out, columns=["slug", "p0", "p1", "start", "lead", "bid", "ask"])


if __name__ == "__main__":
    o = Path(sys.argv[1])
    m = matches(o)
    print(f"{len(m):,} matches, {m.y.isna().mean():.1%} void; median {pd.concat([m.pa, m.pb]).value_counts().median():.0f} matches a player")
    nov1 = pd.Timestamp("2026-11-01", tz="UTC").timestamp()
    use = ((m.t < nov1) & (m.t > nov1 - 120 * 86400) & m.y.notna()).to_numpy()

    def loss(k, dc):
        e = elo(m[m.t < nov1], k, dc)
        z = use[:len(e)] & (e[:, 1] >= 5)
        return -np.log(np.where(m.y.to_numpy()[:len(e)] == 1, e[:, 0], 1 - e[:, 0]))[z].mean(), k, dc

    best = min(loss(k, dc) for k in (100, 200, 300, 450) for dc in (.25, .4, .55))
    print("ratings tuned on Jul-Oct results: log loss %.4f (coin flip 0.6931), k0 %d, decay %.2f" % best)
    e = elo(m, best[1], best[2])
    m[["elo", "nmin", "na", "nb", "resta", "restb"]] = e
    m.to_parquet(o / "ratings.parquet")
    ev = m.assign(day=pd.to_datetime(m.t, unit="s").dt.date)
    dev = prices(o, "dev")
    dev = dev[dev.lead == 600]
    n = pd.read_parquet(o / "nov.parquet")
    n = n[(n.in_play == 0) & (n.ts < n.start_ts - 600)].sort_values("ts").groupby("ticker").last().reset_index()
    P = []
    mt = {k: g for k, g in m.groupby(["pa", "pb"])}
    for r in dev.itertuples():
        for x, y, s in ((r.p0, r.p1, 1), (r.p1, r.p0, 0)):
            g = mt.get((x, y))
            if g is not None:
                g = g[(g.t > r.start - 3600) & (g.t < r.start + 3 * 86400)]
                if len(g):
                    q = g.iloc[0]
                    P.append(dict(s="DEV", y=q.y, elo=q.elo, nmin=q.nmin, na=q.na, nb=q.nb, resta=q.resta, restb=q.restb, bid=r.bid if s else 1 - r.ask, ask=r.ask if s else 1 - r.bid, series=q.series, ev=q.event, t=q.t))
                    break
    byt = m.set_index("a")
    alt = pd.read_parquet(o / "results.parquet").groupby("event").ticker.agg(["min", "max"])
    other = dict(zip(alt["max"], alt["min"]))
    for r in n.itertuples():
        a, s = (r.ticker, 1) if r.ticker in byt.index else (other.get(r.ticker), 0)
        if a in byt.index:
            q = byt.loc[a]
            P.append(dict(s="NOV", y=q.y, elo=q.elo, nmin=q.nmin, na=q.na, nb=q.nb, resta=q.resta, restb=q.restb, bid=r.b if s else 1 - r.a, ask=r.a if s else 1 - r.b, series=q.series, ev=q.event, t=q.t))
    d = pd.DataFrame(P).dropna(subset=["y", "bid", "ask"])
    d = d[(d.ask > d.bid) & (d.ask - d.bid <= .08)]
    d["mid"] = (d.bid + d.ask) / 2
    d.to_parquet(o / "ratings_prices.parquet")
    for nm, x in list(d.groupby("s")) + [("both", d)]:
        x = x[x.nmin >= 5]
        br = lambda p: ((p - x.y) ** 2).mean()
        b, se = logit(x.y.to_numpy(), [L(x.mid), L(x.elo)])
        db = (x.elo - x.y) ** 2 - (x.mid - x.y) ** 2
        print(f"{nm:5}{len(x):5} matches: Brier market {br(x.mid):.4f}, ratings {br(x.elo):.4f} (worse by {db.mean():+.4f} +/- {db.std() / len(x) ** .5:.4f}); result on both: market {b[1]:.2f} (t {b[1] / se[1]:.1f}), ratings {b[2]:+.2f} (t {b[2] / se[2]:+.1f})")
        rest = np.clip(np.log((x.resta.fillna(9e6) + 3600) / (x.restb.fillna(9e6) + 3600)), -4, 4)
        b, se = logit(x.y.to_numpy(), [L(x.mid), L(x.elo), rest, np.log((x.na + 1) / (x.nb + 1))])
        print(f"      + rest advantage {b[3]:+.3f} (t {b[3] / se[3]:+.1f}), more matches played {b[4]:+.3f} (t {b[4] / se[4]:+.1f})")
        for th in (.03, .06, .10, .15):
            r = []
            for sgn, pr, px, win in ((1, x.elo, x.ask, x.y), (-1, 1 - x.elo, 1 - x.bid, 1 - x.y)):
                z = pr - px >= th
                r += list(zip(px[z], win[z]))
            if len(r) > 20:
                px, w = np.array(r).T
                g = 100 * (w - px - .07 * px * (1 - px))
                print(f"      buy where ratings say {100 * th:.0f}c+ cheap: {len(px):4} bets, {g.mean():+.2f}c +/- {g.std() / len(g) ** .5:.2f} each")
