"""One row per market per minute: what could be seen at the close of that minute, and what happened next.

    arch -x86_64 .venv/bin/python research/soccer_alpha/build.py OUT NAME [START END]      # OUT/panel_NAME.parquet from OUT/m

Known at the close of minute t: bid, ask, moves of the mid over 1 / 5 / 15 / 60 minutes, volume and signed flow (contracts x (average trade price - the mid a minute before), its sign only),
how far quotes and trades ran inside the minute, open interest, time since the last trade and since the match's last jump, the score read from prices, the sum of the three winner prices.
Next: the quote a minute later (a taker pays that), the lowest and highest trade of the next minute (fills of a resting order), the mid 5 / 15 / 60 minutes after that, the result.
A later mid is the first one with a spread of 10c or less from then on, and the result if there is none, so decided markets are never dropped."""
import importlib.util
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

R = Path(__file__).resolve().parents[1]


def load(name, path):
    s = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m


sys.path.insert(0, str(R / "soccer"))
sys.path.insert(0, str(R / "soccer_deep"))
_keep = sys.modules.pop("fetch", None), sys.modules.pop("build", None)
deep = load("fetch", R / "soccer_deep" / "fetch.py")
sys.modules["fetch"] = deep
score = load("deep_build", R / "soccer_deep" / "build.py")
sys.modules.pop("fetch", None)
sys.path.remove(str(R / "soccer_deep"))
[sys.modules.__setitem__(k, v) for k, v in zip(("fetch", "build"), _keep) if v is not None]
tm = deep.tm
LIST = Path("/var/tmp/soccer2")
Q = ["bh", "bl", "bc", "ah", "al", "ac"]
T = ["ph", "pl", "pm", "vol", "oi"]


def cube(c, tickers, t0, n):
    """[ticker, minute] arrays; quotes carried forward, trades only where there were any."""
    x = {k: np.full((len(tickers), n), np.nan, "float32") for k in Q + T}
    at = {k: i for i, k in enumerate(tickers)}
    for k, g in c.groupby("ticker", sort=False):
        if k not in at:
            continue
        j = ((g["t"].to_numpy() - t0) // 60).astype(int)
        ok = (j >= 0) & (j < n)
        for f in Q + T:
            x[f][at[k], j[ok]] = g[f].to_numpy()[ok]
    seen = np.isfinite(x["bc"])
    ix = np.maximum.accumulate(np.where(seen, np.arange(n), 0), 1)
    for f, s in (("bc", "bc"), ("ac", "ac"), ("oi", "oi")):
        x[f] = np.take_along_axis(x[f], ix, 1)
    for f, s in (("bh", "bc"), ("bl", "bc"), ("ah", "ac"), ("al", "ac")):
        x[f] = np.where(seen, x[f], x[s])
    x["vol"] = np.nan_to_num(x["vol"])
    return x


def back(a, k):
    out = np.full_like(a, np.nan)
    out[:, k:] = a[:, :-k] if k else a
    return out


def ahead(a, k, end):
    out = np.repeat(end[:, None].astype("float32"), a.shape[1], 1)
    if k < a.shape[1]:
        out[:, :-k] = a[:, k:]
    return out


def roll(a, k):
    s = np.cumsum(a, 1, dtype="float64")
    return (s - np.pad(s, ((0, 0), (k, 0)))[:, :-k]).astype("float32")


def one(a):
    f, g = a
    c = pd.read_parquet(f)
    g = g[g["ticker"].isin(c["ticker"].unique())].sort_values("ticker").reset_index(drop=True)
    ko, end = int(g["ko"].iloc[0]), int(g["end"].iloc[0])
    first = max(int(c["t"].min()), ko - 3 * 3600)
    t0 = ko - ((ko - first) // 60) * 60
    n, pre = (end - t0) // 60 + 1, (ko - t0) // 60
    x = cube(c, g["ticker"], t0, n)
    b, k = x["bc"], x["ac"]
    win01 = (g["result"] == "yes").to_numpy(float)
    ok = np.isfinite(b) & np.isfinite(k) & (k > b)
    mid = np.where(ok, (b + k) / 2, np.nan).astype("float32")
    tight = np.where(k - b <= .10 + 1e-6, mid, np.nan)
    later = pd.DataFrame(np.c_[tight, win01].T).bfill().to_numpy().T[:, :-1].astype("float32")
    ov = g[(g["kind"] == "TOTAL") & g["strike"].notna()].sort_values("strike").index
    win = g[(g["kind"] == "GAME") & ~g["ticker"].str.endswith("-TIE")].index
    if len(win) != 2:
        return None
    side = [g["ticker"][i].rsplit("-", 1)[1] for i in win]
    p = slice(pre, n)
    edge = [np.vstack([((b + k) / 2)[win[j], p], *(score.filled(b[i, p], k[i, p]) for i in g[(g["kind"] == "SPREAD") & g["ticker"].str.contains(rf"-{score.re.escape(side[j])}\d+$")].index)]).sum(0) for j in (0, 1)]
    gl, ld = score.score(b[ov, p], k[ov, p], np.array(edge), n - pre)
    goals, lead = np.r_[np.zeros(pre, int), gl], np.r_[np.zeros(pre, int), ld]
    game = g[g["kind"] == "GAME"].index
    gm = mid[game]
    jump = np.nanmax(np.abs(gm - back(gm, 1)), 0) if len(gm) else np.zeros(n)
    big = np.nan_to_num(jump) >= .05
    sj = np.arange(n) - np.maximum.accumulate(np.where(big, np.arange(n), -999))
    traded = x["vol"] > 0
    st = np.arange(n)[None] - np.maximum.accumulate(np.where(traded, np.arange(n)[None], -999), 1)
    flow = x["vol"] * np.sign(np.where(traded, x["pm"] - np.where(np.isfinite(back(mid, 1)), back(mid, 1), mid), 0))
    flow = np.nan_to_num(flow)
    z = dict(bid=b, ask=k, ret1=mid - back(mid, 1), ret5=mid - back(mid, 5), ret15=mid - back(mid, 15), ret60=mid - back(mid, 60), vol1=x["vol"], vol5=roll(x["vol"], 5), vol30=roll(x["vol"], 30),
             flow1=flow, flow5=roll(flow, 5), flow30=roll(flow, 30), dipb=b - x["bl"], popa=x["ah"] - k, popb=x["bh"] - b, dipa=k - x["al"], ph=x["ph"], pl=x["pl"],
             oi=x["oi"], doi5=x["oi"] - back(x["oi"], 5), st=np.minimum(st, 999), sum3=np.repeat((gm.sum(0) if len(gm) == 3 else np.full(n, np.nan))[None], len(g), 0),
             gjump=np.repeat(np.nan_to_num(jump)[None], len(g), 0))
    z["ask1"], z["bid1"] = ahead(k, 1, np.full(len(g), np.nan)), ahead(b, 1, np.full(len(g), np.nan))
    z["lo1"], z["hi1"], z["nv"] = ahead(x["pl"], 1, np.full(len(g), np.nan)), ahead(x["ph"], 1, np.full(len(g), np.nan)), ahead(x["vol"], 1, np.zeros(len(g)))
    for h in (1, 5, 15, 60):
        z[f"m{h}"] = ahead(later, 1 + h, win01)
    keep = ok & (k - b <= .15 + 1e-6) & (mid >= .02) & (mid <= .98)
    keep[:, -1] = False
    i, j = np.nonzero(keep)
    r = pd.DataFrame({q: v[i, j].astype("float32") for q, v in z.items()})
    r["minute"], r["goals"], r["lead"], r["sj"] = (j - pre).astype("int16"), goals[j].astype("int8"), lead[j].astype("int8"), np.minimum(sj[j], 999).astype("int16")
    r["ix"], r["pay"] = i.astype("int16"), win01[i].astype("float32")
    r["age"] = ((t0 + 60 * j - g["open"].to_numpy()[i]) / 3600).astype("float32")
    r["match"], r["ticker"] = g["match"].iloc[0], g["ticker"].to_numpy()[i]
    return r.drop(columns="ix")


def main(o, name, a=None, z=None):
    t0, d = time.time(), deep.table(LIST)
    d = d[d["result"].isin(["yes", "no"])]
    if a:
        d = d[(d["ko"] >= tm(a + "T00:00Z")) & (d["ko"] < tm(z + "T00:00Z"))]
    J = [(o / "m" / f"{m}.parquet", g) for m, g in d.groupby("match") if (o / "m" / f"{m}.parquet").exists()]
    with ProcessPoolExecutor(8) as ex:
        r = pd.concat([x for x in ex.map(one, J, chunksize=4) if x is not None], ignore_index=True)
    u = d.drop_duplicates("ticker").set_index("ticker")[["kind", "fee", "strike", "league", "ko", "volume"]]
    for c in ("match", "ticker"):
        r[c] = r[c].astype("category")
    r["kind"], r["league"] = r["ticker"].map(u["kind"]).astype("category"), r["ticker"].map(u["league"]).astype("category")
    for c in ("fee", "strike", "volume"):
        r[c] = r["ticker"].map(u[c]).astype("float32")
    r["ko"] = r["ticker"].map(u["ko"]).astype("float64")
    r.to_parquet(o / f"panel_{name}.parquet")
    print(f"{len(J)} matches, {r.ticker.nunique():,} markets, {len(r):,} rows, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main(Path(sys.argv[1]), *sys.argv[2:])
