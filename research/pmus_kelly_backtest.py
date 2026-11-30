"""Quarter-Kelly sizing on the Polymarket US hold-to-the-end history (Nov 28 2026). Descriptive, no pass rule: the
sizing was chosen after the first real session, so this shows what it would have done, not a test of it.

    .venv/bin/python research/pmus_kelly_backtest.py /var/tmp/pmus_hist /var/tmp/lag_esports

Same buys as research/pmus_cap_backtest.py (matches up to Nov 7, 60s fill I; 70s beside it). Like the live trader:
one team per match (the first team bought is the only one bought), $5 an order, $20 a match, equity = bankroll +
settled P&L, cash limits. History has no sizes, so every order is assumed to fill in full (real orders filled ~30% of
what they asked for in the first session). A match's result is taken as known 3h after its start.
  flat  : $5 an order until the $20 cap (the first real session)
  kelly : quarter Kelly on the match position, f* = (fair - cost) / (1 - cost), minus what it holds, <= $5 an order
"""
import math, sys
import numpy as np, pandas as pd
sys.path.insert(0, "research")
import pmus_cap_backtest as C

RESULT_AFTER_S = 3 * 3600


def run(y, mode, bank, order_usd=5.0, match_cap=20.0, kelly=0.25):
    held, used, out, waiting = {}, {}, [], []
    settled, open_usd = 0.0, 0.0
    for b in y.itertuples():
        for w in [w for w in waiting if w[0] <= b.t]:
            waiting.remove(w); settled += w[1]; open_usd -= w[2]
        if held.get(b.m, b.j) != b.j:
            continue
        equity = bank + settled
        if mode == "flat":
            usd = order_usd
        else:
            fstar = max((b.fair - b.cost) / (1 - b.cost), 0.0)
            usd = min(order_usd, kelly * fstar * equity - used.get(b.m, 0.0))
        usd = min(usd, match_cap - used.get(b.m, 0.0), equity - open_usd)
        n = math.floor(max(usd, 0.0) / b.cost + 1e-9)          # whole contracts, as the trader sends
        if n < 1:
            continue
        cost, pnl = n * b.cost, n * b.won - n * b.cost
        held[b.m] = b.j; used[b.m] = used.get(b.m, 0.0) + cost; open_usd += cost
        waiting.append((b.start_ts + RESULT_AFTER_S, pnl, cost))
        out.append((b.m, b.t, b.start_ts, b.ask, cost, pnl))
    return pd.DataFrame(out, columns=["m", "t", "start_ts", "ask", "cost", "pnl"])


def summary(d, name, bank):
    g = d.groupby("m").agg(cost=("cost", "sum"), pnl=("pnl", "sum"), st=("start_ts", "first")).sort_values("st")
    r = g.pnl.sum() / g.cost.sum(); se = math.sqrt(((g.pnl - r * g.cost) ** 2).sum()) / g.cost.sum()
    eq = bank + g.pnl.cumsum(); dd = float((eq.cummax().clip(lower=bank) - eq).max())
    day = g.groupby(pd.to_datetime(g.st, unit="s", utc=True).dt.floor("D")).pnl.sum()
    first25 = next((i + 1 for i, v in enumerate(g.pnl.cumsum()) if v <= -25), None)
    mo = g.groupby(pd.to_datetime(g.st, unit="s", utc=True).dt.strftime("%b")).pnl.sum()
    return {"sizing": name, "bankroll": bank, "matches": len(g), "bought": round(g.cost.sum()), "$/match": round(g.cost.mean(), 2),
            "P&L": round(g.pnl.sum(), 2), "ROI": f"{r:+.1%}", "± SE": f"{se:.1%}", "t": round(r / se, 2),
            "end equity": round(bank + g.pnl.sum(), 2), "swing/match": round(g.pnl.std(), 2), "worst day": round(day.min(), 2),
            "max drawdown": round(dd, 2), "-$25 first hit at match": first25 or "never",
            "by month": ", ".join(f"{k} {v:+.0f}" for k, v in mo.reindex(["Sep", "Oct", "Nov"]).dropna().items()), "avg price": round(float((d.ask * d.cost).sum() / d.cost.sum()), 3)}


def main(U, H):
    pd.set_option("display.width", 260); pd.set_option("display.max_colwidth", 60)
    for off in (60, 70):
        y = C.buys(U, H, off, "I")
        rows = [summary(run(y, "flat", 118.11), "flat $5, $20/match (first session)", 118.11),
                summary(run(y, "kelly", 118.11), "quarter Kelly, $5/order, $20/match (now)", 118.11),
                summary(run(y, "kelly", 1000.0), "quarter Kelly, same caps", 1000.0),
                summary(run(y, "kelly", 1000.0, order_usd=1e9, match_cap=1e9), "quarter Kelly, no caps", 1000.0)]
        print(f"\noffset {off}s, fill I: {len(y)} buys on {y.m.nunique()} matches, "
              f"{pd.to_datetime(y.t.min(), unit='s').date()} to {pd.to_datetime(y.t.max(), unit='s').date()}")
        print(pd.DataFrame(rows).set_index("sizing").T.to_string())


if __name__ == "__main__":
    main(*sys.argv[1:3])
