"""Hedged esports quotes that stand aside when a connected trader is likely to be the one who hits them: model, simulator and the work on matches already used.

    arch -x86_64 .venv/bin/python research/alpha_discovery/dodge.py fit            # weights and cut-off from matches before Dec 15 -> dodge_model.json
    arch -x86_64 .venv/bin/python research/alpha_discovery/dodge.py spent          # what the filter does on the matches it was fitted on, and on Dec 15-26 (all used before)

The base is tennis_edge/esports.py's "the rule" (3c under global, 1c band and lean, 10 a quote, 20 net, 0.25s, strict fills); a test checks the fills are identical. A quote is scored at
every change of either book and 0.25s after each trade, from what was known then: books at that moment, trades at least 0.25s old. Score = log-odds that a fill now would come from a trader whose
order carries no app / API label. Above the cut-off the quote is pulled (0.25s to land, its place in the queue lost). The placebo pulls by the same match's scores moved half
the quotable time along: for the same share of the time, in stretches as long, at the wrong moments."""
from __future__ import annotations

import json
import pickle
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "tennis_edge"), str(HERE.parent / "triangulation"), str(HERE.parents[1])]
import esports as E  # noqa: E402
import maker as Q  # noqa: E402
from look import at  # noqa: E402

ES, LABELS, MODEL = Path("/var/tmp/tennis_edge"), Path("/var/tmp/alpha/es_trades.csv.gz"), HERE / "dodge_model.json"
CUT = pd.Timestamp("2026-12-15", tz="UTC").timestamp()
LAT, OLD = 0.25, 0.25
APP = ["ORDER_INTENT_BUY_LONG", "ORDER_INTENT_BUY_SHORT", "ORDER_INTENT_SELL_LONG", "ORDER_INTENT_SELL_SHORT"]
BASE, DODGE, PLACEBO = "the rule", "dodge", "placebo"
NAMES = ["since_pro", "since_ord", "share", "depth", "own_depth", "lead_spread", "us_spread", "lead_age", "volume5m", "range5m", "move5s", "minutes", "off_even", "vs_best"]


def label(d, T):
    """1 for each printed trade whose taker carries no app / API label, 0 for the others, nan if it isn't in the label file or the field is empty. T: that market's rows (t, price, qty, intent)."""
    key = lambda a, b, c: list(zip(np.round(a, 5), np.round(b, 4), np.round(c, 4)))
    m = dict(zip(key(T["t"], T["price"], T["qty"]), (~T["taker_intent"].isin(APP)).astype(float).where(T["taker_intent"].notna())))
    return np.array([m.get(k, np.nan) for k in key(d["tr"][:, 0], d["tr"][:, 1], d["tr"][:, 2])])


def since(x, t):
    """Seconds from the last of the sorted times x that was at least OLD old, as log10; 1e4 if none."""
    if not len(x):
        return np.full(len(t), 4.0)
    i = np.searchsorted(x, t - OLD, side="right") - 1
    return np.log10(np.clip(np.where(i >= 0, t - x[np.maximum(i, 0)], 1e4), .1, 1e4))


class Match:
    def __init__(self, d, pro):
        self.d, u, tr = d, d["us"], d["tr"]
        o = np.argsort(tr[:, 0], kind="stable")
        self.tt, self.side, self.qty, self.pro = tr[o, 0], np.where(tr[o, 3] > .5, 1, 0), tr[o, 2], pro[o]       # side: whose bids the taker hit
        self.ts = np.union1d(np.union1d(np.union1d(d["g0"][:, 0], d["g1"][:, 0]), u[:, 0]), self.tt + OLD)
        self.mid = (np.nan_to_num(d["g0"][:, 1]) + np.nan_to_num(d["g0"][:, 2], nan=1)) / 2

    def raw(self, t):
        """The price wanted for each team at t, before lean and rounding: esports.work's base rule."""
        d = self.d
        ups = np.array(d["up"])
        i = np.searchsorted(ups[:, 0], t, side="right") - 1
        up = (i >= 0) & (t < ups[np.maximum(i, 0), 1])
        r = []
        for g in (d["g0"], d["g1"]):
            f = E.fair(g, t)
            r.append(np.where(up & (f >= .15 - 1e-9) & (f <= .85 + 1e-9), f - .03, np.nan))
        return r

    def features(self, t, j):
        d, u = self.d, self.d["us"]
        g0, w = d["g0"], self.side == j
        n = np.searchsorted(self.tt, t - OLD, side="right")
        known = np.r_[0, np.cumsum(~np.isnan(self.pro))][n]
        share = np.where(known >= 20, np.r_[0, np.nancumsum(self.pro)][n] / np.maximum(known, 1), .3)
        b = lambda c: at(u[:, 0], u[:, c], t)
        own = at(u[:, 0], np.nansum(u[:, 7:12] if j == 0 else u[:, 17:22], 1), t)
        dep = own + at(u[:, 0], np.nansum(u[:, 17:22] if j == 0 else u[:, 7:12], 1), t)
        cs = np.r_[0, np.cumsum(self.qty)]
        s = np.arange(g0[0, 0], max(g0[-1, 0], g0[0, 0] + 5) + 5, 5.0)
        x = pd.Series(at(g0[:, 0], self.mid, s))
        rng = at(s, (x.rolling(60, min_periods=1).max() - x.rolling(60, min_periods=1).min()).to_numpy(), t)
        i = np.searchsorted(g0[:, 0], t, side="right") - 1
        m, m5 = at(g0[:, 0], self.mid, t), at(g0[:, 0], self.mid, t - 5)
        best = b(2) if j == 0 else 1 - b(12)
        want = (m if j == 0 else 1 - m) - .03
        z = np.column_stack([since(self.tt[w & (self.pro == 1)], t), since(self.tt[w & (self.pro == 0)], t), share, np.log10(np.clip(np.nan_to_num(dep), 1, 1e6)), np.nan_to_num(own / np.maximum(dep, 1e-9), nan=.5),
                             np.clip(np.nan_to_num(100 * at(g0[:, 0], g0[:, 2] - g0[:, 1], t), nan=10), 0, 10), np.clip(np.nan_to_num(100 * (b(12) - b(2)), nan=10), 0, 10),
                             np.log10(np.clip(np.where(i >= 0, t - g0[np.maximum(i, 0), 0], 1e3), .01, 1e3)), np.log10(1 + cs[n] - cs[np.searchsorted(self.tt, t - 300, side="right")]),
                             np.nan_to_num(rng), 100 * np.nan_to_num((m - m5) * (1 if j == 0 else -1)), np.clip((t - d["start"]) / 3600, 0, 5), np.abs(m - .5), np.clip(100 * np.nan_to_num(want - best), -10, 10)])
        return np.nan_to_num(z)

    def simulate(self, block=None, lat=LAT):
        """block: two arrays of True where team j's quote stays away, at self.ts. -> (fills, requests)"""
        t = self.ts
        r = self.raw(t)
        if block is not None:
            r = [np.where(k, np.nan, x) for x, k in zip(r, block)]
        e = np.column_stack([t + lat, *r])
        same = np.r_[False, np.all((e[1:, 1:] == e[:-1, 1:]) | (np.isnan(e[1:, 1:]) & np.isnan(e[:-1, 1:])), axis=1)]
        z, sent = Q.engine(e[~same], self.d["us"], self.d["tr"])
        z = pd.DataFrame(z, columns=["ts", "j", "price", "contracts"])
        d = self.d
        for h in (300, 1800):
            z[f"m{h}"] = np.nan
            for j in (0, 1):
                G = d[f"g{j}"]
                mk, w = (np.nan_to_num(G[:, 1]) + np.nan_to_num(G[:, 2], nan=1)) / 2, z.j == j
                z.loc[w, f"m{h}"] = np.where(z.ts[w] + h <= G[-1, 0] + 5, at(G[:, 0], mk, z.ts[w].to_numpy() + h), d["pay"] if j == 0 else 1 - d["pay"])
        z["payout"] = np.where(z.j == 0, d["pay"], 1 - d["pay"])
        return z.assign(ev=d["ev"], tour=d["tour"], start=d["start"], sent=sent), sent


def score(m, x):
    return m["const"] + ((x - np.array(m["mean"])) / np.array(m["sd"])) @ np.array(m["w"])


def shifted(ts, v, live):
    """The same series read half the quotable time later (wrapping round), counting only moments when there would be a quote, so the share of time pulled is the same."""
    c = np.r_[0, np.cumsum(np.diff(ts) * live[:-1])]
    if c[-1] <= 0:
        return v
    i = np.flatnonzero(live)
    return at(c[i], v[i], (c + c[-1] / 2) % c[-1])


def labels(path):
    T = pd.read_csv(path, usecols=["ts", "ex_ts", "slug", "price", "qty", "taker_intent"], dtype={"ts": str})
    T = T[T["slug"].notna()].astype({"ts": float})                            # the export ends with a "#done" line
    T["t"] = T["ex_ts"].astype(float).fillna(T["ts"])
    return dict(list(T.groupby("slug")))


def slugs(*dirs):
    L = pd.concat([pd.read_csv(d / "links.csv.gz") for d in dirs])
    return L[L["slug"].notna()].drop_duplicates("cid").set_index("cid")["slug"].to_dict()


def one(a):
    f, T, model, what, lat = a
    d = pickle.loads(Path(f).read_bytes())
    if T is None or not len(d["tr"]):
        return None
    m = Match(d, label(d, T))
    base, _ = m.simulate(lat=lat)
    if what == "fit":
        out = []
        for j in (0, 1):
            y = base[base["j"] == j]
            if len(y):
                i = np.searchsorted(m.tt, y["ts"].to_numpy(), side="left")
                who = [np.nanmax(np.r_[m.pro[k:k + 50][(m.tt[k:k + 50] == t) & (m.side[k:k + 50] == j)], -1]) for k, t in zip(i, y["ts"])]
                out.append(pd.DataFrame(m.features(y["ts"].to_numpy() - LAT - 1e-3, j), columns=NAMES).assign(pro=who, **{c: y[c].to_numpy() for c in ("ev", "start", "price", "contracts", "m300", "m1800", "payout")}))
        return pd.concat(out) if out else None
    s = [score(model, m.features(m.ts, j)) for j in (0, 1)]
    dt, out = np.r_[np.diff(m.ts), 0], []
    live = [~np.isnan(x) for x in m.raw(m.ts)]
    cells = {BASE: None, DODGE: [x > model["cut"] for x in s], PLACEBO: [shifted(m.ts, x, v) > model["cut"] for x, v in zip(s, live)]}
    for n, b in cells.items():
        z, sent = (base, 0) if b is None else m.simulate(b, lat)
        away = 0.0 if b is None else sum((dt * (k & v)).sum() for k, v in zip(b, live)) / max(sum((dt * v).sum() for v in live), 1e-9)
        i = np.searchsorted(m.tt, z["ts"].to_numpy(), side="left")                                   # who hit it (for the report only)
        z["pro"] = [np.nanmax(np.r_[m.pro[k:k + 50][(m.tt[k:k + 50] == t) & (m.side[k:k + 50] == j)], -1]) for k, t, j in zip(i, z["ts"], z["j"])]
        out.append(z.assign(cell=n, away=away))
    return pd.concat(out)


def run(files, T, S, model, what="run", lat=LAT):
    Q.build_lib()
    with ProcessPoolExecutor(8) as ex:
        r = [x for x in ex.map(one, [(f, T.get(S.get(f.stem)), model, what, lat) for f in files], chunksize=4) if x is not None and len(x)]
    return pd.concat(r, ignore_index=True) if r else pd.DataFrame()


def fit(x):
    from predict_pro import auc, fit as logistic
    x = x[x["pro"] >= 0]
    X, y = x[NAMES].to_numpy(float), x["pro"].to_numpy(float)
    mean, sd = X.mean(0), X.std(0) + 1e-9
    w = logistic((X - mean) / sd, y)
    m = dict(names=NAMES, mean=mean.round(6).tolist(), sd=sd.round(6).tolist(), const=round(float(w[0]), 6), w=w[1:].round(6).tolist())
    s = score(m, X)
    m["cut"] = round(float(np.median(s)), 6)
    return m, auc(s, y), x


def report(f, days):
    for n in (BASE, DODGE, PLACEBO):
        y = f[f.cell == n]
        if len(y):
            v = {c: E.versus(f, n, c) for c in ("m300", "m1800", "payout")}
            print(f"  {n:9} {y.ev.nunique():4} matches {y.contracts.sum() / days:6,.0f} contracts and ${(y.contracts * (y.payout - y.price)).sum() / days:+5.0f} a day (5-min value ${(y.contracts * (y.m300 - y.price)).sum() / days:+5.0f}), away {y.groupby('ev').away.first().mean():.0%}, connected {y.contracts[y.pro == 1].sum() / y.contracts.sum():.0%}, requests a match {y.groupby('ev').sent.first().mean():.0f}; "
                  + "  ".join(f"{c} {100 * Q.roi(y, c)[0]:+.2f}%" for c in v) + ("" if n == BASE else "; vs rule " + " ".join(f"{100 * a:+.2f} (t {a / b:+.1f})" for a, b in v.values())))


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    fs = sorted((ES / "es").glob("*.pkl"))
    st = {f: pickle.loads(f.read_bytes())["start"] for f in fs}
    T, S = labels(LABELS), slugs(*E.DIRS)
    if sys.argv[1] == "fit":
        x = run([f for f in fs if st[f] < CUT], T, S, None, "fit")
        m, a, k = fit(x)
        MODEL.write_text(json.dumps(m, indent=1) + "\n")
        print(f"{len(x):,} fills on {x.ev.nunique()} matches before Dec 15; {(x['pro'] < 0).mean():.1%} without a label; connected {k['pro'].mean():.1%}; in-sample AUC {a:.3f}")
        print(dict(zip(m["names"], np.round(m["w"], 2))), "cut", round(m["cut"], 3))
    else:
        m = json.loads(MODEL.read_text())
        for n, k in (("fitted on these (Dec 2-14)", lambda s: s < CUT), ("used before, not fitted (Dec 15-26)", lambda s: s >= CUT)):
            g = [f for f in fs if k(st[f])]
            f = run(g, T, S, m)
            print(n)
            report(f, (max(st[x] for x in g) - min(st[x] for x in g)) / 86400)
            f.to_parquet(f"/var/tmp/alpha/dodge_{'dev' if 'fitted on' in n else 'spent'}.parquet")
