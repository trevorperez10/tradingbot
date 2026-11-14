"""How much money the lag strategy can hold: replay the live rules at several bankrolls over the logged quotes.

    python research/capacity.py [--db lag_trades_server.db] [--since 2026-11-12T04:00]

Caps scale with the bankroll (the live bot's $50 per order / $50 per market at $1,000 = 5%). Each bankroll is run
three ways:
  - "top"            fills see only the best ask's size, and the same contracts can fill again on later ticks
                     (the standard replay; fine at $1k, optimistic when the bot wants more than the book has);
  - "top, consumed"  contracts taken at an ask stay gone while that ask is unchanged;
  - "2c, consumed"   plus the contracts within 2c of the best ask, priced at ask + 2c.
"consumed" is the honest number for large bankrolls. Each session (one a day on the server) is its own account.
"""
import argparse, math, sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np
import pandas as pd
from database import TradeDB
from lag_replay import BOT, simulate

p = argparse.ArgumentParser()
p.add_argument("--db", default=str(ROOT / "lag_trades_server.db"))
p.add_argument("--since", default="2026-11-12T04:00", help="sessions starting at or after (UTC): the current rules")
p.add_argument("--bankrolls", default="250,500,1000,2000,5000,10000,25000")
a = p.parse_args()
since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc).timestamp()

db = TradeDB(a.db)
runs = db.lag_sessions_df()
runs = runs[runs.start >= since]
parts = []
for r in runs.run_id:
    q = db.lag_quotes_df(run_id=r)
    parts.append(q[q.in_play == 1])                # signals are in-play only; keeps memory down
quotes = pd.concat(parts, ignore_index=True)
del parts
from kalshi_client import KalshiRestClient
from lagtrader import fetch_results
results = fetch_results(db, KalshiRestClient(), list(quotes.ticker.unique()))   # cached ones aren't refetched
days = (quotes.ts.max() - quotes.ts.min()) / 86400
tk = quotes.ticker.unique()
print(f"{len(runs)} sessions since {a.since}, {days:.1f} days, {len(quotes):,} in-play quotes, "
      f"{quotes.event_id.nunique()} matches, {sum(results.get(t) in ('yes', 'no') for t in tk)} of {len(tk)} "
      "markets resolved\n")

rows = []
for b in [float(x) for x in a.bankrolls.split(",")]:
    base = replace(BOT, bankroll=b, max_stake=0.05 * b, max_ticker_usd=0.05 * b)
    for label, v in [("top", base), ("top, consumed", replace(base, consume=True)),
                     ("2c, consumed", replace(base, consume=True, depth="2c"))]:
        t = simulate(quotes, results, v)
        done = t[t.exit != "open"]
        pm = done.groupby("event_id").pnl.sum()
        cost = done.cost.sum()
        rows.append({"bankroll": int(b), "depth": label, "fills": len(done), "matches": len(pm),
                     "deployed": cost, "deployed/day": cost / days, "pnl": done.pnl.sum(),
                     "pnl/day": done.pnl.sum() / days, "roi": done.pnl.sum() / cost if cost else math.nan,
                     "exp_edge": (done.edge * done.cost).sum() / cost if cost else math.nan,
                     "t": pm.mean() / (pm.std() / math.sqrt(len(pm))) if len(pm) > 2 else math.nan,
                     "avg_fill_usd": done.cost.mean() if len(done) else math.nan,
                     "turnover": cost / b / days})
        print(f"  {int(b):>6} {label:<14} fills {len(done):>5}  deployed ${cost:>9,.0f}  pnl ${done.pnl.sum():>8,.0f}",
              flush=True)
out = pd.DataFrame(rows)
pd.set_option("display.width", 220)
fmt = out.copy()
for c in ("deployed", "deployed/day", "pnl", "pnl/day", "avg_fill_usd"):
    fmt[c] = fmt[c].map(lambda x: f"${x:,.0f}" if abs(x) >= 10 else f"${x:,.2f}")
for c in ("roi", "exp_edge"):
    fmt[c] = fmt[c].map(lambda x: f"{x:+.1%}")
fmt["t"] = fmt["t"].round(2)
fmt["turnover"] = fmt["turnover"].map(lambda x: f"{x:.2f}x/day")
print()
print(fmt.to_string(index=False))
out.to_csv("/var/tmp/capacity_last.csv", index=False)
