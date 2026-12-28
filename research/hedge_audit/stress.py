"""The fill ladder and the stress tests of the frozen rule (sim.py), one row per match and cell.

    arch -x86_64 .venv/bin/python research/hedge_audit/stress.py AUDIT_DIR TEST_DIR FIRST_DIR

Outages: "random" = one of 2 minutes at a random moment of every hour; "worst" = 2 minutes starting 1s before each match's biggest one-minute move in
global's price, which no real outage would manage every time. "api": nothing we send arrives. "feed": global's updates stop and quotes are pulled after 20s."""

from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sim as A  # noqa: E402

N = A.N
LADDER = {"F1 base": {}, "F2 always last in line": dict(last=True), "F3 only trades beyond our price": dict(past=1), "F4 only trades 2c+ past our price": dict(past=2),
          "F5 F3 and half of it": dict(past=1, share=.5), "F6 F4 and 1s reaction": dict(past=2, lat=1.0)}
STRESS = {"1s reaction": dict(lat=1.0), "2s reaction": dict(lat=2.0), "5s reaction": dict(lat=5.0), "1s reaction, F3": dict(lat=1.0, past=1), "2s reaction, F3": dict(lat=2.0, past=1),
          "half the fills": dict(share=.5), "a quarter of the fills": dict(share=.25), "net limit 50": dict(max_net=50), "net limit 100": dict(max_net=100),
          "pulls and cuts take 1s": dict(lat_down=1.0), "pulls and cuts take 3s": dict(lat_down=3.0), "10% of pulls and cuts lost": dict(miss=.1), "50% of pulls and cuts lost": dict(miss=.5),
          "random api outage": dict(freeze="random api"), "random feed outage": dict(freeze="random feed"), "worst api outage": dict(freeze="worst api"), "worst feed outage": dict(freeze="worst feed"),
          "premium 0.5c smaller": dict(premium_cut=.005), "premium 1c smaller": dict(premium_cut=.01), "premium 2c smaller": dict(premium_cut=.02), "premium 3c smaller": dict(premium_cut=.03),
          "together: 1s, F3, 10% lost, 1c smaller": dict(lat=1.0, past=1, miss=.1, premium_cut=.01)}


def windows(m, how):
    kind = how.split()[1]
    a, b = m.us["ts"].iloc[0], m.us["ts"].iloc[-1]
    if how.startswith("random"):
        rng = np.random.default_rng(int(m.cid[2:10], 16))
        return [(x := h + rng.random() * 3480, x + 120, kind) for h in np.arange(a, b, 3600)]
    g = np.arange(a, b, 1.0)
    if len(g) < 200:
        return []
    x = m.g[0]
    mid = np.interp(g, x["ts"], ((x["bid"] + x["ask"]) / 2).ffill().bfill())
    i = int(np.abs(mid[60:] - mid[:-60]).argmax())
    return [(g[i] - 1, g[i] + 119, kind)]


def work(m):
    teams, out = [N.Fast(m, 0), N.Fast(m, 1)], []
    for name, kw in ({"F0 as reported": None} | LADDER | STRESS).items():
        if kw is None:
            f = N.simulate(m, A.K, 0.25, skew=A.LEAN, teams=teams, strict=False)
        else:
            kw = dict(kw)
            if "freeze" in kw:
                kw["freeze"] = windows(m, kw["freeze"])
            f = A.simulate(m, teams=teams, **kw)
        if f:
            d = pd.DataFrame(N.value(m, f))
            c = d["contracts"]
            out.append(dict(cell=name, cid=m.cid, start_ts=m.start_ts, contracts=c.sum(), cost=(c * d["price"]).sum(), pnl=(c * (d["payout"] - d["price"])).sum(),
                            m30=(c * (d["m1800"] - d["price"])).sum(), net=abs(c[d["team"] == 0].sum() - c[d["team"] == 1].sum())))
    return out


def main():
    out = Path(sys.argv[1])
    ms = [(m, "test") for m in N.load(Path(sys.argv[2]), "test", exchange_time=True)] + [(m, "first") for m in N.load(Path(sys.argv[3]), "all", exchange_time=True)]
    with ProcessPoolExecutor(8) as ex:
        r = list(ex.map(work, [m for m, _ in ms], chunksize=2))
    part = {m.cid: p for m, p in ms}
    d = pd.DataFrame([x for a in r for x in a]).assign(part=lambda x: x["cid"].map(part))
    d.to_parquet(out / "stress.parquet")
    for name, x in d.groupby("cell", sort=False):
        line = f"{name:40}"
        for y in (x, x[x["part"] == "test"], x[x["part"] == "first"]):
            for col in ("pnl", "m30")[: 2 if y is x else 1]:
                ret = y[col].sum() / y["cost"].sum()
                se = np.sqrt(((y[col] - ret * y["cost"]) ** 2).sum()) / y["cost"].sum()
                line += f" {ret:+7.2%} (t {ret / se:+5.2f})"
        print(line + f"  {len(x)} matches {x['contracts'].sum():9,.0f} contracts ${x['pnl'].sum():+6.0f} paired {1 - x['net'].sum() / x['contracts'].sum():.0%} worst ${x['pnl'].min():+.0f}")


if __name__ == "__main__":
    main()
