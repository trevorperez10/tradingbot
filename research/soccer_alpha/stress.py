"""Rule B under worse conditions. Information only: none of this moves the verdict in study.py.

    arch -x86_64 .venv/bin/python -W ignore research/soccer_alpha/stress.py OUT NAME [NAME ...]

late = the order rests one minute after the quote it was set from; sold = the position is closed at the quote 5 or 15 minutes after the fill minute, paying the spread and the taker fee, instead of being valued at the mid (dip_forward.closed: the last quote,
whatever the spread; until Dec 29 2026 22:40 PST a fill with no quote inside 15c was closed at the result instead, which made the 8c version look 0.7c better)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import quote as Q  # noqa: E402
import study as U  # noqa: E402
from dip_forward import closed  # noqa: E402

NEXT = ["lo1", "hi1", "bh1", "al1", "nv", "m1", "m5", "m15", "m60"]


def later(d, k):
    """for each row, the position of the same market's row k minutes later (-1 if there is none)"""
    c, m = d["ticker"].cat.codes.to_numpy("int64"), d["minute"].to_numpy("int64")
    key = c * 100_000 + m + 1000
    o = np.argsort(key)
    i = np.searchsorted(key[o], key + k)
    ok = (i < len(o)) & (key[o][np.minimum(i, len(o) - 1)] == key + k)
    return np.where(ok, o[np.minimum(i, len(o) - 1)], -1)


def late(d, k=1):
    """same signal, but what happens next is read k minutes later"""
    j = later(d, k)
    x = d.assign(**{c: np.where(j >= 0, d[c].to_numpy()[j], np.nan) for c in NEXT})
    return x.assign(nv=x["nv"].fillna(0))


def cents(f, c):
    m, t = Q.stat(f, c, "qty")
    return f"{m:+.2f}c (t {t:+.1f})"


def report(o, names, k):
    every, days = [], 0
    ends = U.deep.table(U.LIST).drop_duplicates("match").set_index("match")["end"]
    print(f"\n==== {100 * k:.0f}c behind{'' if k == U.BEHIND else ' (not the frozen rule: a neighbour)'}")
    for n in names:
        d = Q.panel(o, n)
        f, g = U.dip(d, k=k), U.dip(late(d), k=k)
        for c, h in (("s5", 5), ("s15", 15)):
            f[c] = closed(o, f, ends, h)
        every.append(f.astype({"ticker": str, "match": str, "league": str, "g": str}).assign(part=n))
        days += U.DAYS[n]
        print(f"{n}: {d.m.nunique()} matches")
        print("  as set              ", Q.line(f, "qty"))
        print("  one minute late     ", Q.line(g, "qty"))
        print(f"  sold at the quote after 5 minutes {cents(f, 's5')}, after 15 {cents(f, 's15')}")
    f = pd.concat(every, ignore_index=True)
    f["m"] = pd.factorize(f["match"])[0]
    for t, x in (("CHECK + TEST, the parts it wasn't found on", f[f["part"] != "explore"]), ("all three parts (flattered by EXPLORE)", f)):
        if x["m"].nunique() > 5:
            dd = sum(U.DAYS[n] for n in x["part"].unique())
            print(f"{t}:", Q.line(x, "qty"), f" sold after 5 minutes {cents(x, 's5')}, after 15 {cents(x, 's15')}; ${(x['qty'] * x['s5']).sum() / dd:+.2f} a day sold after 5 minutes, ${(x['qty'] * x['p_pay']).sum() / dd:+.2f} held")


if __name__ == "__main__":
    for depth in (U.BEHIND, .08):
        report(Path(sys.argv[1]), sys.argv[2:], depth)
