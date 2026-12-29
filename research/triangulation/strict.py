"""The hedged-quote rule with the two flattering points of the fill model corrected (net.py, `strict`). Written after study.py's verdict.

    arch -x86_64 .venv/bin/python research/triangulation/strict.py dev|test OUT ESPORTS_DIR"""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import net as N  # noqa: E402
import study as S  # noqa: E402

RUNS = {"3c, 0.25s": {}, "2c": dict(k=.02), "4c": dict(k=.04), "5c": dict(k=.05), "6c": dict(k=.06), "3c, 0.5s": dict(lat=.5), "3c, 1s": dict(lat=1.0), "4c, 0.5s": dict(k=.04, lat=.5), "4c, 1s": dict(k=.04, lat=1.0),
        "3c, only through": dict(through=True), "4c, only through": dict(k=.04, through=True), "4c, keep within 1c": dict(k=.04, band=.01), "4c, cap 50": dict(k=.04, max_net=50)}


def work(m):
    teams, out = [N.Fast(m, 0), N.Fast(m, 1)], []
    for name, kw in RUNS.items():
        out += [dict(r, run=name) for r in N.value(m, N.simulate(m, **(S.BASE | kw), strict=True, teams=teams))]
    return out, m.start_ts


def main():
    part, out = sys.argv[1], Path(sys.argv[2])
    with ProcessPoolExecutor(8) as ex:
        r = list(ex.map(work, N.load(Path(sys.argv[3]), part), chunksize=2))
    d = pd.DataFrame([x for a, _ in r for x in a])
    d.to_parquet(out / f"strict_{part}.parquet")
    days = (max(b for _, b in r) - min(b for _, b in r)) / 86400
    S.say(f"{part}: {len(r)} matches, {days:.1f} days\n{'':22}{'held to the result':34}{'30 min later':34}{'5 min later':34}matches contracts  $ a day (held)")
    for name in RUNS:
        f = d[d["run"] == name]
        S.say(f"  {name:20}{S.pct(S.q(f, 'payout')):34}{S.pct(S.q(f, 'm1800')):34}{S.pct(S.q(f, 'm300')):34}{f['cid'].nunique():4} {f['contracts'].sum():9,.0f}   {(f['contracts'] * (f['payout'] - f['price'])).sum() / days:+.1f}")
    (out / f"report_strict_{part}.txt").write_text("\n".join(S.LINES) + "\n")


if __name__ == "__main__":
    main()
