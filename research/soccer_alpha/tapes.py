"""Who pays too much? Every Kalshi taker order in 8,732 soccer tapes (Oct 1 - Nov 20), by what they bought, its price, its size and its timing. Exploration; the resting side's profit is the mirror.

    arch -x86_64 .venv/bin/python research/soccer_alpha/tapes.py OUT          # reads /var/tmp/soccer2

Prints at the same instant and side are one order. Value 10 minutes on = the average price of trades 5 - 15 minutes later in that market (the result if it had stopped trading), so it leans on whoever trades next; the result doesn't."""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import LIST, deep  # noqa: E402
from mine import GROUPS, cells  # noqa: E402

S = Path("/var/tmp/soccer2")


def one(f):
    a = json.loads(f.read_text())
    if len(a) < 1:
        return None
    x = pd.DataFrame(a, columns=["ts", "p", "q", "yes"])
    x["ts"] = (pd.to_datetime(x["ts"], format="ISO8601", utc=True).dt.tz_localize(None) - pd.Timestamp(0)) / pd.Timedelta(seconds=1)
    x["c"] = x["p"] * x["q"]
    x = x.groupby(["ts", "yes"], as_index=False).agg(c=("c", "sum"), q=("q", "sum"), lo=("p", "min"), hi=("p", "max")).sort_values("ts", kind="stable").reset_index(drop=True)
    x["p"] = x["c"] / x["q"]
    t, C, Q = x["ts"].to_numpy(), np.r_[0, x["c"].cumsum()], np.r_[0, x["q"].cumsum()]
    i, j = np.searchsorted(t, t + 300), np.searchsorted(t, t + 900)
    x["later"] = np.where(Q[j] > Q[i], (C[j] - C[i]) / np.maximum(Q[j] - Q[i], 1e-9), np.nan)
    x["gap"] = np.diff(t, prepend=np.nan)
    k = np.searchsorted(t, t - 60)
    x["busy"], x["move"] = np.arange(len(x)) - k, x["p"] - x["p"].to_numpy()[k]
    return x.assign(ticker=f.stem)


def table(z, by, title, least=40):
    print(f"\n{title}")
    z = z[z[by].notna().all(axis=1)]
    g = z.groupby(by, observed=True)
    code, m, h = g.ngroup().to_numpy(), z["match"].cat.codes.to_numpy(), z["half"].to_numpy()
    lab = z.assign(_g=code).drop_duplicates("_g").set_index("_g")[by].astype(str).agg(" / ".join, axis=1)
    a, b = (cells(code, code.max() + 1, m, z[c].to_numpy(), h) for c in ("k10", "kpay"))
    a["lab"] = lab
    q = np.bincount(code, z["q"])
    for i in np.flatnonzero((b["matches"] >= least).to_numpy()):
        print(f"  {lab[i]:44} taker keeps  10 min {a['mean'][i]:+6.2f}c ({a['t'][i]:+5.1f})   result {b['mean'][i]:+6.2f}c ({b['t'][i]:+5.1f})  halves {b['a'][i]:+5.1f} {b['b'][i]:+5.1f}  {int(b['rows'][i]):8,} orders {int(b['matches'][i]):4} m {q[i] / 1e6:6.2f}M")
    return len(a)


if __name__ == "__main__":
    o, t0 = Path(sys.argv[1]), time.time()
    d = deep.table(LIST).drop_duplicates("ticker").set_index("ticker")
    with ProcessPoolExecutor(8) as ex:
        z = pd.concat([x for x in ex.map(one, sorted((S / "tape_explore").glob("*.json")), chunksize=40) if x is not None], ignore_index=True)
    z["ticker"] = z["ticker"].astype("category")
    codes = z["ticker"].cat.codes.to_numpy()
    for c in ("kind", "match", "ko", "result", "league"):
        v = d[c].reindex(z["ticker"].cat.categories).to_numpy()[codes]
        z[c] = pd.Categorical(v) if v.dtype == object else v
    z = z[z["result"].isin(["yes", "no"]) & z["match"].notna()]
    z["minute"] = (z["ts"] - z["ko"]) / 60
    pay = (z["result"] == "yes").to_numpy(float)
    s = np.where(z["yes"], 1, -1)
    z["paid"] = np.where(z["yes"], z["p"], 1 - z["p"])
    later = np.where(z["later"].notna(), z["later"], pay)
    z["k10"], z["kpay"] = s * (later - z["p"]), s * (pay - z["p"])                      # before fees
    z["half"] = (z["ko"] > z.drop_duplicates("match")["ko"].median()).astype(int)
    g = np.full(len(z), "none", "U9")
    for n, v in GROUPS.items():
        g[z["kind"].isin(v).to_numpy()] = n
    g[(z["kind"] == "GAME").to_numpy() & z["ticker"].astype(str).str.endswith("-TIE").to_numpy()] = "draw"
    z["g"], z["match"] = g, z["match"].astype("category")
    z["side"] = np.where(z["yes"], "buys YES", "buys NO")
    z["when"] = pd.cut(z["minute"], [-1e6, -1440, -180, 0, 48, 80, 1e4], labels=["1d+ before", "1d-3h", "last 3h", "first half", "second half", "late"])
    z["size"] = pd.cut(z["q"], [0, 2, 10, 50, 250, 1000, 1e9], labels=["<=2", "3-10", "11-50", "51-250", "251-1000", "1000+"])
    z["price"] = pd.cut(z["paid"], [0, .05, .15, .35, .65, .85, .95, 1])
    z.drop(columns=["later", "price"]).to_parquet(o / "tapes.parquet")
    print(f"{len(z):,} orders, {z.match.nunique()} matches, {z.q.sum() / 1e6:.0f}M contracts, {time.time() - t0:.0f}s")
    n = 0
    n += table(z, ["g", "side"], "what they buy")
    n += table(z, ["side", "when"], "when")
    n += table(z, ["side", "size"], "how much")
    n += table(z, ["g", "side", "when"], "what and when")
    n += table(z, ["g", "side", "size"], "what and how much")
    n += table(z, ["g", "side", "price"], "what and at what price")
    z["round"] = np.where(np.isclose((z["p"] * 100) % 10, 0, atol=.01), "x0c", np.where(np.isclose((z["p"] * 100) % 5, 0, atol=.01), "x5c", "other"))
    n += table(z[z["p"].between(.08, .92)], ["side", "round"], "round prices")
    z["chase"] = pd.cut(s * z["move"], [-1, -.03, -.005, .005, .03, .1, 1], labels=["against a 3c+ move", "against", "flat", "with", "with 3-10c", "with 10c+"])
    n += table(z[z["minute"] > 0], ["g", "chase"], "chasing the last minute's move, in play")
    z["quiet"] = pd.cut(z["gap"], [-1, 1, 10, 60, 600, 1e9], labels=["<1s", "1-10s", "10-60s", "1-10 min", "10 min+"])
    n += table(z, ["g", "quiet"], "time since the trade before")
    print(f"\n{n} cells, {time.time() - t0:.0f}s")
