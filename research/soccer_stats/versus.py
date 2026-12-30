"""Corner forecasts next to Kalshi's corner quotes, one row per market. EXPLORE only here; TEST is opened by corner_study.py.

    arch -x86_64 .venv/bin/python research/soccer_stats/versus.py OUT          # tables for kick-offs Oct 9 - Nov 20"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import corners as C  # noqa: E402
import quotes as Q  # noqa: E402
from stats import by, logloss  # noqa: E402

FIT_END = "2026-10-09"
SAME = {"Hull City": "Hull", "Ipswich Town": "Ipswich", "Leeds United": "Leeds", "Manchester City": "Man City", "Manchester United": "Man United", "Nottingham Forest": "Nott'm Forest", "Atletico": "Ath Madrid",
        "Bilbao": "Ath Bilbao", "Celta Vigo": "Celta", "Deportivo De La Coruna": "La Coruna", "Espanyol": "Espanol", "Real Betis": "Betis", "Real Sociedad": "Sociedad"}
fee = lambda p: .07 * p * (1 - p)


def link(m, d):
    """markets + the forecast of their match (home, away, mean corners, the actual corners). Two teams of one match name it; the date must agree within a day."""
    t = m[m["kind"] == "TCORNERS"].assign(team=lambda x: x["label"].str.rsplit(":", n=1).str[0].replace(SAME))
    pair = t.groupby("match")["team"].agg(lambda x: frozenset(x))
    r = d[d["div"].isin(Q.LEAGUES.values())]
    key = {}
    for i, h, a, day in zip(r.index, r.HomeTeam, r.AwayTeam, r.day):
        key.setdefault(frozenset((h, a)), []).append((day, i))
    ko = m.groupby("match")["ko"].first()
    at = {}
    for k, p in pair.items():
        z = [i for day, i in key.get(p, []) if abs((day - pd.Timestamp(ko[k], unit="s").normalize()).days) <= 1]
        if len(z) == 1:
            at[k] = z[0]
    x = m[m["match"].isin(at)].copy()
    x["row"] = x["match"].map(at)
    x = x.merge(d[["HomeTeam", "AwayTeam", "HC", "AC", "mh", "ma"]], left_on="row", right_index=True)
    x["team"] = x["label"].str.rsplit(":", n=1).str[0].replace(SAME).where(x["kind"] == "TCORNERS")
    return x


def forecast(x, M):
    home = (x["team"] == x["HomeTeam"]).to_numpy()
    tot = (x["kind"] == "CORNERS").to_numpy()
    mean = np.where(tot, x.mh + x.ma, np.where(home, x.mh, x.ma))
    al = np.where(tot, M.alpha[2], np.where(home, M.alpha[0], M.alpha[1]))
    n = np.where(tot, x.HC + x.AC, np.where(home, x.HC, x.AC))
    return x.assign(mean=mean, n=n, p=[C.at_least(s, m, a) for s, m, a in zip(x.strike, mean, al)], y=(x["result"] == "yes") * 1.0)


def quoted(x, c, before=60):
    """Last quote `before` minutes ahead of kick-off, and how much traded in the day up to then."""
    c = c.merge(x[["ticker", "ko"]], on="ticker")
    c = c[c["t"] <= c["ko"] - 60 * before].sort_values("t")
    g = c.groupby("ticker")
    return x.merge(pd.DataFrame(dict(bid=g["bid"].last(), ask=g["ask"].last(), day_vol=g["vol"].sum())), left_on="ticker", right_index=True)


def usable(x, wide=.10):
    return x[(x.bid > 0) & (x.ask < 1) & (x.ask > x.bid) & (x.ask - x.bid <= wide + 1e-9)].assign(mid=lambda z: (z.bid + z.ask) / 2)


def bets(x, p, bar, rest=False, worse=0.0):
    """One contract a market on the side the forecast likes by `bar` after the fee. rest: price = the bid side and no fee (side markets charge makers nothing), as if always filled."""
    ay, an = (x.bid, 1 - x.ask) if rest else (x.ask + worse, 1 - x.bid + worse)
    f = (lambda q: 0 * q) if rest else fee
    gy, gn = p - ay - f(ay), 1 - p - an - f(an)
    yes = (gy >= gn).to_numpy()
    px = np.where(yes, ay, an)
    r = pd.DataFrame(dict(match=x["match"], kind=x["kind"], ko=x.ko, yes=yes, px=px, cost=px + f(px), won=np.where(yes, x.y, 1 - x.y), claim=np.maximum(gy, gn)))
    return r[(r.claim >= bar) & (r.px > 0) & (r.px < 1)]


def roi(b):
    if len(b) < 5:
        return f"{len(b)} bets"
    r = (b.won - b.cost).sum() / b.cost.sum()
    g = (b.won - b.cost - r * b.cost).groupby(b.match).sum()
    se = np.sqrt((g ** 2).sum() * len(g) / (len(g) - 1)) / b.cost.sum()
    return f"{len(b):4} bets {b.match.nunique():3} matches, ROI {r:+6.1%} +/- {se:.1%} (t {r / se:+.1f}), paid {b.cost.mean():.3f}, won {b.won.mean():.3f}, claimed {b.claim.mean():+.3f}"


def info(x):
    o = []
    for k, g in list(x.groupby("kind")) + [("both", x)]:
        a, e = by((g.mid - g.y) ** 2 - (g.p - g.y) ** 2, g.match)
        b, se = by(logloss(g.y, g.mid) - logloss(g.y, (g.p + g.mid) / 2), g.match)
        o.append(f"  {k:<9} {len(g)} markets {g.match.nunique()} matches: squared error price {((g.mid - g.y) ** 2).mean():.4f}, forecast {((g.p - g.y) ** 2).mean():.4f} (forecast better by {a:+.4f} +/- {e:.4f}); "
                 f"averaging the two saves log loss {b:+.4f} +/- {se:.4f} (t {b / se:+.1f}); |gap| {(g.p - g.mid).abs().mean():.3f}, mean gap {(g.p - g.mid).mean():+.3f}; happened {g.y.mean():.3f} price {g.mid.mean():.3f} forecast {g.p.mean():.3f}")
    return o


def model(out):
    d = C.table(out)
    M = C.Model(d[d.day < FIT_END])
    d[["mh", "ma"]] = M.mean(d)
    return d, M


if __name__ == "__main__":
    out = Path(sys.argv[1])
    d, M = model(out)
    m = Q.markets()
    m = m[m.ko < Q.SPLIT]
    x = forecast(link(m, d), M)
    print(f"{m.match.nunique()} matches, {x.match.nunique()} linked; Kalshi's result agrees with the corner count on {((x.n >= x.strike) == (x.y == 1)).mean():.1%} of {len(x)} markets")
    c = pd.read_parquet(out / "corner_quotes_explore.parquet")
    for before in (360, 60, 5):
        q = quoted(x, c, before)
        u = usable(q)
        print(f"\n{before} minutes before kick-off: {len(q)} quoted, {len(u)} usable; median spread {(q.ask - q.bid).median():.3f}, median traded that day {q.day_vol.median():.0f}")
        print("\n".join(info(u)))
        for bar in (0, .02, .04, .06, .10):
            b = bets(u, u.p, bar)
            print(f"  buy, {bar:.0%}+: {roi(b)}")
        b = bets(u, u.p, .04)
        for k, g in b.groupby(["kind", "yes"]):
            print("    4%+", k, roi(g))
        print("  rest at the best price, 4%+ (assumes every order fills):", roi(bets(u, u.p, .04, rest=True)))
    x.to_parquet(out / "corners_explore.parquet")
