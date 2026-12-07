"""Run the frozen Nov 23 forward test (lag_replay.forward_test, unchanged) and record its verdict. Dec 4 2026.

    python research/lag_forward_verdict.py DB          # DB: lag quotes since Nov 22 21:00 UTC + market_results

The frozen rule (lag_replay.py, FORWARD_FROM) says the verdict comes "once the live rules' replay has 150 settled test
matches". forward_test() itself scores every test match in the DB it is given, so run on today's data it would judge
on far more matches than the rule names. This script reports both, without changing the frozen code:
  RULE   matches cut at the 150th settled replay match, ordered by match start (the rule as written; results are known
         now for every one of them, a little more than at the time);
  ALL    every test match to date (what `lag_replay.py --forward` prints today), for information.
Memory: only the columns the replay reads are loaded (13M rows).
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import lag_replay as L  # noqa: E402
from database import TradeDB  # noqa: E402

COLS = ["run_id", "ts", "ticker", "event_id", "outcome_index", "in_play", "fair_prob", "poly_spread", "poly_last",
        "kalshi_ask", "ask_size", "ask_size_2c", "kalshi_bid", "edge", "start_ts"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("db")
    ap.add_argument("--no-fetch", action="store_true")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    db = TradeDB(a.db)
    from_ts = datetime.fromisoformat(L.FORWARD_FROM).replace(tzinfo=timezone.utc).timestamp()
    have = {r[1] for r in db.conn.execute("PRAGMA table_info(lag_quotes)")}
    quotes = db.lag_quotes_df(since_ts=from_ts - 3 * 3600, columns=[c for c in COLS if c in have])
    asks = db.lag_minute_asks_df(since_ts=from_ts - 3 * 3600)
    tickers = sorted(set(quotes["ticker"]) | set(asks["ticker"]))
    if a.no_fetch:
        results = db.results()
    else:
        from kalshi_client import KalshiRestClient
        from lagtrader import fetch_results
        results = fetch_results(db, KalshiRestClient(), tickers)
    asks["result"] = asks["ticker"].map(results)
    print(f"{len(quotes):,} quotes, {quotes['event_id'].nunique()} matches, "
          f"{sum(results.get(t) in ('yes', 'no') for t in tickers)} of {len(tickers)} markets resolved\n")

    starts = L.match_starts(quotes)
    test = starts[starts >= from_ts]
    bot = L.simulate(quotes[quotes["event_id"].isin(test.index)], results, L.BOT)
    settled = bot[bot["exit"] != "open"]["event_id"].unique()
    order = test.reindex(settled).sort_values()
    if len(order) >= L.FORWARD_MIN_MATCHES:
        cut = order.iloc[L.FORWARD_MIN_MATCHES - 1]
        keep = set(test[test <= cut].index)
        drop = set(test.index) - keep
        print(f"RULE: test matches starting up to {datetime.fromtimestamp(cut, timezone.utc):%Y-%m-%d %H:%M} UTC "
              f"(the {L.FORWARD_MIN_MATCHES}th settled replay match)")
        print(L.forward_report(L.forward_test(quotes[~quotes["event_id"].isin(drop)], asks[~asks["event_id"].isin(drop)],
                                              results, from_ts)))
    else:
        print(f"RULE: only {len(order)} settled replay matches; keep collecting")
    print("\nALL: every test match to date (information)")
    print(L.forward_report(L.forward_test(quotes, asks, results, from_ts)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
