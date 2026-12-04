"""Walk-forward on the full history, split into before / after taker costs, at several fold counts."""
from pathlib import Path
import sys
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent   # the project folder
sys.path.insert(0, str(ROOT))
from copytrader import load_history
from database import TradeDB
import trader_scoring as ts

db = TradeDB(sys.argv[1])
matches, trades = load_history(db, None)
cfg = ts.ScoreConfig()
e = ts.copy_entries(trades, matches, cfg)
del trades
gross = e.assign(copy_ret=e["won"] / np.clip(e["copy_price"] - cfg.slippage, 0.01, None) - 1.0)
pm_net, pm_gross = ts.match_results(e), ts.match_results(gross)
print(f"entries {len(e):,}  wallet-matches {len(pm_net):,}  matches {pm_net['condition_id'].nunique():,}")
print(f"copy every buy: net {(e['copy_ret'] * e['dollars']).sum() / e['dollars'].sum():+.3f} dollar-weighted")
for folds in (3, 6):
    for mm in (20, 10):
        c = ts.ScoreConfig(min_matches=mm)
        net = ts.walk_forward(pm_net, c, folds)
        gr = ts.walk_forward(pm_gross, c, folds)
        t = pd.DataFrame({"fold": net["fold"],
                          "from": pd.to_datetime(net["test_from"], unit="s").dt.date,
                          "picked": net["selected"], "active": net["active_in_test"], "matches": net["matches"],
                          "net": net["selected_ret"].round(3), "t": net["t_stat"].round(2),
                          "gross": gr["selected_ret"].round(3), "field_gross": gr["field_ret"].round(3),
                          "field_net": net["field_ret"].round(3)})
        print(f"\n## folds={folds} min_matches={mm}", flush=True)
        print(t.to_string(index=False))
        print(f"mean net {t['net'].mean():+.3f}  mean gross {t['gross'].mean():+.3f}  "
              f"mean edge vs field {(t['net'] - t['field_net']).mean():+.3f}", flush=True)
