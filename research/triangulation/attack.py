"""Attempts to break study.py's PASS.

    arch -x86_64 .venv/bin/python research/triangulation/attack.py first|test OUT ESPORTS_DIR

REPLICATION (fixed Dec 26 2026, before the Dec 2-6 data was downloaded): the frozen rule, with the stricter fills of net.py and trades placed at the
exchange's own time, on every settled match starting Dec 2-6 2026, which no two-sided simulation has seen. It replicates if the held return is
positive with t >= 2 and both halves of the matches are positive.
Also shown: slower delays, and placebos quoting around a price 10 / 60 / 300 seconds old, which should lose if global's price is what pays."""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net as N  # noqa: E402
import study as S  # noqa: E402

RUNS = {"the rule": {}, "study's looser fills": dict(strict=False), "0.5s delay": dict(lat=.5), "1s delay": dict(lat=1.0), "2s delay": dict(lat=2.0), "only through": dict(through=True), "4c": dict(k=.04), "5c": dict(k=.05),
        "4c, 1s, only through": dict(k=.04, lat=1.0, through=True), "keep within 1c": dict(band=.01), "old price: 10s": dict(lat=10), "old price: 60s": dict(lat=60), "old price: 300s": dict(lat=300)}


def work(m):
    teams, out = [N.Fast(m, 0), N.Fast(m, 1)], []
    for name, kw in RUNS.items():
        out += [dict(r, run=name) for r in N.value(m, N.simulate(m, **(S.BASE | dict(strict=True) | kw), teams=teams))]
    return out, m.start_ts


def main():
    part, out = sys.argv[1], Path(sys.argv[2])
    with ProcessPoolExecutor(8) as ex:
        r = list(ex.map(work, N.load(Path(sys.argv[3]), "all" if part == "first" else part, exchange_time=True), chunksize=2))
    d = pd.DataFrame([x for a, _ in r for x in a])
    d.to_parquet(out / f"attack_{part}.parquet")
    days = (max(b for _, b in r) - min(b for _, b in r)) / 86400
    S.say(f"{part}: {len(r)} matches, {days:.1f} days\n{'':24}{'held to the result':34}{'30 min later':34}{'5 min later':34}matches contracts  $ a day (held)")
    for name in RUNS:
        f = d[d["run"] == name]
        S.say(f"  {name:22}{S.pct(S.q(f, 'payout')):34}{S.pct(S.q(f, 'm1800')):34}{S.pct(S.q(f, 'm300')):34}{f['cid'].nunique():4} {f['contracts'].sum():9,.0f}   {(f['contracts'] * (f['payout'] - f['price'])).sum() / days:+.1f}")
    f = d[d["run"] == "the rule"].copy()
    st = f.groupby("cid")["start_ts"].first()
    half = [S.q(f[f["cid"].isin(st[k].index)], "payout") for k in (st < st.median(), st >= st.median())]
    f["pnl"], f["day"] = f["contracts"] * (f["payout"] - f["price"]), (f["start_ts"] // 86400).astype(int)
    by = f.groupby("cid")["pnl"].sum().sort_values(ascending=False)
    s, a, b = S.pairs(f)
    c = f.sort_values("ts")["pnl"].cumsum()
    S.say(f"\nthe rule: halves {S.pct(half[0])} / {S.pct(half[1])}; without best 5 ${by.iloc[5:].sum():+.0f} of ${by.sum():+.0f}; by day {f.groupby('day')['pnl'].sum().round(0).astype(int).tolist()}; hedged {s:.0%} ${a:+.0f}, leftovers ${b:+.0f}; drawdown ${(c.cummax().clip(lower=0) - c).max():.0f}")
    if part == "first":
        h = S.q(f, "payout")
        S.say("REPLICATES" if h["t"] >= 2 and min(z["r"] for z in half) > 0 else "DOES NOT REPLICATE")
    (out / f"report_attack_{part}.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    main()
