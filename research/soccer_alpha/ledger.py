"""Everything the brief asks of a set of simulated trades, held to the result. Pure pandas.

A trade: match, ticker, league, kind, minute, ko (kick-off, epoch s), end (when the market paid, epoch s), side (+1 YES, -1 NO), cost (dollars a contract paid, fees excluded), qty, fees (dollars a contract), payout (0 or 1 a contract of OUR side), spr (cents)."""
import numpy as np
import pandas as pd


def cluster(z, v, by="match"):
    """(ratio of sums, standard error by cluster) of dollars earned over dollars put in; v = earned."""
    g = pd.DataFrame(dict(k=z[by].astype(str).to_numpy(), v=v.to_numpy(float), c=(z["qty"] * z["cost"]).to_numpy(float))).groupby("k")[["v", "c"]].sum()
    r = g["v"].sum() / g["c"].sum()
    return r, float(np.sqrt(((g["v"] - r * g["c"]) ** 2).sum()) / g["c"].sum())


def boot(z, v, n=2000, seed=0):
    g = pd.DataFrame(dict(k=z["match"].astype(str).to_numpy(), v=v.to_numpy(float), c=(z["qty"] * z["cost"]).to_numpy(float))).groupby("k")[["v", "c"]].sum().to_numpy()
    i = np.random.default_rng(seed).integers(0, len(g), (n, len(g)))
    s = g[i].sum(1)
    return np.quantile(s[:, 0] / s[:, 1], [.025, .975])


def capital(z):
    """(most dollars tied up at once, average dollars tied up between the first and the last trade, median hours held)"""
    t0, c = z["ko"] + 60 * z["minute"], z["qty"] * z["cost"]
    e = pd.concat([pd.Series(c.to_numpy(), t0.to_numpy()), pd.Series(-c.to_numpy(), z["end"].to_numpy())]).sort_index(kind="stable")
    k, dt = e.cumsum().to_numpy(), np.diff(e.index.to_numpy(float))
    return float(k.max()), float((k[:-1] * dt).sum() / max(dt.sum(), 1)), float(((z["end"] - t0) / 3600).median())


def drawdown(v):
    c = np.r_[0, np.cumsum(v)]
    return float((np.maximum.accumulate(c) - c).max())


def summary(z, days):
    """the whole list, as a dict"""
    gross, net = z["qty"] * (z["payout"] - z["cost"]), z["qty"] * (z["payout"] - z["cost"] - z["fees"])
    cost, r = (z["qty"] * z["cost"]).sum(), (z["payout"] - z["cost"] - z["fees"]) / z["cost"]
    g, se = cluster(z, net)
    lo, hi = boot(z, net)
    by = net.groupby(z["match"].astype(str)).sum()
    top, avg, held = capital(z)
    order = z.assign(net=net.to_numpy()).sort_values("end")["net"].to_numpy()
    wins, loss = net[net > 0].sum(), -net[net < 0].sum()
    lg, ls = cluster(z, net, "league")
    dg, ds = cluster(z.assign(day=(z["ko"] // 86400).astype(int)), net, "day")
    return dict(trades=len(z), matches=z["match"].nunique(), contracts=z["qty"].sum(), days=days, bought=cost, gross=gross.sum(), fees=(z["qty"] * z["fees"]).sum(), net=net.sum(), net_day=net.sum() / days,
                roi=g, se=se, t=g / se, ci=(lo, hi), t_league=lg / ls, t_day=dg / ds, mean_trade=r.mean(), median_trade=r.median(), median_match=by.median(), win_rate=(net > 0).mean(), win_match=(by > 0).mean(),
                expected_win=z["cost"].mean(), profit_factor=wins / loss if loss else np.inf, drawdown=drawdown(order), peak_capital=top, mean_capital=avg, return_on_capital=net.sum() / top, hours_held=held, spread=z["spr"].mean(),
                without_best5=by.sort_values()[:-5].sum())


def show(s):
    p = lambda x: f"{100 * x:+.1f}%"
    return "\n".join((
        f"  {s['trades']:,} trades on {s['matches']} matches, {s['contracts']:,.0f} contracts, ${s['bought']:,.0f} bought in {s['days']:.0f} days",
        f"  gross ${s['gross']:+,.2f}, fees ${s['fees']:,.2f}, net ${s['net']:+,.2f} (${s['net_day']:+.2f} a day); without the best five matches ${s['without_best5']:+,.2f}",
        f"  return on money spent {p(s['roi'])} +/- {100 * s['se']:.1f} (t {s['t']:+.1f} by match, {s['t_league']:+.1f} by league, {s['t_day']:+.1f} by day), 95% range {p(s['ci'][0])} to {p(s['ci'][1])}",
        f"  a trade: mean {p(s['mean_trade'])}, median {p(s['median_trade'])}; median match ${s['median_match']:+.2f}; won {100 * s['win_rate']:.0f}% (price said {100 * s['expected_win']:.0f}%), matches up {100 * s['win_match']:.0f}%, profit factor {s['profit_factor']:.2f}",
        f"  most money tied up ${s['peak_capital']:,.0f} (average ${s['mean_capital']:,.0f}), return on that {p(s['return_on_capital'])}, largest fall ${s['drawdown']:,.0f}, held {s['hours_held']:.1f} h (median), spread at entry {s['spread']:.1f}c"))


def split(z, by, least=10):
    out = []
    for k, x in z.groupby(by, observed=True):
        if x["match"].nunique() >= least:
            g, s = cluster(x, x["qty"] * (x["payout"] - x["cost"] - x["fees"]))
            out.append((k, x["match"].nunique(), len(x), g, g / s if s else 0.0))
    return pd.DataFrame(out, columns=["cell", "matches", "trades", "roi", "t"])
