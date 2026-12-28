"""Descriptive event studies on the feature tables (questions fixed Dec 26 2026 before running; no pass rule, not a trading test).

    arch -x86_64 .venv/bin/python research/orderflow/extras.py OUT us|kalshi|esports

1. Withdrawal before trades: one side's displayed depth falls by half or more in 10s net of trades, while the mid has not moved and
   no trade happened in those 10s. Mid change toward the emptied side after 1s ... 900s. Control: depth HALVED BY TRADES.
2. After news: the mid moved >= 3c in 60s. Does it keep going or come back? Split by whether signed trades agreed with the move.
3. Thin markets: the same signals where fewer than 1 trade a minute happened. 4. Related soccer contracts: the three sides
   sum to >= 2c away from 100c. 5. Informed or not: after unusually large trades, split by whether the mid moved with them.
Rows overlap in time; errors cluster by event. All periods pooled, with train and test also shown separately for sign checks."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flow as F  # noqa: E402
import study as S  # noqa: E402

HS = (1, 5, 15, 60, 300, 900)


def show(d, name, m, sgn, fee):
    m = np.asarray(m) & np.isfinite(sgn)
    x, s = d[m], sgn[m]
    if len(x) < 100 or x["event"].nunique() < 10:
        S.say(f"  {name:52}{len(x):9,}  too few")
        return
    g = pd.factorize(x["event"])[0]
    c = [S.cl(100 * s * x[f"y{h}"].to_numpy(float), np.ones(len(x)), g) for h in HS]
    cost = 100 * (x["spread"] / 2 + fee * x["mid"] * (1 - x["mid"])).mean()
    early = (x["start_ts"] < S.VAL0).to_numpy()
    half = [100 * (s * x["y60"].to_numpy(float))[k].mean() if k.any() else np.nan for k in (early, ~early)]
    S.say(f"  {name:52}{len(x):9,}{x['event'].nunique():6}" + "".join(f"{q['r']:+7.2f} ({q['t']:+5.1f})" for q in c) + f"{cost:7.2f}   {half[0]:+.2f} / {half[1]:+.2f}")


def main():
    out, v = Path(sys.argv[1]), sys.argv[2]
    d = pd.read_parquet(out / f"table_{v}.parquet")
    fee = 0.07 if v == "kalshi" else 0.0695
    d = d[d["t"] >= d["start_ts"]].reset_index(drop=True)
    f = {k: d[k].to_numpy(float) for k in ("withdraw", "withdraw_quote", "ret10", "ret60", "tfi10", "tfi60", "n60", "v60", "sumdev", "big", "imb1", "gap")}
    S.say(f"\n{v.upper()} in play: mid change in cents after " + " / ".join(f"{h}s" for h in HS) + " (t by event); cost to cross; 60s change train / later")
    half = np.log(2)
    still, none = np.abs(f["ret10"]) < 0.001, f["tfi10"] == 0
    S.say("1. Depth halved in 10s, mid unchanged (sign: toward the side that emptied)")
    show(d, "pulled, no trade in those 10s", (np.abs(f["withdraw_quote"]) >= half) & still & none, np.sign(f["withdraw_quote"]), fee)
    show(d, "pulled by 4x or more, no trade", (np.abs(f["withdraw_quote"]) >= 2 * half) & still & none, np.sign(f["withdraw_quote"]), fee)
    show(d, "pulled, trades happened too", (np.abs(f["withdraw_quote"]) >= half) & still & ~none, np.sign(f["withdraw_quote"]), fee)
    show(d, "halved mostly by trades", (np.abs(f["withdraw"]) >= half) & (np.abs(f["withdraw_quote"]) < half / 2) & still, np.sign(f["withdraw"]), fee)
    S.say("2. The mid moved >= 3c in 60s (sign: direction of the move)")
    mv, sg = np.abs(f["ret60"]) >= 0.03, np.sign(f["ret60"])
    show(d, "all", mv, sg, fee)
    show(d, "trades agreed with the move", mv & (sg * f["tfi60"] > .3), sg, fee)
    show(d, "trades went against it", mv & (sg * f["tfi60"] < -.3), sg, fee)
    show(d, "no trades at all", mv & (f["n60"] == 0), sg, fee)
    show(d, ">= 10c", np.abs(f["ret60"]) >= .1, sg, fee)
    S.say("3. Thin: under 1 trade a minute (sign: the signal's)")
    thin = f["n60"] < 1
    show(d, "best-price imbalance beyond 80%", thin & (np.abs(f["imb1"]) > .8), np.sign(f["imb1"]), fee)
    show(d, "gap to the other venue >= 2c", thin & (np.abs(np.nan_to_num(f["gap"])) >= .02), np.sign(f["gap"]), fee)
    show(d, "gap >= 2c and imbalance agree, all markets", (np.abs(np.nan_to_num(f["gap"])) >= .02) & (f["gap"] * f["imb1"] > 0) & (np.abs(f["imb1"]) > .5), np.sign(f["gap"]), fee)
    if (f["sumdev"] != 0).any():
        S.say("4. Soccer: the three sides sum to 2c+ away from 100 (sign: toward 100)")
        show(d, "2c+", np.abs(f["sumdev"]) >= .02, np.sign(f["sumdev"]), fee)
        show(d, "4c+", np.abs(f["sumdev"]) >= .04, np.sign(f["sumdev"]), fee)
    S.say("5. Unusually large trades in the last 60s (sign: the trades')")
    b = np.abs(f["big"]) >= 1
    show(d, "all", b, np.sign(f["big"]), fee)
    show(d, "mid moved with them", b & (f["big"] * f["ret60"] > 0) & (np.abs(f["ret60"]) >= .005), np.sign(f["big"]), fee)
    show(d, "absorbed, mid unchanged", b & (np.abs(f["ret60"]) < .005), np.sign(f["big"]), fee)
    (out / f"report_extras_{v}.txt").write_text("\n".join(S.OUT_LINES) + "\n")


if __name__ == "__main__":
    main()
