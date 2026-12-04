"""Historical bracket sums from candles already on disk (descriptive; no fetching).

    python research/bracket_sums_hist.py

Weather: /var/tmp/kalshi_weather (KXHIGH* daily-high brackets, hourly candles, Aug-Nov 2026).
Index:   /var/tmp/kalshi_index (KXINX / KXNASDAQ100 daily-close ranges, 1-minute candles, Nov 2026).
At each candle time where every bracket of an event has a candle, with a 0.07 taker fee per contract (unrounded):
  yes margin = 1 - sum(ask + fee)                     (buy YES on every bracket; brackets are exhaustive)
  no margin  = sum over brackets with value of (bid - fee) - 1   (buy NO on every bracket with a bid; pays k - 1)
Candle closes are each market's last quote in the period, not one synchronous snapshot, and carry no sizes: a positive
margin here is an upper bound on what a live book would have shown.
"""
import numpy as np
import pandas as pd

F = 0.07


def sums(c: pd.DataFrame, m: pd.DataFrame, tcol: str, ev: str = "event") -> pd.DataFrame:
    n = m.groupby(ev).ticker.size().rename("n")
    x = c.merge(m[["ticker", ev]], on="ticker")
    x["ask_ok"] = (x.ask > 0) & (x.ask < 1)
    x["yes_c"] = x.ask + F * x.ask * (1 - x.ask)
    v = x.bid - F * x.bid * (1 - x.bid)
    x["no_v"] = np.where((x.bid > 0) & (v > 0), v, 0.0)
    g = x.groupby([ev, tcol]).agg(k=("ticker", "size"), ask_ok=("ask_ok", "sum"), yes=("yes_c", "sum"), no=("no_v", "sum"),
                                  legs=("no_v", lambda s: (s > 0).sum())).reset_index().merge(n, on=ev)
    g = g[g.k == g.n]
    g["yes_margin"] = np.where(g.ask_ok == g.n, 1 - g.yes, np.nan)
    g["no_margin"] = np.where(g.legs >= 2, g.no - 1, np.nan)
    return g


def show(name: str, g: pd.DataFrame, ev: str = "event") -> None:
    print(f"\n== {name}: {g[ev].nunique()} events, {len(g)} event-times with every bracket quoted")
    for side in ("yes", "no"):
        s = g[f"{side}_margin"].dropna()
        if s.empty:
            continue
        pos = g[g[f"{side}_margin"] > 0]
        print(f"  {side}: margin p50 {100*s.median():.2f}c p90 {100*s.quantile(.9):.2f}c p99 {100*s.quantile(.99):.2f}c max {100*s.max():.2f}c;"
              f" > 0 at {100*(s > 0).mean():.2f}% of times ({len(pos)}) on {pos[ev].nunique()} events; within 1c {100*(s > -0.01).mean():.2f}%")
        if len(pos):
            print("    top:", ", ".join(f"{r[ev]} {100*r[f'{side}_margin']:.1f}c" for r in pos.nlargest(5, f"{side}_margin").to_dict("records")))


if __name__ == "__main__":
    mw = pd.read_parquet("/var/tmp/kalshi_weather/markets.parquet")
    cw = pd.read_parquet("/var/tmp/kalshi_weather/candles.parquet")
    gw = sums(cw, mw, "ts")
    show("weather KXHIGH* (hourly)", gw)
    mi = pd.read_parquet("/var/tmp/kalshi_index/markets.parquet")
    mi = mi[mi.series.isin(["KXINX", "KXNASDAQ100"])].rename(columns={"event_ticker": "event"})
    ci = pd.read_parquet("/var/tmp/kalshi_index/candles.parquet")
    ci = ci[ci.ticker.isin(mi.ticker)]
    # 1-minute candles exist only in minutes with activity: carry each market's last quote forward within its event,
    # and treat a bracket with no candle yet as ask 0.01 / no bid (optimistic for the YES side, an upper bound).
    rows = []
    for ev, mk in mi.groupby("event"):
        x = ci[ci.ticker.isin(mk.ticker)]
        if x.empty:
            continue
        for col, fill in (("ask", 0.01), ("bid", 0.0)):
            w = x.pivot_table(index="ts", columns="ticker", values=col).reindex(columns=mk.ticker).ffill().fillna(fill)
            rows.append(w.stack().rename(col).reset_index().assign(event=ev, side=col))
    a = pd.concat(r for r in rows if r.side.iat[0] == "ask").drop(columns="side")
    b = pd.concat(r for r in rows if r.side.iat[0] == "bid").drop(columns=["side", "event"])
    gi = sums(a.drop(columns="event").merge(b, on=["ts", "ticker"]), mi, "ts")
    show("index daily ranges KXINX / KXNASDAQ100 (1-minute, carried forward)", gi)
