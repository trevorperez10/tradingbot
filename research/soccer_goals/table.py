"""One row per goal and market: quotes from 5 minutes before to 31 after, what the goals model expected, the result.

    arch -x86_64 .venv/bin/python -W ignore research/soccer_goals/table.py PART        # archive/soccer/goals/PART/goals.parquet + feed.parquet

A goal here is what could be seen live: the totals prices add up to 0.5+ goals more than within the last 3 minutes (soccer_deep/build.py's score). A real goal adds about 0.9, so the bar hardly picks among goals by size, and goals later
taken back are in. m = the minute it was seen, `pre` = the price 4 minutes earlier. The play-by-play's own goals (only those that stood) are matched afterwards, as a check, never used as a signal.
Quotes: last close carried forward; from a market's own closing time on, both sides are the result."""
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fetch as F  # noqa: E402

B, OUT = F.B, F.OUT
sys.path.insert(0, str(B.R / "soccer_alpha"))
A = B.load("alpha_fair", B.R / "soccer_alpha" / "fair.py")
N = B.load("stats_panel", B.R / "soccer_stats" / "panel.py")
LO, HI = -5, 31
AT = (0, 1, 2, 3, 5, 10)


def fit(T, tick, mid, spr, kind, sh, sa):
    """goals model at one minute: (fair price of every market if nothing happens, if the first team scores, if the second does, rms error), or None"""
    use = [i for i, t in enumerate(tick) if t in T and kind[i] in ("GAME", "TOTAL") and spr[i] <= .061 and .03 <= mid[i] <= .97]
    if sum(kind[i] == "GAME" for i in use) < 3 or not any(kind[i] == "TOTAL" for i in use):
        return None
    e = sum((A.surface(T[tick[i]], sh, sa) - mid[i]) ** 2 for i in use) / len(use)
    b = int(np.argmin(e))
    f = lambda h, a: np.array([A.surface(T[t], h, a)[b] if t in T else np.nan for t in tick])
    return f(sh, sa), f(sh + 1, sa), f(sh, sa + 1), float(np.sqrt(e[b]))


def one(x):
    f, g, ev = x
    c, more = pd.read_parquet(f), f.parent.parent / "x" / f.name
    c = pd.concat([c, pd.read_parquet(more)]) if more.exists() else c
    g = g[g["ticker"].isin(c["ticker"].unique())].sort_values("ticker").reset_index(drop=True)
    ko, end = int(g["ko"].iloc[0]), int(g["end"].iloc[0])
    pre = 15
    t0 = ko - 60 * pre
    n = (end - t0) // 60 + 1
    q = B.cube(c, g["ticker"], t0, n)
    b, a, win01 = q["bc"].copy(), q["ac"].copy(), (g["result"] == "yes").to_numpy(float)
    win = g[(g["kind"] == "GAME") & ~g["ticker"].str.endswith("-TIE")].index
    ov = g[(g["kind"] == "TOTAL") & g["strike"].notna()].sort_values("strike").index
    if len(win) != 2 or not len(ov):
        return [], []
    side = [g["ticker"][i].rsplit("-", 1)[1] for i in win]
    edge = [np.vstack([((b + a) / 2)[win[j]], *(B.score.filled(b[i], a[i]) for i in g[(g["kind"] == "SPREAD") & g["ticker"].str.contains(rf"-{B.score.re.escape(side[j])}\d+$")].index)]).sum(0) for j in (0, 1)]
    s = pre                                                                        # score reading starts at kick-off
    gl, ld = B.score.score(b[ov, s:], a[ov, s:], np.array(edge)[:, s:], n - s)
    for i, z in enumerate(g["close"]):
        k = max(int((z - t0) // 60) + 1, 0)
        b[i, k:], a[i, k:] = win01[i], win01[i]
    first = {g["ticker"][win[0]]: 1.0, g["ticker"][win[1]]: 0.0}
    T, tick, kind = A.M.terms(g.assign(first=g["ticker"].map(first))), g["ticker"].tolist(), g["kind"].tolist()
    ups = [j for j in range(1, n - s) if gl[j] > gl[j - 1]]
    good = lambda G, L: (G + L) % 2 == 0 and abs(L) <= G
    mid, spr = (a + b) / 2, a - b
    code = str(g["match"].iloc[0])
    home = 0 if code[7:].startswith(side[0]) else 1 if code[7:].startswith(side[1]) else -1
    feed = []
    if ev is not None and home >= 0:
        E, stamp, _ = N.read(ev)
        s1, s2 = N.starts(E, stamp, ko, ups)
        feed = [dict(match=code, real=(s1 + cl if h == 1 else s2 + cl - 45), who=(1 if (sd > 0) == (home == 0) else -1), half=h, clock=cl) for h, cl, k, sd, *_ in E if k == "goal" and sd]
        tot = sum(x["who"] for x in feed)
        fine = np.sign(tot) == (win01[win[0]] - win01[win[1]]) and len(feed) == int((g.loc[ov, "result"] == "yes").sum() if len(ov) >= 5 else len(feed))
        for x in feed:
            near = [u for u in ups if abs(u - x["real"]) <= 4]
            x["seen"], x["fine"] = (min(near, key=lambda u: abs(u - x["real"])) if near else -1), bool(fine)
    out = []
    for j in ups:
        G, L, who = int(gl[j - 1]), int(ld[j - 1]), int(ld[j] - ld[j - 1])
        back = [u for u in range(j + 1, min(j + 12, n - s)) if gl[u] < gl[u - 1]]
        ix = np.arange(j + s + LO, j + s + HI + 1)
        past = ix >= n
        ix = np.clip(ix, 0, n - 1)
        bb, aa = b[:, ix].copy(), a[:, ix].copy()
        bb[:, past], aa[:, past] = win01[:, None], win01[:, None]
        r = g[["ticker", "kind", "strike", "fee", "league", "volume", "close"]].copy()
        r["match"], r["ko"], r["minute"], r["goal"], r["lead0"], r["who"], r["taken_back"], r["pay"] = code, ko, j, G + 1, L, who, (back[0] - j) if back else 0, win01
        r["real"] = bool([x for x in feed if x["seen"] == j]) if feed else None
        r["home"] = home
        k0 = j + s - 4
        p = fit(T, tick, mid[:, k0], spr[:, k0], kind, (G + L) // 2, (G - L) // 2) if good(G, L) else None
        r["fair0"], r["hope"], r["fit0"] = (p[0], p[1] if who > 0 else p[2], p[3]) if p else (np.nan, np.nan, np.nan)
        for h in AT:
            k = j + s + h
            y = None
            if k < n and good(int(gl[j + h]) if j + h < n - s else 0, int(ld[j + h]) if j + h < n - s else 0):
                GG, LL = int(gl[j + h]), int(ld[j + h])
                y = fit(T, tick, mid[:, k], spr[:, k], kind, (GG + LL) // 2, (GG - LL) // 2)
            r[f"fair{h or 'm'}"], r[f"fit{h or 'm'}"] = (y[0], y[3]) if y else (np.nan, np.nan)
        lo, hi = q["pl"][:, ix], q["ph"][:, ix]
        for nm, v in (("b", bb), ("a", aa), ("lo", lo), ("hi", hi), ("bh", q["bh"][:, ix]), ("al", q["al"][:, ix]), ("v", q["vol"][:, ix])):
            for w, o in enumerate(range(LO, HI + 1)):
                if nm in "ba" or o <= 15:
                    r[f"{nm}{o}"] = v[:, w].astype("float32")
        out.append(r)
    return out, feed


def main(part):
    o, t0 = OUT / part, time.time()
    d = F.window(o, part)
    L = [(o / "m" / f"{m}.parquet", g, e if (e := o / "ev" / f"{m}.json").exists() else None) for m, g in d.groupby("match") if (o / "m" / f"{m}.parquet").exists()]
    with ProcessPoolExecutor(8) as ex:
        z = list(ex.map(one, L, chunksize=4))
    r, f = pd.concat([y for x, _ in z for y in x], ignore_index=True), pd.DataFrame([y for _, x in z for y in x])
    r.to_parquet(o / "goals.parquet")
    f.to_parquet(o / "feed.parquet")
    print(f"{len(L)} matches, {r.drop_duplicates(['match', 'minute']).shape[0]:,} goals seen in prices, {len(r):,} rows; {len(f):,} goals in the play-by-play, {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main(sys.argv[1])
