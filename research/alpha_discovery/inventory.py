"""The report's inventory table, straight from experiments.toml, with a reading of what each verdict settles.

    arch -x86_64 .venv/bin/python research/alpha_discovery/inventory.py > table.md

`settled` = the data were good enough to reject the idea at our costs; `open: ...` = the test ran out of data, or its instrument could not see the thing asked."""
import tomllib
from pathlib import Path

OPEN = {
    "alpha_trader_labels": "settled that the split exists; open whether it can be used", "alpha_pro_risk_model": "open: needs future matches", "hedged_quotes_dodge_forward": "open: from Dec 31, one look", "alpha_demand_map": "settled as a pattern, not a trade",
    "alpha_kalshi_combos": "settled for different games; open for same-game", "alpha_simple_quotes": "settled",
    "tennis_informed_flow": "open: seen after the fact, never recorded live", "pmus_paper_hold": "open: running to 1,000 matches or day 60", "pmus_prematch_paper": "open: running",
    "pmus_prematch_backtest": "open: history has no sizes, paper test running", "pmus_trader_real": "open: stops Dec 31 with the rebate", "pmus_trader_shadow": "open: as the real stage",
    "hedged_quotes": "open: no real resting order has tested the fills", "hedged_quotes_forward": "open: from Dec 28, one look", "hedged_quotes_shadow": "open: measures speed, not profit",
    "hedged_quotes_pause_forward": "open: from Dec 29, one look", "hedged_quotes_audit": "open: same fill question", "esports_quote_timing": "open: forward test running",
    "tennis_two_venue_quotes": "open: all recorded matches are used up", "hedged_quotes_transfer": "open for tennis only (t 1.8); NFL and college football too few games",
    "kalshi_mentions": "settled for base rates; rare-word NO is an untested lead", "kalshi_hourly_temperature": "settled for free data; a faster index feed untested",
    "pmus_reversal": "settled; skipping US-drop gaps has only 50 real fills", "orderflow_sports": "settled as a trade", "insider_buying_survivors": "open: no prices for delisted companies",
    "cef_discounts": "open: beats the funds, not index funds", "volatility_premium_timing": "open: 395 days is short", "sharp_book_arb": "open: the free odds feed covers too few matches",
    "pmus_maker_kalshi_anchor": "open: stopped at day 12.5 by a full disk", "pmus_maker_subsecond": "settled for one-sided quotes at this size", "pmus_maker_forward_markout": "settled for one-sided quotes at this size",
    "pmus_niche_leagues": "open for minor esports and darts (few, thin matches)", "kalshi_lag_real": "settled: about break-even", "kalshi_lag_backtest_90d": "settled by the forward tests",
    "kalshi_lag_underdog_floor": "settled: strategy retired", "pmus_backtest": "settled by the live price log", "pmus_price_rule": "settled for prices, not for results", "kalshi_pmus_nonsports": "open: US-only side seen afterwards, books thin",
    "pmus_sizing_study": "open: test t 2.0", "kalshi_prints_vs_quotes": "void", "tennis_favourites_backtest": "retracted", "tennis_favourites_forward": "void with the result it was built on"}
WORD = {"historical_backtest": "backtest", "simulated_fill": "simulated fills", "price_log": "price log"}
CENTS = {"descriptive": "describes, no verdict"}

if __name__ == "__main__":
    e = tomllib.load(open(Path(__file__).resolve().parents[2] / "experiments.toml", "rb"))["experiment"]
    print("| Experiment | Markets | Evidence | Tried | Verdict | What it settles | Result |\n|---|---|---|---|---|---|---|")
    for x in e:
        s = OPEN.get(x["id"], CENTS.get(x["status"], "settled"))
        r = x["summary"].replace("|", "\\|")
        print(f"| {x['title'].replace('|', '/')} (`{x['id']}`) | {', '.join(x['markets'])} | {WORD.get(x['evidence'], x['evidence'])} | {x.get('variants', '')} | {x['status'].replace('_', ' ')} | {s} | {r} |")
