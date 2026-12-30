"""Resting orders in the minutes after a goal, and goals the referee takes back. Exploration.

    arch -x86_64 .venv/bin/python -W ignore research/soccer_goals/rest.py PART

An order set from the quote at the close of minute k stands for the whole next minute. Filled if somebody traded past its price or the other side's best price reached it. 1 contract; the series' maker fee.
Value: the mid 5 minutes after the fill minute, sold at the quote then (taker fee), and the result."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import accuracy as C  # noqa: E402
from trades import COLS, fee, stat  # noqa: E402


def fills(d, k, inside):
    """inside: cents better than the best price (0 = join it, -3 = behind it), or 'mid' = halfway"""
    out = []
    v = {(s, h): d[f"{s}{h}"].to_numpy(float) for s in ("b", "a", "lo", "hi", "bh", "al") for h in (k, k + 1) if f"{s}{h}" in d}
    b, a = v["b", k], v["a", k]
    late = pd.DataFrame(np.c_[d[[f"m{h}_" for h in range(k + 6, 32)]].to_numpy(float), d["pay"]].T).bfill().to_numpy()[0] if f"m{k + 6}_" in d else None
    for s in (1, -1):
        p = np.floor((a + b) / 2 * 100 + 1e-6) / 100 if inside == "mid" and s > 0 else np.ceil((a + b) / 2 * 100 - 1e-6) / 100 if inside == "mid" else (b + inside / 100 if s > 0 else a - inside / 100)
        ok = np.isfinite(b) & np.isfinite(a) & (a - b >= .019) & (p >= .02) & (p <= .98) & ((p < a - 1e-6) if s > 0 else (p > b + 1e-6))
        hit = ok & (((v["lo", k + 1] < p - 1e-4) | (v["al", k + 1] <= p + 1e-6)) if s > 0 else ((v["hi", k + 1] > p + 1e-4) | (v["bh", k + 1] >= p - 1e-6)))
        x = d.loc[hit, COLS].copy()
        q, mf = p[hit], d["fee"].to_numpy(float)[hit] * p[hit] * (1 - p[hit])
        z = (d[f"b{k + 6}"] if s > 0 else d[f"a{k + 6}"]).to_numpy(float)[hit]
        z = np.where(np.isfinite(z), z, x["pay"])
        x["side"], x["px"], x["spr"] = s, q, (a - b)[hit]
        x["jump"] = s * ((a + b)[hit] / 2 - x["pre"])
        x["v5"], x["sold"], x["hold"] = s * (late[hit] - q) - mf, s * (z - q) - fee(z) - mf, s * (x["pay"] - q) - mf
        out.append(x)
    return pd.concat(out, ignore_index=True)


def main(o):
    d = C.load(o)
    for h in range(1, 32):
        d[f"m{h}_"] = np.where((d[f"a{h}"] - d[f"b{h}"]) <= .1501, (d[f"a{h}"] + d[f"b{h}"]) / 2, np.nan)
    f = lambda x: "  ".join(f"{n} {r:+6.2f} ({t:+4.1f})" for n, (r, t) in ((n, stat(x, c)) for n, c in (("5 min", "v5"), ("sold", "sold"), ("result", "hold"))))
    n, good = 0, []
    for k in (0, 1, 2, 3, 5, 8):
        for i in (-5, -3, -1, 0, 1, "mid"):
            z = fills(d, k, i)
            print(f"minute {k}, {'halfway' if i == 'mid' else f'{i:+d}c'}: {f(z)}  {len(z):,} fills")
            for (r, u), x in z.groupby(["role", np.select([z.jump >= .03, z.jump <= -.03], ["rose", "fell"], "flat")]):
                for w, y in [("", x), *((f"spread {g}", y) for g, y in x.groupby(pd.cut(x.spr, [0, .031, .061, .11, 1]).astype(str)))]:
                    if y.m.nunique() >= 60:
                        n += 1
                        good.append((stat(y, "sold")[1], stat(y, "hold")[1], f"  minute {k} {i:>4} {r:12}{u:5}{w:24} {f(y)}  {len(y):,} fills {y.m.nunique()} m"))
    print(f"\n{n} cells; sold t >= 3: {sum(g[0] >= 3 for g in good)}, result t >= 3: {sum(g[1] >= 3 for g in good)}; best by either")
    for g in sorted(good, key=lambda g: -max(g[:2]))[:20]:
        print(g[2])
    t = d[(d.taken_back > 0) & (d.taken_back <= 11) & (d.kind.isin(["GAME", "TOTAL", "SPREAD", "BTTS"]))]
    print(f"\ngoals taken back: {t.drop_duplicates(['match', 'minute']).shape[0]}, after a median {t.drop_duplicates(['match', 'minute']).taken_back.median():.0f} minutes")
    for g, x in t.groupby("role"):
        i = x.taken_back.to_numpy()
        m = x[[f"m{h}_" for h in range(1, 32)]].to_numpy(float)
        at = lambda e: m[np.arange(len(x)), np.minimum(i + e, 30) - 1]
        s = np.sign(x.m0 - x.pre)
        c = lambda y: "{:+5.2f} ({:+4.1f})".format(100 * (q := C.mean(np.asarray(y, float), x.m.to_numpy()))[0], q[0] / q[1] if q[1] else 0)
        print(f"  {g:12} still left of the jump: 1 min after it was taken back {c(s * (at(1) - x.pre))}, 5 min {c(s * (at(5) - x.pre))}; from 1 min after to the result {c(s * (x.pay - at(1)))}  {len(x)} rows")


if __name__ == "__main__":
    main(C.OUT / sys.argv[1])
