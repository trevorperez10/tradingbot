# Kalshi / Sharp-Book Paper Arbitrage Bot

Paper-trading only. Compares devigged sharp sportsbook prices (mocked now, Pinnacle / The Odds API later)
to Kalshi ask books for esports and tennis, then logs simulated fills. Nothing here places real orders.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt   # setup
.venv/bin/python -m pytest -q                                           # all tests
.venv/bin/python -m pytest tests/test_engine.py -q                      # math only
.venv/bin/python paper_trader.py --seconds 600 --seed 0                 # simulated 10-min run (finishes in seconds)
.venv/bin/python paper_trader.py --realtime --seconds 120               # wall-clock run
.venv/bin/python paper_trader.py --seeds 50 --db seeds_50.db           # 50 seeds + cross-seed distribution (~1 min)
.venv/bin/python view_logs.py                                           # report on every run in paper_trades.db
.venv/bin/python view_logs.py --db seeds_50.db --last 10                # most recent N runs
.venv/bin/python view_logs.py --run <run_id> --run <run_id>             # specific runs
```

### `paper_trader.py` flags

| Flag | Default | Meaning |
|---|---|---|
| `--seconds` | 600 | Session length per seed |
| `--seed` / `--seeds` | 0 / 1 | Run seeds `seed .. seed+seeds-1`. With more than one, print the view_logs report for those runs |
| `--db` | `paper_trades.db` | SQLite file. Runs append, so use a fresh file per experiment |
| `--realtime` | off | Wall-clock sleeps instead of `SimClock` |
| `--bankroll` | 1000 | Starting cash per run. Kelly sizes off remaining cash |
| `--kelly` | 0.25 | Kelly multiplier |
| `--min-edge` | 0.04 | Fee-inclusive EV threshold |
| `--max-stake` | 50 | Hard dollar cap per order, fees included |
| `--max-ticker-exposure` | 50 | Open dollars per Kalshi market |
| `--latency-min` / `--latency-max` | 1.0 / 1.5 | Simulated order latency, seconds |
| `--events-per-sport` | 4 | Mock matches per sport |
| `--quote-noise` | 0.0 | Log-odds noise on the mock sharp quotes. 0 means the sharp book equals the truth |
| `--kalshi-lag` | 30 | Mock Kalshi lag time constant, seconds. Lower means less edge |
| `--no-settle` | off | Leave trades open at the end of the run |

### `view_logs.py` report

The output is markdown tables, readable raw in a terminal:
- **Overall**: trades, win rate vs expected (mean fair prob of the sides bought), cost, realized P&L vs expected P&L (sum of edge × cost), realized ROI vs expected edge, average fill price, average latency.
- **By run**: one row per run with seed, the same metrics, return on bankroll, max drawdown, signal fill rate, and how many signals were lost to latency.
- **Return distribution** (when there is more than one run): mean, std dev / variance, min / median / max, % of runs profitable, t-stat of the mean, and max drawdown (worst and mean).
- **By sport**.

Max drawdown is computed on bankroll + cumulative realized P&L in fill order. Mock runs settle everything at the end, so it is not a mark-to-market drawdown.

## Architecture

| Module | Role | Status |
|---|---|---|
| `engine.py` | Pure math: odds conversion, multiplicative devig, Kalshi fees, edge, fractional Kelly, book-walking sizing | done + tested |
| `mock_world.py` | Shared simulated truth: log-odds random walk + jumps; Kalshi belief lags it (OU pull); `settle()` draws winners | done + tested |
| `odds_client.py` | `SharpMarket` model, `OddsClient` protocol, `MockOddsClient`, `OddsApiClient` (The Odds API v4, h2h, decimal) | done; live API untested |
| `kalshi_client.py` | `KalshiMarket`/`OrderBook` models, `KalshiClient` protocol, `MockKalshiClient`, read-only `PublicKalshiClient` | done; live API untested |
| `paper_trader.py` | `PaperTrader`: scan, size, simulated latency, re-read book, re-size as a limit order, log; `settle_open` + `MockSettler`; `SimClock` | done + tested |
| `database.py` | `TradeDB` + `PaperTrade` model; SQLite `paper_trades` table, settlement, pandas export | done + tested |
| `database.py` (`runs`) | One row per run: seed, config JSON, signals/fills, skip reasons | done + tested |
| `metrics.py` | Pure pandas: `summarize`, `per_run`, `distribution`, `max_drawdown` | done + tested |
| `view_logs.py` | Markdown report; `--run`, `--last` filters; `report()` reused by `--seeds` | done + tested |

Data flows one way: clients -> `paper_trader` -> `engine` (pure) -> `database` -> `metrics` -> `view_logs`.
`engine.py` must stay free of I/O, clocks and randomness.

Mocks: build one `MockWorld(seed, clock=...)` and pass it to both `MockOddsClient` and `MockKalshiClient`. The world advances lazily to `clock()` whenever either client reads it. Tests drive it with `FakeClock` from `tests/conftest.py`. The mock Kalshi side has one YES market per outcome, and its tickers link back to sharp events through `event_id`/`outcome_index`. Real Kalshi markets have no such link yet, so a name-mapping layer is still needed.

Execution model (paper_trader): each signal draws its own latency in `latency_range`. Signals in one tick are in flight together, so they execute in arrival order. After the delay the book is re-read. The re-size takes only levels at or below the signal's worst fill price, spends at most the dollars committed at signal time, and keeps the signal-time fair value. A skipped signal is counted as `after_latency:<reason>`. Exposure is capped per ticker (`max_exposure_per_ticker`). Kelly sizes off remaining cash. Open trades and exposure are scoped to `run_id`, because mock event ids repeat across seeds. Each seed is split with `np.random.SeedSequence(seed).spawn(4)` into separate world / odds / Kalshi / latency streams, so a given seed reproduces exactly and neighbouring seeds don't share streams.

Kalshi orderbook gotcha: the API returns bids only. YES asks come from NO bids: `yes_ask = (100 - no_bid) / 100` (`yes_asks_from_no_bids`).

## Math conventions (engine.py)

- Prices are dollars on a $0.01 grid in [0.01, 0.99], with a $1.00 payout. Kalshi cents are divided by 100 at the client boundary.
- **Devig**: `fair_i = (1/d_i) / sum(1/d_j)`.
- **Fee**: `ceil(0.07 * C * P * (1-P))` to the cent, per fill. Sizing uses the unrounded per-contract fee. Then the final order is re-checked with rounded fees (`reason="fee_rounding"`).
- **Edge** = `fair / (price + fee_per_contract) - 1`, i.e. EV per dollar. `min_edge=0.04` means +4% EV after fees.
- **Kelly**: `f* = (q - c) / (1 - c)`, scaled by `kelly_multiplier=0.25`.
- **Sizing** (`size_order`): walk asks from cheapest up. Skip levels priced above the `min_edge` limit. Cap cumulative spend at quarter Kelly *at each level's cost*, then at `min(max_stake, bankroll)` including rounded fees. `SizingResult.reason` names the binding limit.

## Rules

- Change the math only together with tests. The randomized invariant test in `tests/test_engine.py` covers hard caps, depth and edge.
- Never add order-placement endpoints. Kalshi access stays read-only.
- Judge strategy changes across many seeds (`--seeds 50`), not single runs. Trades on the same match are correlated, so one run is noisy.
- Mock results are an upper bound. With `--quote-noise 0` the sharp book is the truth. Check changes under `--quote-noise 0.15 --kalshi-lag 10` as well.
