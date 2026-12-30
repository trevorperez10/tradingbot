"""Kalshi combos: what did the other side of retail parlay buyers earn? Random tape sample from combos_fetch.py. DEV windows (before Dec 17) unless `hold`.

    arch -x86_64 .venv/bin/python research/alpha_discovery/combos.py legs OUT            # legs' prices in the trade's minute (public batch candles)
    arch -x86_64 .venv/bin/python research/alpha_discovery/combos.py run OUT [hold]

Fair = product of the legs' mids at the last full minute before the trade (1 - mid for NO legs), an independence price; combos with two legs on the same game are reported apart because
their legs move together. Maker's margin: price received - fair when the taker buys YES, fair - price when the taker sells. Fee = combo makers pay half the taker's 0.07 p(1-p)
(third-party description of the fee schedule; the series' `fee_type` confirms a combo maker fee exists)."""
from __future__ import annotations

import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from combos_fetch import get  # noqa: E402
from common import cl  # noqa: E402

CUT = pd.Timestamp("2026-12-17", tz="UTC").timestamp()


def game(tk: str) -> str:
    """'KXNBAGAME-26DEC29BKNPOR-POR' -> '26DEC29BKNPOR': the code shared by every market on one game."""
    p = tk.split("-")
    return p[1] if len(p) > 1 else tk


def load(out: Path) -> pd.DataFrame:
    t = pd.read_parquet(out / "combo_trades.parquet")
    m = pd.read_parquet(out / "combo_markets.parquet").drop_duplicates("ticker")
    t = t.merge(m, on="ticker", how="left")
    t["yes"], t["qty"] = t["yes"].astype(float), t["qty"].astype(float)
    t["legs"] = t["legs"].fillna("[]").map(json.loads)
    t["n"] = t["legs"].map(len)
    t["same"] = [len({game(a) for a, _ in x}) < len(x) for x in t["legs"]]
    t["ts"] = (pd.to_datetime(t["time"], utc=True) - pd.Timestamp(0, tz="UTC")) / pd.Timedelta(seconds=1)
    t["day"] = pd.to_datetime(t["time"], utc=True).dt.strftime("%m-%d")
    t["pay"] = np.where(t["result"] == "yes", 1.0, np.where(t["result"] == "no", 0.0, np.where(t["result"] == "scalar", pd.to_numeric(t["settlement_value_dollars"], errors="coerce"), np.nan)))
    return t


def legs(out: Path):
    t = load(out)
    t = t[t["pay"].notna()]
    jobs = []
    for w, x in t.groupby("win"):
        tk = sorted({a for l in x["legs"] for a, _ in l})
        jobs += [(int(w), tk[i:i + 80]) for i in range(0, len(tk), 80)]
    print(len(jobs), "calls", flush=True)

    def one(j):
        w, tk = j
        e = w // 60 * 60                                                    # the last full minute before the window, and the one after it
        r = get("/markets/candlesticks", gap=0.26, market_tickers=",".join(tk), start_ts=e, end_ts=e + 120, period_interval=1, include_latest_before_start="true")
        num = lambda c, k: float(c.get(k, {}).get("close_dollars") or np.nan)
        o = []
        for m in r.get("markets", []):
            c = [(x["end_period_ts"], num(x, "yes_bid"), num(x, "yes_ask")) for x in m.get("candlesticks", [])]
            a, z = [x for x in c if x[0] <= e][-1:], c[-1:]
            if c:
                o.append((w, m["market_ticker"], *(a[0][1:] if a else (np.nan, np.nan)), *z[0][1:]))
        return o

    with ThreadPoolExecutor(4) as ex:
        r = [y for x in ex.map(one, jobs) for y in x]
    d = pd.DataFrame(r, columns="win leg bid ask bid1 ask1".split())
    d.to_parquet(out / "combo_legs.parquet")
    print(len(d), "leg quotes")


def fair(t: pd.DataFrame, q: pd.DataFrame) -> pd.DataFrame:
    Q = {(w, l): (b, a) for w, l, b, a in zip(q["win"], q["leg"], q["bid"], q["ask"])}
    Q1 = {(w, l): (b + a) / 2 for w, l, b, a in zip(q["win"], q["leg"], q["bid1"], q["ask1"])} if "bid1" in q else {}
    f, wide, ask, mv = [], [], [], []
    for w, ls in zip(t["win"], t["legs"]):
        p, s, k, d = 1.0, 0.0, 1.0, 0.0
        for l, side in ls:
            b, a = Q.get((w, l), (np.nan, np.nan))
            d = max(d, abs(Q1.get((w, l), np.nan) - (a + b) / 2)) if d == d else d
            b, a = (b, a) if side == "yes" else (1 - a, 1 - b)
            p, k, s = p * (a + b) / 2, k * a, max(s, a - b) if a == a else np.nan
        f.append(p), wide.append(s), ask.append(k), mv.append(d)
    return t.assign(fair=f, leg_spread=wide, all_asks=ask, moved=mv)


if __name__ == "__main__":
    out = Path(sys.argv[2])
    if sys.argv[1] == "legs":
        legs(out)
        sys.exit()

    part = "all" if "all" in sys.argv else "hold" if "hold" in sys.argv else "dev"
    t = load(out)
    t = t if part == "all" else t[(t["win"] >= CUT) if part == "hold" else (t["win"] < CUT)]
    print(f"{part}: {len(t):,} combo trades in {t['win'].nunique()} windows on {t['day'].nunique()} days; settled yes/no {t['pay'].notna().mean():.1%}; paid by YES buyers ${(t['yes'] * t['qty'])[t['taker'] == 'yes'].sum():,.0f}")
    print("  results:", t["result"].fillna("missing").value_counts().to_dict(), "| legs with a miss allowed:", f"{(t['allowed_leg_misses'].fillna(0).astype(float) > 0).mean():.1%}")
    q = pd.read_parquet(out / "combo_legs.parquet")
    t = fair(t, q)
    t["fee"] = 0.035 * t["yes"] * (1 - t["yes"])
    s = np.where(t["taker"] == "yes", 1, -1)                                # +1: the maker sold YES
    t["margin"], t["pnl"] = s * (t["yes"] - t["fair"]), s * (t["yes"] - t["pay"])
    t["risk"] = np.where(s == 1, 1 - t["yes"], t["yes"])
    t["w"] = np.minimum(t["qty"], 50 / t["risk"])                           # at most $50 of the maker's money on a trade
    t = t[t["pay"].notna() & t["fair"].notna() & (t["allowed_leg_misses"].fillna(0).astype(float) == 0)]
    t["stake"] = 1 - t["risk"]                   # what the taker put up

    def tab(x, by):
        o = []
        for k, y in x.groupby(by, observed=True):
            if len(y) < 40:
                continue
            m, sm, _ = cl(y["w"] * y["margin"], y["w"] * y["stake"], y["day"])
            p, sp, _ = cl(y["w"] * y["pnl"], y["w"] * y["stake"], y["day"])
            r, sr, n = cl(y["w"] * (y["pnl"] - y["fee"]), y["w"] * y["risk"], y["day"])
            e = (y["w"] * y["margin"]).sum() / (y["w"] * y["risk"]).sum()
            o.append(dict(zip(by if isinstance(by, list) else [by], k if isinstance(k, tuple) else (k,)), trades=len(y), combos=y["ticker"].nunique(), taker_usd=(y["w"] * y["stake"]).sum(), price=(y["w"] * y["yes"]).sum() / y["w"].sum(),
                          fair=(y["w"] * y["fair"]).sum() / y["w"].sum(), won=(y["w"] * y["pay"]).sum() / y["w"].sum(), margin=f"{m:+.1%} ({m / sm:+.1f})", real_hold=f"{p:+.1%} ({p / sp:+.1f})",
                          expected_on_risk=f"{e:+.2%}", real_on_risk_after_fee=f"{r:+.2%} ({r / sr:+.1f})"))
        return pd.DataFrame(o)

    pd.set_option("display.width", 260)
    f = lambda n, d: print("\n" + n + "\n" + d.to_string(index=False, float_format=lambda v: f"{v:,.4f}" if abs(v) < 1 else f"{v:,.0f}"))
    print("margin = maker's edge over the independence price, share of the taker's stake (t by day); real_hold = what the maker actually kept, same base; on_risk = share of the maker's own money")
    t["px"] = pd.cut(t["yes"], [0, .001, .01, .03, .1, .2, .4, .7, 1])
    t["legs_n"] = pd.cut(t["n"], [1, 2, 3, 4, 6, 10, 200], labels=["2", "3", "4", "5-6", "7-10", "11+"])
    y = t[t["taker"] == "yes"].copy()
    t["half"], y["half"] = (np.where(z["win"] < CUT, "Dec 1-16", "Dec 17-27") for z in (t, y))
    f("taker side", tab(t, "taker"))
    f("taker buys YES: period x same-game legs", tab(y, ["half", "same"]))
    f("the same, legs steady (no leg moved 2c+ across the trade's minute)", tab(y[y["moved"] < .02], ["half", "same"]))
    r = y[~y["same"]]
    d = r.groupby("day").apply(lambda z: pd.Series(dict(margin=(z["w"] * z["margin"]).sum() / (z["w"] * z["stake"]).sum(), kept=(z["w"] * z["pnl"]).sum() / (z["w"] * z["stake"]).sum())), include_groups=False)
    print("\ndifferent games, by day: margin over the legs' price is", f"{(d['margin'] > 0).mean():.0%} of days positive, mean {d['margin'].mean():.1%}, sd {d['margin'].std():.1%}; kept at the result sd {d['kept'].std():.1%}")
    g = pd.cut(r["margin"] / r["yes"], [-9, -.1, 0, .03, .06, .1, .2, .4, 1])
    print("share of different-game buys by the seller's margin (share of the price):", (r.groupby(g, observed=True)["w"].size() / len(r)).round(3).to_dict())
    f("taker buys YES, by same-game legs", tab(y, "same"))
    f("taker buys YES, by price", tab(y, "px"))
    f("taker buys YES, different games only, by legs", tab(y[~y["same"]], "legs_n"))
    f("taker buys YES, different games only, by price", tab(y[~y["same"]], "px"))
    f("taker buys YES, different games only, 3c-40c, by legs", tab(y[~y["same"] & y["yes"].between(.03, .4)], "legs_n"))
    t["size"] = pd.cut(t["qty"] * t["stake"], [0, 1, 5, 25, 100, 1e9])
    f("taker buys YES, different games, by the taker's stake in dollars", tab(t[(t["taker"] == "yes") & ~t["same"]], "size"))
    t.drop(columns=["legs"] + [c for c in t if str(t[c].dtype) == "category"]).to_parquet(out / f"combo_scored_{part}.parquet")
