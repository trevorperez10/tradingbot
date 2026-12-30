# Kalshi / Sharp-Book Paper Arbitrage Bot

Paper-trading only. Compares devigged sharp sportsbook prices (OddsPapi: Pinnacle, then a fallback median; or mocks)
to Kalshi ask books for esports and tennis, then logs simulated fills. A second strategy (`copytrader.py`) finds
copyable esports traders from public Polymarket fills and paper-copies them on Kalshi and Polymarket US. Nothing here
places real orders.

## Commands

```bash
python3 -m venv .venv && .venv/bin/pip install -U pip && .venv/bin/pip install --only-binary=cryptography -r requirements-dev.txt   # setup (old pip tries to build cryptography from source)
.venv/bin/python -m pytest -q                                           # all tests
.venv/bin/python -m pytest tests/test_engine.py -q                      # math only
.venv/bin/python paper_trader.py --seconds 600 --seed 0                 # simulated 10-min run (finishes in seconds)
.venv/bin/python paper_trader.py --realtime --seconds 120               # wall-clock run
.venv/bin/python paper_trader.py --seeds 50 --db seeds_50.db           # 50 seeds + cross-seed distribution (~1 min)
ODDSPAPI_API_KEY=... caffeinate -i .venv/bin/python sweep.py --games cs2 dota2 --hours 24   # full-day sweep, Pinnacle + fallback (~4 OddsPapi requests per game)
.venv/bin/python sweep.py --grade                                       # settle what has resolved, report by price source (free)
ODDSPAPI_API_KEY=... .venv/bin/python paper_trader.py --live --games cs2 --seconds 3600   # 1h live esports paper session (~9 OddsPapi requests)
.venv/bin/python paper_trader.py --settle-live                          # later: settle open live trades from Kalshi results (free)
.venv/bin/streamlit run dashboard.py                                   # dashboard at http://localhost:8501 (reads paper_trades.db)
DASHBOARD_DB=seeds_50.db .venv/bin/streamlit run dashboard.py          # open a different DB by default
cd web && npm install && npm run build && cd ..                         # build the web dashboard (Node 20, laptop only)
TB_PMUS_DB=pmus.db .venv/bin/uvicorn webapi.app:app --port 8502         # web dashboard (read-only API + built app) at http://localhost:8502
ODDSPAPI_API_KEY=... .venv/bin/streamlit run dashboard.py              # enables the live Coverage scan button
ODDSPAPI_API_KEY=... .venv/bin/python coverage.py --games cs2           # record a matcher coverage scan (~2 OddsPapi requests)
.venv/bin/python copytrader.py backfill --days 30                       # Polymarket esports history -> copytrade.db (free, ~1-2h for 30 days)
.venv/bin/python copytrader.py rank --delay 60                          # score wallets on delayed, fee-paying copies
.venv/bin/python copytrader.py follow --seconds 3600                    # paper-copy on Kalshi + Polymarket US (free; --no-polyus for Kalshi only)
.venv/bin/python copytrader.py settle                                   # settle copy trades from Kalshi / Polymarket US results
.venv/bin/python polymarket_us.py --games cs2 dota2                     # Polymarket US esports markets + best prices (free)
caffeinate -i .venv/bin/python lagtrader.py --seconds 3600              # in-play Kalshi vs Polymarket-mid paper test -> lag_trades.db (free)
.venv/bin/python lagtrader.py --grade                                   # settle, then score fills + every logged quote by edge band
.venv/bin/python lagtrader.py --sport tennis --db lag_tennis.db --min-side-fair 0.65   # same test on ATP/WTA + Challengers
.venv/bin/python lag_replay.py                                          # replay the variant grid over logged quotes, train/test holdout
deploy/deploy.sh root@HOST                                              # install / update the always-on server copy of the lag test
deploy/status.sh root@HOST                                              # is it running, quotes and fills per run
deploy/pull_db.sh root@HOST                                             # snapshot the server DB to ./lag_trades_server.db
.venv/bin/python pmus_logger.py --seconds 3600 --db pmus.db             # log Polymarket US vs global prices (free, read-only)
.venv/bin/python arb_logger.py --report --db arb.db                     # Kalshi + Polymarket US arbitrage depth log (server: arb-logger)
.venv/bin/python pmus_logger.py --report --db pmus.db                   # progress against the fixed rule
.venv/bin/python mm_logger.py --report --db mm.db                       # sub-second maker-test log (server: mm-logger)
.venv/bin/python mm_sim.py --db mm.db --pmus-db pmus.db                 # resting-order test: cell table + fixed verdict
.venv/bin/python mm_forward.py --db mm.db --pmus-db pmus.db             # maker forward check on 30-min markouts (read-only)
.venv/bin/python mm_live.py --db mm_live.db --pmus-db pmus.db           # maker pilot, SHADOW (server: mm-live.service, installed, not enabled)
.venv/bin/python mm_live.py --hedged --db mm_hedged.db --pmus-db pmus.db   # two-sided hedged quoting, SHADOW only (refuses --real-money)
.venv/bin/python depth_logger.py --report --db depth.db                   # global order book depth log (server: depth-logger)
.venv/bin/python mm_live.py --db mm_live.db --report                    # maker pilot: actions, request rate, fills, P&L by mode
.venv/bin/python mmk_logger.py --report --db mmk.db                     # Kalshi-anchored maker log (server: mmk-logger)
.venv/bin/python mmk_sim.py --db mmk.db                                 # Kalshi-anchored maker test: cells + fixed verdict
.venv/bin/python polymarket_client.py --games cs2 --closed --days 2     # list Polymarket matches (free)
.venv/bin/python view_logs.py                                           # report on every run in paper_trades.db
.venv/bin/python experiments.py [--check]                              # experiment registry: verdicts, evidence, multiple testing; --check verifies rule hashes
ODDS_API_KEY=... .venv/bin/python odds_client.py --list-sports [--all]  # The Odds API sport keys (free call). It has NO esports (checked Nov 2026)
ODDSPAPI_API_KEY=... .venv/bin/python oddspapi_client.py                # OddsPapi quota (unmetered)
ODDSPAPI_API_KEY=... .venv/bin/python oddspapi_client.py --sample cs2   # live Pinnacle esports sample (costs 2 requests)
.venv/bin/python kalshi_client.py --discover [--all-series] [--series KXLOLGAME]  # live match-winner series / events / tickers
.venv/bin/python kalshi_client.py --discover --balance                  # + portfolio balance (needs Kalshi credentials)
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
| `games.py` | `detect_game()` from league names, Odds API sport keys and Kalshi tickers (lol / cs2 / valorant / dota2) | done + tested |
| `odds_client.py` | `SharpMarket` (now with `start_time`, `sport_key`), `MockOddsClient`, `OddsApiClient` (`from_env` discovers esports keys, per-key cache `min_refresh_s`, quota headers), `ChainedOddsClient` fallback, `combine_lines` / `CompositeOddsClient` (Pinnacle, else median of other books), `BudgetedOddsClient`, `--list-sports` CLI | done; tested with recorded-shape fixtures, not live |
| `oddspapi_client.py` | `OddsPapiClient`: Pinnacle esports moneylines (LoL / CS2 / Dota 2 / Valorant) as `SharpMarket`. Fixtures cached 1h, `/odds-by-tournaments` (3 tournaments per call) cached 5 min, 1s cooldown, `max_requests` cap, unmetered `account()`. `OddsPapiHistory` prices fixtures from free `/historical-odds` | done; tested with doc-shaped fixtures, not live |
| `kalshi_client.py` | `KalshiAuth` (RSA-PSS signing), `KalshiRestClient` (series → events → `KalshiEvent`, order books, read-only balance/positions, 429/5xx retry), `OrderbookStream` (WebSocket snapshot + deltas, seq-gap check), `MockKalshiClient`, `--discover` CLI | done; tested with fixtures, not live |
| `paper_trader.py` | `PaperTrader`: scan, size, simulated latency, re-read book, re-size as a limit order, log; `settle_open` + `MockSettler`; `SimClock` | done + tested |
| `database.py` | `TradeDB` + `PaperTrade` model; SQLite `paper_trades` table, settlement, pandas export | done + tested |
| `database.py` (`runs`) | One row per run: seed, config JSON, signals/fills, skip reasons | done + tested |
| `matcher.py` | Esports entity resolution: `NameMatcher` (normalize + alias table + rapidfuzz), `EventResolver` links `SharpEvent`s to `KalshiEvent`s and outputs linked `KalshiMarket`s | done + tested |
| `live.py` | `LiveSession`: budgeted OddsPapi loop (quota check, then retarget in-window matches, then one odds call) behind a 1.5s Kalshi order-book loop. `settle_live_trades` settles from Kalshi market results. Writes `feed_status` and a matcher scan per sharp check | done + tested; one live run crashed on an unhandled Kalshi timeout (since fixed), no full live hour completed yet |
| `sweep.py` | `DailySweep`: 24h window priced from free history, Kalshi polled every 5s, each signal re-priced before it counts, trading stops before each match starts. `grade_report` splits results by price source | done + tested (simulated) |
| `coverage.py` | Matcher coverage scans: live Kalshi match-winner events vs sharp markets → `match_scans` / `match_results` (per-event status, score, reason code, counterpart) | done + tested |
| `dashboard.py` | Streamlit: Performance (KPIs, cumulative P&L, per-run returns), Trades (open exposure vs cash, filterable trade log), Coverage & matcher (coverage by game, reason codes, both sides' events), sidebar controls to run simulations and live scans | done + tested (AppTest) |
| `polymarket_client.py` | `PolymarketClient`: Gamma esports moneyline matches (`PolyMatch`, series ids in `POLY_SERIES`) and Data API v2 fills with wallets (`PolyTrade`), cursor paging, 429 retry | done; tested with live-shaped fixtures, checked live |
| `trader_scoring.py` | Pure pandas: price each leader buy at the follower's delay, hold-to-resolution copy return with Kalshi fees, per-match aggregation, train/test qualification, delay decay curve | done + tested |
| `polymarket_us.py` | `PolyUsClient`: read-only Polymarket US (CFTC DCM) esports match-winner events as `KalshiEvent`, order books as `OrderBook` (short side = 1 - long bids), settlement as Kalshi-style `result`. Book cache + 429 cooldown | done + tested; checked live |
| `copytrader.py` | `backfill` / `rank` / `follow` / `settle` CLI. `CopyFeed` turns leader buys into one-sided `SharpMarket`s, `CopyKalshi` exposes only the copied side's linked market on a venue, `CopySession` runs one unchanged `PaperTrader` per venue (`<run>` Kalshi, `<run>-pmus` Polymarket US) | done + tested; both venues traded in 4-min live checks, no live follow hour yet |
| `lagtrader.py` | Live paper test: Polymarket CLOB mid as fair value vs batched Kalshi in-play books, PaperTrader with a max-edge cap, every comparison in `lag_quotes`, `--grade` scores fills and the whole quote set | done + tested; first 3-min live check ok |
| `lag_replay.py` | Offline variant grid over `lag_quotes`: same execution rules as the bot, train/test split by match, pick on train t-stat, report test | done + tested; needs more settled data |
| `executor.py` | Demo-exchange executor: `DemoTrader` (signed V2 IOC create, balance, fills; demo hosts only), `DemoExecutor` (PaperTrader hook: shadow decides, then the same order goes to demo, logged in `demo_orders`; stop file, daily cap, error breaker, no POST retry), `reconcile`, CLI `check` / `smoke` / `reconcile` | done + tested; **on the server in demo mode since Nov 15 2026** |
| `mm_logger.py` / `mm_sim.py` | Sub-second Polymarket US + global WebSocket log (every best-price change, every US trade with taker side) and the resting-order (maker) simulation with a rule fixed before the first row | done + tested; on the server since Dec 2 2026 |
| `mmk_logger.py` / `mmk_sim.py` | Kalshi-anchored maker test: Kalshi books (~1s REST polls) + the Polymarket US socket on arb_logger's links (tennis, US sports, soccer, esports control), and the same simulation as mm_sim with Kalshi's mid as the fair, rule fixed before the first row | done + tested; on the server since Dec 3 2026 |
| `arb_logger.py` | Read-only Kalshi + Polymarket US arbitrage depth log, esports + tennis / NBA / college / NHL / NFL / soccer, pre-match and in-play: at each episode (pair < $1 after fees, 2 rounds) reads both books, `arb_eps` / `arb_links` in `arb.db` | done + tested; on the server since Nov 30 2026 (all sports since Dec 1) |
| `pmus_logger.py` / `pmus_score.py` / `pmus_paper.py` / `pmus_quick.py` | Read-only Polymarket US vs global price log (1.5s) with a pass rule fixed before the first row; `PmusDB` (`pmus.db`), scoring, report. No account, no orders | done + tested; on the server since Nov 25 2026 |
| `shadow.py` | Shadow mode: for each paper signal, the order a live bot would send (Create Order V2, IOC bid), live risk limits, simulated IOC fill on the book at arrival, `shadow_orders` log + settlement. No network code | done + tested; live on the server from Nov 14 2026 |
| `metrics.py` | Pure pandas: `summarize`, `per_run`, `distribution`, `max_drawdown` | done + tested |
| `experiments.py` + `experiments.toml` | Registry of every experiment (Dec 4 2026): rule fingerprint, evidence level, variants tried, verdict, what runs on it now; summary with a multiple-testing view | done + tested |
| `view_logs.py` | Markdown report; `--run`, `--last` filters; `report()` reused by `--seeds` | done + tested |

Data flows one way: clients -> `paper_trader` -> `engine` (pure) -> `database` -> `metrics` -> `view_logs`.
`engine.py` must stay free of I/O, clocks and randomness.

Mocks: build one `MockWorld(seed, clock=...)` and pass it to both `MockOddsClient` and `MockKalshiClient`. The world advances lazily to `clock()` whenever either client reads it. Tests drive it with `FakeClock` from `tests/conftest.py`. The mock Kalshi side has one YES market per outcome, and its tickers link back to sharp events through `event_id`/`outcome_index`. Real Kalshi markets are linked by `matcher.py`.

Execution model (paper_trader): each signal draws its own latency in `latency_range`. Signals in one tick are in flight together, so they execute in arrival order. After the delay the book is re-read. The re-size takes only levels at or below the signal's worst fill price, spends at most the dollars committed at signal time, and keeps the signal-time fair value. A skipped signal is counted as `after_latency:<reason>`. Exposure is capped per ticker (`max_exposure_per_ticker`). Kelly sizes off remaining cash. Open trades and exposure are scoped to `run_id`, because mock event ids repeat across seeds. Each seed is split with `np.random.SeedSequence(seed).spawn(4)` into separate world / odds / Kalshi / latency streams, so a given seed reproduces exactly and neighbouring seeds don't share streams.

Matcher safety rules (matcher.py), which keep it from linking the wrong market:
- Scores run 0–100 and the default threshold is 85. Both teams must clear it.
- If the swapped orientation also clears it, the event is rejected (`ambiguous_orientation`).
- Roster qualifiers (Academy, NXT, Rising, fe, ...) must agree exactly.
- Names of 3 characters or fewer (T1, TL, KT) match only exactly or through the alias table.
- Two different alias-table teams always score 0.
- Game and start time must agree when both sides know them.
- Exactly one candidate may survive, and a Kalshi event claimed by two sharp events rejects both.
- Every rejection has a `reason`. A team the matcher refuses to link (e.g. "Movistar KOI" vs "KOI") is fixed by adding an alias in `DEFAULT_ALIASES` or a JSON file (`NameMatcher.with_alias_file`), never by lowering the threshold.
- Feed Kalshi's per-side label (`yes_sub_title`) as `KalshiOutcome.label`, not the full question text.
- Kalshi game detection uses exact series-ticker prefixes from `KALSHI_SERIES_GAMES`.

Live credentials (environment only, never committed or printed):
- `ODDSPAPI_API_KEY`: OddsPapi, the esports sharp source. Every metered call costs one request, including 4xx/5xx. The free tier is about 250 requests a month, enough to verify the integration but not to poll live. Watch `/account` (free). CS2 was checked live (Nov 2026): market 171 with outcomes 171/172 gave real Pinnacle prices, and all 3 priced fixtures linked to the right `KXCS2GAME` events at score 100. Dota 2 was checked live too: `/markets` names 161 "Winner" with outcomes 161 = team 1 and 162 = team 2, and prices lined up with Kalshi on the one upcoming match available. Its retrospective coverage: 7 of 30 finished Kalshi matches (23%), all 7 priced before start. LoL 181 and Valorant 611 follow the same pattern but are not yet checked live.
  - `/account` keeps the quota on `subscriptions[current_subscription_id]` (`request_limit`, `request_count`, `plan`). The raw response includes the API key and email, so use only `parse_account()` output.
  - Free plan: Pinnacle `has_live_odds = False`, so prices are pre-match only. No WebSocket.
  - Coverage gap: OddsPapi lists far fewer CS2 fixtures than Kalshi has open events (see Full-day sweep), and only some of those have a Pinnacle line.
  - Fixtures also carry `participant{1,2}ShortName` / `Abbr`, which could feed the alias table.
- `ODDS_API_KEY`: The Odds API key. No esports coverage; keep it for tennis. Odds calls cost quota, so keep `min_refresh_s` (default 30s) well above the trader's 1s poll.
- `KALSHI_DEMO_API_KEY` + `KALSHI_DEMO_PRIVATE_KEY_PATH` (or `KALSHI_DEMO_PRIVATE_KEY`): **demo** exchange key from
  https://demo.kalshi.co (separate accounts and keys from production). Only `executor.py` reads them. On the server
  they live in `/etc/tradingbot/demo.env` + `kalshi-demo.pem` (root:bot 0640), installed by the user with
  `deploy/enable_demo.sh`.
- `KALSHI_API_KEY` is the API key ID, plus `KALSHI_PRIVATE_KEY_PATH` (PEM file) or `KALSHI_PRIVATE_KEY` (PEM text). Only portfolio endpoints and the WebSocket need them. REST market data is public.
- Signing is `base64(signature(timestamp_ms + METHOD + path))`. Kalshi keys are **Ed25519** (its recommended type; a
  ~119-byte PEM saved as a .txt, signs the text directly) or 2048-bit RSA (RSA-PSS-SHA256). `KalshiAuth` takes both;
  the type comes from the parsed key, not the PEM header. `path` includes `/trade-api/v2` (or `/trade-api/ws/v2`) and excludes the query string.

Live wiring: `KalshiRestClient.esports_events()` + `SharpEvent.from_market()` → `EventResolver.resolve()` → `.kalshi_markets()` gives linked markets for `PaperTrader`. Kalshi's per-side label is `yes_sub_title`.

Live Kalshi formats (checked against the public API, Nov 2026):
- The order book sits under `orderbook_fp`, as `yes_dollars` / `no_dollars` = `[["0.4100", "994.10"], ...]`. Prices are dollar strings and sizes are fractional strings, floored to whole contracts. Legacy `orderbook` and cent arrays are still parsed.
- Markets carry `occurrence_datetime`, used as the event time. It ran 1-4h off OddsPapi start times in live checks, so trading windows and cutoffs use OddsPapi's `startTime`. Positions and balance may come as `*_fp` / `*_dollars`, and both forms are handled. The portfolio shapes are not yet checked live.
- Match-winner series are `KXLOLGAME`, `KXCS2GAME`, `KXCSGOGAME`, `KXDOTA2GAME`, `KXVALORANTGAME` (`games.KALSHI_SERIES_GAMES`). `esports_events()` uses only these. Other `Esports`-tagged series (spreads, first dragon, MVP, total maps) have two-way events with team names in the labels and must never be linked to a moneyline.
- Esports series are detected by Kalshi's `Esports` tag. Never use ticker substrings: they matched `KXUNDOTARIFFVOTE` as Dota.

Kalshi orderbook gotcha: the API returns bids only. YES asks come from NO bids: `yes_ask = (100 - no_bid) / 100` (`yes_asks_from_no_bids`).

## Live loop (live.py, `paper_trader.py --live`)

Two speeds, so a tiny OddsPapi budget can drive a fast Kalshi loop:
- **Sharp check** every `--sharp-interval` (default 450s = 7.5 min). `BudgetedOddsClient` runs these steps in order:
  1. Check quota via unmetered `/account`. Below `--min-quota` (10), the feed halts for the session and logs a warning.
  2. Retarget: refresh Kalshi esports events (free, at most every 10 min) and OddsPapi fixtures (cached 1h, about 1 request per game per session). Link them by name and start time, and keep matches starting within `--window-hours` (2) or started under 3h ago.
  3. Make one `/odds-by-tournaments` call for only the targeted tournaments. Devigged fair probabilities are cached in memory.
- **Kalshi loop** every `--kalshi-poll` (1.5s). PaperTrader reads linked order books against the cached fair values. Latency simulation and post-latency re-sizing are unchanged.

Guardrails:
- `--max-sharp-requests` (default 12) is a hard per-session cap enforced inside `OddsPapiClient`, so every billed call counts.
- `QuotaExhausted` (a `SourceExhausted`) halts the feed.
- Fair values older than 2 × interval are never traded. A halted or failing feed stops new trades within about 15 min instead of trading stale lines.
- No in-window matches means no odds call: only the free quota check runs.

Budget: a 1h CS2 session is 1 fixtures request + 8 odds requests ≈ 9. That is about the free tier's daily allowance (250 a month, ~8 a day). More games add a fixtures request each, plus odds calls when targeted matches span more than 3 tournaments. The free plan has no Pinnacle in-play odds, so in-play matches usually come back unpriced.

Trades usually settle after the session ends. Run `paper_trader.py --settle-live` later: it settles each open trade from its own Kalshi market `result` (yes/no) and leaves unresolved or voided markets open.

## Full-day sweep (sweep.py)

Assumes Pinnacle moves slowly, so only Kalshi is polled quickly.
- **Fixtures** (`/fixtures`, 1 request per game) refresh every `--fixtures-hours` (6), about 4 requests a day for CS2. Fixtures with `hasOdds=false` are kept, because lower-tier lines post late.
- **Prices** come from `/historical-odds`, which costs no quota (confirmed: request count unchanged across a call). A pass runs every `--reprice-minutes` (60). It reads up to 3 books per call with about 5s between calls, and stops reading a fixture once Pinnacle prices it. Book slugs must be exact (`bovada.lv`, `betonline.ag`): one bad slug makes the whole call return 400.
- **Fallback** (`combine_lines`): with no Pinnacle line, devig each other book separately and take the median, marked `sharp_source="fallback"`, `sharp_book="fallback:a+b"`. It needs 2+ books within 8 points of each other, otherwise no price.
- **Re-check**: a signal against the cached price triggers a fresh free read. The trade happens only if the edge still clears `--min-edge` (skips `recheck_*`). If the re-check fails, there is no trade.
- **Start cutoff**: a match stops trading 60s before its listed start. Pre-match prices against an in-play Kalshi book look like huge false edges, so never remove this. Unknown start time means not tradable.
- **Grading**: `sweep.py --grade` settles from Kalshi results and reports all / pinnacle / fallback. Fills on one match are correlated, so count matches, not trades. Keep Pinnacle and fallback results separate: fallback prices are soft books, not sharp ones.
- **Stopping**: `pkill -f "sweep.py --games"`. Don't match on `bin/python`: on macOS that only hits the `caffeinate` wrapper and leaves the Python process running.
- **Restarting**: use `--resume RUN_ID` when a run has open trades. A fresh run forgets them, so exposure caps would reset and positions could double.
- **Coverage limit**: a match OddsPapi doesn't list can't be priced by any book. Nov 2026: 41 Kalshi CS2 matches dated Nov 4 against 15 OddsPapi fixtures in 30h. Retrospective check (40h, Nov 2026): 39 of 124 finished Kalshi CS2 matches (31%) had an OddsPapi fixture; of 25 sampled, 9 had a Pinnacle price before start, 8 had 2+ other books, 5 one book, 3 none. So timing is not the main gap: most Kalshi matches never appear on OddsPapi. Some lines also post only 0.2-3h before start. OddiWire (ODDIN.GG feed, demo key) checked Nov 5 2026, about 01:15 UTC: 0 CS2 matches at any tier, 4 Dota 2, 1 LoL, so it was not integrated. It is an odds supplier's model price rather than a sharp book, and its terms don't mention licensing of the ODDIN data.

## Dashboard (dashboard.py)

- Run `.venv/bin/streamlit run dashboard.py`. The sidebar picks any `*.db` in the folder, scopes runs (All / Latest / Pick), and has an auto-refresh toggle.
- Tabs (since Nov 25 2026): **Overview** (is everything running, real money and room to the stops, one line per
  experiment in `EXPERIMENTS`), **Real money** (live orders, P&L chart, by day, then shadow mode), **Lag bot**,
  **Polymarket US**, and **Archive** with the older tools as sub-tabs (Performance, Trades, Kalshi vs books, Live feed,
  Coverage). Close an experiment by editing its `EXPERIMENTS` line. `trade_dbs()` keeps the tennis and pmus files out of the sidebar.
- **Kalshi vs books** (Archive): latest price for every linked upcoming side from `market_quotes`, with Kalshi and the books on one scale (implied chance, plus odds), gap, edge after fees, verdict, and each book's raw odds. `sweep.py` and `--live` write it from `PaperTrader.on_quote`. A process started before this table existed has to be restarted to fill it. It keeps only the latest row per ticker, no history.
- **Performance** tab shows results by price source once fallback trades exist. The Trades tab has source and book columns.
- **Live feed** tab: last sharp fetch time and age, OddsPapi quota left, next check, halt reason, linked markets, and matches in window (from `feed_status`). Also active matched markets and unlinked in-window sharp matches with reason codes, from the latest live matcher scan. A warning shows if status is more than 2 min old (loop not running).
- **Run simulation** calls `paper_trader.main()` in-process against the selected DB.
- **Coverage scan** appears only when `ODDSPAPI_API_KEY` is set at launch. It spends OddsPapi quota, so it is gated behind a checkbox. Kalshi calls are free.
- The cumulative P&L x-axis defaults to settled-trade order. Simulated runs overlap in wall time, so fill time is only meaningful for live runs.
- Data is cached per DB file mtime, so new trades or scans show on the next rerun.
- Tests use `streamlit.testing.v1.AppTest` (`tests/test_dashboard.py`). Keep the dashboard importable headless: no blocking calls at import, and every external call behind a button.

## Web dashboard (webapi/, web/; since Dec 7 2026)

A second, faster dashboard beside Streamlit. Overview, Research and Shadow Test exist; the other nav items are placeholders.
Build on the laptop with `arch -x86_64 npm run build` (its node_modules are x64).
- `webapi/data.py` reads the databases **read-only** (`mode=ro` + `PRAGMA query_only`) with small direct queries (no
  `load_pmus` / `mm_sim` loaders; ~0.7s for the overview). `webapi/app.py` (FastAPI) has GET routes only:
  `/api/overview?range=today|7d|30d|90d|all` (15s cache) and the built app (`web/dist`) with an SPA fallback.
  `tests/test_webapi.py` checks read-only connections, GET-only routes, no `executor` import, and hand-computed figures.
- Paths from env: `TB_PMUS_DB`, `TB_MM_DB`, `TB_MMK_DB`, `TB_KALSHI_LEDGER` (default: the server paths, then the repo).
- **Evidence levels are never pooled.** Each book is its own ledger with one tag: `pmus_real` (pmus_orders live, filled;
  commission charged), `pmus_shadow`, `pmus_paper_hold` (pmus_paper), `pmus_prematch_paper` (pmus_pre_paper),
  `kalshi_lag_real` (tax ledger rows with `source=bot`). Backtests have no daily series: the chart never draws them; the
  registry's passes / leads are listed as reference text. Missing numbers are null and shown as "—", never 0.
- Definitions: P&L / ROI count positions **settled** in the range (by settlement time), ROI pooled with SE clustered by
  match; win = payout >= 0.99 a contract, counted by match; avg edge and slippage (fill - ask, cents, contract-weighted)
  are over positions **entered** in the range; fill rate = filled / (filled + unfilled IOCs), blocked signals excluded;
  risk figures use `PmusLimits` and stage 2 (`stage_start`).
- Real money counts **the current stage only** (orders sent from `PmusLimits.stage_start`), like the trader's report and
  its stop (user's decision, Dec 7 2026); stage 1 (Nov 28 19:25-21:55 UTC, -$54.12 settled) is shown as a separate note
  (`real_earlier_stages`), never added in. The weekly 70% fee rebate is not counted.
- Frontend: React + TypeScript + Vite + Tailwind + ECharts in `web/`, built on the laptop (`npm run build`); the server
  has no Node and serves `web/dist`. `npm run dev` proxies `/api` to 8502. Colours are fixed per evidence level
  (`web/src/format.ts`). `node_modules/` and `dist/` are git-ignored, so build before `deploy.sh`.
- Server: `deploy/tradingbot-web.service` (uvicorn on 127.0.0.1:8502, `MemoryMax=400M`); `deploy.sh` enables it when
  `web/dist/index.html` exists. **Live on the server since Dec 7 2026 17:16 UTC** (first install copied only `webapi/`,
  `web/dist` and the unit, so the trader wasn't restarted; ~0.6s an overview, ~180 MB). The Mac tunnel (`deploy/mac/install_tunnel.sh`) forwards 8502 as well as 8501 (re-run it).
- Definitions (fixed Dec 7 2026, hand-checked in `tests/test_webapi.py`): wins / losses / expected win rate are **per position**
  (match + team; paper buys both teams, which per match read as "void"); ROI and its SE stay clustered by match. Fill rate =
  orders with a fill / orders sent (error + pending included, as the trader counts); fill fraction = contracts filled /
  asked over orders with a known outcome. Risk room also subtracts error / pending orders of the last 24h at full size.
  "Previous period" = the same window shifted back whole UTC days (Today vs yesterday to the same time). Each book carries
  its fee basis; Polymarket US rebates received (`tax-pmus/cash-2026.csv`) are shown beside real money, never added in.
- Health (`health()`): components (feed heartbeats with error count and status note, newest quote row, mm_conn sockets,
  systemd services and timer jobs, last order per book, real money on/off, stop file), each ok / stale / down / idle /
  info / unknown. Overall "healthy" only if every required one is ok; anything systemd can't confirm is "unknown", never
  green. Since Dec 29 2026 the maker log's sockets read "idle", not "down", while it runs with no match to follow (overnight), unless a match is in play that it should have. `/api/health` only says the API process answers. The journal isn't readable by `bot`, so no journal errors.
- Kalshi book: `kalshi_attribution.py` positions with class `bot` (`TB_KALSHI_ATTRIBUTION`, server
  `/var/lib/tradingbot/tax-attribution/attribution_positions.csv`); mixed / unknown / manual are counted and excluded.

- **Research pages** (Dec 7 2026; `webapi/research.py`, `web/src/pages/`): `#/research` lists every registry entry by
  evidence level (status and why, live sample and result only for books the dashboard reads, rule fingerprint and whether it
  still matches, variants, multiple-testing bar). `#/research/pmus_paper_hold` is the in-play paper account in depth. Every
  headline number comes from `pmus_paper.stats / halves / verdict` (the frozen code); the verdict clock starts at the
  logger's first quote row. Breakdowns (price, edge, game, week) and sensitivities are labelled descriptive, never tests.
  Execution evidence (audit Dec 7, 412 settled matches): a paper fill is the next poll (~1.5s) still showing the ask
  (68% of signals); its size is from a CDN-cached `/book` read, median 16.5s old (p90 29s), 6% fallback (3 contracts).
  The only observed fills are real orders on the same signal (±10s, same team): 209 trades, 90% got a fill, 72% of
  contracts, same price, but asking ~4 contracts vs the paper's ~12. Result then: +$154, +1.45% ± 2.89% (t 0.5);
  full fee -0.75%, 1c worse -0.5%: the edge, if any, is smaller than the execution and fee uncertainty.
  `#/research/maker` (`/api/research/maker`, 5-min cache, ~5s a read on the server): both maker tests (global- and
  Kalshi-anchored, one- and two-sided) from the stored `mm_fills` / `mk_fills` / `mk_fills2`, with `mm_sim.cell_stats` /
  `mm_sim.verdict` themselves. Before the first look it also shows the frozen procedure run as if the look were today,
  labelled "Preview, not a verdict", and t × √(21 / days) labelled as a projection. Round trips use a vectorised copy of
  `mmk_sim.round_trips` (tests check they agree; the original took ~13s).
  Fills are summed in SQL first (`research.fills_sql`: one row per match / K / LAT / team / which markouts exist, plus a
  zero row carrying each group's last fill time for $/day): loading every row OOM-killed the web service at its 400 MB cap
  once `mk_fills2` reached 333k rows (Dec 10 2026). Tests check every cell, the verdict and $/day equal the frozen code on raw rows.

## Kalshi bot / manual attribution (kalshi_attribution.py; Dec 7 2026)

The server's tax ledger tags every Kalshi position `manual` since `lag_trades.db` was deleted (the split came from its
`live_orders`). `kalshi_attribution.py extract --db archive-copy --sha256 ... --out tax/attribution/kalshi_bot_orders.json`
saves the bot's own order log once (3,327 orders, source sha256 f1c02d67...e68c, from `archive/lag_trades.db.gz`);
`reconcile --orders ... --fills fills.json --settlements settlements.json --out DIR` writes `attribution_fills.csv`,
`attribution_positions.csv` and `report.txt`, deterministically and without touching its inputs.
- A fill is `bot` only on an exact Kalshi `order_id` match with the bot's log; `unknown` if a send with no response (no
  order id, not a 4xx) on the same market could explain it (buy, price <= limit, within 2s before / 120s after); else
  `manual` (`before_bot_log`, `after_bot_log`, `order_id_not_in_bot_log`). Duplicate fills collapse; conflicting copies,
  logged-vs-exchange fill counts and settlement mismatches are reported, never fixed. Positions: bot / manual / mixed / unknown.
- Result (fills to Dec 6): 1,873 bot, 104 manual, 0 unknown fills; 838 bot positions (closed P&L -$1.56), 95 manual
  (-$25.11); every logged fill count matches the exchange; identical to the Nov 30 ledger's 684 bot / 69 manual.
- `tax_ledger.py` and its outputs are unchanged: wiring the attribution into the tax files is the user's decision.

## Copy trading (copytrader.py)

Kalshi's public trades have no trader ids, and its leaderboard and profiles are login-only (checked Nov 2026). Polymarket
fills are public per wallet, so discovery runs on Polymarket and execution is paper-simulated on Kalshi.

Polymarket data (all free, no key; checked live Nov 2026):
- Gamma `/events?series_id=` (cs2 10310, lol 10311, dota2 10309, valorant 10369). `limit` caps at 100, page by `offset`.
  The match-winner market has `sportsMarketType == "moneyline"`; map and totals markets are ignored. After close,
  `outcomePrices` `["1","0"]` gives the winner and `["0.5","0.5"]` means voided (excluded). The open list also holds
  stale events from months ago, so filter by `gameStartTime`.
- Data API **v2** `/v2/trades?condition=` (v1 returns 410). Cursor-only paging, 1000 a page, up to 20 condition ids,
  filters re-sent every page. `taker_only=false` adds maker rows; rows don't say which side was the maker. Fills
  after the result is known trade at 0.99+.
- CS2 alone has ~900 matches a month over $5k volume. 30 days of all four games is a few million fills.

Scoring (`trader_scoring.py`) measures what a follower would earn, not what the leader earned:
- Each leader BUY is copied at the first fill on that market at or after `ts + delay_s` (default 60s), plus 1c
  slippage, rounded up to the cent, with Kalshi taker fees, then held to resolution. Leader exits are ignored, so
  scalpers whose edge is in selling score badly, which is intended. Buys priced outside 0.05–0.95 are skipped.
- Fills on one match are correlated: returns are dollar-weighted within a (wallet, match), then every match weighs the
  same. Count matches, not fills.
- Qualification uses only the earliest 70% of matches (train): 20+ matches, t ≥ 1.5, still positive without the 3
  best matches, no match over 35% of gross profits, both teams bought in at most 25% of matches. Then the latest 30%
  (test) needs 5+ matches with a positive mean. Thousands of wallets are screened, so the train table alone always
  shows lucky wallets. Never loosen these filters to get a leader.
- `copy_edge` = all-sample mean × n / (n + 30). Only qualified wallets get one, and only they are followed.
- `rank` prints a decay curve (copy return at 0/30/60/120/300s). An edge that falls off before your real lag isn't
  copyable.

Follow loop:
- Polls fills on open in-window Polymarket matches every `--poll` (15s), paging back only to the newest fill seen
  minus 120s. Leader buys made before warm-up ends are not copied. Measured lag (Nov 7 2026): median 9-10s, max 17s.
  The Data API's own ingestion lag is ~2s (`/v2/status`).
- **CDN cache:** `/v2/trades` responses are CloudFront-cached up to 300s per URL. A fixed poll URL served the same
  page for 5 minutes. `trades_since` varies `end` (ignored on condition queries) to force a miss, with 200-row pages
  (uncached 1000-row pages timed out at 30s). Never drop either.
- **Clock:** fill timestamps are server time. After a Mac sleep the local clock was 63 min off, so the feed uses
  `Date + Age` from responses (`server_offset_s`). Cached responses keep the origin `Date`, so `Age` must be added.
- Fair value = (1 + copy_edge) × cost of buying at the latest Polymarket price. So Kalshi trades only when it is at
  least `--min-edge` cheaper than following on Polymarket would be. Signals last `--ttl` (300s). Opposite-side buys
  by two leaders on one match cancel both.
- Only the copied side's Kalshi market is exposed to PaperTrader. A two-outcome SharpMarket also gives the other side
  a fair value of 1 - q, so exposing both could buy the side the leader faded.
- `copy_signals` logs every leader buy with `lag_s` (seen minus fill time). If real lag runs above the `rank` delay,
  re-rank at the real lag.
- Linking (Nov 7 2026): 37 of 46 upcoming Polymarket esports matches linked to Kalshi at score 100. The rest weren't
  on Kalshi.
- Fees on the Polymarket global side are not modelled. Each venue's paper leg pays its own taker fee.
- `follow` caps each wallet's edge at `--max-edge` (0.10) for sizing.

Polymarket US (`polymarket_us.py`; public, no key, `https://gateway.polymarket.us`; checked live Nov 7 2026):
- A separate CFTC-regulated venue. Leaders trade on the global exchange, so this is a second paper execution venue.
  League slugs `cs2`, `lol`, `dota2`; no Valorant. 111 open esports match-winner markets, books mostly $25-30k deep,
  but low traded volume ($716 on one match vs millions on global).
- Match-winner: `sportsMarketType == "esports_match_winner"`, one instrument, `long: true` = first team. Tickers
  are `PMUS:<market slug>:<0|1>`. `/settlement` returns `{"settlement": 1}` once long wins; an error while open.
- Taker fee `theta × C × p × (1 - p)`, theta 0.095 below $10k trailing 30-day taker volume (from Nov 6 2026), 0.0695
  in an account's first 7 days. Higher than Kalshi's 0.07. `--polyus-fee` sets it.
- Rate limit is documented as 25 req/s, but `/book` answered 429 (Retry-After 10s) at ~2-4 req/s. Books are cached
  3s per market (both sides share one fetch), and a 429 pauses book reads instead of sleeping in the loop.
- Linking global → US: 23 of 34 non-Valorant upcoming matches. The rest weren't listed on US.

Results so far (30 days, 1,259 matches, 3.56M fills, `rank` at 60s): 32 of 5,352 eligible wallets qualify, with
ranked edges of 15-43%. **The out-of-sample check fails**: the 68 wallets that pass the train filters average -6.4% on
test matches (47% positive), vs -9.0% (34%) for the field. Copying every buy loses 5.2% dollar-weighted (fees +
slippage), so there's no broad pricing bias. Stricter variants (t ≥ 2.5, CLV > 0, pre-match only, low in-play) select
1-22 wallets and none show a reliable positive test return. Treat `qualified` as unproven until forward paper results
or a longer history say otherwise. `rank` prints this check every run.

90 days (Aug 10 - Nov 7 2026, 4,352 matches, 11.3M fills, 9.07M copyable buys; backfill ~5h, `rank` ~8 min / 4.4 GB):
45 qualify. The walk-forward (`rank` prints it; select on all earlier matches, copy the next period) settles the question
for taker copying at 60s:
- Picked wallets beat the field by ~12.5 points in every fold (3 and 6 folds, min_matches 10 or 20). Selection is real.
- But the field loses ~8-10% **before** costs (buyers pay the spread to makers), so beating it isn't profit. Picked
  wallets earn about +2% before costs (range -0.2% to +5%) and -0.6% to -1.1% after Kalshi fee + 1c slippage.
- The edge shrinks over time: 6-fold net returns +2.7%, +5.7%, -2.2%, +1.4%, -4.8%, -9.3% (last two t ≈ -2.4, -2.9).
- Conclusion: copying as a taker is not profitable. Only cheaper execution (maker orders) could close a ~3-5 point
  cost gap, against a ~2% gross edge. Don't follow `qualified` wallets with real money on these results.
- Gamma `/events` returns 422 past offset 2000; `iter_events` restarts with `start_date_max` and dedupes ids.

Tennis (`backfill --games atp wta --db copytrade_tennis.db`; Gamma series atp 10365, wta 10366, same `moneyline`
shape; `TENNIS_SERIES`). Keep it in its own DB, because `rank` scores every stored game together. `follow` is
esports-only (no Kalshi tennis linking). 90 days (Aug 10 - Nov 8 2026): 5,822 matches, 9.9M fills, backfill ~9h,
9 GB DB. 21 qualify, but tennis is worse than esports:
- Copying every buy loses 4.8% dollar-weighted. The field loses ~8% before costs, ~12% after.
- Picked wallets beat the field by ~9-10 points per fold, but they are negative **before** costs: about -1.3% to -2.3%
  on average (3 and 6 folds), and -2.2% to -3.5% after. Only 2 of 6 folds are positive, and none is significant.
- Conclusion: no copyable edge in Polymarket tennis, even before fees.

Consistent tennis winners (Dec 15 2026; `research/tennis_wallets.py load DB OUT` / `run OUT`, selection rule in its docstring,
hash a7cb4a83, fixed before any P&L; `tennis_wallet_profiles.py`, `tennis_wallet_copy.py` descriptive; reports in
`/var/tmp/tennis_wallets`; DB = unpacked `archive/copytrade_tennis.db.gz`). Selected on the first 60% of matches (60+ matches, t >= 3 by
match and by day, 70% of weeks up, top 3 matches <= 25%), checked on the last 40%:
- **They persist, but most earn almost nothing.** 200 of 2,243 active wallets; 98% of 195 were positive later (others 44%). 177 are
  snipers (95c+ in the last 30 min): +0.03% of volume (t 0.4), one loss wipes out hundreds of wins.
- 15 fast in-play takers: +3.8% later (t 7.7; +3.0% after a 0.03 fee). They buy within seconds of a move (price already 1-2c
  their way) and it runs +1-1.5c more within 5-60s. Nine of them look like one operator (overlapping trades) and nearly stopped in the
  check period. Biggest: thestingsnake ($161k then $133k). **Not copyable:** 10-60s later -0.5% to -0.8% before fees in the first
  period, +2.2% (t 2.8) in the second but +0.2-0.9% +/- 2 at $10 a copy after fees.
- Makers (0xD9E0AA..., NM-UAT): resting orders ~2h to the end, both teams, 8% net held, ~20 fills a match, price 1c+ worse before
  the fill and +0.2-0.6c better after. +0.5-0.8% of volume; 219 other active makers made +0.3% (t 0.3), so it isn't the style alone.
- Lead only: bahn-cuon-baby, tiny pre-match favourite bets held to the result ($8-17), beat the closing price by +1.14% +/- 0.31 in
  the check period (held +6.1% +/- 2.8). The one slow style; one wallet of 18, and the source of its prices is unknown.

What the profitable esports wallets actually do (90d; scripts in `research/`, each takes a scratch dir holding the
parquet files `load.py` writes):
- Maker vs taker: Data API rows don't label it, but within a transaction the taker is the largest row (259/259
  matched `taker_only=true`). True P&L = cash flows + final position × payout; markets net to ~0 (median exactly 0).
- The biggest winners ($1-4.5M) are a few whales with t < 1: big bets, not demonstrable skill.
- Share of wallets (30+ matches) with t > 2 (chance ≈ 2%): resolution snipers (buying/bidding 0.95+) 65% but ~0.2%
  ROI; in-play makers 11%; in-play mixed 6%; in-play takers 3%; every pre-match group 1-2.5% (no skill).
- Top in-play takers (t > 2, 100+ matches) trade right after the price moves (+1.9c their way in the prior 60s) and
  the price keeps going +0.7c within 5s, +1.0c by 60s. The average in-play taker gets ~0 after the fill. So their
  edge is reacting to game events seconds before the crowd: speed, which a 10s+ copy can't capture.
- Unconditional prices are calibrated: the pre-match close and in-play 5-min snapshots are within ~1-2% of the
  result rate in every bucket (mild longshot overpricing in-play). No static rule (favourites, longshots, close)
  beats a 1c spread plus Kalshi fees; "first touch of an in-play favourite in 0.5-0.8" loses 3-5%.
- Kalshi `/markets/trades` is public with `taker_side` and timestamps. Kalshi esports volume is small (hundreds to
  ~20k contracts a match).

Kalshi vs Polymarket lag backtest (`research/kevents.py`, `ktrades.py`, `lag.py`, `bands.py`, `jumps.py`; Nov 9 2026):
- Settled Kalshi events (`status=settled`; `parse_event` drops non-active markets, so the script builds `KalshiEvent`s
  itself) linked to 2,843 of 4,352 Polymarket matches, winners agreeing on 99.9%. 6.24M Kalshi prints (~360M contracts).
- Each print is an ask someone hit (taker NO on team i = buying the other team at 1 - yes_price). Fair = last Polymarket
  taker print `lat` seconds earlier; held to resolution with Kalshi taker fee, capped at 100 contracts a print,
  dollar-weighted (equal-weighting matches is dominated by tiny matches and flips the sign).
- Kalshi doesn't lag on big moves: after a 5c+ Polymarket jump, the first Kalshi print has already moved ~105% of it.
- In-play prints 0-4% below Polymarket do pay: at 2s, +2.4% (0-2% band, t 2.5) and +6.8% (2-4%, t 3.9), positive in
  both halves; at 15s, +2.1% / +3.5%. Bigger gaps (>6%) earn ~0 or lose: Kalshi is right and Polymarket is stale.
  Buying at or above Polymarket loses 4.3%. Pre-match samples are too small to call.
- Caveat: prints are asks *someone already took*, so returns may include that taker's own information. It needs a
  forward paper test against live Kalshi books before it counts. Capacity: ~$6M of capped in-play prints in the
  0-4% bands over 90 days, all of it competed for.
- Timestamps: `astype("int64")` on microsecond datetimes is not nanoseconds. Convert with
  `(dt - pd.Timestamp(0)) / pd.Timedelta(seconds=1)`.

Why the lag strategy works: two diagnostics (`research/lag_diagnostics.py live|backtest`; Nov 15 2026). The 90-day
set was rebuilt with `sport_links.py` + `ktrades_par.py` (5,193 of 5,324 linked markets; the other 131 never traded,
and the final pass had no failures) into `/var/tmp/lag_esports`:
- **Who moves after a signal** (live quotes Nov 9-15, 938 bot signals on 214 matches, one per market-minute): the
  2.55c gap closes from both sides. The Kalshi ask moves toward Polymarket +0.55c in 5s, +1.41c in 30s, +2.21c in
  5 min (t 5-9), and the bid follows. Polymarket moves toward Kalshi 0.37c, 0.45c, 1.26c (t 2.5-5). So Kalshi does
  lag (about 60-75% of the gap), and about a third is Polymarket noise. Selling early doesn't work: the Kalshi bid
  stays 2.5-3.3c under the price paid for 5 min, so the edge is only collected by holding to the result. The
  90-day print version shows Polymarket's 30s *median* of prints moving 1.4c toward Kalshi, but that fair is
  stale by construction; the live CLOB mid is the cleaner measure.
- **Is it just a favourite bias?** No, on 90 days. In-play favourites at Polymarket 65-85% returned -0.9% / +0.7% /
  +1.6% (all t < 1) when Kalshi was dearer than Polymarket, +2.8% at 0-1% cheaper and **+4.1% (t 2.2) at 1-4%
  cheaper**. 85%+: about 0 when dearer, +4.1% (t 4.0) at 1-4% cheaper, both halves. 35-65% at 1-4%: +3.9% (t 1.5).
  Underdogs (<35%) lose at every gap. So the gap matters, and a Kalshi-only favourites rule has no support.
  The live week (323 matches) showed favourites 65-85% paying +4-6% at every gap, including dearer ones; against
  2,300+ matches of history that is most likely noise, and a reason the live P&L is running above expectations.
- Working hypothesis: Polymarket's in-play esports market (where the fast traders are) moves first; Kalshi's thin
  books catch up over seconds to minutes. Small gaps on sides Polymarket rates as likely winners are mostly real
  lag; on underdogs a "discount" is mostly Polymarket overrating them. Keep the Polymarket dependency.

Where else could the lag strategy work? (`research/venue_volume.py`, Nov 16 2026; 30 days of match-winner volume,
Polymarket moneyline $ vs Kalshi contracts × $0.50):
- The lag needs a market where Polymarket is the venue that leads. Polymarket / Kalshi volume: Dota 2 7.5x, LoL 3.7x,
  CS2 3.7x, Valorant 1.9x; all four are already traded. Next: EPL 1.3x, China CBA 1.2x, Korea KBL 0.9x, Serie A 0.8x,
  UCL 0.7x, NBA 0.5x, NHL 0.5x, WTA 0.4x, ATP 0.25x (tennis failed), NFL 0.2x, college football 0.1x, men's college
  basketball 0.07x, women's college basketball 0.02x, table tennis 0.01x, ITF 0.01x.
- Kalshi dominates almost every non-esports sport, including table tennis (Kalshi's Russia Liga Pro ~$9M a month,
  Polymarket ~$70k) and women's college basketball ($33M vs $0.7M). Small esports titles (R6, CoD, Overwatch, MLBB)
  are under $1M a month on both venues.
- The only roughly even, non-esports candidates are EPL (deep, efficient books on both) and CBA / KBL basketball
  (~$40k a match on each). None was backtested.

Per-map version of the lag backtest (`research/maps_collect.py`, `research/maps_lag.py`; Nov 12 2026):
- Kalshi map-winner series: `KXCS2MAP` (older `KXCSGOMAP`; `KXCS2MAPWINNER` is empty), `KXDOTA2MAP`, `KXLOLMAP`
  ("Game N"), `KXVALORANTMAP`. The event ticker is the match code plus `-N` (`KXCS2GAME-26NOV112330VITFURIA` ->
  `KXCS2MAP-26NOV112330VITFURIA-2`), and the markets keep the match market's team suffix, so linking is exact.
  Polymarket map markets are `child_moneyline` inside the match's Gamma event, `groupItemTitle` "Map N Winner" /
  "Game N Winner". They sometimes list the teams in the other order (`flip`). Valorant maps are thin on Kalshi.
- 30 days (Oct 8 - Nov 7): 1,150 linked matches -> 2,144 maps, winners agreeing on 99.3%. 1.26M Kalshi map prints and
  1.1M Polymarket map taker fills, about 55 min to collect (`iter_trades(taker_only=True)` halves the rows). The
  match version ran on the same 1,027 matches.
- **Per map is not better.** In-play, 1-4% edge, sides >= 35% (the live rules), Polymarket 5s old: map +0.7%
  (t 0.41, 913 matches, $673k) vs match +2.2% (t 1.06, 949 matches, $934k). At 2s the map bands were -1.6% / +0.9% /
  +3.9% against match +3.3% / +4.8% / +2.8%. At 15s map was negative in every band. Maps also have about 2/3 of
  the match markets' capped volume. No live map version was built.
- In this 30-day window even the match version is only t ~1, weaker than the 90-day figures. Underdogs (<35%) were
  *positive* here (match +13%, t 1.1; map +6.6%), unlike the 90-day backtest (-3.9%) and the live data. Noise either
  way: the underdog rule rests on the live every-ask result and the 90-day backtest, not on this window.

Does the MATCH price lag map results / map prices? (`research/maps_vs_match.py DIR /var/tmp/lag_esports`, rule fixed in
its docstring before running; Dec 2 2026; data `/var/tmp/maps_vs_match`, report `report.txt` there). **NOT SUPPORTED on
either venue.** Implied match fair = map score + the current map's last price (Kalshi or Polymarket map tape) with maps
iid at a strength s solved from the pre-match match price; buy Kalshi match prints or Polymarket match taker prints
>= 2/4/6% under it (2s / 15s), in-play, sides 35-95%, one per side-minute, held.
- Data: the Nov 12 per-map files were gone, so `maps_collect.py --days 90 --until 2026-11-08` was rerun (3,277 maps,
  ~90 min). `poly_match_taker.parquet` = fills2's taker rows + BUY/SELL from copytrade.db (fills2 has no side).
- **The deciding map usually has no market on either venue** (BO3 at 1-1: no "Game 3 Winner" on Polymarket, empty Kalshi
  "-3" event; 664 of 698). The first run required every played map, kept only 2-0 sweeps, and "passed" at +25-38% (t 5-9):
  outcome-correlated selection, void. The fix (in the docstring) treats an unlisted decider as known only via the match
  result and the match market's own decided time. 1,508 matches (1,414 BO3, 94 BO5), train to Oct 20.
- Picks: Kalshi kmap / post-map-end 300s / >= 2% / 2s: train +10.0% (t 1.8) -> test -4.1% (t -0.6). Polymarket kmap /
  all / >= 4% / 2s: train +4.2% (t 1.2) -> test +4.8% (t 1.1, halves -0.7 / +10.4%). No train t near 3.
- Bands (all periods): buying >= 2% under the implied fair returns +1-5% (t <= 1.9); >= 4% over it loses 7-8% (t -3).
  A slightly informative model, not a tradable lag. Only 5.5% of the Kalshi pick's buys were also lag-bot signals.
- Speed: at the map's decided moment (map price >= 0.97) the match price has done ~35-41% of the move the model implies
  (from 120s before), ~50% at +10s, ~60% at +30s, ~75-78% at +5 min, about the same on both venues; the remaining
  |match - implied| (~4.5c) is mostly model error (maps aren't iid), not lag, since buying it doesn't pay.

Tennis version of the lag backtest (`research/sport_links.py`, `research/ktrades_par.py`, then `lag.py` / `bands.py`
unchanged; Nov 14 2026):
- Kalshi tennis match-winner series: `KXATPMATCH`, `KXWTAMATCH`, `KXATPCHALLENGERMATCH`, `KXWTACHALLENGERMATCH`
  (`KXITFMATCH` / `KXITFWMATCH` have no Polymarket counterpart; `KXATPGAME` / `KXWTAGAME` are empty). Labels are full
  player names, so the default matcher links them: 3,399 of 5,822 Polymarket matches (Aug 10 - Nov 8), winners
  agreeing on 100%.
- `sport_links.py` compares each Polymarket match only with Kalshi events within the resolver's 12h window (bisect).
  Comparing every pair (5.8k x 16k) was 100M+ fuzzy scores and hours; the windowed version takes 15s, same links.
- Kalshi tennis is ~10x busier than esports: ~5k prints a market. `ktrades_par.py` fetches with threads and saves
  chunks (resumable); 6 threads drew many 429s, rerun with 1-2 threads to fill the gaps.
- **No lag edge and no favourite edge in tennis** (full data: 26.7M in-play prints, 3,399 matches, prints capped at
  100, 2s latency). Every gap band loses: 0-2% -2.0% (t -3.4), 2-4% -2.4% (t -2.7), 10%+ -6.1%; the live rules
  (1-4%, fair >= 35%) -2.3% (t -2.7). By Polymarket fair: <35% -9.1%, 35-65% -3.8%, 65-85% -1.6% (t -1.4), 85%+
  -0.8%. Kalshi price 65-95c: -1.5% (t -1.5). Kalshi is right and Polymarket is stale: points move prices in seconds.
- **Retracted: the "favourites win +4-5%" result was a sampling artifact.** It came from the first download pass
  (4,486 of 6,798 markets), before the markets that hit 429s were refetched. Busy markets need more pages, so they
  failed more often, and busy matches are the long, close ones where favourites lose: median 1.6k prints a match
  where both markets came in the first pass vs 16.5k where neither did. Favourites returned +8.1% (t 8.1) on the
  first group and -9.9% (t -4.8) on the second. **Lesson: never analyse a partial download whose failures can
  correlate with the outcome; finish (or randomly sample) first.** The esports backtest fetched every market
  sequentially, so it isn't affected, and its favourite result stands on its own.
- **Other tennis approaches** (`research/tennis_explore.py`, `research/tennis_pre90.py`; Nov 15 2026; 29.5M Kalshi
  prints, 3,399 matches; train = matches before Oct 13 14:24 UTC (60%), candidate needs train t >= 3, survivor
  needs test t >= 2, both fixed before running):
  - Kalshi taker buys lose at every in-play price (-0.3% to -14%), and after any prior 30s move (no momentum or
    reversal: every band -2.5% to -6.9%, t -2 to -11).
  - Maker side of every print (0.0175 maker fee): in-play +0.1% to +1.6%, never above t 1 on train. Not an edge,
    and real queue position would make it worse.
  - Reverse lag (buy Polymarket when it lags the last Kalshi print): before fees +4-9% at 4%+ gaps in-play but t
    1-2; with the Polymarket US fee (θ 0.095) nothing is positive and significant.
  - **Pre-match 90-97c favourites** passed the rule dollar-weighted (train +4.8% t 4.3, test +4.9% t 4.7), but it is
    informed flow, not a rule: equal-weighted (one buy per match, or one per side-minute) it **loses 4-7%** (test t
    -2.2 to -2.4). The profit sits in the 35 busiest matches (25-1,250 pre-match 90c+ prints), which all won,
    likely walkovers / injury news priced in by insiders. Buying every 90c+ ask loses.
  - Post-hoc lead, not tested forward: at a pre-match 90-97c print with 5+ such prints on that side in the prior
    10 min, the side won 98.7-100% at ~93c (5-20 prints: +3.1% / +2.3% train / test; 50+: all 21 matches won).
    About 160 matches in 2 months, and one loss costs ~13 wins. It needs Kalshi's trade tape polled live
    (`/markets/trades`, public), which nothing logs yet.
  - Conclusion: no viable tennis strategy for a taker on Kalshi from these data.
- **Forward test live since Nov 14 2026 22:21 UTC:** `lagtrader.py --sport tennis` (service `lagtrader-tennis`,
  `/var/lib/tradingbot/lag_tennis.db`) logs every linked tennis side. Kalshi series are `TENNIS_KALSHI_SERIES`
  (passed as `KalshiRestClient(series_tickers=...)`); Polymarket series atp / wta. Tennis SharpEvents carry no game
  (Kalshi tennis events have none). Paper trades use `--min-side-fair 0.65` with the usual 1-4% band, but the test
  is the quote log: score favourites (fair >= 0.65) on every ask by edge band, matches not quotes. Challenger
  Polymarket books are often 3-5c wide, so many sides fail `max_spread` for trading but are still logged. Tennis
  start times are scheduled, not actual, so early "in-play" rows can be pre-match.
- **Kalshi favourites paper trader** (built on the retracted result above; its forward test will most likely fail)
  (`--favourites`; `KalshiFavourites` / `FavConfig` in lagtrader.py; on the server
  from Nov 14 2026 ~23:00 UTC). A second PaperTrader in the same process with its own run id (runs config
  `strategy: kalshi_fav`, fills `sharp_source = "kalshi_fav"`). It reuses the LagFeed's links and this tick's batched
  books (`run_together`), so no extra API calls. Buys any in-play side whose **Kalshi** ask is 0.65-0.95, whatever
  Polymarket says, at flat stakes: $5 an order, $20 a market, each market offered at most every 5 min. Fair is set to
  the ask's cost × 1.045 (the backtest's average) with min_edge 0.03, which only acts as a limit price (best ask, at
  most ~1c above). Polymarket is used only to find the matches, so a live version wouldn't need it.
- **Decision rule for Kalshi favourites, fixed Nov 14 2026 before any data:** after at least 14 days (from Nov 14
  22:21 UTC) **and** 150 settled matches, it passes only if (1) the favourites paper fills and (2) every in-play
  ask at 0.65-0.95 (one per market per minute, `lag_minute_asks_df`) both show a positive return with t >= 2.5 by
  match, and positive in both halves by match start. Anything less is a fail or "keep collecting"; don't widen the
  ask range, change the stake or drop tours after looking. The dashboard Tennis tab shows the progress.
- `--settle` also caches results for every market quoted in the last 3 days and quiet for 30 min
  (`TradeDB.lag_quoted_tickers`), so the every-ask tests can score markets nobody traded.

Capacity (`research/capacity.py`, Nov 14 2026; live rules since Nov 12, 2.6 days, 131 matches): caps scale with the
bankroll (5% per order and per market). `lag_replay.Variant(consume=True)` keeps contracts taken at an ask gone while
that ask is unchanged; without it a large bankroll refills from the same visible contracts every tick and overstates
volume up to 2x. `depth="2c"` adds the contracts within 2c of the best ask at ask + 2c. Deployed per day (2c,
consumed): $1.1k at a $1k bankroll, $1.8k at $2k, $3.5k at $5k, $5.4k at $10k, $8.8k at $25k. Turnover falls from 1.1x
to 0.35x a day, so the books, not the bankroll, cap it around $5-10k. Replay ROI was ~+5% against a ~2.2% expected
edge at fill; plan on the expected edge (about $24/day at $1k, ~$120/day at $10k), and the replay can't see other
bots competing for the same asks.

Same-match hedging / arbitrage (Nov 12 2026, server `lag_quotes`, 2.3 days, 140 matches, both sides of each match per
tick):
- **Kalshi only, both teams at once:** YES(A) + YES(B) asks sum under $1 often (16,687 ticks on 97 matches, as low as
  $0.96). After taker fees only 39 ticks on 11 matches stay under $1, at 0.03-1.5c a pair on 1-37 contracts, and
  rounding (then modelled to the cent; real fees round to $0.0001) removes most of that. Not tradeable.
- **Cross-venue (team A on Kalshi + team B on Polymarket):** Polymarket esports markets now carry taker fees
  (`feeType` `sports_fees_v2`, `feeSchedule` rate 0.03, `takerOnly`; the exact formula isn't in the market data, so
  it was bounded at 0.03 × min(p, 1 - p)). With Kalshi rounding and gaps that lasted 2+ ticks, the trade taken on the
  2nd tick, and at most 100 contracts: about 730 profitable episodes on ~100 matches, a median 0.44c a pair and
  $0.12 an episode, median 10s long, 78% in-play. That's ~$160/day as an *upper bound*: Polymarket depth isn't logged,
  and it assumes both legs fill at once.
- Concentration: 3 matches were $152 of the $362. The biggest, BORRACHEIROS vs your end (CS2, Nov 11), showed a 16c
  pre-match gap for 20 min, and Kalshi then settled it **`scalar`** (cancelled or forfeited). Venues settle voids by
  their own rules, so a "guaranteed" cross-venue pair can lose on both legs. Wide books (e.g. Dota 2 at 83/94c on
  both venues) produce phantom gaps.
- Practical blockers: Polymarket global isn't available to US persons. The US venue is Polymarket US, with a higher
  fee (θ 0.095) and separate, thinner books that have never been logged. Two-venue legging risk, and capital split
  across venues.
- Hedging later (buy A cheap, buy B later so the pair costs < $1) isn't extra edge. Its EV is the sum of the two
  legs' EVs; it only changes variance. Live two-sided pairs both locked gains (pair < $1) and losses (pair > $1).
- **Kalshi + Polymarket US** (`research/kalshi_pmus_arb.py DATA_DIR`, Nov 30 2026; descriptive, rules in its
  docstring). Data: server `lag_quotes` × `pmus_quotes` / `pmus_sizes`, Nov 25 18:50 - Nov 30 19:49 UTC (5.04 days),
  joined exactly on the global condition id (`lag_quotes.event_id` = `poly:<cid>` = `pmus_matches.cid`; all 428 side
  names agree at matcher score 100). 214 linked matches, 2.24M paired ticks, all in-play (the US logger writes no
  pre-match rows). Kalshi YES A + US B under $1 after both taker fees on 1.2% of ticks (rebated US fee) / 0.6% (full).
  Episodes (2+ ticks, taken on the 2nd):
  - Rebated fee: **408 a day on 39 matches a day**, median 0.74c a pair, median 3s long (p90 27s). Size is the
    question: US size was measured for only 11% of episodes (`pmus_sizes`, every 30s; median 13 contracts at the best
    price). With 3 contracts when unmeasured: **$18/day**. With the Kalshi ask size (cap 100) when unmeasured:
    **$140/day upper bound** (median $0.09 an episode, 15 contracts), $101/day without 137 episodes lasting > 60s or
    over 5c a pair (post hoc: likely a paused Kalshi market showing a stale book, e.g. M80 vs Eternal Fire, 24c pairs
    for 26 min). 3+ ticks halves it ($74/day).
  - Full fee (from Jan 1 2027): 145 a day, $9/day (3 contracts) to $69/day (upper bound).
  - Concentration is mild: top 5 matches 22-33% of profit. CS2 ~73%.
  - Voids: 7 of 214 linked matches (3.3%) voided on all three venues (Kalshi scalar, global -1, US fractional).
    Both settle near the last price, so a pair moved by 0-4c (Phantom Academy vs Banger Gang 0.96 / 1.04): bounded,
    but 4c is ~5 median episodes. Only 3 episodes fell on void matches. No winner disagreements.
  - Versus the Kalshi + global estimate above (~320 episodes a day, median 0.44c, $160/day upper bound): about as
    many gaps, slightly wider, a similar upper bound, and legal for a US person.
  - **Not worth building now.** The upper bound assumes both legs fill at once at full size: real Polymarket US IOCs
    filled 2.91 of 8 and 0.1 of 13 contracts (Nov 28), US depth is unmeasured for 89% of episodes, episodes last ~3s
    (two venues, legging risk), and two-thirds of the rebated profit disappears with the rebate on Dec 31. Realistic
    is the low end (~$10-40/day for a month).
  - **Depth log, all sports, live since Dec 1 2026 ~00:45 UTC** (`arb_logger.py`, service `arb-logger`,
    `/var/lib/tradingbot/arb.db`, read-only, no keys; the esports-only first version ran Nov 30 20:22 - Dec 1 00:45 into
    `arb_episodes`, now unused). Groups (`GROUPS`): esports (control), tennis (ATP / WTA / Challengers / ITF singles),
    NBA, men's and women's college basketball (separate groups, so they can't cross-link), NHL, NFL, college football,
    soccer (~50 Kalshi league series, three-way). It runs on its own: US `/v2/sports/{sport}/events` (uncached, best
    bid / ask per market, live events listed first; a `live=true` param is ignored) and Kalshi `/markets?series_ticker=`
    every 10 min + batched `/markets/orderbooks`. In-play round every 3s, pre-match (from 6h before the start) every 20s.
    - Pairs per outcome X: Kalshi YES X + US not-X, and Kalshi NO X (1 - YES bid) + US X. Soccer pairs each of team A /
      draw / team B with its own US yes/no market; Kalshi's Tie market pairs with the US draw. In two-way sports, Kalshi
      YES A and NO B against the same US leg are one opportunity: `--report` merges them.
    - Linking: Kalshi ticker suffix == US team abbreviation, or matcher score >= 85 on any US name (city variants for
      NBA / NHL / NFL, "First Last" for tennis "Last, First"), Kalshi event day within a day, matcher.py's safety rules
      (both teams, not the swapped orientation, one candidate, contested Kalshi events rejected). First run: 324 events
      linked (esports 50, tennis 94, NBA 13, NCAAMB 51, NCAAWB 23, NHL 29, NFL 15, NCAAF 16, soccer 33). Side check on
      the first prices (`arb_links.k_mid0` / `us_mid0`): 150 of 152 sides within 10c, the other 2 one wide-book ITF
      match leaning the same way: no flipped sides. Misses are mostly ITF matches Kalshi doesn't list.
    - Every episode: US book read once (cache-busted), both books walked; `us_age_s`, `read_status` (ok / reused /
      rate / limited / recent), profit at best prices and walking, rebated and full fee. Rules text for both venues is
      kept per link (`arb_links.us_rules` / `k_rules`).
    - Rate limits: Kalshi meters tokens per IP (600; a batched book read costs 10, `/events` with nested markets 50,
      so the relink uses `/markets`) and the lag bot shares the IP: calls >= 0.5s apart, paused when the headers show
      under half the budget left, 60s after a 429. US calls >= 0.35s apart; a 429, or the price logger's
      `pmus_status.limited` rising, pauses us and doubles the gap. 6-min server test: 0 new 429s for the lag bot, the
      price logger (count stayed 8) or us; ~0.6 US and ~0.35 Kalshi calls/s.
    - `python arb_logger.py --report --db arb.db` (also `deploy/status.sh`): episodes/day, margin, duration, read
      coverage, US size, $ an episode and $/day by group and phase. Judge after ~1 week.
    - **Paused Kalshi markets (Dec 3 2026).** At 2.7 days tennis in play showed a "$197-263/day" upper bound, but 76% of
      it was two ITF women's matches (Noguchi vs Bruno, Jadhav vs Patil) where Kalshi had paused trading: zero Kalshi
      prints 08:00-09:40 UTC, the book frozen (550 at 78c, 1,500 at 13c) while US traded the live score. Without them,
      ~$15/day upper bound (two more wide-book ITF matches $27 of it), the rest ~$3/day; median episode $0.00 on 0.1
      contracts. Since then, in play, each episode stores `k_book_age_s` (our reads saw Kalshi's top 3 levels a side
      unchanged that long) and, at >= 60s (`STALE_S`), `k_trade_age_s` from `/markets/trades`; `k_stale` = 1 when both are
      >= 60s or the tape can't be read, and `--report` leaves those out (printing what it left out). Older rows were
      flagged once by `--backfill-stale` from the trade tape alone (book age NULL).
  - **Settlement rules, Kalshi vs Polymarket US (read Dec 1 2026 from both venues' market text):** overtime is
    included on both (NBA / NHL incl. shootout / NFL / college); NFL ties pay $0.50 on both; soccer is 90 min +
    stoppage on both, draw its own outcome (no extra time / penalties); postponements: both 48h / two days (tennis two
    weeks). Cancellations settle at a "fair price" each venue sets for itself, so a "locked" pair can move a few cents
    either way (esports voids: 0-4c, Nov 2026). **The one both-legs-lose case: ITF tennis walkovers.** Kalshi ITF
    (`KXITFMATCH` / `KXITFWMATCH`) pays $0.50 to both players if the match never starts; US pays the last fair price.
    A pair buying the favourite on Kalshi + the underdog on US then pays 0.50 + (1 - p_fav): on an 80c favourite the
    pair returns $0.70. Kalshi Challenger and esports use a fair price instead. Esports: US settles a tie at $0.50,
    Kalshi's text has no tie rule (BO2 draws). Retirements: both pay the official winner (Kalshi ITF: the retiring
    player resolves No).
  - **The US `/book` endpoint is CDN-cached (`max-age=30`) unless the URL varies:** a random query param gives
    `cf-cache-status: MISS` and a transactTime ~1s old (checked Nov 30 2026). `pmus_logger.read_book` doesn't vary it,
    so `pmus_sizes` reads (paper-account sizes, shadow fill sizes) can be up to 30s stale; `book_ts` shows by how much.

Post-decision stale prices (`research/post_match_stale.py DATA_DIR [--fetch]`, rule fixed in its docstring before
running; Nov 30 2026). Can the side global Polymarket has as decided still be bought below $1 after fees? Decided = global mid
>= 0.97 held 60s, buy only after that; first fill per match at the next tick if the ask is still <= 0.97 / 0.98 / 0.99;
PASS needs ROI t >= 3 by match, the 95% upper bound of the loss rate under break-even, and $10/day.
**NOT WORTH TRADING on either venue.** "Decided" isn't decided: the side lost in 10 of 514 Kalshi esports matches (1.9%),
5 of 362 tennis (1.4%) and 1 of 189 Polymarket US, about what a 97-99c price implies. No voids among them.
- Kalshi esports (Nov 9-30, 583 decided): decision -> close median 27 min (p90 71), -> settlement 32 min. Asks <= 0.99 in 80%
  of matches (median 138 contracts), <= 0.97 in 46% (median 42). First fill: <= 0.97 +3.4% +/- 1.4 (t 2.5, $40/day, 4.0% lost vs
  4.3% break-even), <= 0.98 +0.5%, <= 0.99 +0.3%. Lock-up ~35 min.
- Kalshi tennis (Nov 14-25, 362 decided; books of thousands of contracts): +0.1% to +0.3% (t < 0.3) at every threshold.
- Polymarket US esports (Nov 25-30, 189 decided): asks <= 0.99 in only 39% of matches. <= 0.99 +1.0% +/- 0.2 (t 5.5) but $3/day
  (size measured on 9% of fills, else 3 contracts), and with 1 loss in 74 the bound can't clear the 1.2% break-even.
- The loggers can't show "after the match ended": lag_quotes and pmus_quotes stop when global Polymarket drops the match, and
  Gamma `closedTime` is the UMA resolution, hours after Kalshi has settled. So there is no clean "ended" flag. The post-decision
  window is seen only through Kalshi prints, and those show no edge either.

## Lag paper test (lagtrader.py)

Forward test of the backtest above, against every ask rather than only the ones someone took.
- `python lagtrader.py --seconds 3600` (writes `lag_trades.db`), later `--grade` (settles, then scores fills and
  every logged quote), or `--settle`. Free and read-only on both venues.
- `LagFeed` is both PaperTrader clients. Every `refresh_s` (300s) it links `PolymarketClient.upcoming` matches to open
  Kalshi match-winner events with `EventResolver`. Each tick (`--poll` 1.5s) it makes one Polymarket `POST /books`
  (CLOB, no CDN cache, ~0.3s) and one Kalshi `/markets/orderbooks` call.
- Kalshi `/markets/orderbooks` takes at most 100 tickers, passed as a **repeated** `tickers` param (a list in
  `requests`). A comma-joined value is read as one ticker (returns 1 book, or 400). `get_orderbooks` chunks by 100.
  Batched books serve the scan for 0.5s; the post-latency re-read fetches that one book fresh.
- Fair = outcome 0's CLOB mid (else 1 - outcome 1's), only when the spread ≤ `--max-spread` (0.04) and the price is
  inside 0.03-0.97. A failed Polymarket poll means no fair values that tick, so no trades. `/books` levels aren't
  relied on for order (bids come ascending, asks descending); best = max bid / min ask.
- Trades when the edge is in [`--min-edge` 0.01, `--max-edge` 0.04], in-play only (`--pre-match` to widen).
  `TraderConfig.max_edge` skips as `above_max_edge`. Bigger gaps lost in the backtest.
- **Since Nov 12 2026 04:01 UTC** (session `e4a1996a` on) it also skips sides Polymarket rates under
  `--min-side-fair` (`MIN_SIDE_FAIR` 0.35), counted as `below_min_fair` (`TraderConfig.min_fair`). See Underdogs under
  Lag replay. Compare results before and after that time separately. The dashboard's "would buy" and stretches
  (`tradable_quotes`) apply the same floor and show "Underdog (skipped)". Quotes are still logged for every side.
- `lag_quotes` is written by the feed (`LagFeed(recorder=LagQuoteLog.record)`), not by PaperTrader. Every tick it
  logs **every linked side**: pre-match matches starting within `ahead_s` (2h), and wide or decided Polymarket books
  too, all unfiltered, so `lag_replay.py` can test other rules. Columns:
  - Polymarket: raw mid fair, this side's own bid / ask / spread, book age, and last trade.
  - Kalshi: ask, size at the ask, contracts within 2c of the ask (`ask_size_2c`), bid, size at the bid.
  - Also the edge vs mid, `start_ts`, and names.
  Trading still uses only in-play sides with spread ≤ `max_spread`. Rows are flushed every 500, about 15-30s.
  `grade_quotes` takes one 1-contract buy per ticker per minute by edge band. That's the unconditional test the
  backtest couldn't do. Count matches, not quotes.
- Polymarket `/books` `last_trade_price` is **market-wide**: both tokens report the same number, the last trade in
  whichever direction. The feed orients it per side (last or 1 - last, whichever is nearer that side's mid). Rows
  logged before that fix were corrected in place with the same rule.
- Kalshi results are cached in `market_results` (`fetch_results`): final ones aren't refetched.
- Voided / cancelled matches settle `scalar` on Kalshi, paying `settlement_value_dollars` a YES contract (0.32-0.67
  seen, Nov 2026). `kalshi_client.market_result()` stores them as `"scalar:<value>"` and `result_payout()` turns any
  stored result into dollars a contract; paper (`settle_live_trades`, `won` NULL, shown "void"), shadow and live
  orders all settle at that value. Before Nov 20 2026 they were left open forever. Every-ask grading keeps only yes/no.

## Order flow study (research only; Dec 26 2026)

Do order-book / order-flow signals predict prices, and is anything left after costs? **Prediction yes, trading NOT SUPPORTED.** Report:
`reports/Order flow alpha in prediction markets.md`. Code `research/orderflow/` (`flow.py` features + queue model, `build.py` tables,
`study.py` rule 7a4f5a3c, `sweeps.py` 33fa0dfc, `cats.py` eb9a9d3f, `lead.py` / `extras.py` / `large_orders.py` / `maker_check.py` / `classic.py`
descriptive, `fetch_kalshi.py`). Data `/var/tmp/orderflow` (macOS cleans it; the source is `archive/mmk.db.gz` + server mm.db).
- Best-price imbalance predicts 60s (test t 13.8 US, 7.2 Kalshi) at 0.09-0.15c per SD vs ~2c to cross. OFI explains ~20% of the same
  minute's move and ~0.02% of the next. The other venue's price is the strongest signal; OFI adds almost nothing to static imbalance.
- Depth halving with no trade precedes the price: +0.09c in 5s, +0.15c in 60s (t 13-20), both venues. Useful only to cancel orders.
- 93% of large displayed orders are pulled, 43% within 2s; price moves toward them (+0.32c), so don't filter or fade them.
- Joining the best price for 30s loses 2.7-3.1% (filled as price falls through); real makers' +0.56c comes from sweeps. Resting 1-5c behind
  and fading sweeps lose too. Kalshi taker pick +2.3% +/- 2.6, held -6.9%: fail.
- Kalshi outside sport: no trade-flow signal at 1-60 min (449 random events).
- **Lead only (post hoc):** esports, global price + US book, model fitted Dec 7-15, +2.86% +/- 0.90 (t 3.2) at the full fee on 287 later matches,
  gap alone +1.5% +/- 1.3; 1c worse +0.7%; median fill 0.3 contracts, ~$3 a day. Proposed next: a frozen forward test on `mm.db`, no orders.
- Kalshi has no historical book depth; `/markets/trades` runs ~4 pages/s with 4 threads (public budget 600 tokens, 50 a call).

## Hedged quoting (research/triangulation/; Dec 26 2026; simulated fills, nothing sends orders)

Bids on BOTH teams on Polymarket US esports, 3c under global's mid. **PASS on its frozen rule**; the best-supported strategy so far, but no real
resting order has tested the fills. Report: `reports/Consolidated research and hedged quoting strategy.md` (ranks every inefficiency found).
- `net.py` two-sided simulator (mm_sim's queue model; `strict` = fills capped at the size traded, post-only judged on arrival), `study.py` rule 3d76c09e,
  `strict.py`, `attack.py` (stress, stale-price placebos, Dec 2-6 replication), `budget.py` (one request budget for all matches), `limits.py`,
  `forward.py` rule b934ef8e; `makers.py` / `state.py` descriptive; `fetch.py` / `table.py` / `explore.py` three-venue taker idea (no use in play).
  Data `/var/tmp/orderflow/esports` (from Dec 7), `/var/tmp/tri/first` (Dec 2-6), both from `research/pmus_reversal_fetch.py HOST OUT [START END]`.
- Test Dec 13-26 (373 matches): held +2.46% +/- 0.60 (t 4.1), $36/day at 10 a quote and 20 net; strict + 15 requests/s +2.6% (t 4.1). Dec 2-6 (320 matches):
  +2.2% +/- 1.0 (t 2.3), 30-min only +1.3% (t 1.2). 1s delay +2.4% / +1.5%. Quoting off a 60s old price loses 1.4-2.6%.
- 92% of contracts end up paired (each pair pays $1): that is why the error is 0.6 points vs ~5 for the one-sided maker tests that failed.
- Unbudgeted it wants up to 177 requests in a second (limit 25). A latest-wins queue with price cuts first works at 8-15 a second.
- 4c looked better in both sets; 3c stays (frozen). Capital ~$300 at this size.
- **Forward test:** matches from 2026-12-28 00:00 UTC, one look at 300 matches with a fill. Needs `mm-logger` running (~0.5 GB a day with pmus.db).
- **Two-sided shadow, built Dec 27 2026 (`mm_live.py --hedged`, limits `HEDGED`, own DB `mm_hedged.db`; `deploy/mm-hedged.service`).** Refuses real money. One
  shared budget of 12 requests a second plus a burst of 6, pulls and price cuts first, newest price wins; every request saved as `pending` before it is sent (can't save = not sent, except pulls);
  quotes only while pmus.db says the match is live. `research/triangulation/replay.py first|test` runs recorded data through the live engine: +2.4% / +2.6% against
  budget.py's +1.9% / +2.6%, contracts by match correlate 0.99, waits under 0.25s. Server check: 70s with upcoming matches treated as live, 10 quotes, 0 errors,
  ~21 ms from global's change to our request.
- **Shadow running on the server since Dec 28 2026 02:38 UTC** (user's decision; service `mm-hedged`, `/var/lib/tradingbot/mm_hedged.db`, no orders). It answers one question: do we keep
  up in live matches? The profit verdict stays with `forward.py` (which still simulates 15 a second). Dashboard: http://localhost:8502/#/hedged (`/api/hedged`, `webapi/hedged.py`).
  - Since Dec 29 2026 the page also shows the three forward tests (`hedged.FORWARD`: hedged quotes, pause, dodge): finished matches, about how many count (81% had a fill Dec 2-26) and the expected look date at the
    last week's pace. Counts only: the rules allow no returns before the look. Status comes from `experiments.toml`, so copy that to the server too when a verdict is recorded.
  - Pace: about 9 counted matches a day over the holidays (about 28 a day Dec 2-26), so the looks fall between about mid-January and Jan 31, not a firm Jan 11.
  - Request cap: 15 a second with a burst of 15 let 29 through in one second on recorded matches (limit 25 for our whole address; another docs page says 20). 12 + 6 = at most 18, same
    simulated return (+2.65% vs +2.64%), slowest 1% of waits 0.36s on the worst day. The rulebook (5.3(c), Apr 2026) bans "excessive messaging" without a number; we'd send ~36,000 requests
    a day (~60 a fill): ask Polymarket US in writing before any real pilot.
  - Fixed Dec 28: a feed marked down after 20 quiet seconds never came back until the match list changed (`Maker.heard`).
- **Live fill tracking rebuilt Dec 27 2026 (live path only, never run against the exchange).** Before, a fill racing with a cancel, a re-price or the answer to a place was lost, and one
  seen by both the stream and a lookup could count twice. Now every live order has a record (`Order`, table `ml_orders`) that outlives its quote; stream and lookup totals are compared with
  what is booked, and it is looked up until final, across restarts. Halts: an order unconfirmed for 2 min, a re-price that returns a new id.
  Shadow replay of Dec 2-6 identical before and after (11,592 rows), so the server's copy wasn't updated.
  - Docs (Dec 27): modify's answer is an empty acknowledgement and quantity is the total incl. filled; whether the id stays, and how fills then count, isn't stated. Modifies done as cancel/replace can
    be rejected for a 5s "Order Processing Max Delay Exceeded". Both need a first real order to settle.
- **Crash-tested Dec 28 2026 (live path; `tests/mm_crash.py`, sample in `tests/test_mm_crash.py`).** The real `Maker.run()` in simulated time against a fake exchange, killed at every request and database write, with
  lost / silent / refused answers, dropped feeds, a full disk and stops, then restarted. With the same harness the old code failed 455 of 4,304 runs: lost a fill, left an order resting, doubled up, passed a cap or used an old price. Now 0 of 8,608.
  - Fixed: places whose answer was lost, or that we died before saving, are looked for across restarts, and their match isn't quoted meanwhile; an unanswered re-price is pulled; contracts on orders no longer quoted
    count against the caps; stopping waits for requests on their way; books are cleared when a feed drops; saved writes keep their order.
  - ~2% of the crash runs end in "check the account": quoting halts, across restarts, until `mm_live.py --db X --checked` after looking by hand. It never books a guessed fill. A net position of 0 proves nothing if places on both
    teams are in doubt (they cancel out).
  - The fake exchange follows the docs, not observed behaviour, so a first real order is still needed. Shadow is unchanged (replay of 373 matches: same 8,346 fills and 503,052 requests) except that it now waits for new
    books after a reconnect. On the server since Dec 28 2026 20:51 UTC (`mm-hedged` only; old file `/var/tmp/mm_live.before-dec28.py` there).
  - Run: `arch -x86_64 .venv/bin/python tests/mm_crash.py --jobs 4 --first 200` (~1 min a seed; fresh seeds find more than repeats).
- **Same rule on Kalshi esports: FAIL (Dec 28 2026; `research/triangulation/kalshi.py fetch|check|run`, hash in the registry; report and data `/var/tmp/kalshi_hedged`).** YES bids on each team's own
  Kalshi market, 3c under global, Dec 3-15, 484 matches: held -2.03% +/- 0.50 (t -4.1, 383 matches), 30 min -1.9%, halves -3.5 / -0.9%, -$43 a day; 1s delay -2.4%, only trades past us -2.4%, 2c and 4c
  also lose. 91% paired, but pairs earned $623 and leftovers lost $1,140.
  - Why (`kalshi_why.py`, descriptive): fills start 2.9c under global on Kalshi and 3.0c on Polymarket US; 5s later 0.1c dearer than global vs still 1.2c under. Whoever sells to us on Kalshi is
    ahead of global's price. Control: Polymarket US on the same matches and settings +1.8% +/- 0.6 (t 2.9), so the simulator isn't the reason.
  - Limits: books ~1.2s apart, best level only. Valorant +2.9% (57 matches, t 2.4) is one of three splits, not a lead. Don't build Kalshi quoting or faster Kalshi recording for this.
- **Why it works, and does it transfer? (Dec 28 2026; `research/mechanism/why.py build|run OUT`, rule hash in the registry; `extras.py` descriptive; data and `report.txt` in `/var/tmp/mechanism`).**
  **TRANSFER NOT SUPPORTED: no other sport passes.** Same frozen two-sided rule on Polymarket US priced off Kalshi, Dec 3-15, no request limit:
  - Tennis +0.69% +/- 0.37 (t 1.8, Holm p 0.20, 1,150 matches, halves +1.8 / -0.3%, $28/day); men's college basketball -0.2%, NBA -0.4%, soccer -0.7%, women's college -1.3%, NHL -4.8%
    (t -3.0). NFL +1.4% (26 games) and college football -0.3% (19) are too few. Control: esports priced off Kalshi +0.9% (t 1.3), so the leader's price matters.
  - Why, on real esports trades 3-15c under global (no fill model; 5-min value). Supported: more is kept after an order that swept 2+ prices (+3.95c vs +1.88c, t 6.5) and on Polymarket US
    than on Kalshi in the same matches (+3.4c vs +1.8c, t 3.8). Not supported: quiet matches (they keep LESS, +2.0c vs +3.6c) and "global hadn't just fallen" (+0.7c, t 1.6).
  - Caution: on those real trades +3.46c at 5 min is +0.21c +/- 1.13 at the result. A few big CS2 matches cause much of it (at most 500 contracts a match: +2.5c, t 2.9). The strategy's own
    simulated fills don't fade (result minus 5-min value +0.1% +/- 0.8 / +0.1% +/- 0.6).
  - Real trades 3-15c under Kalshi keep +1.4 to +3.8c after 5 min in every sport, yet resting 3c under Kalshi doesn't pay: that average picks good moments with hindsight.
    Value every trade that reaches a bid 3c under at the bid's own price (the honest version) and tennis keeps +0.8c, men's college basketball +1.4c, NHL -4.7c.
  - Leads only: tennis (Challenger +1.4%, t 2.4, one of five splits), which would need a new rule on new data. The Kalshi books were read ~1s apart.
- **Adversarial audit (Dec 27 2026; `research/hedge_audit/`, fill-ladder rule 61b9516f; report `reports/Hedged quoting adversarial audit.md`):** ROBUST TO THE FILL MODEL by its rule, real
  fills still unproven. 693 matches: base +2.67% +/- 0.56, always last in line +2.5%, only trades past our price +2.6% (t 4.0), 2c+ past it +2.4% (t 2.7); with 15 requests/s and 1s:
  +1.2% (t 2.2, ~$18/day) and +0.7% (t 0.9). 5s reaction +0.6%.
  - Bought 3.2c under global, global falls 2.1c in a minute (random moments 0), ~1.3c a contract is left. Pairs +$946, unpaired -$224; 81% of opened contracts pair (median 7 min), 37% of
    pairs cost $1+. Pairing cuts the noise, it doesn't create the profit. Market making, not arbitrage.
  - Global and US are equally accurate here (Brier 0.1788 / 0.1789) and neither simply leads; a 2c+ disagreement resolves 1.9c +/- 0.9 toward global.
  - ~10% of global's updates reach the logger > 0.25s late (US 0.4%). CS2 +1.3% vs +5.3% for Dota 2 / Valorant (descriptive). Global's depth isn't logged.
- **Global order book depth, recording since Dec 28 2026 07:25 UTC** (`depth_logger.py`, service `depth-logger`, `/var/lib/tradingbot/depth.db`; public feed, no keys, no orders). Every size change at every
  price on global for esports matches from 10 min before the start to 4h after, team 0's token only (team 1 is its mirror). `book_at(con, tok, ts_ms)` rebuilds the book, None while the socket was down.
  Question it is for: does size behind global's best price warn of a move before it hits our bids? No study or rule written yet: fix the rule before looking.
  - Checked live: best prices equalled the exchange's on 2,959 of 2,959 changes, 0 sequence gaps. Pauses itself under 5 GB free. Its own service, so `mm-logger` (the forward test's data) is untouched.
  - Changes carry `epoch` / `seq` (contiguous per token), so a missed message shows up in `gd_status.gaps`.
- Survivorship trap hit here: marking fills only while global is 5-95c drops decided matches (mostly losers). Mark at any level, then the result.
- Live on Dec 26: paper hold +3.2% +/- 2.5 (734 matches; +0.9% at the full fee), real stage 2 +$56.60 (+4.3% +/- 4.0, 774 matches).

## Tennis edge study (research/tennis_edge/; Dec 28 2026; research only, simulated fills)

Is there any workable tennis strategy? **Nothing proven; one lead (INCONCLUSIVE by its own rule).** Data: Kalshi + Polymarket US, Dec 3-15 (`data.py`, 1,802 markets, split at Dec 9 00:00 UTC before
exploring), plus Kalshi quotes Nov 14-25 (594 markets, `slow.py`). Outputs `/var/tmp/tennis_edge`.
- **The lead** (`tennis_study.py`, rule frozen, hash in the registry): in play, bid for both players 4c under the LOWER of the two venues' mids while they agree within 1c. Picked from ~80 designs on the first
  half (+5.3%, t 3.3, 402 matches); **later matches +1.27% +/- 1.36 (t 0.9, 404 matches), 30 min +0.6%, halves +3.4 / -0.4%, $16/day** at 10 a quote. 5s after a fill +2.0% (t 5.9), then it fades.
  Old prices (60s) lose 3.4%. 3c: -0.4%; 5c: +3.2% (t 1.6, not the rule). At ~62 matches a day, a true +2% needs about 2 weeks to reach t 2 and 4 weeks for t 3; +1.3% about 9 weeks for t 3.
  All of these matches are now used up: the next step can only be a new recording (nothing records tennis since Dec 15).
- **Trap:** buying on Kalshi within 0.3s of a Polymarket US jump looks like +3-20% (t 20-40). It is our ~1s Kalshi polling: the gap is gone 1.5s later (1-7% fill). Exact Kalshi trade times
  (`tape.py`, `lead.py`) show both venues move together. Never test a sub-2s taker idea on `mk_k`.
- Buying on Polymarket US when Kalshi looks higher loses 2-6% at every gap. Joining the best bid loses 0.2-1.4%, with or without book imbalance.
- Slow signals, both samples: favourites, comebacks, pre-match favourites who trail, momentum, reversals. None beats its ~1.8c cost. 5-min momentum after 10c+ moves is real but only +0.3-0.5c.
- `engine.c` is net.py's strict fill model in C (tests check they agree): 60 designs on 944 markets in ~20s.

- **Other ground truths and order patterns (Dec 28 2026; exploration on the earlier matches only).** None makes a tennis strategy:
  - Jump timing (`rhythm.py`): a 2c+ jump starts within 5s 5% of the time 2-15s after the last one, 19% at 30-50s (the next point), 35% once the five-level book is under 10% of its usual size.
    Joining the best bid only 2-15s after a jump with a full book lifts -1.3% to about 0. Fills within 2s of a jump lose ~10%.
  - Order patterns (`patterns.py`): 18 signals (imbalance, flow, order size, drain, returns, x jump risk) forecast 0.6-0.9c at best; buying costs ~2.5c. Orders of 1-9 contracts predict, larger ones don't.
    Takers in the 3s before a jump are right only ~50% of the time.
  - Player ratings (`results.py`, `ratings.py`; Elo on 73,698 settled Kalshi matches): Brier 0.2215 vs the market's 0.1783; nothing added to the price (t 0.3). Set-1 markets (`sets.py`): nothing added.

## CS2 team ratings (research only; Dec 28 2026)

Do ratings from past results know anything Kalshi's pre-match CS2 price doesn't? **NOT SUPPORTED.** `research/cs2_ratings/`: `fetch.py results|prices OUT`, `ratings.py` (pure; Elo and day-by-day
Bradley-Terry, tuned on Jul - Sep results only), `study.py OUT` (hash 1bae160d, fixed before any price was fetched). Reports in `archive/cs2_ratings/`, data `/var/tmp/cs2_ratings`.
- 10,219 matches, 965 teams since late 2025, 7% void. **Test Oct 1 - Dec 27 2026, 2,225 matches:** adding ratings to the price saves 0.00055 +/- 0.00044 of log loss (t 1.2); 620 bets -0.6% +/- 1.9, halves +2.3 / -3.9%;
  1c worse -5.3%. Accuracy: price 66.0%, ratings 63.5%, always comparing 10 minutes before the start. Ratings alone lose 3-6% at gaps of 2-10c.
- Most bets (489 of 620) came from the fit thinking favourites too cheap, not from ratings; later favourites were priced 66.4% and won 66.0%.
- Post hoc only: ratings carry some weight where the spread is over 2c (t 2.4) or a team has under 20 matches (t 2.3), none for well-known teams (t 0.2).
- Not tested: map picks, rosters, player form (Cito's full history is $299 a month and its terms don't guarantee rights to the data). A true edge under ~5% a bet could be missed.
- API: `custom_strike.esports_competitor` is a stable team id; `rules_primary` has the scheduled start; `KXCS2MAP-<match>-N` gives map scores; 1-minute candles for old markets run ~4 a second.

## When to stand aside: esports hedged quotes (research/tennis_edge/timing_study.py; Dec 28 2026; simulated fills)

**Two of three filters PASS on later matches** (rule and hash fixed first; chosen among ~24 on 421 matches before Dec 13, tested on 292 from Dec 13; difference vs the frozen 3c rule on the same matches):
- **C, pull both bids for 2s after either venue's mid moves 2c+ in a second:** 30-min value +1.33 points (t 2.1, Holm p 0.036), held +3.5% vs +2.5%, 18% FEWER requests. 5-min +1.24 (t 3.2).
- **A, pull while the US five-level book is under half its 2-min median:** +1.02 (t 2.5, p 0.020), held +3.3%, but 26% MORE requests. B (venues within 2c): +0.38, FAIL.
- They improve return per contract, not income: $34 / $38 a day vs $33 (30% / 16% fewer contracts). Stress (`timing_stress.py`): both halves, 1-5s pauses, 40-60% cut-offs, 1s delay (+1.8 / +1.6) and only trades past us
  (+1.7 / +0.5) keep the sign. CS2 and Dota 2 only; Valorant -0.4. Without the 10 matches that helped most, the gain is about 0.
- **Nothing was changed:** the frozen strategy, its forward test and the shadow bot run as before.
- **Forward test of C (the pause), rule FIXED Dec 28 2026 ~17:35 UTC** (user's decision; `pause_forward.py DIR`, hash 3db51cdf): matches from 2026-12-29 00:00 UTC, pause minus base on the same matches,
  one look at 300 matches with a base fill or Jan 31 (at least 150). PASS: 5-min difference t >= 2, 30-min and result differences > 0. Before the look it prints only the count.
  - 5 minutes is the main measure because only it is measurable: 713 earlier matches gave +1.3 (t 4.9) at 5 min, +0.9 (t 2.2) at 30 min, +0.7 (t 1.7) at the result.
  - Data: `research/pmus_reversal_fetch.py root@HOST DIR 2026-12-29 2100-01-01`. Read-only, nothing new runs on the server; it needs `mm-logger` and `pmus-logger` through January (19 GB free on Dec 28).
  - `tests/test_pause_forward.py` hashes the simulator's source: don't edit `esports.work`, `maker.engine`, `engine.c`, `net.load` or `look.at` before the look.
  - **Results queue was stuck (found Dec 28 2026; fixed in `pmus_logger.awaiting_result`, on the server since Dec 28 18:37 UTC).** It asked Gamma about the 10 oldest unsettled matches of the last 7 days, and ten without results
    (nine cancelled) filled it: 13 finished matches were waiting, and 7 played ones had aged out unrecorded earlier. Now the least recently asked go first. Both forward tests, the paper accounts and the
    maker logs need these results. Old file: `/var/tmp/pmus_logger.before-dec28.py` on the server.

## Alpha discovery (research/alpha_discovery/; Dec 29 2026; research only)

Mined our own logs for something new. Report: `reports/New alpha discovery and research roadmap.md` (ranks five ideas, three proposed experiments; appendix = the whole registry via `inventory.py`). Data `/var/tmp/alpha`.
Splits fixed first: esports before / from Dec 15, sports before / from Dec 9, combos before / from Dec 17. **All of it is now used**; matches from Dec 28 were not read (only trade sizes of one, to check the volume counter).
- **Trader labels** (`taker_intent` / `maker_intent` in the US trade feed): `UNDEFINED` = read as an exchange-connected member ("pro"; an inference: our 1,365 API fills are never it). Held-back (`confirm.py`, 639cb1bb):
  resting orders keep +1.47c from ordinary opening takers (t 9.7) and lose 1.24c to pros (t -6.4) in esports, +0.55 / -1.20c in other sports. Our simulated hedged fills: pros hit 26%, ordinary minus pro +5.7c at 30 min
  (t 4.3), +6.6c at the result (t 3.4). Ordinary makers as a group earn about nothing: what they win from ordinary takers, pros take back.
- **Pro-risk model** (`predict_pro.py`, 7be8d311): AUC 0.764 on held-back fills, but low- minus high-risk fills +2.1c at 5 min (t 3.7), +0.7c at 30 min (t 0.6): **NOT SUPPORTED**, best lead.
  Trap: features must use trades at least 0.25s old, or other fills of the same order leak the label (0.85 became 0.72).
- **Demand map** (`confirm_map.py`, fab3e07c): Valorant's premium (+0.56c over other games) and college basketball's before the start persist; the evening premium does not; team premiums don't repeat.
- **Before games** resting orders keep 0.2-0.5c on 4-5M contracts a day, but joining the best price loses 0.3-0.5c (`pregame.py`): it is queue priority. Resting 1-3c behind 2-6 hours early also **FAILS** (`early.py`, ae92debb; six versions -0.2 to -0.6c, 59-69% run over; Dec 9-15 not read).
- **Forward test, FIXED Dec 29 2026 (`dodge_forward.py`, 414520ff; user's decision):** the frozen 3c hedged rule with bids pulled while a refitted model (`dodge.py`, `dodge_model.json`) expects a pro to hit them, against the rule
  and a placebo. Matches from 2026-12-31 00:00 UTC, one look at 300 (mid-January to Jan 31, by pace), **after** the looks of `forward.py` and `pause_forward.py`. Used matches Dec 15-26: +2.5 points at 5 min (t 4.1), +3.1 at the result (t 3.1), same
  dollars from half the contracts, placebo ~0; not a clean test (the idea came from their fills). `tests/test_dodge_forward.py` hashes the code and model: don't edit them before the look.
  Commands: `python research/pmus_reversal_fetch.py root@HOST DIR 2026-12-31 2100-01-01`, `dodge_forward.py labels root@HOST DIR`, `dodge_forward.py DIR`. Needs `mm-logger` and `pmus-logger` through January.
- **Kalshi combos** (`combos*.py`, a3a1673a; 18.9% of trades): different-game sellers kept +19.7% then +0.0% +/- 7.7: **NOT SUPPORTED**; 0.16c left after the fee. Same-game is 14% above independent legs, real correlation unknown.
- Rejected: quoting inside wide spreads, resting at 95c+, following labelled takers. The public feed omits some volume (exchange counter a median 1.46x the tape).

## Soccer quoting (research/soccer/; Dec 29 2026; research only, simulated fills)

Do the esports-style resting bids work on soccer? **NOT SUPPORTED: both designs fail their rule; one lead (the minute after a goal).** Polymarket US soccer, Dec 3-15, 399 matches (three yes-no markets each), split at
Dec 9 00:00 UTC. `volume.py`, `quotes.py` (64 designs), `goals.py` (26 more), `goal_study.py` (rule 43a5f310), `extras.py`; data and `report.txt` in `/var/tmp/soccer`, copy in `archive/soccer/`.
- **Volume** (`volume.py`): Polymarket US has 8% of the combined Kalshi + US contracts in soccer vs 12-16% in NBA / NFL / NHL / college / esports, 10% tennis. Median 17k contracts a match (Kalshi 217k); EPL mean 372k vs 3.5M.
- Before kick-off the spread is 1c with ~17-25k contracts queued at the best price; in play ~300-500. Always-on bids 1-4c under any fair lose or make nothing: goals run them over.
- **Quiet minute:** bids only 5-60s after a 6c+ move in 10s (play has stopped). Picked matches: D1 5 min +9.3%, result +18.8%. **Later matches: D1 5 min +8.8% (t 2.2), 30 min -0.5%, result -2.3% +/- ~8; D2 +3.8% (t 1.4) / -1.5% / +2.2%: FAIL.** The
  same windows 5 minutes later lose; 1s delay and only-trades-past-us keep the 5-minute gain. Both periods, post hoc: 5 min +9.1% (t 4.0), ~$7 a day at 10 a quote, ~$20 at 50.
- After a goal the price neither drifts nor reverses (|t| < 1.7 to 15 min in Kalshi's price), so there is nothing to buy as a taker.
- All recorded soccer is used; nothing records it since Dec 15.
- **Same designs resting on Kalshi: FAIL (`kalshi_study.py plan|fetch|run OUT`, rule fe97362e).** Recorded Kalshi books, its public trades, maker fee (0.0175 in the big leagues), only trades past our price: D1 5 min +0.4% (t 0.2),
  result +2.0% (t 0.5), 130 matches; D2 -0.4%, +1.8% (t 0.7), 174 matches; 1s delay -1.8% / -1.6% at 5 min. The 5-minute gain exists only on Polymarket US.
- **Trap:** don't rebuild Kalshi's prices from its trades (`kalshi_goals.py`): they go stale just as a goal moves the market, and the same bids then look like -4% to -14%. Against recorded books (`kalshi_books.py`) it is about 0.
  So matches without recorded books can't be tested.

## Soccer deep dive on Kalshi (research/soccer_deep/; Dec 29 2026; research only)

Is any Kalshi soccer market mispriced enough to trade? **NOTHING FOUND: the exploration gave one candidate, and it FAILED its test.** `PLAN.md` (ideas and date split, written first), `fetch.py`, `build.py` (prices + score read from the
totals ladder), `model.py`, `states.py`, `trades.py`, `side_quotes.py`, `scores.py`, `bias.py`, `decided.py`, `scored_study.py`; data `/var/tmp/soccer2`, reports `archive/soccer/deep_*`. Explored: kick-offs Nov 21 - Dec 10 (1,999 matches),
trades Oct 1 - Nov 20. **Kick-offs Dec 11-28 are downloaded and were never looked at.**
- **Already scored (rule 1df0c52e): FAIL.** Buying "player X to score" at 95-99c once it has traded there for a minute: -0.66% (t -1.1), 21 of 488 markets lost (4.3% vs 1.4% break-even). In the exploration none had lost.
- **Buying at the quote:** 1 of 1,265 cells with t >= 3, median -5.9%. Game state, big clubs, draws, drift: nothing. YES buyers lose far more than NO buyers (exact scores -30%).
- **Do a match's markets fit together?** To ~1-1.6c. Buying what the goals model (from winner + totals) calls cheap doesn't pay; 0 outright locks.
- **Selling exact scores before kick-off:** ~0.3c a contract at the ask, behind ~9,000-13,000 contracts (live check of a few EPL matches).
- **Resting inside wide in-play gaps** (60 matches, simulated): 2c from fair, pulled 0.5s after a move, +0.8c at 5 min (t 1.4). "Wins by 2+" at +20c was five matches; the other ~1,800 show no bias.
- **Trap: include markets that never traded** (`fetch.py candles OUT START END never`). Leaving them out keeps winners (a scorer's market trades after he scores): first goalscorer looked 2.8c cheap and buying every score looked like a sure
  profit in 73-93 matches. With them, neither exists.

## Soccer statistics (research/soccer_stats/; Dec 29 2026; research only)

Does better soccer data (shots, corners, cards, fouls, rest days, live events) know something the price doesn't? **NOTHING FOUND.** `PLAN.md` (ideas and date split, written first), `market.py`, `corners.py`, `quotes.py`,
`versus.py`, `events.py`, `panel.py`, `press.py`, `corners_live.py`, `fouls_study.py`, `worth.py`; data `/var/tmp/soccer3`, reports `archive/soccer/stats_*`.
- **Before the match:** shot, corner and rest-day ratings add nothing to bookmakers' closing price (8,312 held-back matches, every |t| <= 1.5); nor does this season's expected goals (1,732 matches, in-sample).
  The corner forecast is good (slope 1.01 on 7,420 unseen matches) but Kalshi's corner price is as good or slightly better (100 matches); buys at 2%+ gaps lose 11-16%.
- **In play** (1,931 matches, 448 with every shot): shots, corners, cards, substitutions add nothing to the price; after the stoppage board, totals priced 49.8% happened 49.8%. Corner markets in play have a 21c spread.
- **Many fouls so far, buy under (rule c0345a67): FAIL.** The best of ~112 in-play cells (+15.9%, t 2.5, Nov 21 - Dec 10) lost 8.3% +/- 3.5 on matches it wasn't picked on (Oct 1 - Nov 20, 543 matches, 4,441 buys), both halves negative;
  buying over loses too (-4.4%). Kick-offs Dec 11-28 stay closed, never looked at.
- **What live shot data could be worth at best** (`worth.py`, a rough calculation from arXiv 2605.16066's coefficient, assuming nobody else uses it): moves a fair price 1.4-1.8c against 1.6-2.0c of cost; beats the cost about a third of the time, by 1.1-1.4c.

Data sources checked Dec 29 2026:
- **Kalshi's own play-by-play** (free, documented, no key): `/milestones?type=soccer_tournament_multi_leg`, `/live_data/milestone/{id}`, `.../game_stats`; finished matches stay readable; ~7 matches a second, no 429s. About a quarter of
  matches have every shot and foul; the rest only goals, corners, cards, substitutions. No expected goals. 9-13% of matches miss a goal or keep a ruled-out one. Genius events carry two times: a median 1.9s apart (302 matches); our own delay in a live match isn't measured.
- **Kalshi's Developer Agreement v1.1 (section 3)** limits the API to a member's own trading on Kalshi, storing data included, bars sharing it, and bars using the API to monitor its performance. Its separate Data Feed Program (CFTC filing, Oct 14 2026)
  covers basketball, football, table tennis and elections for members with 1%+ of maker volume: not soccer.
- **football-data.co.uk** (free, private light use): 22 divisions, shots, corners, cards, referee, closing odds; expected goals from 2026/27 only. Use the address without `www.`.
- Paid: Sportmonks EUR 29-249 a month plus EUR 199-399 for live expected goals (updated every 30-60s); API-Football about $19. The official low-delay feeds (Genius, Sportradar, Stats Perform) are contracts with sportsbooks, no public price.
- Not used: StatsBomb open data (its licence forbids commercial use, analysis included), FBref (lost its advanced stats Jan 2026), Understat, FotMob, Sofascore, ESPN (automated access blocked or barred).
- Trap: the feed's clock starts at the real kick-off, not the listed one, and half-time length varies: `panel.py` times events from the feed's own stamp or the usual delay, never from prices.

## Soccer alpha discovery (research/soccer_alpha/; Dec 29 2026; research only, simulated fills)

What do full one-minute bars of every Kalshi soccer market show? **Both frozen rules FAIL; one lead (deep dips on the side a goal can't hurt).** Report: `reports/soccer_alpha_discovery.md`. `PLAN.md` (split and bars, written first), `fetch.py`, `build.py`,
`fair.py` (goals model + what the next goal does to each price), `mine.py` / `placebo.py` / `boost.py` / `tapes.py` / `early.py` / `hours_view.py` (scans), `dips.py`, `study.py` (hash d74f456a), `stress.py`; data `/var/tmp/soccer4`, outputs `archive/soccer/alpha_*`.
EXPLORE Nov 24 - Dec 10 (1,483 matches), CHECK Oct 1 - Nov 20 (700 random), TEST Dec 11 - 28 (1,145). **All used now**, except that rule A was never computed on Dec 11 - 28.
- **A, offer a team at 5 - 15c in a 2c+ spread, held:** +2.8c where found, CHECK +2.0c (t 1.2): FAIL. **B, bid 5c behind where no goal can hurt by over 0.5c, 5+ quiet minutes:** 5-minute value CHECK +4.7c (t 3.2), TEST +2.2c (t 1.85, Holm p 0.065): FAIL.
  B closed at the real quote with the fee kept only +0.7c (t 0.8) on CHECK + TEST.
- **Lead only (seen after the verdict): 8c behind** keeps +3.5c sold (t 3.2), +8.6c held (t 2.5), 172 CHECK + TEST matches, $1.30 - 3 a day at 10 contracts; deeper is steadily better, the side a goal can hurt -5.8c.
  (First written as +4.3c: fills with no quote inside 15c were closed at the result. Close at the last quote whatever the spread.)
- **Forward test of the 8c dip, rule FIXED Dec 29 2026** (user's decision; `dip_forward.py`, hash in the registry): kick-offs from 2026-12-30 19:15 UTC (moved earlier from Dec 31 before any had kicked off, user's request), one look at the first 200 matches with a fill (about 25 - 40 days) or the end of February (at least
  120). PASS: sold at the quote after 5 minutes t >= 2, held > 0, both halves > 0, > 0 without the best five. Nothing runs in between; prices are public and downloaded afterwards into `archive/soccer/forward`.
  Command: `arch -x86_64 .venv/bin/python -W ignore research/soccer_alpha/dip_forward.py update` (~6 min, every two weeks or so, because Kalshi moves markets to a slower archive after about 5 weeks). It shows only the count until the look.
  `tests/test_soccer_alpha.py` hashes the code it uses (`study.dip`, `dips.orders`, `quote`, `build`, `fair`, `soccer_deep` table / score / model, `fetch`): don't edit those before the look.
- Goals are what ruin resting orders: at the best price the side a goal can hurt loses 3.7c in 5 minutes, the other 0.5c. Taker: 0 of 29,695 cells with t >= 3 at 5 minutes. Before kick-off, main prices are within 1 - 3c of results.
- **Traps:** a 5-minute value at the mid isn't money, so also close at the quote (`stress.py`). In thin markets the price can leap past an offer with no trade printed: count that as a fill too, or losses go missing. Ideas found on the first 335 - 700 matches mostly vanished by 1,483.

## Breakout study (research only; Dec 26 2026)

Do opening-range breakouts, volatility-compression breakouts or failed-breakout reversals pay? **NOT SUPPORTED: nine tests, nine FAILs.** Report:
`reports/ORB and volatility breakout research.md`. Code `research/breakout/` (`fetch.py` Kalshi sample, `events.py` tables, `study.py` rule bc8ed20c,
`fade.py` rule 8ad583dd, `answers.py` / `capital.py` descriptive); outputs `archive/breakout_reports/`. Books never pooled: Kalshi (3,698 random
markets closed Oct 1 - Dec 25, 1-minute candles, no sizes), Polymarket US esports (Dec 7-26) and other sports (Dec 3-15).
- Average move after a break -0.4c to +1.3c vs 2-4c cost; plain breaks lose 3-4%, and 1.5-2.5% with no fee. Compression: no better than other
  breaks, smaller later moves. ~25-55% of breaks fail, and the way back pays nothing either.
- Kalshi ORB pick (1,000th contract, 5 min, volume, 24h) +5.4% +/- 5.2 on test: 5 of 146 events are most of it, 31% of neighbours positive. Not a lead.
- The other venue's price explains it: 2c+ ahead of the break +1.8-2.5c in 5 min, 2c+ behind -1.7c; the break itself adds ~0 (t 1.0 / -0.4).
- Least settled: Kalshi breaks after a compressed 24h, +1.9c +/- 1.0 next day vs 3.1c cost (262 events).
- Kalshi listing calls: page by random close-time windows for big series, and pace ~0.5s (100 tokens) / 0.27s for candles; faster only draws 429s.

## Always-on server (deploy/)

- **Retired Dec 6 2026 (user's decision; the server disk reached 91%, ~3 GB a day):** the Kalshi lag bot (`lagtrader`
  paper + shadow, and `lagtrader-settle.timer`; real money had stopped Dec 3 with no open positions) and `arb-logger`.
  `deploy.sh` keeps all three disabled. `lag_trades.db` (13.7 GB) is on the laptop as `archive/lag_trades.db.gz`
  (sha256 checked against the server's file) and was deleted on the server; `lag_tennis.db` went the same way.
  The journal is capped at 200 MB (`SystemMaxUse` in journald.conf). Still running: pmus-logger (with the live
  Polymarket US trader), mm-logger, mmk-logger (kept to its Dec 10 first look, ~2.3 GB a day), the dashboard and the
  tax-ledger timers. To use the archive: `gunzip -k archive/lag_trades.db.gz` (needs ~14 GB free), then
  `lag_replay.py --db archive/lag_trades.db`.
The lag test runs on a small Ubuntu cloud server so it keeps logging with the laptop closed.
- `deploy/deploy.sh user@host` covers the first install and every code update. It installs python3-venv, sqlite3
  and rsync, creates an unprivileged `bot` user, and rsyncs the code to `/opt/tradingbot` (no `.db`, `.venv`,
  `.git` or `research/`). It builds the venv and installs `deploy/lagtrader.service`.
- The service runs `lagtrader.py --seconds 86400 --db /var/lib/tradingbot/lag_trades.db`: one session (run id) a
  day, restarted by systemd after each day and after any crash (`Restart=always`, 30s). SIGTERM is turned into a
  clean stop, so quotes are flushed and the run recorded.
- `lagtrader-tennis.service` runs the tennis version (`--sport tennis --min-side-fair 0.65 --favourites`) into its
  own `lag_tennis.db`, so the esports test is untouched. Its dashboard tab was removed on Nov 25 2026 (the result it was
  built on is retracted) and the service was stopped the same day, with the user's OK (`deploy.sh` keeps it disabled). On Dec 6 2026 (user's OK, server disk at 91%) `lag_tennis.db` (5.4 GB) was moved to the laptop as `archive/lag_tennis.db.gz` (729 MB, sha256 of the uncompressed file d3c53ca5...ed25, matching the server's) and deleted on the server.
  The dashboard ignores `*tennis*.db`.
- `pmus-logger.service` runs `pmus_logger.py` into `/var/lib/tradingbot/pmus.db` (see Polymarket US logger).
- `lagtrader-settle.timer` runs `lagtrader.py --settle` hourly (both DBs), so the server's fills get their P&L without anyone
  logging in.
- `lagtrader-dashboard.service` runs Streamlit bound to **127.0.0.1:8501 only**, with
  `DASHBOARD_DB=/var/lib/tradingbot/lag_trades.db` and `DASHBOARD_READONLY=1` (hides Run simulation and Coverage
  scan, which would write mock runs into the lag DB or spend OddsPapi quota). It's capped at `MemoryMax=900M` and
  `Nice=10`, so the bot comes first. To view it, run `ssh -N -L 8501:127.0.0.1:8501 root@HOST`, then open
  http://localhost:8501 (a local Streamlit on 8501 has to be stopped first). Nothing is exposed publicly. The
  tunnel target must be `127.0.0.1`, not `localhost`: on the server `localhost` resolves to `::1` first, and
  Streamlit listens on IPv4 only, so a `localhost` target gives "channel N: open failed: connect failed: Connection
  refused" on every page load.
- **Always-on tunnel on the Mac:** `deploy/mac/install_tunnel.sh root@HOST` installs a per-user LaunchAgent
  (`com.tradingbot.dashboard-tunnel`, `~/Library/LaunchAgents`). It runs that ssh tunnel with BatchMode and
  keepalives, starts at login, and launchd restarts it whenever it exits (sleep, Wi-Fi change), throttled to 30s.
  Killed on purpose, it was back in 22s (Nov 14 2026). Log: `~/Library/Logs/tradingbot-tunnel.log`. Remove it with
  `deploy/mac/uninstall_tunnel.sh`. Installed on the user's laptop, so http://localhost:8501 works as a bookmark.
- The Lag test tab loads **a recent window of one session** (Quotes: 30 min / 2h default / 4h), only
  `LAG_VIEW_COLS`, read in 50k-row chunks, held in one shared `st.cache_resource` frame. Names and games are
  worked out per market, not per row. Each of these was needed: a busy 10h session is ~780k quotes, and loading it
  whole OOM-killed the dashboard over and over (one-shot `read_sql_query` peaked at 1.1 GB for a 211 MB frame;
  `cache_data` copies frames on every read). 6 busy hours peaked at 783 MB against the 900 MB cap.
  The default view is **Since current rules** (`SINCE_RULES`): P&L, positions and fills count only sessions that
  started at or after `RULES_SINCE` (2026-11-12 04:00 UTC, when the underdog rule went live; label `RULES_LABEL`).
  **When the live bot's rules change again, update `RULES_SINCE` / `RULES_LABEL` in dashboard.py** so the default
  view resets with them. **All sessions** covers every session; older fills are marked by their market's last quote
  (`latest_lag_quotes_df`). In both group views the board, stretches and chart are the current session.
- **Dashboard speed** (Nov 15 2026, 7.4M quotes): listing sessions with a GROUP BY over lag_quotes took 14s, and the
  dashboard redid it on every 15s flush. Now `lag_sessions` (run_id, start, last, quotes) is kept by the SQLite
  trigger `lag_sessions_upkeep` on every lag_quotes insert (so any writer, old code included, keeps it current);
  `TradeDB` creates and back-fills it in one transaction when the trigger is missing, and `deploy.sh` runs that
  before restarting services. Edit quotes in place only with `rebuild_lag_sessions()` after. Position marks use
  one index lookup per ticker (8.5s -> 0.2s). The Lag test quote window is a `QuoteWindow` held in memory and
  topped up by rowid (`lag_quotes_df(after_rowid=)`) instead of reloaded (6s -> 0.2s a refresh; the first load of
  a session still takes a few seconds). The every-ask sample (`lag_minute_asks`: first in-play quote with a
  Kalshi ask per market per minute) is kept by a second trigger, `lag_minute_asks_upkeep` (5.5s scan -> instant).
  `DASHBOARD_PROFILE=1` prints each section's time to stderr; warm page runs on the server were ~0.5s.
- The DB runs in **WAL mode** (`TradeDB` sets it; it persists) with a 30s busy timeout. Before that, a long dashboard
  read held the lock past the 5s default and crashed the bot with `database is locked` (Nov 10 2026). Now readers
  never block the writer, and `LagQuoteLog.flush` keeps rows and retries on `OperationalError` instead of crashing.
- Ubuntu's daily `apt-daily-upgrade` restarts services after library updates (~07:00 UTC). Each restart is a clean
  stop and a new short session; harmless.
- `LagQuoteLog` flushes every 500 rows **or 15s**, so the dashboard trails the bot by at most ~15s.
- **Heartbeat:** every 30s `LagFeed.beat` writes a `feed_status` row (source `lagtrader`), whether or not anything is
  linked. For this source `linked_markets` = matches linked to Kalshi, `target_fixtures` = Polymarket matches in the
  window, and `cached_markets` = linked matches in play. Overnight UTC there are often no linked matches, so no quotes
  for an hour or more. The banner uses the heartbeat to say "Bot running ... no match linked right now" instead of
  "isn't writing". It only warns when both the quotes and the heartbeat are stale (> 90s).
- `deploy/merge_db.py SRC DST` merges another lag DB: new quote sessions (whole runs; existing ones are skipped),
  plus paper_trades / runs / market_results (INSERT OR IGNORE). Columns are matched by name, and it's safe to rerun
  and to run next to the live bot. Run it as `bot` on the server. The laptop sessions of Nov 9 (d824095a, 42555ffd,
  e72f0a1e) were merged into the server DB this way.
- `deploy/status.sh user@host`: service state, next settle, last log lines, quotes and fills per run, disk use.
- `deploy/pull_db.sh user@host` takes a SQLite `VACUUM INTO` snapshot (not `.backup`, which restarts forever on a busy DB) into `/var/tmp`, gzips it and copies it to
  `./lag_trades_server.db`. Then run `lag_replay.py --db lag_trades_server.db`. The dashboard's Lag test tab reads
  whichever local DB has the newest lag quote, so a fresh pull shows up without picking it in the sidebar.
- Live since Nov 9 2026 on Hetzner Cloud, Nuremberg; **moved to Ashburn, VA on Nov 28 2026** (snapshot + rebuild, same
  disk and services; Polymarket US geolocates requests and saw the old box as DE). Ubuntu 26.04, Python 3.14, 2 vCPU,
  2 GB RAM, 38 GB disk. From Ashburn: Kalshi ~22 ms, Polymarket CLOB ~110 ms, Polymarket US gateway ~60 ms. The
  full test suite passes on 3.14.
  - `/tmp` is a 955 MB RAM disk there: never stage large files in it (pull_db uses `/var/tmp`).
  - Latency from the server, about 30 ms to Kalshi (CDN edge) and 90 ms to the Polymarket CLOB, is better than the
    laptop (110-220 ms / 270-630 ms). A US location isn't needed. Hetzner's US locations only sell the CPX line
    (~$21/mo); EU CX23 is ~€6.
- No credentials on the server: all market data is public. Size: ~640 quotes/min at ~280 bytes, about 260 MB/day,
  so allow 25 GB+ of disk. The bot itself uses ~150 MB of RAM; run replays on the laptop after pulling the DB.
- `lag_replay.Variant.max_fill_wait_s` (5s) skips fills whose next quote came after a logging gap (laptop sleep,
  restarts). Without it a signal could "fill" hours later at a price nobody saw.

## Shadow mode (shadow.py, `lagtrader.py --shadow`)

A dry run of a real-money executor on the lag bot's signals. On the server since Nov 14 2026 06:41 UTC (session
`2fb3b0b0`). **It sends nothing:** shadow.py has no network code, kalshi_client has no write endpoints, and
`tests/test_shadow.py::test_nothing_can_send_an_order` enforces both. Sending, to the demo exchange only, is
`executor.py` (next section), which wraps this executor; real money still needs the user's decision (Rules).
- Hook: `PaperTrader(on_execute=...)` is called for every signal when its order would arrive (after the simulated
  latency), with the book re-read then. `ShadowExecutor.on_execute` decides independently of the paper bot.
- Limits (`ShadowLimits`, flags `--shadow-*`): $150 bankroll, quarter Kelly, 1% min edge, $5 per order (fees
  included), $20 per match (both teams together), $100 open, $20 daily loss stop (settled shadow P&L since 00:00
  UTC). Also a stale-price guard (the Polymarket fair must be < 5s old) and a 10s per-market cooldown, so no double
  orders. Blocked orders are logged with `block_reason`. Open positions are re-read from `shadow_orders` on start and every
  60s (`open_refresh_s`), so restarts don't reset the limits and settled orders free up room. Before Nov 20 2026 they
  were read only on start: a busy session filled the $100 open cap with already-settled orders and blocked every
  signal (`size:max_stake`) for 14 hours.
- The request body is Kalshi **Create Order (V2)**, `POST /trade-api/v2/portfolio/events/orders` (checked against
  docs.kalshi.com Nov 13 2026; the old `/portfolio/orders` writes return 410 `deprecated_v1_order_endpoint`). Buying
  YES = `side: "bid"` on the market's single book, with `price` and `count` as dollar/fixed-point strings ("0.5800",
  "6.00"), `time_in_force: "immediate_or_cancel"`, `self_trade_prevention_type: "taker_at_cross"` and
  `cancel_order_on_pause: true`. A 201 means accepted, not filled: check `fill_count` / `remaining_count`.
- Fill model: the IOC takes asks at or below the limit from the book read at arrival, up to the count; the rest is
  cancelled. The Kalshi taker fee is rounded up per price level. Paper fills and shadow fills differ in size (the
  shadow bankroll is small) and can differ in whether they fill.
- Settlement: `lagtrader.py --settle` (and the hourly timer) also settles shadow orders from Kalshi results. The
  dashboard's Lag test tab has a Shadow mode section: orders it would send, blocked reasons, fill rate, spend,
  settled P&L, and the last 50 decisions.

## Demo exchange (executor.py, `lagtrader.py --shadow --demo`)

Stage 2 of the rollout (paper -> shadow -> **demo** -> tiny live). Built Nov 15 2026 after the user changed the
read-only rule for the demo exchange only.
- Demo REST base `https://external-api.demo.kalshi.co/trade-api/v2` (also `demo-api.kalshi.co`); WebSocket
  `wss://external-api-ws.demo.kalshi.co/trade-api/ws/v2`. Credentials are not shared with production.
- Demo lists the same esports events as production under the same tickers (every open prod CS2 / Dota 2 /
  Valorant event was there, Nov 15 2026), but its books are nearly empty (3 of 100 CS2 books had orders). So IOCs
  mostly fill 0: this stage tests signing, payloads, responses, errors, rate limits and reconciliation, not P&L.
  The shadow log keeps measuring fills against production books.
- Create Order V2: `POST /portfolio/events/orders`; 201 = accepted, then read `fill_count` / `remaining_count`
  (IOC: final), `average_fill_price`, `average_fee_paid`, `ts_ms`. Default cost 10 rate-limit tokens per request.
  Fills: `GET /portfolio/fills` (`order_id`, `ticker`, `min_ts`; `count_fp`, `yes_price_dollars`, `is_taker`,
  `fee_cost`).
- `DemoExecutor` wraps `ShadowExecutor`: shadow makes every decision with its limits; each `would_send` is sent
  with the same body and `client_order_id` `demo-<run>-<id>` and logged in `demo_orders` (status accepted / error /
  stopped, HTTP status, exchange order id, fills, latency, request and response). Extra stops: the stop file
  (`/var/lib/tradingbot/DEMO_STOP`, checked before every send), `--demo-max-orders` per UTC day (300), and a breaker
  after 5 failed sends in a row. A POST is never retried; `executor.py reconcile` compares exchange fills with
  the log and lists fills for orders whose response was lost.
- Server: `lagtrader.service` reads `EnvironmentFile=-/etc/tradingbot/demo.env` and appends `$DEMO_FLAG`; without the
  file the bot is shadow-only. `deploy/enable_demo.sh root@HOST key.pem` (asks for the key id, runs `executor.py
  check`, restarts the bot) / `deploy/disable_demo.sh root@HOST`. `deploy/status.sh` shows demo on/off and orders.
- **On since Nov 15 2026 ~19:06 UTC** (session f89ff303 on): the user installed an Ed25519 demo key; demo balance
  $100 (fake). Checked live: signed balance read, a smoke IOC (1 contract at $0.01) returned HTTP 201 with
  fill_count / remaining_count 0.00 and an order id, and `reconcile` read `/portfolio/fills` cleanly.
- What to check before live: orders accepted (no 400s from payload shape or price grid), latency, 429 behaviour,
  `reconcile` clean for days, the stop file and breaker work, and no order outside the shadow limits.

## Tiny live stage (executor.py, `lagtrader.py --shadow --real-money`)

Stage 3 of the rollout (paper -> shadow -> demo -> **tiny live**). The user decided on Nov 16 2026 to start it before
the paper t >= 3 bar (paper was t 1.57 on 224 matches, +2.8% vs +2.0% expected; shadow fills 80%), on the backtest
evidence plus capped downside. Its purpose: real fills, latency and competition for the asks, which paper can't show.
- `LiveExecutor` wraps `ShadowExecutor` like the demo executor: shadow decides and sizes ($150 bankroll, $5 orders),
  the same IOC body goes to production (`client_order_id` `live-<run>-<id>`), logged in `live_orders` with the real
  cost (fill_count x average price + `average_fee_paid` per contract), and settled by `lagtrader.py --settle` (the
  hourly timer) from Kalshi results.
- `LiveLimits`, checked on **real** fills before every send, on top of every shadow limit: $5.25 per order as sent,
  $20 open per match, $100 open in total (orders whose response was lost count at their worst case for 24h), $20
  settled loss per UTC day, **stops for good once settled P&L is back to $0, i.e. the $159.98 starting balance** (`max_total_loss` 0;
  $50 until Nov 26 2026, lowered at the user's request; persisted, survives restarts), 200 orders a
  day (100 until Nov 23 2026: the user raised it after it bound every day, at 16:18 and 19:45 UTC on Nov 21-22), 3 failed sends in a row halt the session, stop file `/var/lib/tradingbot/LIVE_STOP`, no smoke orders.
- A definite one-market rejection (`executor.MARKET_REJECTIONS`: `trading_is_paused`, `market_inactive`,
  `market_closed`, any 4xx; nothing is placed) doesn't count toward the breaker: that market gets no orders for
  `market_pause_s` (300s), logged `stopped` / "market paused". Added Nov 19 2026 (user's OK) after three 409
  `trading_is_paused` (Kalshi pauses markets mid-match) halted live sending from 09:13 UTC until the daily restart.
- Fund the Kalshi account with only the stage's money (~$150): the balance is the final cap.
- Server: `deploy/enable_live.sh root@HOST key` (asks to type REAL MONEY and the Key ID, runs `executor.py check
  --real-money`, removes the demo key: demo and live are exclusive, restarts the bot) / `deploy/disable_live.sh`.
  `lagtrader.service` reads `/etc/tradingbot/live.env` (`LIVE_FLAG=--real-money`). `deploy/status.sh` and the
  dashboard's Lag test tab (Real money section) show orders, fills, cost and P&L.
- Known handicap: the order goes out after PaperTrader's simulated 1-1.5s latency, then the real round trip
  (~0.2-0.5s from Nuremberg), so real fills may trail shadow's.
- **Stopped for good Dec 3 2026 ~06:28 UTC** by the $0 total-loss floor (settled P&L -$1.58 since Nov 16, after
  +$17.86 on Dec 2; roughly break-even over ~2.5 weeks). **The user decided the same day to leave it stopped.** Paper
  and shadow keep running; real Kalshi orders resume only by a new explicit decision (and a new floor).
- First real order (Nov 16 2026 19:31 UTC): 2 contracts at $0.93, filled in 308 ms, $1.87 with fee, the same as
  shadow's simulated fill; `reconcile --real-money` clean. Starting balance $159.98.
- **Tax records** (`tax_ledger.py`, read-only, production key): a daily timer (`tax-ledger.timer`, 06:30 UTC, only
  when live.env exists) archives every fill and settlement into `/var/lib/tradingbot/tax/fills.json` /
  `settlements.json` (Kalshi moves old records to `/historical/*` endpoints after a cutoff, so the archive is the
  record) and writes `ledger-YEAR.csv` (one row per market position: opened, closed, contracts, cost basis incl.
  buy fees, payout, proceeds, gain/loss), `summary-YEAR.csv` (by month and year), `open-positions.csv` and
  `checks.txt` (settlement vs fill mismatches). `deploy/pull_tax.sh root@HOST` refreshes it and copies it to `./tax/`
  (git-ignored). Settlement `revenue` is in cents; cost and fee fields are dollar strings. Kalshi doesn't issue a
  trade-level 1099 for event contracts and their tax treatment is unsettled: the ledger is for the user's tax
  preparer, reconciled against Kalshi's own P&L statements (Account -> Tax Info).
- Server location: Germany is not on Kalshi's restricted-jurisdiction list (Member Agreement, checked via secondary
  sources Nov 16 2026). The account holder is a US resident in the US; the server is only where the bot runs.
  Moved to Hetzner Ashburn on Nov 28 2026, which removes the ambiguity; Polymarket's
  read-only data works from US IPs (the laptop ran the bot).
- **Decision rules, fixed Nov 16 2026 before any real fill:**
  - Stop the stage if total settled loss reaches $50 (automatic), or if after ~150 matches the real ROI is below the
    paper ROI over the same period by more than noise explains (about 2 standard errors by match).
  - Compare real vs shadow fill rate and ROI weekly. A real fill rate far below shadow's (other bots taking the asks)
    is a finding in itself, not a reason to loosen limits.
  - Scale above $150 only once paper or live reaches t >= 3 by match, and only by the user's explicit decision.

## Polymarket US logger (pmus_logger.py, pmus_score.py)

Tests the one open question from the Polymarket US backtest: when US is 4%+ cheaper than global after fees, is the price
still there 1-2 seconds later, and is it worth anything a minute after that? Read-only: no account, key or orders
(`tests/test_pmus.py::test_the_logger_cannot_trade`). Started Nov 25 2026.
- **Endpoints, measured from the server (Nov 25 2026):** `/v1/markets/{slug}/book` is CDN-cached (Age 23s seen) and
  429s above about one request per 2s, so never poll it for prices. The event list `/v2/sports/esports/events` is uncached
  (`cf-cache-status: DYNAMIC`), lists live matches first with `bestBidQuote` / `bestAskQuote`, and took 100 of 100 polls at
  1/s. Sizes come from one /book read every 30s, kept with its `transactTime`. The markets WebSocket needs an API key.
- The caching also means the live measurement of the price-history offset (85-90s) was biased late: the 60-70s rows of
  the backtest (+2.8% / +4.7%, test t 1.3 / 2.6) are the credible ones.
- Every 1.5s: one event-list call, one CLOB `POST /books`, one row per linked match that is live or past its start. Links
  every 5 min (same matcher). Results from Gamma. Matches are re-scored at most every 10 min into `pmus_signals`, so the
  dashboard never scans the quotes. About 40 MB a day.
- **Rule, fixed before the first row** (`pmus_score.py` docstring and `test_rule_constants_are_frozen`): value left 60s after a fill that
  was still there 1s+ later, pooled by buy, errors by match. Look 1 at 5 days and 100 matches with a fill; look 2 at 14
  days. PASS needs mean >= +1%, t >= 3, both halves positive. A PASS only earns a paper test on match results: on Kalshi a filter
  passed this kind of price measure and then showed nothing in results.
- First look: about 10 contracts at the best ask (median of 52 readings, quartiles 3 / 38), so capacity is tiny even if it passes.
- **Verdict at look 1 (Nov 30 2026 19:16 UTC): PASS.** Value left 60s after a fill +6.94% +/- 1.04% (t 6.71) on 1,807
  buys, 177 matches, halves +7.5% / +6.3%. By the fixed rule this shows the gaps last and keep value a minute on; it is
  not evidence that holding them to the result pays. That is the paper account's verdict (first look at 300 matches).
- **Paper account** (`pmus_paper.py`, set up Nov 25 2026 at the user's request so results don't wait for the price rule; the frozen
  `pmus_score.py` is unchanged). $1,000, every filled gap since the logger started, contracts on offer at that price (max 25, 3 if unknown, 0 if the
  book says the price was gone), $50 open a match, held to the result, rebated fee (unrebated tracked). The logger reads a match's book
  once when a gap appears. `PmusDB.rebuild_paper()` replays the whole account from signals, sizes and results into `pmus_paper`
  whenever something was scored (about every 5 min), so it's repeatable. **Rule fixed before any trade settled:** looks at 300 / 600 / 1,000 settled
  matches (last look at 60 days), PASS t >= 3.0 / 3.0 / 2.5 with both halves positive, FAIL if the 95% upper bound is below 0 or the
  last look doesn't pass. Trades before the gap-triggered book reads (about 19:30 UTC on Nov 25) mostly use the 3-contract fallback.
- **Freshness and direction check** (Nov 25 2026, first 50 minutes): the event-list prices match the book's own `transactTime` best at 0-2s
  (95% exact), so they're fresh. After a gap Polymarket US moves toward global (+2.5c in 60s, +4.0c in 3 min, SE 0.8-1.4 by match) while
  global barely moves (-0.5c / +0.7c); the gap was about 0.3c two minutes earlier. Selling at the US bid after 3 min made +4.0% after
  both rebated fees. 41 fills on 9 matches, and the 3 minutes was picked after seeing it.
- **Quick-sell account** (`pmus_quick.py`, set up Nov 25 2026 at the user's request): the same buys, sold at the Polymarket US bid at the first poll 181s+ later
  (until 240s, else held to the result), both fees, 1c worse with no size reading and 2c worse for contracts beyond the bid's size. Counts only matches
  scheduled to start after `pmus_meta.quick_start` (2026-11-25 19:50:23 UTC) **and first logged after it** (Polymarket reschedules matches; added the same evening with 0 trades
  counted), so the 9 matches above can't decide it. `pmus_quick_preview` / `pmus_cut_preview` hold the same rules on the other matches: computed, never in a verdict, and not shown on the dashboard (removed Nov 26 2026 at the user's request). Exits are computed with the signals (`pmus_exits`). **Rule
  fixed before any counted trade:** looks at 100 / 200 matches bought (first buy order), day 3+ (last look day 14), read 6h later so held losers have
  settled; PASS ROI >= +1%, both halves positive, t >= 3.0 / 2.5; FAIL if the 95% upper bound is below +1% or the last look doesn't pass.

- **Cut-losers account** (`pmus_cut.py`, set up Nov 26 2026 at the user's request): the same buys; at the quick-sell exit, sell only if the bid after the
  fee is below the cost of a contract, otherwise hold to the result. Picked from six sell-or-hold policies on 30 finished matches (hold all +12.9% +/- 8.0,
  this +8.7% +/- 4.1, sell all at 3 min +1.5% +/- 1.2), so it counts only matches after `pmus_meta.cut_start` (same first-logged rule; `pmus_cut_preview`
  for the rest). Choosing when to sell can't create an edge on fair prices: it tests whether holding has one (the side won 59% vs 55% priced) with
  half the swings. **Rule fixed before any counted trade:** looks at 150 / 300 matches bought, day 7+ (last day 30), read 6h later; PASS ROI > 0,
  both halves positive, t >= 3.0 / 2.5; FAIL if the 95% upper bound is below 0 or the last look doesn't pass.
- **Cut-losers backtest** (`research/pmus_cut_backtest.py`, rule fixed before running; `research/pmus_fetch.py` rebuilt the data into
  `/var/tmp/pmus_hist`; 2,364 linked matches up to Nov 7, independent of the Nov 25-26 choice). **DOES NOT SUPPORT** the rule. At 60s, buying
  that minute: HOLD +3.1% +/- 1.2 (t 2.7, halves +3.8 / +2.5), SELL at 3 min -4.7% (t -30), CUT -2.3% +/- 0.5 (t -4.6); with the next
  minute's price: HOLD +3.4% (t 2.3), CUT -3.0% (t -5.1). At 70s HOLD +5.1% / +4.3%, CUT -0.7% / -2.7%. 64-75% of buys get cut: three
  minutes later the bid is usually below the price paid just from the spread, so "cut losers" mostly sells into the spread and gives up
  the hold's edge. The live in-sample +8.7% was noise. Holding to the result is the only version with support (on global's price).
- **Stop-loss backtest** (`research/pmus_stop_backtest.py`, rule fixed before running, same 2,364 matches): sell once the US bid falls
  to (1 - x) of the price paid, else hold. **DOES NOT SUPPORT any stop.** At 60s, fill I, sale at the next minute: HOLD +3.1%, stop 10%
  -2.1%, 20% -1.4%, 30% -1.1%, 50% +0.6% (every stop below HOLD by 2.6-5.3 points, paired t -2.6 to -5.1); same order with fill W and at
  70s. Even a 50% stop triggers on 59% of buys: in-play prices swing that far and often come back. The worst match is still about -19%.
- **Fixed-price floor** (`research/pmus_floor_backtest.py`, rule fixed before running): sell once the US bid reaches 5 / 10 / 15 / 20c.
  **DOES NOT SUPPORT any floor.** 60s, fill I, next-minute sale: HOLD +3.1%, 5c +2.3%, 10c +1.8%, 15c +1.7%, 20c +0.3% (paired t -1.4
  to -2.5). Sides that touched 10c won 8.7%, 15c 12.4%, 20c 19.4%: about what the price said, so the sale only pays spread and fee.
  Swings don't shrink (most losers reach 5c anyway, so the sale saves a few cents a contract).
- **Per-match cap** (`research/pmus_cap_backtest.py`, descriptive, no pass rule; $10 a buy in time order, $1,000, Sep 6 - Nov 7,
  ~2,000 matches; 60s fill I): cap $10 / $25 / $50 / none: P&L $1,675 / $2,555 / $3,036 / $5,015, ROI +8.3 / +5.5 / +3.7 / +3.1%, worst
  day -$73 / -$167 / -$262 / -$411, max drawdown $155 / $250 / $483 / $453. The first buys of a match earn the most per dollar (same order at 70s
  and fill W), but that was seen, not tested. Losses are bounded by the cap, not by exits; history has no sizes, so $10 a buy may not fill.
- **Other sports** (`research/pmus_sports_fetch.py` -> `/var/tmp/pmus_sports`, `research/pmus_sports_backtest.py`, rule fixed before
  running; Aug 28 - Nov 26 2026). US games link to global by slug (strip `aec-`; global spells women's college basketball `cwbb-`); tennis,
  UFC and some esports by date + names via Gamma `series_id`. Recent US match-winner types are per sport (`tennis_match_winner`,
  `ufc_fight_winner`, `basketball_team_full_game_winner`, ...), and this season's NFL games sit under `nfl-week-N` tags (only 20 linked).
  Fair = global CLOB `/prices-history`, so esports was rerun as the control: **+3.5% (t 3.75, halves +4.9 / +2.1, fill W +3.3%) on 3,931
  matches**, in line with the prints-based +3.1%, so the method is valid and esports passes again. **No other sport is a lead** (60s, fill I):
  tennis +0.5% (t 0.8, 4,773 matches, second half -1.5%), college football -1.2%, college basketball -2.4%, NBA -1.9%, MLB -3.2%, NHL -4.6%,
  women's college basketball -4.9%, UFC -13.9% (61 matches), NFL too few. Soccer (three-way, yes/no per team) wasn't tested. Same at 70s.
- **Niche leagues** (`research/pmus_niche_fetch.py` -> `/var/tmp/pmus_niche`, `research/pmus_niche_backtest.py`, rule fixed before running,
  same method; 190 US leagues, at most 1,500 sampled a league; several codes can share one Gamma series, so dedupe by series id or the name
  matcher sees every candidate twice and links nothing). **No lead.** 60s fill I: lower-tier tennis -7.3% (t -3.5, 3,323 matches; ATP doubles
  -12%, ITF women -11%), table tennis +0.1% (2,431), non-US basketball -1.2% (653), non-NHL hockey -2.2% (350), cricket -3.8% (62).
  Closest: **minor esports** (R6, Overwatch, RL, CoD) +59% (t 2.6, 244 matches, both halves and fill W positive) and **darts** +25% (t 2.2,
  183, second half -1.7%), but the median gap is 9-15c and 5 matches hold 76-77% of the profit: stale prices in thin books. Pickleball +37%
  (t 0.8), Asian baseball +8% (t 1.1). Lower-tier tennis fill W shows inf (a 0 price in the US history); its I result stands.
  **Since Nov 27 2026 the logger also logs R6 / Overwatch / Rocket League / CoD** (`MINOR_ESPORTS_SERIES`, `pmus_logger.EXTRA_GAMES`):
  `PmusDB.signals()` returns only `MAIN_GAMES` (every verdict and the dashboard read it), `signals(extra=True)` the minor games, and
  `report()` prints them on their own line. Most of these were between seasons on Polymarket US then (last OW match Nov 22, R6 Nov 15).
  **Since Nov 30 2026 it also logs darts** (user's request, after `research/pmus_why_esports.py` found darts fits the
  "global leads, US catches up" pattern): global series `pdcdarts` 12754 and `modus` 12755 (`DARTS_SERIES`), US
  `/v2/sports/darts/events` with `sportsMarketType` `darts_match_winner` (`MATCH_WINNER_TYPES`). In `EXTRA_GAMES`, so in no
  verdict and never traded; `report()` prints its own line. The two venues list darts start times hours apart (US 09:40
  vs global 13:10 for one Modus match), so darts links look 6h further ahead and the darts list is polled from the
  earlier of the two start times (a second US call only then).
- **Why esports and not other sports** (`research/pmus_why_esports.py`, diagnostic, hypotheses written first; Nov 30
  2026; same data and signals as the sports / niche backtests). After a 4%+ gap, global's minute price reverts 5-10c
  everywhere (it's a noisy last-trade fair). The part that pays is the **US price catching up**, and that only happens
  where global is the informed venue:
  - US share of the gap's close at 15 min: esports **17%** (+1.1c, t ~12), minor esports 53%, darts 32%, hockey
    (non-NHL) 10%, Asian baseball 10%; US sports, tennis, cricket, non-US basketball, WNBA about 0% (US doesn't move).
  - In-play accuracy (Brier, by match): **global beats US only in esports** (and non-NHL hockey); US beats global in
    college basketball / football, NBA, NHL, women's college basketball, lower-tier tennis, table tennis, pickleball;
    ties elsewhere. Where US is the better price, a "gap" means global is stale, so buying it loses.
  - Spreads and persistence don't separate the groups. Hypothesis: esports price discovery happens on global Polymarket
    (3.7-7.5x Kalshi's volume, the fast in-play traders), and Polymarket US is a thin follower; in US sports the US book
    is quoted off sharper sources (sportsbooks, Kalshi) and global is the follower; niche sports' global books are thin
    and stale. Screen for new markets: US moves toward global after gaps and global is at least as accurate.
- **Soccer** (`research/pmus_soccer_fetch.py OUT` -> `/var/tmp/pmus_soccer`, `research/pmus_soccer.py OUT /var/tmp/pmus_sports`,
  rule fixed in its docstring before running, hash 35421e6f; Nov 30 2026). Three-way: home / draw / away are separate yes-no
  markets (US `soccer_team_full_time_winner`, slugs `atc-<lg>-...-<code>`; global drops `atc-`, and 7 leagues use another code:
  lg1 -> fl1, ligpor -> por, lmx -> mex, eflch -> elc, tsl -> tur, uecl -> col, scp -> scop; mismatched team codes are linked
  by names in the league's Gamma series). 16 leagues, ~90 days, at most 300 random matches a league: 1,559 matches, 4,677
  markets, 0 failed downloads. Both sides of each market, same signal / fills / errors as the sports backtest, clustered by
  match. **NOT SUPPORTED.** 60s fill I -0.6% +/- 2.3 (t -0.25, 1,399 matches; halves +1.3 / -3.2), fill W -0.7%, 70s the same;
  esports control in the same code +3.5% (t 3.75). After a gap global reverts 10-11c while US moves +0.3c (US share 2-3%,
  esports 11-17%), and US is the more accurate venue in play (Brier 0.1325 vs 0.1336, -0.0012 +/- 0.0004). Mean signal gap
  13.6c (esports 8.1c): global's soccer price is the stale or noisy one, like US sports. No league or market kind stands out
  (La Liga +11.9% t 2.4 among 16 leagues is chance; information only).
- **Pre-match gaps** (`research/pmus_prematch.py fetch|run`, rule fixed in its docstring before running, hash 417f1adf;
  Nov 30 2026). Same signal as the in-play backtests but only before the start (real time = label + 60s < min(US, global
  start)); data `/var/tmp/pmus_prematch` (4,532 esports matches Aug 28 - Nov 26, US + global CLOB 1-minute history from
  start - 10 days; US quotes start a median 22h before). **PASS by the fixed rule:** fill I +9.1% +/- 1.4 (t 6.7, 3,223
  matches, halves +11.9 / +5.7), fill W +8.8%, same at 70s; in-play control on the same links +2.7% (t 4.6). Caveats
  (seen after the verdict): about half the profit is gaps over 50% (7k buys, 731 matches: US ask ~20c vs global ~50c,
  +84%), likely thin early US quotes; without them +4.1% (t 3.0), gaps <= 20% +3.6% (t 2.5), <= 10% +2.8% (t 1.8).
  First buy per side only +9.1% (t 10.7). By month +14 / +12 / +4 / +8%. Since listing: < 6h after listing +23-34%
  (+6.6%, t 1.7 without gaps > 20%). Pre-match accuracy (Brier) is a tie except the listing hour (global better); after a
  gap US closes 56-60% of it in 15-60 min. Overlap: 92% of pre-match matches also had in-play buys, the same side on 86%
  of sides (per-match P&L correlation 0.08). Sizes are unknown, so the next step was logging, not trading.
  - **Pre-match log, live since Dec 1 2026 07:20 UTC** (user's request; `PmusLogger.poll_pre`): links reach 48h ahead
    (`pre_ahead_s`), and every 15s (`pre_poll_s`) one US list call + one CLOB call write a row per linked esports match
    that US quotes and that hasn't started (not live on US, before the global start) into **`pmus_pre_quotes`** (no `live`
    column). A pre-match gap by the frozen rule's thresholds (evaluated as if live) reads that match's US book into
    **`pmus_pre_sizes`**, each match at most every 10 min, >= 3s after any other book read. Both tables are separate so
    `pmus_score`, the paper / quick / cut accounts and the trader never see a pre-match row; the in-play `wanted` rule
    and `sample_size` (in-window links only) are unchanged. `awaiting_result` also fetches results for matches that only
    have pre-match rows. `report()` prints a pre-match line. First minute: 45 matches, 0 errors.
  - **Pre-match paper account, rule FIXED Dec 1 2026 before any signal was computed** (`pmus_pre_paper.py` docstring,
    `test_pre_match_rule_constants_are_frozen`; user's request). The frozen in-play thresholds (gap >= 4% after fee, side
    >= 35%, global spread <= 4c, US spread <= 6c, ask 5-95c, one attempt per side per 5 min, 20 fills a side), MAIN_GAMES
    only; fill at the next pre-match row 5-40s later if the ask is no worse; fee rebated before 2027-01-01, full after
    (`fee_at`); sizes, $1,000, $50 a match, held to the result, voids 50c: as `pmus_paper` (its `ledger` gained an optional
    `fee_for`; None keeps the frozen account unchanged). Looks at 150 / 300 / 500 settled matches (last look by day 45 from
    the first pre-match row): PASS ROI > 0, t >= 3.0 / 3.0 / 2.5, both halves positive; FAIL if the 95% upper bound < 0 or
    the last look doesn't pass. Signals are computed once a match has started (`score_pre`, `pmus_pre_done`) into
    `pmus_pre_signals`; `rebuild_pre_paper` replays `pmus_pre_paper` in housekeeping. Dashboard: a row in the Polymarket US
    tests table and on the Overview. A PASS means a discussion with the user, nothing automatic.
  - **Live-sized copy** (`ledger_live` -> `pmus_pre_live`, Dec 1 2026, user's request, before any pre-match trade
    settled; informational, never the verdict): the same fills sized like the live trader: $200 starting equity, 1% of
    equity per match topped up on later gaps, whole contracts at the un-rebated fee, $5 an order and a match, one team per
    match, capped by the size on offer. The report and dashboard show its P&L, ROI and max drawdown (`max_drawdown`).
- **Does Polymarket US lag Kalshi in US sports?** (`research/kalshi_pmus_fetch.py` + `research/kalshi_pmus_us_sports.py`,
  rule fixed in the docstring before any Kalshi price was fetched; Nov 30 2026). **No: FAIL in every league and pooled.**
  Kalshi game-winner series `KXNBAGAME`, `KXNHLGAME`, `KXNFLGAME`, `KXNCAAFGAME`, `KXNCAAMBGAME`, `KXNCAAWBGAME`,
  `KXMLBGAME`, linked to the US markets in `/var/tmp/pmus_sports` with `EventResolver` on team locations (US team name
  minus nickname; NHL swaps `name` / `safeName`, NFL's `safeName` is "NE Patriots"; nickname initial when a location is
  shared, as Kalshi writes "Los Angeles C"): 3,917 of 4,736 linked, every Kalshi result agrees (21 CFB voids dropped).
  Fair = Kalshi 1-minute candle mid (spread <= 4c). Markets settled before Kalshi's historical cutoff (Oct 1 2026) have
  no nested markets in `/events` and 404 on `/series/.../candlesticks`: use `/historical/markets` and
  `/historical/markets/{ticker}/candlesticks` (plain keys, null fields in empty minutes). Every linked market fetched.
  - Pre-set 60s, fill I: all +0.0% +/- 0.9 (2,656 matches); NBA 0.0%, NHL -4.8%, CFB +2.9% (t 1.2, 2nd half -0.1%),
    CBB -1.3%, WCBB -1.5%, MLB -0.6%, NFL 16 matches. After a gap the US price doesn't move (US share ~0%).
  - **But the 60s offset reads a stale Kalshi price**: candles close on the minute, so label + 58s picks the candle that
    closed at the label. At 70s (candle closing at label + 60s), the venues agree to 0.6c on average (NBA 0.2c, NHL 0.4c,
    college basketball 0.3c) and only 1.1% of in-play minutes show a 4c+ gap, vs 12% at 60s. Post-hoc, not in the
    verdict: those rare 70s gaps do close mostly by the US price moving (61% at 5 min, +1.4c), and buying them shows +27%
    (t 2.0, 577 matches, second half -1.0%; W +34%, t 1.7, second half -11%), concentrated in CFB and MLB. Brier ties.
  - Reading: Polymarket US quotes US sports off Kalshi (or the same feeds) within the minute; there's no minute-scale lag
    to take. The leftover big-gap tail is thin and unstable across halves. A seconds-scale lag can't be ruled out from
    minute data; it would need both venues logged live. US price-history `lp + sp` is always 1 (one price, not an
    ask), so fills at it are assumed, here and in the esports backtests.
- **Would a faster trader help?** (`research/pmus_latency.py MM_DB PMUS_DB`, measurement fixed in its docstring before
  running; Dec 4 2026, mm.db snapshot, 1.87 days, 117 matches). The frozen gap rule on the sub-second log: 704 signals a day
  (9,689 episodes). **Gaps are short and thin:** median episode 0.20s (54% < 0.25s, 76% < 1.5s), median ~1 contract on offer at
  or under the trader's limit. Fillable share by reaction delay: 100% at 0s, 88% at 0.25s, 69% at 1.5s, 58% at 5s; value left
  60s later decays from +4.2% (0s) to +3.1% (1.5s) and +1.5% (5s). Fast (0.25s) vs the 1.5s poll model: fillable +33 points,
  but only **+$5 +/- 5 a day** (left60) at a $5 order, held result +$8 +/- 38. The live trader already reacts in 0.70s
  median (order round trip 0.06s), so the real gain is smaller. **Not worth building a WebSocket trader for money**; the
  constraint is size on offer, not speed. Snapshot tip: `.backup` of a busy WAL DB restarts forever; use `VACUUM INTO`.
- **Who takes the gaps** (`research/pmus_orderflow.py MM_DB PMUS_DB`, questions fixed in its docstring before running, hash
  3f5081b1; Dec 6 2026, mm.db Dec 2-6, 4.56 days, 96k in-play US taker orders on 314 matches; ~3h to run; report
  `/var/tmp/pmus_orderflow/report.txt`). Descriptive.
  - Flow: takers paying **above** global's mid are 81% of US contracts (4.35M, median 8 a order) and lose ~1.5-2c a contract
    to makers at every horizon. Takers at a frozen-rule gap (>= 4%) are 1.3% of contracts (67k, $37k, median 1 contract)
    and gain +4.0c (1s) to +4.4c (60s), t 8-20: the gap is real value. Held-to-result on the few settled matches is noise
    (-25% +/- 22).
  - Reaction since the gap appeared: bimodal. 23% of gap orders within 0.25s (bots), 31% within 0.5s; 33% after 5s, and those
    slow ones are half the contracts (bigger orders). Median 1.6s. Fast and slow takers earn about the same markout.
  - Episodes (18.8k, median 0.26s): 86% start because global moved. 67% end by global moving back (a flickering mid, not a
    taker), 26% taken, 6% the US maker requoting. Of episodes lasting 1.5s+, 38% are taken.
  - Crowding: our live fills are 8% of gap orders, 1% of gap contracts. At our order (0.68s median after the gap) someone
    else had already taken it in 14% (their first take 0.14s in); we filled 48% of those vs 95% otherwise (mean fill 42%).
    A few fast bots compete, but most gaps are not taken by anyone: size, not competition, is the limit.
- **Reversal: gaps opened by a US price drop** (`research/pmus_reversal_fetch.py HOST OUT`, `research/pmus_reversal.py count|run OUT`,
  rule in its docstring, hash 955eb3be, fixed Dec 26 2026 before the data was downloaded; data and `report.txt` in
  `/var/tmp/pmus_reversal`). **NOT SUPPORTED.** Matches Dec 7-26, order 0.7s after the gap, $5, full fee. REVERSAL = the US ask fell
  2c+ in 10s while global moved <= 0.5c.
  - 30-min markout -2.48% +/- 2.37 (t -1.04, 294 matches, halves -7.4 / +1.5%) vs +0.07% +/- 1.38 for the other gaps; held -6.6% +/- 4.1
    vs -1.7% +/- 2.4. All six descriptive variants are negative too.
  - Why (seen after): these buys pay 3.9c under global, then **global falls 4.2c +/- 0.4 within 60s** to the US price. The drop is news, not a
    liquidity shock. The other gaps also lose 2.6c of their 3.7c in 60s, and the full fee is 1.6c.
  - So gaps at the current threshold are worth about 0 at the full fee and +2.3% +/- 1.4 (t 1.7) at the rebated one (30-min
    markout, descriptive). Skipping US-drop gaps is a lead only: our real fills had just 50 of them ($56), too few to judge.
  - Vectorised gap detection (tests check it equals `pmus_latency.View.gap`): the whole run takes ~30s, vs hours for the older scripts.
  - The laptop venv holds x86_64 wheels: if numpy fails to import, run it as `arch -x86_64 .venv/bin/python`.
- **Why quick-sell trailed its scoping** (Nov 26 2026, 34 counted matches): scoped +2.4% +/- 3.1 before the sale-price penalties (9 matches), counted
  +0.1% +/- 0.8. US caught up less (+2.5c vs +3.1c in 3 min) and global gave back more (-1.0c vs -0.1c), so the bid minus the price paid (+0.96c) only
  covers the two rebated fees (0.96c); the 1-2c penalties (half the sales) make it -2.8%. The scoped figure was within its noise.
- **Maker version** (`research/pmus_maker_sim.py PMUS_DB`, rule fixed in its docstring before running, hash c6add367; Nov 30
  2026 copy, 195 settled in-play matches, train to Nov 27 19:00 UTC / test after). Rest a post-only bid for each team at the
  global mid minus 1/2/3/4/6c, re-quoted every poll (1.5s cancel latency); fill only when the next poll's US ask is at or
  below the bid (last in queue), 10 contracts, held. Makers pay no fee and get no rebate below $10M maker volume
  (docs.polymarket.us/fees); the Liquidity Incentive pool isn't published and wasn't modelled. **NOT SUPPORTED.** Fills are
  adversely selected: global's value is above the bid at the fill but falls after it, so the markout vs global is negative at
  10 / 60 / 300s for every offset up to 4c (test 60s -2.0% to -3.6%, 300s -3% to -8%). The US ask drops through a stale
  bid because global moved first. Train pick (1c, side >= 35%, first-$20 ROI +12.3% t 2.1) -> test -2.3% +/- 6.5 (60s markout
  -2.3%); every test variant's first-$20 ROI is negative. The stricter fill rule (ask <= bid - 1c) is worse everywhere. Only 6%
  of maker fills land within 10s of a taker gap fill, so it doesn't make the taker strategy cheaper. Capacity looked large
  (~800 fills a day at 1c), but those are the picked-off fills. Same matches: the taker rule's 60s value left is +5.7% / +6.0%
  (train / test), and its held ROI is +9.6% / 0.0% (small sample, noisy). Missed fills (market sells that never show an ask
  at our price) can't be seen in these data.

## Live game-state feeds (research/esports_feed_study.py; Nov 30 2026, research only)

Asked: could a live game-state feed (rounds, kills, objectives) let us trade before Polymarket global moves? **No-go at
this account's scale.**
- **Every free or public feed carries the spectator delay**, the same delay the broadcast has: Dota 2 Steam
  `GetLiveLeagueGames` / DotaTV (`stream_delay_s`, 120s+ set by the league; needs a free Steam Web API key from the
  user, every `IDOTA2Match_570` call is 403 without it); OpenDota `/api/live` (keyless, but only top pub games: 0 league
  games at 20:19 UTC Nov 30 with a Dota 2 match live on Polymarket US); GRID Open Access (free application; CS2 / Dota 2,
  Series Events not included; its Riot LoL / Valorant data is delayed 5 min); PandaScore's standard live feed
  (stream-synced, ~2s frames, Basic Live ~€1,000/mo per game per third parties); LoL `feed.lolesports.com` (undocumented,
  needs the site's embedded key: not used). HLTV's scorebot is off limits (terms). No public Valorant feed.
- **Undelayed data is licensed B2B to sportsbooks**: Bayes (official CS2 / Dota 2 via ESL FACEIT and others), GRID
  (official Riot LoL / Valorant, ESL FACEIT; core feeds sub-200 ms P95), PandaScore `low_latency_feed` (Pro, contact
  sales). Enterprise contracts with terms aimed at betting operators; prices unpublished.
- A public feed can beat Twitch viewers only by transport + reaction time (a few seconds), and global already moves
  with the broadcast: after a 5c+ global jump the first Kalshi print had moved ~105% of it.
- **What a lead is worth** (`value`; 2,582 matches, 198k in-play minutes of global taker prints): mean |move| 0.28c /
  0.52c / 0.84c / 1.7c / 2.7c at N = 2 / 5 / 10 / 30 / 60s; perfect foresight beyond a 2c cost 0.08c / 0.18c / 0.33c /
  0.85c / 1.5c a contract per in-play minute. With ~10 contracts at the Polymarket US best ask, even a perfect 10s
  lead is ~$2 a match-hour before costs; only 30-60s leads (i.e. undelayed official data vs the 120s+ delay) are
  material.
- **Retrospective timing failed** (`ends`, 721 OpenDota games on 303 matches): Valve's `start_time` isn't the horn
  (Polymarket locks a median 12 min after start_time + 90 + duration), so OpenDota can't time events to the second.
  `live` records Steam league games next to both Polymarket venues if the user ever supplies `STEAM_API_KEY`.

## Resting-order (maker) test on Polymarket US (mm_logger.py, mm_sim.py; since Dec 2 2026)

Can a bid resting on Polymarket US a few cents under global's price make money if it is pulled within ~0.25s of global
moving? research/pmus_maker_sim.py said no at 1.5s re-quotes (fills came right after global moved against the bid). No
history has sub-second books or US trades with their side, so this is a forward log, not a backtest.
- **Feeds (checked Dec 2 2026 from the server):** global `wss://ws-subscriptions-clob.polymarket.com/ws/market` is public
  (`{"assets_ids": [...], "type": "market", "custom_feature_enabled": true}`; book / price_change with best_bid / best_ask /
  best_bid_ask / last_trade_price; text `PING` every 10s). Polymarket US `wss://api.polymarket.us/v1/ws/markets` needs the API
  key in the handshake (Ed25519 over timestamp + `GET` + `/v1/ws/markets`): the user's key is used read-only, as by the tax
  ledger. Both camelCase (`subscriptionType: "SUBSCRIPTION_TYPE_MARKET_DATA"`, `marketSlugs`) and snake_case numeric forms are
  accepted; MARKET_DATA sends a full-book snapshot on every change, TRADE sends price, quantity, `taker.side` / `maker.side`
  on the long book (ORDER_SIDE_BUY = lifted offers), `tradeTime` (ns ISO), trade `id`. Median receive delay vs exchange time
  ~43 ms global, ~47 ms US. US books near the best price were often hundreds of contracts deep in the first check.
- **Log** (`mm-logger.service`, `/var/lib/tradingbot/mm.db`, `EnvironmentFile=/etc/tradingbot/pmus.env`): links = pmus.db
  `pmus_matches` (read-only) x Gamma token ids, every 5 min, matches from 4h ago to 6h ahead; sockets reconnect when the links
  change. Tables `mm_g` (global best prices per change, team j's own token), `mm_g_trades`, `mm_us` (top 5 levels a side as
  JSON, on change), `mm_us_trades`, `mm_conn` (connect / drop times; the sim quotes only while both feeds are up), `mm_links`,
  `mm_status`. First 2-minute run: 23 matches, 897 US book rows, 66 US trades, 0 errors.
- **Rule FIXED Dec 2 2026 before the first row** (`mm_sim.py` docstring, `tests/test_mm.py::test_rule_constants_are_frozen`):
  bid at floor_cent(global mid - K) for each side >= 35% (global spread <= 4c), re-placed LAT after each global change, pulled
  LAT after the fair goes invalid, post-only against the US ask seen LAT earlier; join behind the shown size, fill on trades
  at our price after the queue, or all at once on a trade through it; 10 contracts a quote, 50 a team, one team per match,
  no maker fee, held (void 50c). Grid K 1-4c x LAT 0.1 / 0.25 / 0.5 / 1.5s. Decision at LAT 0.25s: pick K on the first half
  of matches (best 300s-markout t, >= 30 train matches), PASS on the second half if held ROI t >= 2.5, 300s markout t >= 3
  and >= $10/day; FAIL if the held ROI's upper bound < 0 at any look or no PASS by day 21. Looks day 7 (>= 100 matches), 14,
  21. A PASS means a discussion with the user; nothing here can trade (`test_neither_module_can_trade`).
- **Scoring and dashboard:** `mm-sim.timer` (hourly at :20) runs `mm_sim.py --update`, which simulates each settled match
  once for the whole grid into `mm_fills` (`mm_scored` marks it done). The dashboard's **Maker test** tab
  (`DASHBOARD_MM_DB`, server `/var/lib/tradingbot/mm.db`) reads only those tables plus the log's status: feed health,
  verdict, the 16-cell grid with markouts and held ROI, and cumulative P&L by K at 0.25s. It never runs the simulation.
  Each update also replaces `mm_pending` (fills so far on linked matches still waiting for a result, with a 60s markout on
  fills at least 60s old): shown on the tab as "Waiting for results", informational only, never in the verdict.

- **Both global-anchored maker verdicts: FAIL (recorded Dec 26 2026).** Simulated fills; the two tests share matches, so they
  aren't independent.
  - `mm_sim.py`, last look (day 21; read at day 24.5, 832 matches; pick 3c, test half 369 matches): held +1.8% +/- 4.4
    (t 0.40, bar 2.5), 300s markout +1.6% +/- 0.6 (t 2.89, bar 3.0), $9.40/day (bar $10). All three missed.
  - `mm_forward.py`, last look (first 300 matches): 30-min markout +3.59% +/- 1.67 (t 2.15, bar 3.0), halves +1.2% / +5.9%,
    300s markout +2.33% (t 3.67), R -4.60% +/- 4.43 (t -1.04), $24.91/day; held (info) -1.01% +/- 4.95. Only the primary
    bar missed; the 300s figure isn't a pass.
  - Reading: prices move our way after a simulated fill, but no profit at the result has been shown and the fills are
    untested. The pilot condition wasn't met. A retry needs a new rule on future matches and a test of real fills.
    `mm-logger` still runs. `mm_forward.py` took 13 min on the server.
- **Forward markout check (`mm_forward.py`, rule FIXED Dec 10 2026 ~05:45 UTC, hash aea26b1d; user's request).** At day 7.9
  the frozen test's pick (3c) showed test held +4.4% +/- 6.6 (t 0.66) and 300s markout +1.8% (t 1.97): the held bar
  (t 2.5) needs ~12,000 matches at a 2% edge, so mm_sim will most likely end without a PASS whatever the edge. Held P&L =
  markout + (result - later price), and the second term averages 0 if global is calibrated, so this check makes the
  30-min markout primary. One cell (3c, 0.25s, chosen by mm_sim on earlier matches), only matches starting from
  2026-12-10 12:00 UTC, mm_sim.simulate unchanged. Mark = global mid with spread <= 4c (no 5-95% bound); after the log
  ends, the last mark. PASS: 30-min markout t >= 3, both halves > 0, 300s markout > 0, calibration term R = held - M30
  t > -2, $10/day; FAIL: markout upper bound < 0, R t <= -2, or no PASS at the last look (150 / 300 matches, or day 21).
  ~45 matches a day get a 3c fill, so 300 matches is ~1 week. Read-only CLI, on the server since Dec 10 (no timer; run it by
  hand). It loads one match at a time (~270 MB peak): loading them all at once ran the 2 GB server out of memory (Dec 12).
  It doesn't test the fill model; a PASS only earns a discussion of a tiny live pilot.

- **Maker pilot infrastructure (`mm_live.py`, built Dec 10-11 2026 at the user's request; shadow only, never enabled).** The
  same quoting rule as mm_sim at mm_forward's cell (3c, every global change, pulled when the fair goes invalid, one team
  per match after a fill), run live: mm_logger's two market sockets (parsers reused, nothing written to mm.db) drive a pure
  `Engine` (`target` / `evaluate` / `done` / `fill`), and the runner sends through `executor.PmusTrader` only with
  `--real-money`. Shadow sends nothing and fills on mm_sim's queue model (a test checks it gives mm_sim's own fills).
  - Polymarket US resting orders (docs read Dec 10 2026): `POST /v2/orders` with `post_only: true` (400
    `POST_ONLY_WOULD_CROSS` if it would take) and `TIME_IN_FORCE_GOOD_TILL_DATE` + `expiration_time_ms`; `POST
    /v2/order/{id}/modify` (price, **total** quantity incl. filled, `good_till_time_ms`; side can't change); `POST
    /v1/order/{id}/cancel`; `GET /v2/orders/open?slugs=`; `POST /v1/orders/open/cancel` with an **empty list cancels every
    open order on the account**, so `executor.PmusTrader.cancel_open` refuses one and mm_live never calls it. Private
    stream `wss://api.polymarket.us/v1/ws/private` (`SUBSCRIPTION_TYPE_ORDER`, <= 100 markets); 25 requests/s per IP shared
    across endpoints; makers pay no fee and get no rebate below $10M maker volume. New executor methods: `modify_order`,
    `cancel_order`, `cancel_open`, `open_orders` (tested; **not yet on the server**: deploy.sh before enabling).
  - Request rate (last 24h of mm.db, 3c rule, every side): mean 0.9 a second, but busy seconds reach 36-79, 5s windows 40/s.
    So `MmLimits` has a place/move budget (8/s, burst 10) and a separate pull budget (12/s); a move without budget becomes a
    pull, never a stale quote. `max_sides` (6) keeps a pilot to a fraction of that.
  - `MmLimits` defaults are a proposal, not a decision: 5 contracts a quote, 10 a team, 6 sides at once, $50 open (filled at
    cost + resting), $15 daily loss, $40 total (open counts; settled past it stops for good, persisted in `ml_meta`), feeds
    quiet 20s = down (pull everything), 3 failed sends halt, 4xx pauses that side 5s, stop file `/var/lib/tradingbot/MM_STOP`.
    Matches where the taker trader holds a live position are skipped (`taker_cids`, pmus.db read-only); the taker doesn't
    know about the maker, so running both can net positions on one market: run the pilot after the taker stops (Jan 1)
    or accept that.
  - Safety: every order expires 10 min after it was placed or moved (a dead bot's quotes lapse); on stop / SIGTERM / halt
    each of OUR orders is cancelled by id; at a live start, open orders on our markets whose ids are in `ml_actions` are
    cancelled; a place with no answer (timeout / 5xx / no id) is looked for among open orders (same side, price, size, not
    known) for 10 min and cancelled. Live fills: the private stream (deduped by trade id) and a lookup of each resting order
    every 15s (`cumQuantity` is the truth). Settled from Polymarket US's settlement price. `mm_live.db`: `ml_actions`,
    `ml_fills`, `ml_meta`, `ml_status`.
  - Server: `deploy/mm-live.service` (installed by deploy.sh, **not enabled**; shadow unless `/etc/tradingbot/mm-live.env`
    has `MM_FLAG=--real-money`), `deploy/enable_mm_live.sh root@HOST` (type REAL MONEY, runs the read-only `--probe`, writes
    the env file, starts the unit) / `deploy/disable_mm_live.sh`; `status.sh` prints a MAKER PILOT line.
  - Checked Dec 11 2026 on the server (copied mm_live.py only): a 3-min shadow run linked 13 matches, both feeds up, 5
    places, 0 errors; the probe connected to the private stream but got no message in 20s (no orders on the account), so
    the stream's message shape is unverified and the 15s lookups are what live fills rely on. Not yet seen live: modify's
    answer (same or new order id), GTD expiry behaviour, real queue position.

## Kalshi-anchored maker test (mmk_logger.py, mmk_sim.py; Dec 3 - 15 2026, ended early)

**Ended early at day 12.5 (Dec 15 2026, user's decision), no formal verdict.** `mmk.db` reached 24.7 GB (~2.3 GB a day) and
filled the server disk at 13:15 UTC: the trader, paper accounts and every logger stopped for hours. Last reading, test half:
one-sided 3c held -2.5% (t -1.07), 300s markout -1.3% (t -2.84); two-sided 4c held -0.1% (t -0.10), markout +0.4% (t 1.09).
`deploy.sh` keeps `mmk-logger` and `mmk-sim.timer` disabled. On the laptop: `archive/mmk.db.gz` + `archive/mmk.db-wal` (keep
the WAL beside the unpacked `mmk.db`) and `archive/mmk_results.db` (links, results, fills, scored, conn; `mmk_sim.py --db` reads it).

The maker test above prices US bids off global Polymarket, which leads only in esports. Everywhere else Kalshi leads
Polymarket US (leader/follower screen: US does ~96% of the closing in non-sports, follows Kalshi in tennis, and quotes US
sports off Kalshi within the minute), so this runs the same test with Kalshi as the anchor. Read-only; nothing can trade
(`tests/test_mmk.py::test_neither_module_can_trade`).
- **Log** (`mmk-logger.service`, `/var/lib/tradingbot/mmk.db`, `EnvironmentFile=/etc/tradingbot/pmus.env` for the US
  handshake only): links from arb_logger's linker (re-run every 10 min in-process, its tables in memory), one `mk_links`
  row per US market with `k_long` / `k_short` (soccer: `k_short` None, short fair = 1 - long). Kalshi: public batched
  `/markets/orderbooks`, in play every 1s, pre-match (within 6h) every 5s, calls >= 0.25s apart, paused under half the IP
  budget or 60s after a 429 (MemoryMax 700M: it peaked at 366 MB in its first 17h); `mk_k` row per change of best bid / ask / sizes at our receive time. Polymarket US: mm_logger's
  `on_us` into `mm_us` / `mm_us_trades`, split over sockets of 200 markets (`US_PER_SOCKET`): a connection refused the
  11th subscription ("max subscriptions per connection reached", 553 markets on one socket). `mm_conn` feeds `kalshi` / `us`.
- First run (Dec 3 08:10 UTC): 551 US markets (tennis 216, soccer 93, esports 88, NCAAWB 53, NHL 34, NFL 29, NCAAMB 19,
  NCAAF 16, NBA 3), 3 sockets, ~1 Kalshi call/s, 0 errors, no 429s for the other services. Side check on the first
  prices: 172 markets with both books, median gap 1.5c (tennis) / 2.5c (esports); all 13 over 10c were wide Kalshi books
  (mostly ITF, 30-60c spreads) with the US price inside them, no flipped sides. Pre-match Kalshi tennis / esports spreads
  were a median 5c / 10.5c vs 1c on US, so the 4c rule leaves many pre-match sides unquoted. ~2 MB per 10 min early on
  (watch disk; mm_us is most of it).
- **Rule FIXED Dec 3 2026 before the first row** (`mmk_sim.py` docstring, `test_rule_constants_are_frozen`): mm_sim's
  rule with Kalshi's mid (own YES market, spread <= 4c, 5-95%, side >= 35%) as the fair, seen only at poll times;
  `mm_sim.simulate` imported unchanged (queue, post-only, 10 a quote, 50 a side, one side per US market, no fee); held to
  Polymarket US's own settlement (`mk_results`, from `/v1/markets/{slug}/settlement` 3h+ after the start). Grid K 1-4c x
  LAT 0.25 / 0.5 / 1.5s. Errors clustered by US event. Verdict at 0.25s on every group except esports (the control):
  train / test by median start, pick K on train 300s-markout t (>= 30 train events), looks day 7 (>= 100 events) / 14 /
  21, PASS held t >= 2.5, markout t >= 3, >= $10/day; FAIL upper bound < 0 or no PASS by day 21. A PASS means a
  discussion with the user.
- **Two-sided variant (classic market making), rule FIXED Dec 3 2026** (user's request, while mk_results / mk_fills /
  mk_scored were all empty; second part of the `mmk_sim.py` docstring). The one-sided rule buys at a discount and holds:
  after a fill it never quotes the other team. Here both teams are bid at once all the time (a bid for B = an offer on
  A), so a fill on each side is a round trip paying exactly $1 whoever wins. No 35% floor, no one-side rule; inventory
  |long - short| <= 50 (`MAX_NET`) and <= 200 bought a side per market (`MAX_GROSS`); no price skew. Everything else
  (fair, fill engine logic, grid, pass bar, looks) as above; fills in `mk_fills2`, its own verdict. `round_trips()` reports
  the share of contracts paired and the paired vs leftover P&L (descriptive).
- `mmk-sim.timer` (hourly at :35) runs `mmk_sim.py --update`: results, then each settled US market scored once for the
  whole grid into `mk_fills` and `mk_fills2`. `stored_cells` reads each cell from SQL (group filter in SQL, repeated strings shared): reading
  the whole table OOM-killed the job at its 500 MB cap every hour from about Dec 9 to Dec 12 (mk_fills2 ~450k rows); the
  report now peaks ~250 MB. Dashboard: Maker test tab, second section (`DASHBOARD_MMK_DB`) with a two-sided table, and an Overview row for each version.
  `deploy.sh` installs both units when `pmus.env` exists; `status.sh` prints the log report and verdict line.

## Polymarket US trader (pmus_trader.py; shadow since Nov 27 2026)

Built at the user's request before any Polymarket US verdict, so the plumbing is ready if the paper tests pass. **Real
money on Polymarket US needs the user's own decision** (and their KYC'd account and API key); nothing sends now.
- API (docs.polymarket.us, checked Nov 27 2026): trading at `https://api.polymarket.us`, headers `X-PM-Access-Key`,
  `X-PM-Timestamp` (ms, within 30s), `X-PM-Signature` = base64 Ed25519 over `timestamp + METHOD + path` (secret = base64,
  first 32 bytes the seed). Order: `POST /v2/orders` {marketSlug, side BID/ASK on the YES (long) book, price {value,
  currency}, quantity, time_in_force IOC}; 200 = accepted with `executions` (fills, `lastShares`, `lastPx`,
  `commissionNotionalCollected`), 400 = rejected, 503 `ORDER_OUTCOME_UNKNOWN` = look the order up first. Buying the
  second team is an ASK at 1 - price, fully collateralized (costs the same as buying). **One side per market**: buying the
  other team nets the position down, so the trader skips it (`holds_other_side`). No test exchange. 25 req/s per IP; a 5s
  "Order Processing Max Delay Exceeded" reject is a latency reject, not a rate limit. API taker fee 0.0695 x C x p(1-p),
  70% rebated **weekly** through Dec 31 2026 (sizing uses the full fee).
- `executor.py` (still the only module that places orders): `PmusAuth`, `PmusTrader(real_money=True)` (host check
  `require_pmus`; balance, positions, one order; POST never retried, `Idempotency-Key` sent), `pmus_fills`,
  `pmus_auth_from_env` (`PMUS_LIVE_KEY_ID` + `PMUS_LIVE_SECRET_PATH`), `executor.py pmus-check` (signed reads only).
  `tests/test_executor.py` enforces it.
- `pmus_trader.py`: `PmusTraderHook` is called by `PmusLogger(on_poll=)` after every poll (the logger and the frozen
  rule modules are unchanged and still can't trade). Signal = the frozen `pmus_score.match_signals` on that poll's row,
  MAIN_GAMES only, one attempt per side per 5 min, 20 a side. IOC limit at the highest price still +4% after the rebated
  fee, at most 2c over the ask; $5 an order. `PmusLimits` (decided Nov 28 2026, below): $20 a match, $100 open,
  $20 daily loss, $25 total loss (stops for good), 200 orders a day, 3 failed sends halt, quote older than 3s never sent,
  stop file `/var/lib/tradingbot/PMUS_STOP`, a 4xx pauses that market 5 min. Shadow fills on the next poll 1-8s later if
  the ask is no worse, up to the size on offer when a book was read in the last 10s. Settles from Polymarket US's own
  `/v1/markets/{slug}/settlement`. Everything in `pmus_orders` (mode shadow / live) in `pmus.db`.
- **One-side paper account** (Nov 27 2026, user's request): `pmus_paper.ledger(..., one_side=True)` -> `pmus_paper_one_side`,
  same rules and looks, but no buy of the team we don't hold while we hold the other (as the trader does). The frozen
  account stays the verdict of record (its rule was fixed first). First comparison (day 2.6, 91 settled matches): frozen
  566 trades +$243 (+8.2% +/- 4.9), one side 379 trades (a third fewer) +$180 (+8.7% +/- 11.6). Same return, but buying both
  teams was a natural hedge: without it the error by match is more than twice as large.
- Server: `pmus-logger.service` runs `pmus_trader.py`, shadow unless `/etc/tradingbot/pmus.env` exists (then `$PMUS_FLAG`
  = `--real-money`). `deploy/status.sh` prints "POLYMARKET US REAL MONEY: ON/off" and the trader report.
- **Live pieces (built Nov 28 2026, not switched on):** `deploy/enable_pmus.sh root@HOST secret.txt` (checks the file is
  base64 of 32/64 bytes, asks to type REAL MONEY and the Key ID, installs `/etc/tradingbot/pmus-live.key` + `pmus.env`
  root:bot 0640, runs `executor.py pmus-check` and removes both if it fails, restarts the service) /
  `deploy/disable_pmus.sh`. Halt without a restart: `touch /var/lib/tradingbot/PMUS_STOP`.
  - **Orders are saved before they are sent (Dec 15 2026, after a full disk stopped everything for 6 hours).** `_send` first
    inserts the row as `pending` (counted at full size by every limit for 24h); if that write fails nothing is sent. An
    answer that can't be written is kept in memory and in the journal, retried every poll, and blocks live sending
    ("answer not saved yet") until saved. `pending` with no order id = sent, outcome not recorded: check `pmus-reconcile`.
    `mm_live.py` still records orders after sending them: fix that before ever enabling its real-money mode.
  - The dashboard's health shows "Disk space" (warns under 6 GB free, down under 2 GB; the logs grow ~0.5 GB a day).
  - Order lookup is `GET /v2/order/{id}` (**singular**; the plural path was a bug until Nov 28). It has no executions:
    fills come from `cumQuantity`, `avgPx`, `commissionNotionalTotalCollected` once `state` is FILLED / CANCELED /
    EXPIRED / REJECTED (`executor.pmus_order_fill`). Live orders answered `pending` are looked up every 30s
    (`PmusTraderHook.resolve_pending`). No lookup by client id exists, so a lost response stays `error` (counted at full
    size for 24h).
  - `executor.py pmus-reconcile --db pmus.db` (reads only; also logged at each live start) compares net contracts per
    market (long +, short -) from live filled, unsettled orders with `/v1/portfolio/positions` `netPositionDecimal`
    (expired skipped), and lists orders of unknown outcome. `/v1/portfolio/activities` trade rows have no order id,
    side or commission, so positions are the reconcile key. Busted trades (`TRADE_STATE_BUSTED`) reverse a fill.
  - Fees in the live P&L are the commission actually charged; the 70% rebate arrives weekly as
    `ACTIVITY_TYPE_TAKER_FEE_REBATE` and isn't in the P&L (the report and dashboard show it separately).
  - Dashboard: Polymarket US tab, "Trader: orders it sends" (real money and shadow: P&L, ROI ± SE by match, fills,
    open, today vs the daily stop, room to the final stop, held-back reasons, last 50 orders); Overview shows a
    "Polymarket US real money" tile once live orders exist.
  - The server moved to Ashburn on Nov 28 2026 so orders come from a US IP (Polymarket US geolocates requests).
  - **Tax ledger (`pmus_tax_ledger.py`, Nov 30 2026; read-only, `PmusReader` can only GET):** daily timer
    `pmus-tax-ledger.timer` (06:40 UTC, only when `pmus.env` exists) archives `/v1/portfolio/activities` into
    `/var/lib/tradingbot/tax-pmus/activities.json` (fetching back to the first already-archived page) and writes
    `ledger-YEAR.csv` (one row per resolved market: team held, bot / manual by order id from `pmus_orders`, opened,
    closed, contracts, cost basis = position cost + commissions, proceeds = cost + the exchange's realized P&L,
    gain/loss), `summary-YEAR.csv` (by month; fee rebates and bonuses as separate cash income), `cash-YEAR.csv`
    (deposits, withdrawals, rebates, bonuses), `open-positions.csv`, `checks.txt` (busted trades, contract mismatches,
    sales before resolution). Trade records carry the full aggressor execution (order id, side, intent, lastShares,
    lastPx, commissionNotionalCollected), more than the docs list. `deploy/pull_tax.sh` copies it to
    `./tax/polymarket-us/` (git-ignored). First run: 482 activities, 78 resolved positions (58 bot: -$44.71, matching
    the bot's own log's -$44.72; 20 manual: -$19.57), $8.66 commissions, a $1.18 fee rebate and a $25 referral bonus.
  - **Limits decided Nov 28 2026 (user):** the `PmusLimits` defaults are the first live stage's caps: $5 an order (at the
    un-rebated fee; quarter Kelly below it since the evening of Nov 28), $20 open a match, $100 open in total, $20 settled loss a UTC day, $25 settled loss in total (then it
    stops for good), 200 orders a day, 3 failed sends halt, quotes older than 3s never sent. Raising any of them, or
    switching real money on, needs the user's explicit decision; the key is installed only by the user.
- **Decision rules for the Polymarket US live stage, fixed Nov 28 2026 before any real order (don't change after looking):**
  1. Automatic stops: $25 settled total loss (for good; **$150 from the stage-2 restart, user's decision Nov 28**), $20 settled loss a UTC day, and **Jan 1 2027 00:00 UTC**
     (`PmusLimits.rebate_until`): the signal and limit price assume the 70% rebate, so real orders stop when it ends.
     Going past it needs a confirmed extension and the user's new decision. Shadow keeps running either way.
  2. Measure: settled P&L with the commission actually charged (the weekly rebate is not counted, which is
     conservative) over cost, pooled, errors clustered by match. Never one vote per match. Shadow is measured the same
     way over the same period (orders since the first real one). `pmus_trader.py --report` prints the comparison.
  3. Stop early (switch to shadow with `deploy/disable_pmus.sh`) once real has 50+ settled matches and its ROI trails
     shadow's by 2+ standard errors (independent errors combined). The report flags it as "STOP RULE MET".
  4. Stop if the frozen price rule (`pmus_score`) or the frozen paper account (`pmus_paper`) reaches FAIL at any look.
  5. Weekly from the first fill, compare real and shadow fill rate and ROI. A real fill rate under half of shadow's
     (others taking the asks) is a finding, not a reason to loosen limits, widen the limit price or raise the order size.
  6. No limit goes up unless real results reach t >= 3 by match, and then only by the user's explicit decision.
- **Real money ON since Nov 28 2026 19:25 UTC** (user installed the key with `enable_pmus.sh`; balance $118.11). The first
  two real IOCs filled in 185-303 ms, partially (2.91 of 8 and 0.1 of 13 contracts: fills are fractional), and the
  reconcile was clean. The account also holds the user's own non-esports positions: `pmus_reconcile` compares only
  `PMUS_BOT_PREFIXES` markets (aec-cs2/dota2/lol/valorant) and markets the bot traded, and lists the rest as
  `other_positions`.
- **First real session (Nov 28 2026 19:25-21:03 UTC): stopped by the total-loss stop.** 21 fills on 6 matches, $68 bought;
  4 settled: PRE vs HAVU +$6.48, MIR vs PL -$15.99, maybe vs LT -$15.86, EP vs GX -$17.00 (3 of 4 near coin flips lost;
  P ~ 31%). The stop then counted **settled** P&L only: it tripped at -$25.37 (21:03) while ~$45 was still open, so the
  settled loss reached -$42.37 with $11.75 more open. Each losing match had filled to ~$16 by buying again every 5 min
  as the price fell (Lunacy 60, 59, 53, 47, 33c), each buy still ~3c under global. Shadow had hit its own daily stop
  earlier and skipped many of those buys, so it isn't a clean comparison for the day.
- **Fix (Nov 28 2026, user's OK): open positions count against the total-loss stop.** A new order needs settled P&L minus
  everything open (at cost) minus the order itself to stay above -$25 (`total loss room`); a settled loss of $25 still
  stops for good. The dashboard shows "Room to the final stop" on that basis. Real money stays halted (settled -$42.37);
  restarting is the user's decision, and with a $25 stop the $20 match cap allows barely one losing match.
- **Quarter-Kelly sizing (Nov 28 2026, user's decision):** the trader had copied the paper account's fixed size ($5 an
  order until the $20 cap), which put ~$9-16 on near coin flips and kept buying a falling team. Now `PmusLimits.kelly`
  0.25: f* = (fair - cost) / (1 - cost) at the limit price and rebated fee, times equity (`bankroll` $118.11 + that
  mode's settled P&L), minus what the match already holds; `order_usd` $5 is still a per-order cap, `kelly=0` restores
  flat sizing. Blocked signals show `kelly`. Replay of 3 days of logged gaps, one team per match, $118
  (scratch script, descriptive, chosen after the data): flat $5/$20 swung +/-$11.43 a match, drew down $112 and hit a
  -$25 stop in 95% of reorderings; quarter Kelly $3.34 a match, +/-$3.08, drawdown $26, 11%; ROIs all ~+4% +/- 9
  (indistinguishable). It favours higher-priced sides (avg 56.5c vs 47.7c), as the Kalshi bot's Kelly does.
  History version (`research/pmus_kelly_backtest.py`, descriptive; 2,017 matches Sep 6 - Nov 7, full fills assumed,
  one team per match, $5/$20 caps, from $118): quarter Kelly +6.2% (t 2.6) at 60s, +10.5% (t 4.3) at 70s; flat $5
  +7.2% at 60s but went broke within 28 matches at 70s. Once equity grows the caps bind and sizes converge to flat;
  every version drew down $190-330 and passed -$25 within 10-30 matches.
- **Stage 1 final: -$50.91 settled** (MIR vs PL, maybe vs LT, EP vs GX and aimclub vs TSA lost; PRE vs HAVU won).
- **Stage 2, from 2026-11-28 21:55 UTC (user's decision): $5 a match, a fresh $150 stop, Kelly on the real balance.**
  `PmusLimits.stage_start` = 1795902900: the total-loss stop (and shadow's Kelly equity) count only orders sent from
  then, so stage 1's -$50.91 doesn't use up the $150. `max_match_usd` 5, `max_total_loss` 150 (settled P&L since the
  stage start minus everything open at cost; a settled -$150 stops for good). Live Kelly equity = the account's
  `currentBalance` (read every 5 min) + the bot's open positions at cost; $67.20 (the account at the restart) until the
  first read. Order cap $5, open cap $100, daily stop $20 and the Dec 31 rebate cutoff are unchanged. With ~$3 Kelly bets
  and $5 match caps, the estimated chance of reaching -$150 is a few percent at a 3% edge, near 0 at 6%; at a +6% edge
  the expected result by Dec 31 is roughly +$100-200 before the partial-fill shortfall. Rule 3 (real vs shadow at 50
  matches) and rules 4-6 still apply.
- **Sizing study (Nov 30 2026, `research/pmus_sizing_study.py`, rule fixed in its docstring before running; hash
  8f0fcf2c).** Why the frozen paper account swung -$189 in one night (28 matches, five of them -$172): it puts ~4% of
  equity on a match (up to 25 contracts a gap until $50), about 4x what the edge supports. On 2,017 history matches:
  - Bigger apparent gaps don't earn more: 4-6% gaps +0.8%, 6-8% +1.1%, 8-12% +2.9%, 12-20% +0.6%, only 20%+ +12.6%
    (t 2.4, rare); corr(apparent edge, outcome) 0.04. Kelly on the apparent gap mis-sizes (lambda = realized/apparent
    0.64 on train, and not monotone).
  - **The edge is in the first gap of each match: +6.5% (t 3.4)**; later gaps +1-3% (t < 1.4).
  - Chosen on train by the fixed rule (best median log growth with P(drawdown > 20%) <= 10%): **1% of equity on the
    first gap of each match, nothing after.** Test: ROI +7.1% (t 2.04), max drawdown 16.4%, P(DD > 20%) 20%. Paper
    sizing: test drawdown 67% (P 100%); the live quarter-Kelly rule at a 5% match cap: 56%. Full fills assumed.
  - **Live and shadow switched to it on Nov 30 2026 18:45 UTC (user's decision):** `PmusLimits.sizing = "first"`,
    `first_frac` 0.01 of equity (live: cash balance + open at cost; shadow: bankroll + its P&L since the stage start) on
    the first gap of a match that gets a fill; later gaps in that match are held back as "first gap only". An unfilled
    first attempt leaves the match open. `$5` order and match caps, the $150 stop since Nov 28 21:55 and the Dec 31
    cutoff are unchanged; `sizing="kelly"` / `"flat"` restore the earlier rules. No live-mirror paper account was added
    (shadow sizes like live: since 18:48 UTC it uses the live equity whenever real money is on; before that it used
    `bankroll` and sized ~3x smaller). The first real order filled 0.1 of 3 contracts, so since Nov 30 19:08 UTC (user's decision) a partly filled
    match is topped up to the 1% target on later gaps (held back as "at 1% target" once there). History: later gaps
    +1.2-3.3% each (t 0.7-1.4), positive but weaker than the first; topping up after partial fills was never backtested. Projection at ~$164 and ~30 matches a day: about +$100-135 by Dec 31 if the edge
    is +7% (+/-$47 1 SD), +$45 at +3%, about -$4 at 0.

## Lag replay (lag_replay.py)

Offline parameter search over `lag_quotes`, instead of extra live bots (they'd see the same prices).
- `python lag_replay.py [--split 2026-11-16] [--grid default|extended|followup] [--min-train-matches 10] [--save trades.csv]`,
  or `--forward` for the frozen Nov 23 forward test (below).
- Execution mirrors the bot: a signal fills at the first logged quote of that market ≥ `latency_s` (1s) later, if
  its ask is no worse than the signal's. The fill is capped by that quote's ask size and by the dollars committed at
  signal time. It uses `engine.size_order` with per-order fee rounding. Each run id is its own $1,000 account. Cash
  returns when a position closes: a converge sale, or the market's last quote for settled ones. Unresolved markets
  stay open and are left out of the score.
- `Variant` options:
  - edge band and `max_spread`;
  - `fair`: `mid` or `last`;
  - `phase`: in-play, pre-match or all;
  - sizing and entry: `kelly`/`topup` (the live bot: Kelly sizes the whole position, re-entries top it up) or
    `flat`/`once` ($10, one entry per side per match);
  - exit: `hold`, or `converge` (sell once the Kalshi bid reaches the Polymarket price seen at entry, else hold;
    bid depth is ignored);
  - `max_match_usd`;
  - `hold_s` / `hold_tol`: only signal if the fair stayed within `hold_tol` (1c) for the last `hold_s` seconds,
    with no logging gap over `max_fill_wait_s` in that window.
- `default_grid()` is fixed in advance: 3 bands × 2 spreads × 2 sizing/entry × 2 exits = 24, plus `BOT` (the live
  rules). `extended_grid()` adds fair × phase = 96. Old sessions have no `poly_last` or pre-match rows, so those
  variants only see newer sessions.
- Selection: split matches at `--split` (default the median start). Pick the best **train t-stat** (per-match
  P&L) among variants with enough train matches, then report its test ROI, t and rank, beside the live bot's rules
  and how many variants were positive in each half. A pick that doesn't hold up in test was luck. Don't change the
  live bot's parameters on train results alone.
- First run (Nov 9 2026, one 48-min session, 10 matches, 4 of 20 markets resolved): pipeline works, nothing to
  conclude. Hold variants had no closed trades yet.
- **Follow-up grid** (`--grid followup`, Nov 11 2026). The first 47 settled matches were −1.7% vs +2.0% expected,
  and the analysis suggested three fixes:
  - drop 3%+ gaps, which lost while 1-3% made money;
  - cap dollars per match: one Dota 2 upset took $51 of top-ups on one side;
  - `hold_s`: before fills, Polymarket had just jumped 2.5-4.3c toward the side bought, then reverted 1-8c.
  The grid is band (1-4%, 1-3%) × `max_match_usd` (none, $25) × `hold_s` (0, 30s, Polymarket within 1c over the
  window, with log coverage) = 8, on the bot's own sizing and exit. It splits at `FOLLOWUP_FROM` (2026-11-11) by
  default, because those ideas came from the data before it: **only matches after that date test them.**
  In-sample (78 matches before the split, 47 with trades), every effect was small and t ≈ 0. The bot's rules were
  −0.8% and 1-3% was −0.4%. 1-3% + $25 cap + hold30s was best at +0.4% (33 matches). hold30s alone was *worse*
  (−4.6%). So the per-fill and per-band contrasts in that analysis mostly don't survive full replay with sizing.
  Don't change the live bot until the post-split test agrees. Replays of the whole server DB need ~1 GB of RAM:
  run them on the laptop.
- **Underdogs** (Nov 12 2026, 97 settled matches; live −2.2% vs +1.9% expected, t −0.69). Sides bought at a Polymarket
  fair under 35% won far less often than priced, and it shows up in three places:
  - live fills: they won 7% against 24% priced;
  - every in-play ask at 1-4% edge: −24% (t −2.5, 91 matches), negative in both halves (before Nov 11 −18%, t −2.1;
    after −30%, t −1.6);
  - the 90-day backtest: <35% −3.9% (t −0.6), while 65-85% made +4.2% (t 2.6) and >85% +3.1% (t 3.6). So the
    backtest's edge came from favourites.
  This matches the earlier Polymarket finding of mild longshot overpricing in-play. A "discount" on an underdog is
  usually Polymarket overrating it.
  `Variant.min_side_fair` skips such sides. `BOT` now carries `min_side_fair=0.35` (the live rules from Nov 12), and
  every grid also runs `BOT_BEFORE_NOV12` (the old rules) for comparison. In the replay (split Nov 11), skipping <35% took the bot's rules from
  +0.1% / −1.9% (train / test) to +0.3% / +0.4%. That's a small dollar effect, because Kelly sizes cheap sides
  small. Even without underdogs the strategy is about breakeven so far: the backtest's +2-7% isn't showing up yet.
- **Forward test, frozen Nov 23 2026** (`lag_replay.py --forward`; `FORWARD_*` / `FWD_*` constants). The weekend of
  Nov 21-22 looked weak (paper -$37, but 3 matches were -$80; every ask +6.4%; real -$1.21). Looking at Nov 12-22
  for causes turned up two candidates that lost in paper, real money and every ask alike:
  - **A**: skip sides Polymarket rates under 50% (live 35%). 35-50% sides: paper -10.5% (t -1.7), real -16.8%
    (t -1.4), every ask -14.3% (t -1.4). The 90-day backtest disagreed (35-65% at 1-4%: +3.9%, t 1.5).
  - **B**: skip gaps over 3% (live 4%). 3-4% gaps: paper -5.5%, real -14.4%, every ask -3.4%. The backtest said
    2-4% paid best.
  Chosen by looking, so they're tested only on matches starting from 2026-11-23 00:00 UTC, while the live bot
  keeps its rules. **Pass rule, fixed before any test data:** once the live rules' replay has 150 settled test
  matches, a candidate passes only if (1) the every-ask buys it removes lose money, (2) the live rules' replay
  trades it removes lose money and (3) its own replay makes more than the live rules'. Anything else fails. A+B is
  reported but can't pass. Don't change the candidates, the date, the count or the rule after looking; a pass
  still needs the user's OK to go live. Run it on the laptop: `deploy/pull_db.sh root@HOST`, then
  `.venv/bin/python lag_replay.py --db lag_trades_server.db --forward` (expected verdict ~Nov 28).
  **Verdict (run Dec 4 2026, late; `research/lag_forward_verdict.py DB` cuts at the 150th settled replay match, matches
  starting up to Nov 26 13:00 UTC, without changing the frozen code): both FAIL.** Live replay -$51.70 (-1.3%, t -0.47).
  A: removed every-ask buys +46.7% (39 matches, t 0.9), removed replay trades -$60.55, replay +$35.86 vs live: fails check 1.
  B: removed asks +74.5% (19 matches), replay -$26.91 vs live: fails checks 1 and 3. On all 516 settled matches to Dec 4:
  same verdicts. Live rules stay as they are. Not actionable: the live replay's own 35-50% trades lost -$274.73 (t -2.88)
  while every ask on those sides made +18.7%. The server DB is 12.4 GB, more than the free disk, so the script's data
  was copied with `INSERT ... SELECT` of quotes since Nov 22 21:00 UTC into a TradeDB-created file, not a full snapshot.
  Not tested, leads only: CS2 weakest (every ask -0.1%); fills made while already holding the other team -0.3% vs
  +3.0% (both halves, t < 1 each).
- **Where the edge goes** (Nov 25 2026; 699 real and ~3,700 paper fills against the raw quotes). The bot signals on
  short Polymarket spikes: a paper fill looks 1.6c cheap, and on the next 1.5s tick Polymarket is already 0.9c lower
  (per fill; 1.5c per contract, t -14). Value left after 60s: paper -0.2% (se 0.2), real -0.1% (se 0.4) of cost. The claimed
  ~2% edge at fill is **not** an expected return; don't quote it as one. Results so far: real +0.7% (288 matches,
  t 0.3), paper +0.7% since Nov 12 (637, t 0.5). Claimed edge doesn't predict what is left (correlation -0.07 paper,
  -0.15 real). Best-of format explains nothing (90 days: BO1 +0.4% vs BO3 +4.1%, permutation p 0.38; live disagrees).
  No sizing scheme beat quarter Kelly beyond noise.
- **Fees:** Kalshi's own fill records (650 real orders) charge the unrounded 0.07 x C x P x (1-P), not a cent round-up:
  $12.59 paid vs $15.25 under `kalshi_taker_fee`. Paper and shadow are understated ~0.16% of cost and 211 shadow
  signals were blocked as `fee_rounding`. **Fixed Nov 28 2026** after the forward test's verdict (which used the old cent
  round-up): paper, shadow, replay and sizing now round fees up to $0.0001. Rows logged before then keep their old fees;
  compare results across that date with this in mind (about +0.16% of cost from the fix).
- **Wait-and-recheck filter on 90 days** (`research/lag_filter90.py`, rule and pass criteria fixed before running;
  Polymarket held 3s, and Kalshi's price for that side not 1c+ lower than 30s earlier). It **passed its own rule**:
  kept +10.3% (t 3.6, halves +13.2 / +6.1) vs dropped +3.0% by dollars. At our size (the first $20 of each match, in
  time order): kept +3.5% (t 2.1) vs dropped -0.4% (gap P(<= 0) 0.03), but second half kept +1.2% +/- 2.4. It didn't
  replicate on live matches: history-method prints kept +0.7% vs dropped +2.6%, paper fills -3.8% vs +2.0%, real
  +0.8% vs +0.7%. Don't act on it.
- **Never average returns with one vote per match, or scale a match's total down to a cap.** How many trades a match
  produces depends on how it unfolds (the losing side drops under 35% and stops being bought), so on simulated
  no-edge matches that average reports **+2.7%** and the scaled cap +2.4%. Use pooled sums with match-clustered errors,
  and cap in time order (the first $X of each match). t-stats on per-match P&L **sums** are fine.
- **History vs live: no real disagreement** (`research/prints_vs_quotes.py`, Nov 25 2026; 896 live matches, every
  Kalshi and Polymarket trade). Its pre-set verdict ("NOT REACHABLE") used the biased equal weighting and is **void**,
  as is the "+4.5% per match" it set out to explain. Unbiased: history's live rules make +5.0% +/- 1.4 over every print
  (big, busy matches) but only **+0.8% +/- 1.5 on the first $20 of each match** (second half -0.9% +/- 2.2).
  Live since Nov 9: prints +2.2% +/- 2.2, the bot's own quotes -3.6% +/- 2.7 (all $), -1.3% +/- 3.3 (first $20).
  One $1 buy a market-minute earns 0% +/- 1.4 at the price somebody paid and about -2% at the ask the bot sees 1s later (1.5c
  higher), at every Polymarket gap. The bot had 71% of the prices on screen beforehand.
- **Retune / pivot search** (Nov 25 2026; pooled measures, rules fixed first, pick on early matches and check on later).
  Nothing for Kalshi esports passed:
  - Static taker rules: 41 price / gap / spread cells on every ask since Nov 9 (226k buys, 903 matches). None reached
    train t >= 3. Paying the ask loses almost everywhere; the in-play Kalshi spread averages 7.9c.
  - Linear forecast model on both venues' prices, moves and depth (215k rows, 850 matches): every threshold lost inside
    train; test 300s markout +0.7c (t 1.8), result +1.2c +/- 1.8. FAIL.
  - Maker, 24 variants on 90 days (`research/maker_backtest.py`; Polymarket- or Kalshi-anchored; esports maker fee is
    zero, series `fee_type` "quadratic"; tennis charges makers): in-play loses 1-6% on history and 8-13% on live
    (t -3 to -6). With the bot's fresh CLOB mid (`research/maker_live.py`): -6% to +1.5% in-play, nothing passes.
    Conservative: it only counts prints that trade through our price. Pre-match live looks positive (+4% to +20%, t 1-2,
    small) but the 90-day history contradicts it.
  - **Pre-match maker, tennis + esports** (`research/kalshi_prematch_maker.py /var/tmp/lag_tennis /var/tmp/lag_esports`,
    rule fixed in its docstring before running, hash 35bb40dc; Nov 30 2026). Polymarket is the anchor (no OddsPapi key on
    the laptop for Pinnacle). Offer team j at Polymarket fair + 1/2/3/4/6c in the 24h before start; fill on Kalshi prints
    through our price (max 20 contracts); maker fee 0.0175 for tennis, 0 for esports; held. **Not supported for either.**
    - Tennis (3,393 matches): every train variant loses (first $100 per match -0.6% to -13.9%). Closing value against
      Polymarket's price at the start is negative at almost every offset (-1% to -3%), so pre-match Kalshi tennis takers are
      informed (fits the insider / walkover finding above).
    - Esports (2,503 matches): picked 6c / 600s, train +6.4% (t 1.3) -> test -1.3% (t -0.2), uncapped -13.6% +/- 9.0.
    - Lead only, not a pass: esports closing value is positive at 3-6c in both halves (test +1.0% to +4.7%; about half the
      quoted margin drifts away before the start). Held-to-result is negative in test, and the result is what pays.
- **Kalshi liquidity rewards** (`research/lip_study.py`, Nov 25 2026; 260 random running programs, 14 days of public trades
  and hourly candles). Rules (help center): one snapshot a second; orders at or above the reference price (first level
  with cumulative size >= target/5) score full, below it x discount^ticks; share of qualifying size per side; needs the
  target on both sides; US members only; $1 minimum per program; ends Jan 1 2027. New size at the best price does count.
  Estimated rewards roughly cancel pick-off losses: resting 50 / 100 / 300 a side, net +0.07 / +0.11 / +0.09% of capital
  a day, t 0.4-0.7 (about -2 to -3c a contract filled at 24h). The "quiet third" PASSED the pre-set rule but **only by
  look-ahead** (quietness and losses from the same 14 days); chosen on week 1 and measured on week 2 it loses (-0.34 /
  -0.20 / -0.03% a day) and 61% of "quiet" markets traded. Single book snapshot; no queue model. Not worth pursuing
  at this account size.
- **Polymarket US vs global backtest** (`research/pmus_backtest.py`, Nov 25 2026; 2,922 linked CS2 / Dota 2 / LoL matches
  since Aug 9, one price a minute from public `/v1/price-history`, 0 failed downloads). API taker fee 0.0695 with a 70%
  rebate through Dec 31 2026 (0.021 net). **Timestamps label the start of the minute:** live books (430s, ~10s
  sampling) match best at label + 85-90s and global prints at + 70s, so the pre-set run (treating the label as the
  time) was invalid. Corrected, side >= 35%, gap >= 4%: buying at that minute's price earns +2.8 +/- 1.0 / +4.7 +/- 1.1 /
  +7.6 +/- 1.0% at offsets 60 / 70 / 85s (test half +1.9 t 1.3 / +4.0 t 2.6 / +7.0 t 4.9). It rises with the offset, as
  look-ahead would. If the ask must last to the next minute: +2.6 to +3.7%, test t 0.6-1.4, no pass. All the profit is in
  buys whose price moved toward us within the minute (+13% vs about 0), i.e. a matter of seconds a minute grid can't
  resolve. By the pre-set rule an I-only pass means "worth logging live", nothing more; the same kind of number on
  Kalshi turned out unreachable.
- **Sizing study** (`research/kalshi_sizing_study.py lag_trades_server.db`, rule fixed in its docstring before running,
  hash 33b92c2b; Nov 28 snapshot, bot signals with a 10s cooldown and lag_replay fills, 766 settled matches, train 460 to
  Nov 21 / test 306). **Keep quarter Kelly; nothing beats it out of sample.**
  - Claimed edge doesn't predict return: 1-contract bot sample 1-2% +0.4%, 2-3% +1.2%, 3-4% +5.5% (se 7.3), corr +0.02;
    every ask 1-4% corr +0.08. Train lambda (realized / claimed) 0.49, so quarter Kelly on the claimed edge is about
    half Kelly on the realized one. By fair, every ask 1-4%: 85%+ +6.1% (t 4.1), 65-85% +6.8% (t 1.6), 50-65% +0.5%.
  - First signal of a match vs later: train +7.5% (t 2.4) vs ~0%, but test **-2.0%** vs +1-3%. Unlike Polymarket US,
    no first-gap effect; the train figure was noise.
  - Pick (train growth, P(DD>20%) <= 10%): qk_live (train +3.3%, t 2.7). Test: every rule lost (qk_live -1.4%, t -0.7;
    first_1% -4.5%; flat_1% -4.4%; qk_cal -0.5%). With an edge near 0, smaller stakes only lose less; no rule is
    distinguishable from another, and the fixed rule says keep the live one.
- Kalshi fee docs (`fee_rounding`): direct-member balances round to $0.0001, matching the real fills.
- Dashboard: `DASHBOARD_DB=lag_trades.db .venv/bin/streamlit run dashboard.py` (or pick the DB in the sidebar).
  A **Lag test** tab appears first whenever the DB has `lag_quotes`. It shows:
  - running/stopped status, from the last quote's age;
  - a live board of the latest quote per linked market, with a status: would buy / no edge / gap too big /
    Polymarket too wide / pre-match (logged only);
  - "Trades it would have taken": `opportunity_episodes` over `tradable_quotes` (in-play, Polymarket spread ≤ 4c,
    as the bot trades), stretches where an ask stayed inside the edge band, with whether the bot actually filled each;
  - a per-market price chart (Polymarket mid, Kalshi ask/bid, the buy-below line, fills);
  - a **Fetch results from Kalshi** button that runs `grade_quotes`.
  The tab always shows: if the sidebar DB has no `lag_quotes` it reads `lag_trades.db` (or another DB that has
  them) and says so. Game comes from the ticker's series prefix (`game_of`). A Games filter applies to every table.
  Further parts:
  - "Trading now" line and a By game table: live matches, quotes, stretches, fills, cost, expected / marked /
    realized P&L.
  - P&L monitor (`mark_positions`), each fill three ways: expected at fill (edge × cost), marked (real P&L if
    settled, else contracts × latest Polymarket fair − cost), and if sold now (latest Kalshi bid less the taker fee).
    A **Settle finished matches** button runs `settle_live_trades`. Chart times are UTC to match the tables.
  Min/max edge inputs there only change what the tab counts, not the running bot. Sessions started before
  `match_title` / `side` were logged show ticker parts instead of names.
- First live check (Nov 9 2026, 3 min): 11 of 30 Polymarket matches linked, 1,910 quotes, no feed errors. Kalshi sat
  about 1c above the Polymarket mid; 2% of quotes were in the 0-4% band. Quarter-Kelly on a 1-4% edge sizes $0.30-3
  a trade. Fee rounding mattered when it was modelled per cent; since Nov 28 2026 it's $0.0001 and negligible.

## Math conventions (engine.py)

- Prices are dollars on a $0.01 grid in [0.01, 0.99], with a $1.00 payout. Kalshi cents are divided by 100 at the client boundary.
- **Devig**: `fair_i = (1/d_i) / sum(1/d_j)`.
- **Fee**: `0.07 * C * P * (1-P)` per fill, rounded **up to $0.0001** (`engine.FEE_TICK`). Until Nov 28 2026 it was rounded up to the cent, which Kalshi doesn't do (1,155 real fills: all within $0.0001 of the unrounded formula; $40.03 charged vs $45.24 under the cent round-up). Sizing uses the unrounded per-contract fee, then the final order is re-checked with rounded fees (`reason="fee_rounding"`, now rare).
- **Edge** = `fair / (price + fee_per_contract) - 1`, i.e. EV per dollar. `min_edge=0.04` means +4% EV after fees.
- **Kelly**: `f* = (q - c) / (1 - c)`, scaled by `kelly_multiplier=0.25`. It sizes the whole position in a market, not each order: `size_order(..., existing_cost=)` nets off what is already open there.
- **Sizing** (`size_order`): walk asks from cheapest up. Skip levels priced above the `min_edge` limit. Cap cumulative spend at quarter Kelly *at each level's cost*, then at `min(max_stake, bankroll)` including rounded fees. `SizingResult.reason` names the binding limit.

## Rules

- **Experiment registry** (`experiments.toml`): add an entry for every new study, with its rule fingerprint once the rule is
  fixed (`python experiments.py --fingerprint PATH`), variants tried and evidence level. Record verdicts there as well as
  here. `tests/test_experiments.py` fails when a frozen rule's text changes: a deliberate change goes under that entry's
  `changes` (date, from, to, reason) with the new hash, never as a silent hash edit. Never pool evidence levels
  (backtest, simulated fill, price log, paper, shadow, real) in one result.
- Change the math only together with tests. The randomized invariant test in `tests/test_engine.py` covers hard caps, depth and edge.
- Order placement lives only in `executor.py`. `DemoTrader` reaches only Kalshi's **demo** exchange (`require_demo`);
  `LiveTrader` reaches only production (`require_live`) and only when built with `real_money=True`, which only
  `lagtrader.py --real-money` and `executor.py ... --real-money` do. `tests/test_executor.py::
  test_only_executor_can_place_orders_and_only_on_demo` enforces all of it. The user decided on **Nov 16 2026** to
  start the tiny real-money stage (below). Raising any `LiveLimits` cap, or any other real-money path, needs another
  explicit decision by the user. Never read production credentials for writes outside `live_auth_from_env`
  (`KALSHI_LIVE_*`, separate from the read-only `KALSHI_API_KEY`), and never send a real order from a dev machine or
  a test. `kalshi_client.py` and `shadow.py` stay read-only.
- Judge strategy changes across many seeds (`--seeds 50`), not single runs. Trades on the same match are correlated, so one run is noisy.
- Mock results are an upper bound. With `--quote-noise 0` the sharp book is the truth. Check changes under `--quote-noise 0.15 --kalshi-lag 10` as well.

## Kalshi weather (research only; Nov 30 2026)

Do free model forecasts beat Kalshi's daily-high-temperature markets? **No.** `research/kalshi_weather_fetch.py OUT`
then `research/kalshi_weather.py OUT` (rules fixed in its docstring before running; data in `/var/tmp/kalshi_weather`,
~9 MB, report in `report.txt` there).
- Markets: 20 US daily-high series (`KXHIGHNY`, `KXHIGHCHI`, `KXHIGHMIA`, `KXHIGHAUS`, `KXHIGHLAX`, `KXHIGHDEN`,
  `KXHIGHPHIL`, and the `KXHIGHT*` series for SEA, DC, PHX, SFO, ATL, DAL, BOS, MIN, LV, NOLA, OKC, SATX, HOU). The thin
  EWR / TTN / SAN / SDF series (~3k contracts a day) were left out. Six brackets a day: `less X` (high <= X-1),
  `between lo hi` (inclusive), `greater X` (>= X+1). They now settle on The Weather Company's value at the
  CLI station in `rules_primary` (Central Park, Midway, ...), not the NWS report. The market's `expiration_value` is the high
  (3 events carry a bracket label instead). Each market opens the morning before and trades until 23:59 local.
- API notes: `/markets/candlesticks` (batch) returns nothing for markets older than about 2 months. Use the per-market
  `/series/{s}/markets/{t}/candlesticks` (or `/historical/...`), which work for settled markets. Candles carry the hourly
  close of the best yes bid / ask, with no sizes. Open-Meteo Single Runs API (`single-runs-api.open-meteo.com`, `run=`)
  gives any past GFS / ECMWF run, with no look-ahead.
- Test: Aug 1 - Nov 29 2026, 2,420 city-days, 14,520 markets, 0 failed downloads. Per-city OLS on the 00z GFS + ECMWF max,
  Normal error, fitted on train (to Oct 11). Decision times D-1 14:00 and D 10:00 local, buying at the candle ask or 1 - bid
  with the taker fee, held to settlement. 24 variants (time x side x edge 5-40%).
  - Pick: T2 yes edge >= 40%. Train -13.3% (t -2.1). **Test -23.2% (t -3.0)**, both halves negative. **0 of 24
    variants were positive in test.** NOT SUPPORTED.
  - The market is a much better forecaster than the model. Test Brier was model 0.138 / 0.128 vs Kalshi mid 0.096 / 0.080
    (T1 / T2), and even Kalshi's D-1 price beats the model on the morning of. The model also drifted with the season
    (test bias -0.7 to -1.0 F, |z| < 1 only 61-62% vs 74% in train). A better model (NBM, HRRR, the latest runs, morning
    obs) might narrow the gap, but it starts ~40% worse in Brier.
- Kalshi calibration (mid, spread <= 10c, all days): longshots are overpriced. Buying YES at the ask loses ~60% at <= 5c,
  ~22-26% at 5-15c and ~13-18% at 15-30c, at every time from D-1 14:00 to D 10:00 (t -4 to -15). 50-85c sides win
  a bit more than priced (+0.5% to +7%, t < 2.1). A post-hoc lead only, not tested: buying NO on cheap brackets
  costs the spread, and a 95c NO earns at most ~4%.
- Liquidity is large for Kalshi: ~180M contracts in 121 days, median 5.2k a market, 39k a city-day (LA 420k, NYC 182k,
  Miami 146k; New Orleans / San Antonio ~17k). Median contracts traded per market in the 3h after the decision:
  58 at D-1 14:00, 666 at D 10:00.

## Kalshi hourly temperature (research only; Dec 15 2026)

Do the hourly markets (`KXTEMPNYCHS`, `KXTEMPMIAH`, `KXTEMPCHIHS`, `KXTEMPLAXHS`) lag the airport readings they settle on? **NOT SUPPORTED.**
`research/kalshi_hourtemp_fetch.py OUT asos|markets|candles`, then `research/kalshi_hourtemp.py OUT` (rule in its docstring, hash 12c34a68, fixed
before any price was fetched; data and `report.txt` in `/var/tmp/kalshi_hourtemp`; `wide_CITY.parquet` = the stations side by side).
- They settle on Kalshi's own Weather Index: the average of 5-8 airport stations (1-minute ASOS via Synoptic) at the top of the hour, to
  0.01 F, official ~5 min later. Strikes 1 F apart, a new set each hour. Synoptic's commercial feed is quote-only (14-day trial); tools such as
  minutetemp.com already sell live index estimates.
- Free stand-in: IEM `asos1min.py` (whole degrees F; DPA missing, CDW mostly). The rebuilt index matches official values to 0.3-0.45 F (sd).
- 6,805 city-hours Sep 10 - Dec 14, train to Nov 6; readings 3 min old; buy at the candle ask. Pick T-10, edge >= 15c: train -4.3%
  (t -1.4) -> test -1.9% +/- 2.9 (t -0.6). 0 of 20 variants positive in either period.
- Kalshi's price already knows more: implied temperature rms 0.44 F at 30 min and 0.34 F at 2 min, ours 0.87 / 0.54. Ours adds
  information (weight 0.07-0.18, t 3-7 on test) but improves the error by only 0.003-0.016 F.
- Not settled: an exact, faster feed (the index itself moves ~0.2 F rms in 3 min). Small prize: median 25 contracts trade in the next minute.
- API: batch `/markets/candlesticks?market_tickers=` (80 at a time) covers markets since Oct 10; older ones need one
  `/historical/markets/<ticker>/candlesticks` call each (~70 min for 16k).

## Kalshi crypto (research only; Nov 30 - Dec 1 2026)

Do Kalshi's BTC / ETH price markets lag spot, so a taker can buy below fair from live spot + volatility? **No.**
`research/kalshi_crypto_fetch.py OUT` (data, `/var/tmp/kalshi_crypto/hist`, ~90 MB), `research/kalshi_crypto_record.py
OUT --minutes N` (live books + Coinbase websocket), `research/kalshi_crypto.py backtest|live|prints DIR` (rules fixed in
its docstring before running; reports in `/var/tmp/kalshi_crypto/*.txt`).
- Markets: every crypto series settles on CF Benchmarks' RTI (BRTI / ETHUSD_RTI), the **simple average of the 60
  one-second values before the close**. `KXBTC15M` / `KXETH15M`: one market every 15 min, YES if the closing 60s average
  >= the opening one (`floor_strike`), sub-cent grid (`tapered_deci_cent`). `KXBTCD` / `KXETHD`: hourly "above X" ladders
  (188 / 300 strikes, $100 / $5 apart; open 1h, the 5pm ET one 25h); `KXBTC` / `KXETH` hourly ranges (thin);
  `KXSOL*`, `KXXRP*`, `KXDOGE*` similar. Fees: `fee_type` quadratic, `fee_multiplier` 1 (standard 0.07).
- Volume (30 days to Nov 30): BTC15M 10.9B contracts (~3.8M a market, ~38k prints a market, median print 8.5),
  ETH15M 0.7B, KXBTCD 1.1B, KXETHD 33M. Books: 1c spreads; 15M ~1.3-1.9k contracts at the best ask, 5-7k within
  2c; hourly near-money ~300 at the best, ~2.5k within 2c. Capacity isn't the problem.
- Binance 1s closes x a basis from the latest 15M strike reproduce the settlement within 0.5 bp (median) and the
  outcome 98-98.5% of the time, so Binance is a good RTI proxy.
- **Candle backtest (test of record)**, Oct 31 - Nov 30, every 15M market (5,669 with candles) and every hourly market
  within 2% of spot at the open (29k markets), one decision per market-minute, lognormal fair for a 60s average with
  trailing 1h vol, train 60% / test: **NOT SUPPORTED for either.** 15M pick (edge >= 10%) train +0.9% -> test -14.4%
  (t -3.25; buying a minute later -30%); hourly pick (edge >= 20%) train -17% -> test +6.4% (t 0.44, halves +30 / -20%).
  Every edge band loses on the whole period (15M -2% to -8%, hourly -2% to -8%; the "cheapest" asks are the worst).
  Brier: on 15M the model ties Kalshi's mid (0.156 vs 0.158); hourly candle mids look worse than the model (0.135 vs
  0.088), but those candles are mostly quiet minutes with stale quotes, and buying the model's "edges" still loses.
- **Live lag** (two recordings, ~47 min of 1s books in all, laptop slept through the rest): 1s changes in the Kalshi mid
  correlate with fair changes from Coinbase at lag 0 (0.48 / 0.43 hourly ladders), +1s 0.1, nothing after. After 5 bp/s
  spot jumps Kalshi had moved a median ~40% of the model's fair move by 1-2s and 85% by 5s (ETH, 82 pairs), small samples.
  **Prints** (contiguous first 76 of a 15% hash sample of 15M markets, 3.6M prints; the download was stopped, so a
  time slice, not a failure-shaped set): squared error between print price and fair(t - k) is smallest at k = 0 and rises
  steadily (47.8 / 57.1 / 65.9 / 90.4 / 126 x1e-4 at 0 / 1 / 2 / 5 / 10s). Takers who paid below fair lost (-8% to -13%).
- Conclusion: Kalshi crypto is priced off spot within about a second by market makers; the leader/follower gap that
  works for Polymarket US esports doesn't exist here at taker speed from a laptop. Not worth building.

## Kalshi maker screen by category (research only; Dec 3 2026)

Is resting-order (maker) flow safe anywhere on Kalshi, outside esports? **NOT SUPPORTED; no category stands out.**
`research/kalshi_maker_screen.py fetch|run OUT` (rule in its docstring, hash d7c14d63, fixed before any tape was
fetched; data, `report.txt` and `cells.csv` in `/var/tmp/kalshi_maker`).
- Sample: the longshot study's frame (settled Aug - Nov 2026), per category events in random order until 150 events or
  300k prints: 1.50M maker fills (every print's resting side, capped 25 contracts) on 1,435 events, 0 failed downloads.
  `/markets/trades` costs 50 rate-limit tokens a call, `/historical/trades` 10. Trades carry `taker_side`
  (`taker_outcome_side`, `taker_book_side` too). Elections hit the print cap after 8 events (mega markets).
- By category, held to the result: weather -0.4%, commodities +3.1% (t 2.8), crypto +2.6%, economics 0%, entertainment
  -0.7%, financials -4.8%, mentions +0.6%, politics -0.5%, sci/tech -0.5%, sports -0.5%, elections +6.2% (8 events).
  1h / 24h markouts are within +/-2.5% everywhere: no category's flow is clearly benign or clearly toxic.
- By price: makers buying under 15c lose 46% (the longshot bias from the other side); 85-98c +4.9% (t 3.6), but train
  +1.0% / test +6.9% and **+1.7% (t 1.8) without the 8 election events**; median hold 19 days.
- Pick (train t): Sports 85-98c in the last 6h, train +6.7% (t 11.7) -> test +8.0% (t 11.2) on only 28 test events
  (< 30): fails the rule. Mostly late in-play soccer favourites (Eredivisie, Danish Superliga); 17 of 96 events had a
  losing fill, +$7.1k on $104k. Seen after the verdict; and every print is assumed to be our fill, while late in-play
  favourites have deep queues of other makers. 45 of 87 eligible cells were positive in test (chance).
- Pitfalls: event files with no trades save `block` / prices as object columns (cast after concat); `T.cat` is the
  pandas categorical accessor, use `T["cat"]`.

## Kalshi gas prices (research only; Dec 3 2026)

Does a public-data model (recent AAA changes + RBOB futures) beat Kalshi's daily US gas price ladder? **No.**
`research/kalshi_gas_fetch.py OUT` then `research/kalshi_gas.py OUT` (rule in its docstring, hash 1273296d, fixed before
any candle or futures price was fetched; data and `report.txt` in `/var/tmp/kalshi_gas`).
- Market: `KXAAAGASD`, "AAA national average regular gas on day D strictly greater than $X", strikes 0.5c apart
  (`greater`), opens 13:00 UTC on D-1, closes 04:59 UTC on D, settles ~12:06 UTC on D on AAA's number
  (`expiration_value`, 4 decimals); fee quadratic, multiplier 1. Daily since late March 2026 (a few 2023-24 events).
  Median ~166k contracts an event. `KXAAAGASM` (monthly) has maker fees; `KXAAAGASW` (weekly) is empty.
- Model: OLS of the daily change on the last two changes, the 7-day mean change and RBOB's 5 / 10-close change.
  It halves the error of "no change" (test residual SD 1.3c vs 2.0c), but **the market is far more accurate**: Brier
  model 0.10-0.12 vs market mid 0.03-0.05 (test), and the market's lead grows through the day (it sees intraday data,
  e.g. GasBuddy's live average, which has no free history).
- 36 variants (time x side x edge 5-40%): pick T1 NO edge >= 20% train +14.6% (t 0.6) -> **test -16.1% (t -1.1)**;
  1 of 36 positive in test; T2 / T3 lose 30-50% (t -2 to -4). NOT SUPPORTED.
- Calibration (mid): mild YES overpricing at 5-30c (mid 9% won 4.9%; 22% won 14%), the usual longshot pattern; not
  tested as a trade (the longshot study found half-spread + fee eats it).
- Pitfall hit here too: `astype("int64")` on a microsecond datetime is not nanoseconds; the first run matched no
  quotes. Use `(dt - pd.Timestamp(0)) / pd.Timedelta(seconds=1)`.

## Kalshi index markets (research only; Nov 30 2026)

Do Kalshi's S&P 500 / Nasdaq-100 markets lag the index, so a taker can buy below a model fair? **No.**
`research/kalshi_index_fetch.py OUT` then `research/kalshi_index.py OUT` (rules fixed in its docstring before running;
data in `/var/tmp/kalshi_index`, 378 MB, report in `report.txt` there).
- Series: `KXINXU` / `KXNASDAQ100U` (hourly above/below, settle 10:00-16:00 ET on the index value at that time,
  ~90 strikes an event, ~$560k / $330k of prints a day), `KXINX` / `KXNASDAQ100` (daily close ranges, 25-point
  brackets, ~$5k / $1k a day), `KXINX15M` (S&P up in 15 min vs the 1-min close at the window start, ~$230k a day).
  Fee `quadratic`, multiplier 1 (0.07). `linear_cent` prices. Settlement source S&P DJI (Pyth, Bloomberg, ... as
  backups); `expiration_value` is the index value. `KXINXI`, `KXNDQ15M`, `KXINXAB` and the old non-KX series are empty.
- Underlying: Yahoo chart API 1-minute bars of `^GSPC`, `^NDX`, `^VIX` (the indexes themselves; 1m only for the last 30
  days, unofficial endpoint, personal-use terms). Bar close at the settle minute matches `expiration_value` (median 0 bp).
  Pyth's history API now needs a key (Hermes historical 401); `^VXN` has no 1m bars.
- Kalshi rate limits are shared across everything on the machine: with another fetch running, ~20% of requests got 429.
- Test: Nov 2-30 (20 trading days, train 12 / test 8), 476k prints on 712 events. Lognormal fair from the last
  completed index bar, VIX-scaled vol with a train-fitted intraday profile. Picked hourly, edge >= 10%: train +12.5%
  (t 2.3) -> **test -0.7% (t -0.2)**, halves +3.4% / -6.2%. NOT SUPPORTED. 15m loses at every edge; daily ranges are
  too thin (15 test events).
- **No lag.** Kalshi prints fit the index best at delta +0s (interpolated between minute closes; hourly and 15m), daily
  at +15s; -15s already fits worse. Kalshi's price beats the model's Brier at prints (0.200 vs 0.212 on test) and ties
  it on every-ask minutes. Picked signals claimed +10.3c, and the next Kalshi print 10s+ later had moved +0.2c: the
  "edge" is model error, not Kalshi lagging. Not tested: a sub-second feed (1m bars can't show a lag under ~15s).
- No live latency sample: the study ran after US market hours.

## Kalshi bracket sums (bracket_logger.py; Dec 1 2026, research only, not deployed)

Can buying every leg of one mutually exclusive Kalshi event lock a profit? **No: nothing paid in 1.6 live hours or in
four months of weather candles.** `bracket_logger.py` (read-only, no keys, `brackets.db`; tests
`tests/test_bracket_logger.py`), `research/bracket_sums_hist.py` (candles already on disk).
- Kalshi marks events `mutually_exclusive` (collateral `MECNET`): 11,235 of 18,754 open events (Nov 30 2026), 3,098 with
  3+ active markets (42,461 markets). Most are election candidate lists and sports futures; 132 are exhaustive numeric
  ranges (weather highs / lows, crypto and index ranges, GDP, CPI, ...), 649 are 3-way games (team / team / Tie).
- Two trades: **NO on every leg with a bid** pays k - 1 for k legs whoever wins, whether or not the list is exhaustive,
  so it pays when the YES bids sum over $1 after fees. **YES on every leg** pays $1 only if the outcomes are exhaustive:
  checked from the strikes (one `less`, one `greater`, contiguous `between`s at the strikes' precision) or a 3-market
  `*GAME` event with a Tie. Candidate lists' YES sums under $1 (KXRPRESPRIMARY etc.) leave people out: not arbitrage.
  Fees use each series' `fee_multiplier` (`/series`; 0, 0.5 and 1 exist).
- Live (Nov 30 23:55 - Dec 1 01:30 UTC, laptop, 8 tokens/s; the full set wants ~150 tokens/s, so events are read by
  lateness relative to their interval and 1,890 of 3,098 got read; the slowest tier was mostly skipped): 18,586 event
  reads, **0 episodes, no read ever positive**. Best YES margin -1.97c (3-way soccer), ranges -2.4c (p50 -6.3c);
  best NO margin 0.00c (KXBTCY), then -0.01c / -0.03c; 14 events came within 1c. Market makers keep the sums pinned at
  about $1 plus fees.
- History (weather KXHIGH*, 2,420 events, hourly candle closes Aug-Nov 2026): YES positive at 0.08% of event-hours (52,
  max 3.0c), NO 0.07% (50, max 1.2c); about 0.4 a day across 20 cities, unknown size, and candle closes aren't
  simultaneous, so an upper bound. Index daily ranges (1-min candles only in active minutes) are uninformative.
- `/events?with_nested_markets=true` is 50 tokens a page (~94 pages for every open event); `--events-json` starts from a
  saved dump. A sibling fetch on the same IP caused 22 429s an hour at our 8 tokens/s.

## Kalshi favourite-longshot bias (research only; Dec 1 2026)

Is the longshot overpricing seen in Kalshi weather broad enough, across categories, to trade the other side (NO on cheap
YES, YES on 85-97c favourites) after the taker fee and spread? **NOT SUPPORTED** (the registered rule printed PASS, but
on cells with no losses at all, see below). `research/kalshi_longshot_fetch.py sample|candles OUT`, then
`research/kalshi_longshot.py check|run OUT [--corrected]` (rules in its docstring, hash 765153fc; data and
`report.txt` / `report_corrected.txt` in `/var/tmp/kalshi_longshot`).
- Sample: settled markets closing Aug 1 - Nov 30 2026, 12 categories x 300 random events (series in random order, <= 15
  events a series, <= 10 markets an event): 3,303 events, 21,927 markets, 0 failed downloads. World / Health / Social /
  Companies have almost nothing settling in the window. Decisions 24h / 6h / 1h (and 168h / 72h) before the anchor, at
  the last hourly candle's bid / ask, 1 contract, held; errors clustered by event; train to ~Nov 1, test after.
- API notes: `/historical/markets` and `/events` **ignore** min/max_close_ts (only live `/markets` honours them), so
  frames are drawn series-first. Rate limit is a 600-token bucket refilling ~200/s; `/events` and every candlestick
  endpoint cost 50, `/markets?event_ticker` and `/historical/markets?event_ticker` are unmetered. Hourly candles are
  **omitted when nothing changed** (next open = prior close): carry the last candle forward, never require one per
  hour. `/events?status=settled` drops events with any open market. `expected_expiration_time` is not rewritten on
  an early close (C1: 7% / 15% of YES / NO equal close), so it is the ex-ante anchor; `early_close_condition` has
  ~300 wordings, so don't classify deadline markets by text. Batch candlesticks 400 when the range is too long.
- **Registered run**: 5 of 164 cells "survive" (NO at YES ask <= 5c in Commodities, Economics, Politics,
  Entertainment; +1.2-1.6% test, t 6-12), but every one had **zero losing trades** (46-151 trades): the t-stat only
  measures cost variation. The 95% upper bound of the event loss rate (3.9-7.2%) is far above the 1.2-1.5% that
  wipes out the margin. Two defects found after running: R4 "favourites" were mostly dead books (92-97c ask, 0-3c
  bid), giving a spurious -38%; and text-classified deadlines missed variants.
- **Corrected (post-hoc: anchor = expected expiration for all; bid >= 1c and spread <= 10c)**, pooled: NO <= 5c +0.5% /
  -0.4% / +0.0% (24h / 6h / 1h, t < 1.4); NO 5-15c -0.7% / +0.2% / +1.8%; NO 15-30c -4.5% / -6.6% (t -2.0 / -2.3);
  YES 85-97c -3.6% / -2.2% / +4.7% (t -2.0 / -1.0 / 2.1, 50 trades). Same two zero-loss Commodities cells survive.
- Calibration (24h, mid): longshots are overpriced, but only by ~2c: 2-5c mid 3.1% vs 1.25% realised (t -4.3), 5-10c
  6.9% vs 4.6% (t -2.4); 10-95c is calibrated within noise; 95-98c wins 98.2% vs 96.6% (t 2.5). Buying NO at 1 - bid
  pays the half-spread plus fee, which is about the size of the bias. Weather's 13-60% losses at the YES ask were
  mostly the spread on cheap brackets, not a bigger bias.
- Best / worst (corrected, all times): Financials NO 5-15c +3.6% and Sci/Tech NO <= 5c +1.4% (few or no losses), Economics
  NO 15-30c +7.7% (t 1.9); Sports NO 15-30c -9.1% (t -2.3), Entertainment NO 15-30c -8.7%, Sports YES 85-97c -7.0%.
- Deadline slice ("by DATE" markets, 168h -> 1h before the deadline): no faster-than-justified YES decay. NO on cheap
  YES (<= 15c) is -2.5% to +0.2% from 168h to 6h (t < 1), -8.5% / -16.8% at 1h (21 / 16 trades); cheap YES at 1h hit
  more often than priced (2-5c: 9.5% of 21), small.
- Capacity: median 200-350 contracts traded on a market in the 6h after a decision (p75 1.3-3.5k); the sampled
  markets alone saw ~$10-30k a day per rule. Not the constraint.
- Conclusion: the bias is real but ~2c at the tails, smaller than half-spread + fee; selling longshots is
  picking up pennies with no observed losses and a loss-rate bound 3-5x break-even. Not worth trading.

## Kalshi vs Polymarket US, non-sports (research only; Dec 2026)

Are there cross-venue arbitrages or a lead/lag between Kalshi and Polymarket US outside sports? **No arbitrage worth
capital; the history test is NOT SUPPORTED (rule hash e5f5bd6d).** Kalshi is the informed venue: after a 4c+ gap the US
price does 96% of the closing. `research/kalshi_pmus_nonsports_fetch.py OUT inventory|closed|books|ksettled|history`,
then `research/kalshi_pmus_nonsports.py OUT link|snapshot|histlinks|history`; data and `report.txt` in
`/var/tmp/kalshi_pmus_nonsports`.
- US non-sports API: `/v1/events?categories=politics|culture|crypto|finance|macro|climate|geopolitics|technology|science`
  (`closed=true|false`, `limit` 100, `offset` paging; 9 categories, `/v1/categories` lists the tabs; `/v2/events` 404s).
  Dec 1: 997 open events / 9,096 markets (politics 443, culture 252, crypto 63, finance 57, macro 57, climate 48).
  Closed crypto / finance lists are 60k+ 5m/15m up-down events. Many US series copy Kalshi's (temp-*high = KXHIGH*,
  btc-above-day = KXBTCD, usgas-week = KXAAAGASW, usfed-fomc = KXFEDDECISION, uscpi = KXCPI, ...).
- **Gotchas:** a closed US market's `outcomes` labels are not in `outcomePrices` order: read the result from
  `marketSides[long=true].price` (agrees with `/v1/markets/{slug}/settlement`). `feeCoefficient` 0.11 on every market is the
  retail tier-1 rate; API takers pay 0.0695 (70% rebated to Dec 31). `/v1/price-history` returns 14 days of minutes in one
  call; Kalshi candlesticks cap at 5,000 a request. US politics quotes on a 0.001 tick.
- Linking (fuzzy title >= 75, guard words that must agree on both sides: city, tenor, high / low, nominee, round, dates,
  years; strikes as canonical intervals, names token_sort >= 90 with equal numbers; dated series by close time;
  contested Kalshi events dropped): **226 open US events / 2,613 markets** linked (crypto 720, culture 1,270, politics
  326, macro 186, climate 72). Weather brackets are often offset 1F between venues (different contracts, not linked).
- Snapshot (both books read back to back, median 2.8s apart): 1,117 two-sided pairs; median mid gap 0.5-1c. Pairs < $1
  after both taker fees on 157 markets, ~$21k at book depth but **~0.6% total margin**, $20.7k of it on 2028 presidential
  state markets (~25 months lock-up, ~0.3%/yr). Pairs settling within 6 months: ~$320 on $50k, mostly 0.2-2c longshot
  tick differences. Not worth capital.
- History (4,037 settled pairs Apr-Nov 2026: weather 2,117, macro 1,135, politics 711, culture 74; 0 failed downloads;
  results disagree on 6 markets / 4 weather events):
  - Who moves after a 4c+ gap: US +0.27 / +1.18 / +2.51c at 1 / 15 / 60 min, Kalshi +0.01 / +0.05 / +0.10c.
  - Brier: Kalshi better in every category (US - Kalshi +0.0036 +/- 0.0008).
  - Fixed trade rule (buy the cheaper venue, held): train +9.0% (t 2.5) -> **test -5.8% (t -0.95)**, halves -10.6 / -2.2%.
  - Post-hoc lead, not a pass: buying **US** when cheaper +20% (train +22%, test +17% +/- 9), but +80% of it at 20c+ gaps
    (stale US prices, one-price history, fills assumed; US ask size median 3-150 contracts). Buying Kalshi when cheaper
    loses (-8%). A read-only logger plan for it is in `report.txt` (not built).
- **Resolution differences (both-legs-lose risk):** weather (US = NWS CLI, Kalshi = The Weather Company; the 6
  disagreements), snow (Kalshi counts a trace, US needs 0.1 in), San Jose low (Kalshi hourly readings vs US CLI minimum),
  Musk net worth (Bloomberg vs Forbes), 2028 president (wins election vs inaugurated), state winners (statewide votes vs
  electoral votes, ME / NE), Chinese AI leaderboard read 2h apart. CPI, jobs, Fed, gas, diesel, Treasury, BRTI crypto,
  awards: same source and strike.

## Kalshi mention markets (research only; Dec 2026)

Are "will X say W" markets (speeches, press briefings, earnings calls, sports broadcasts, TV shows) mispriced against
the word's own base rate, enough for a taker after fee and spread? **NOT SUPPORTED.** `research/kalshi_mentions_fetch.py
markets|candles|depth OUT`, then `research/kalshi_mentions.py run OUT` (rule in its docstring, hash 624c2383, fixed
before any candle or outcome; data and `report.txt` in `/var/tmp/kalshi_mentions`).
- Series: category `Mentions` on `/series` (470) or `MENTION` in the ticker: 505, 442 with settled markets. All
  `quadratic`, `fee_multiplier` 1. Biggest: `KXTRUMPMENTION` (253M contracts settled), `KXWCMENTION` (World Cup, 146M),
  `KXTRUMPSAY`, `KXTRUMPMENTIONB`, `KXNBAMENTION`, `KXNFLMENTION`, `KXMAMDANIMENTION`, `KXSECPRESSMENTION`,
  `KXVANCEMENTION`, `KXFEDMENTION`; ~230 `KXEARNINGSMENTION*` (tag `Earnings`). 86,391 settled markets on 4,401
  events (Jan 2025 - Nov 2026), ~1.2B contracts; mention volume peaked Jan-Jul 2026.
- API: the word is `custom_strike.Word` (= `yes_sub_title`), phrased per event ("Ukraine" vs "Ukraine / Ukrainian",
  "China (5+ times)"). Markets **close early when the word is said** (`can_close_early`), so YES markets close mid-event;
  NO markets close at the end. No start time is published (`occurrence_datetime` is unreliable): the study anchors
  on the event's earliest close. Each event has an "event does not qualify" leg (dropped). `/historical/markets?
  series_ticker=` lists the old ones; per-market historical candles took ~3-4.5s an event at 3.3 req/s (2h for 1,504
  events, 0 failures, 0 429s).
- Test: events Jun 1 - Nov 30 2026 (27,895 markets, 1,535 events), train before Aug 20. Decisions 24h and 3h before the
  anchor at the hourly candle (carried forward), bid >= 1c, spread <= 10c. Fair = the same series + word's earlier
  hit rate shrunk to the series YES rate (k 2), n >= 3. 16 variants (time x YES/NO x edge 5-40%), 1 contract, held.
  - **0 of 16 variants positive in train.** Pick D24 NO edge >= 5%: train -1.3% (t -0.4) -> test +2.5% +/- 5.3 (t 0.47),
    halves -5.1% / +9.3%. Every YES variant loses 11-30% (t -2 to -7) in both periods.
  - **The market beats the base rate**: Brier mid 0.164 / 0.151 vs base rate 0.200 / 0.203 (D24 / D3). Traders already
    know the speaker, the event and the news; past hit rates are stale.
- Calibration (mid): YES is overpriced by ~1.5-4c from 5c to 65c (D3: 5-10c mid 7.6% vs 4.2% realised, 20-35c 27.4% vs
  23.5%, 50-65c 57.9% vs 53.9%); 65-95c is fair; 95-98c wins 98-99% (+1.5-2.5c, few losses). That bias is about the
  size of half-spread + fee: every NO at 1 - bid returns -2% to +0.3% pooled by group (earnings, sports, politicians).
- Word types (base rate, n >= 5): "rare" words (hit <= 20%) are the most overpriced (mid 17.8% vs 13.4%): their YES loses
  33%, NO +2.0% (t 2.0) / +2.7% (t 3.3). **Post-hoc, not a pass**: rare-word NO split by time is train +2.6-2.8% (t
  2.3-2.7), test +0.2% (t 0.1) at 24h and +2.8% (t 1.8) at 3h, with the loss-rate bound (18%) above break-even
  (15-17%). Catchphrases (hit >= 80%) are fair (mid 78-80% vs 78-81%); NO on them loses 10-17%.
- Capacity: median 5.3k contracts a market, 85k an event; traded in the 6h after the decision median 140 (24h) /
  4.3k (3h). One live book snapshot (2 open events, 53 markets): median 29 at the best ask, 224 within 2c.
- Conclusion: mention markets are priced better than base rates, with a mild YES (longshot-side) overpricing that
  half-spread + fee eats. The rare-word NO lead could be a forward paper test; it isn't worth more on these data.

## Leader / follower screen (research only; Dec 2 2026)

One test for "which venue leads" on every linkable pair of Kalshi, global Polymarket and Polymarket US, generalizing
`research/pmus_why_esports.py`. `research/leader_follower.py OUT` (rule in its docstring, hash 5a629b31, fixed before
the module ran on any data; reads only data on disk; report `report.txt` + `rows.csv` in `/var/tmp/leader_follower`).
- Data reused: `/var/tmp/pmus_sports` (US + global 1-minute histories, Kalshi candles for US sports), `pmus_niche`,
  `pmus_soccer`, `lag_esports` / `lag_tennis` (Kalshi prints; linked to the US slug via `pmus_hist/links.parquet` for
  esports and `copytrade_tennis.db` token0 for tennis: 2,118 / 3,146 markets on all three venues),
  `kalshi_pmus_nonsports` (3,128 settled pairs). Not covered (nothing on disk): Kalshi vs anything for soccer / niche,
  global vs anything for non-sports.
- Method: minute grid; signal = 4c+ gap between two venues (one per market per 5 min); moves measured from **T+1 to
  T+1+h** (one-minute skip, so print bounce and the up-to-120s-old global sample cancel; without it global "closes"
  ~100% of every gap in the first minute in every sport). Follower = venue with >= 50% of the 15-min close (pooled,
  delta-method SE clustered by match / event). Brier paired by match. CANDIDATE = 30+ matches, follower's 15-min move
  t >= 3, leader's Brier no worse (within 2 SE), and the follower is tradable by a US person (Kalshi or PM US; "global
  follows" is never a candidate).
- **Controls all hold (METHOD VALID):** esports global vs US is a candidate (US follows, 79% +/- 6%, +1.17c, Brier
  tie); every US-sports league and soccer global vs US are not (US sports pooled: global follows 77%, US more
  accurate by 0.006 Brier; soccer: no follower move). Non-sports Kalshi vs US is a candidate as expected (US follows
  98% +/- 1%, +1.18c, Kalshi more accurate), in climate, macro and politics separately.
- Other findings: global follows Kalshi in US sports (76%, Kalshi more accurate: global is the stale venue there too);
  Kalshi vs US in US sports has too few 4c+ gaps to say (508 matches, no follower move). Esports Kalshi vs global:
  Kalshi follows (117%, +1.88c) but by Brier global was slightly *less* accurate than Kalshi's print VWAP (+0.0005 +/-
  0.0002), so "leader less accurate" (the live lag test is the better evidence there). Niche: global follows in lower
  tennis tiers; table tennis US follows but global is far less accurate; darts / minor esports / hockey no clear move.
- **New candidates:**
  - **Tennis, Kalshi vs PM US: PM US follows Kalshi** (231% +/- 79% of the close, +0.62c +/- 0.16 in 15 min, Kalshi
    more accurate by 0.0008 +/- 0.0003; 2,688 matches). The one real new lead: a fixed-rule "buy PM US when cheaper
    than Kalshi" tennis backtest on the same data, or the arb logger's tennis rows (`arb.db`), is the next step.
    **Backtested Dec 2 2026: NOT SUPPORTED** (`research/kalshi_pmus_tennis.py OUT`, rule in its docstring, hash
    59222b92; report `/var/tmp/kalshi_pmus_tennis/report.txt`). Fair = VWAP of Kalshi prints in the 60s before the US
    minute's real time; signal / fills / fee exactly as the frozen esports rule (`pmus_backtest.trades`). 3,146 linked
    markets, Kalshi prints Sep 7 - Nov 8. 60s, edge 4%, fill I: -0.5% +/- 0.6 (t -0.8, 2,559 matches), halves +1.3% /
    -2.4%; fill W +1.2%; full fee -0.9%. Same code with global as the fair: -0.9%. Seen after the verdict, not a lead:
    edges >= 20% +36% (607 matches) and every 70s / 6% variant positive (up to +8%, t 4.6), but returns rise with the
    offset (look-ahead, as in the esports US backtest) and 4-20% edges all lose. A 0.6c follow is too small to pay
    the spread and fee.
  - Tennis, global vs PM US: US follows (61% +/- 12%, only +0.39c); the trade backtest already failed (+0.5%, t 0.8).
  - Esports, Kalshi vs PM US: Kalshi "follows" at 52% +/- 7%: both follow global; no usable leader between them.

## Crypto funding carry (research only; Dec 8 2026)

First study outside prediction markets. Can hedged spot / perpetual positions on BTC, ETH and SOL earn more than T-bills
after fees, slippage, basis moves, capital tied up and forced exits? **FAIL** by the rule fixed in
`research/funding_carry.py` (fingerprint 63478646, before any history was fetched). `research/funding_fetch.py OUT` then
`research/funding_carry.py run OUT`; data and `report.txt` in `/var/tmp/funding` (850 MB).
- Access from US IPs (laptop and server): Binance's API 451s and Bybit's 403s, but `data.binance.vision` (funding archive,
  1-minute spot / perp klines) works; Hyperliquid, Kraken Futures (~1 year), OKX (~3 months) and FRED work. Coinbase's US
  perpetual-style futures (`BIP` / `ETP` / `SLP-20DEC30-CDE`, hourly funding, 0.01 BTC / 0.1 ETH / 5 SOL a contract) show
  only the current rate (product list) and candles from Jul 18 2025: no public funding history, so the US question needs a
  forward log. Binance spot klines switched to microsecond times on 2025-01-01; a month not yet published as a monthly
  file is read from its daily files. Coinbase's fee pages refuse automated reads; third parties report a US entry tier of
  0.50% / 0.90% (maker / taker) after Sep 16 2026 (unverified).
- Test (S1 costs: spot 0.10%, perp 0.05%, 2 / 5 bp slippage; capital = spot + 3x margin; daily resets, 1m liquidation
  check): H 0 / 10 / 20 / 30% trailing-24h funding to enter. Picked H 20% (train 2020-23 +6.2%/yr over T-bills, t 5.6)
  -> test 2024 - Nov 2026 +0.9%/yr +/- 0.4 (t 2.45, CI +0.2 to +1.7): all of it in 2024; funding never reached 20% from
  about mid-2025, so the second half is 0. Always-in: train +3.5% -> test -0.7%/yr. By year (picked): 2020 +7.8%,
  2021 +16.4%, 2023 +0.2%, 2024 +2.7%, 2022 / 2025 / 2026 never in.
- Stress replays (60-min perp outage at each window's biggest 1m move, exit at the worst prices): BTC -3.5% to -9.8% of
  capital, ETH up to -42% and SOL up to -32% (2021-05-19, measured from a crash-wick minute that recovered 40-65% within the
  hour, which exaggerates). One outage on a crash day costs years of carry.
- US retail costs (S2, unverified fees) lose in every variant (-1% to -22%/yr on test).
- Cross-venue (Binance vs Hyperliquid perps, descriptive): the trailing-24h spread crosses the 10% / 5% thresholds ~45 times
  a year; funding earned ~34% of capital over 3.5 years vs ~64% in round-trip costs: -14% (BTC) to -44%/yr (SOL).
- Reading: the funding premium was real in 2020-21 and has mostly gone (crowded by funds and products like Ethena). What's
  left is under 1%/yr over T-bills, smaller than the cost of one bad outage. Not worth building.

## Insider buying (research only; Dec 10 2026)

Do opportunistic insider purchases (Cohen, Malloy and Pomorski 2012: insiders who traded in each of the 3 prior years
but not in the same calendar month each year) beat routine ones over the next month? **Inconclusive, and descriptive
only** (survivors only, so it can't pass or fail). `research/insider_fetch.py OUT [--only sec|shares|french|tbill|prices]`
then `research/insider_buying.py run OUT` (rule in its docstring, hash 0c648719, fixed before any price was fetched;
data, `report.txt` and `positions.parquet` in `/var/tmp/insider`). Design E1 of `reports/Small quant trading opportunities.md`.
- Data (all free): SEC Insider Transactions Data Sets (79 quarters 2006q3 - 2026q1, 4.25M filings; SEC refuses a
  User-Agent without a name and email: `insider_fetch.Sec` reads it from `SEC_CONTACT`, set by the user, never in code),
  XBRL frames `dei:EntityCommonStockSharesOutstanding` (306k values) for market cap, Kenneth French NYSE ME breakpoints,
  Yahoo chart v8 daily prices (split-adjusted; un-adjusted with its split events). **Yahoo has no delisted companies:
  2,944 of 6,049 candidate tickers (49%) were missing**, so every stock is a survivor. SEC published only through
  2026q1, so events end in March 2026. Filing tickers are messy (`(CALX)`, `ABC, ABCD`): `norm_ticker` cleans them and the
  identity check (filing price vs Yahoo's un-adjusted close within 15% on 60%+ of filings) decides; it dropped 1,005 of
  3,197 issuer-ticker pairs, many with a median ratio of 1.00 (noisy filing prices), which only shrinks the sample.
- Test (Form 4 P by classified insiders, entry at the open after the filing date, 21 sessions, $5+, NYSE p20+ market cap,
  20 / 50 bp a side for big / small, monthly sums of (portfolio - SPY); train 2010-17, test 2018 - Mar 2026):
  - **Spread opportunistic - routine, test: +0.62% a month +/- 0.41 (t 1.49, 100 months)**, halves +0.55% / +0.68%,
    2x cost +0.58%; train +0.18% (t 0.5). Fixed reading "inconclusive" (t between 1 and 2).
  - Opportunistic vs SPY is negative even with survivors' upward bias: -0.40% / -0.46% a month (train / test), -1.26% at
    2x cost (t -3.1). Routine -0.47% / -1.09%. So as a long-only trade it loses after costs; only the spread is positive.
  - Descriptive: the spread is in small caps (20th-50th pct, +1.37%, t 1.85); NYSE median and up +0.04%. 920 / 1,626
    opportunistic positions (train / test) on 365 / 609 issuers.
- Reading: no sign of a tradable long-only edge for a small account. Survivorship-free prices (paid) could only tell
  whether the small-cap spread is real; a long-short version needs borrow on small caps.
- `classify()` must stay vectorised (owner x year presence counted with groupby); the first loop version ran 10+ min.
  The run itself takes ~5 min of CPU (it ran 2h40m wall because the laptop slept).

## Rebalancing front-run (research only; Dec 28 2026)

Harvey, Mazzoleni and Melone (NBER w33554): trade S&P 500 against 10-year Treasuries ahead of 60/40 rebalancing. **FAIL** after the paper's sample.
`research/rebalance/`: `data.py OUT END` (Yahoo SPY / IEF, FRED), `build.py`, `strategy.py` (pure), `study.py OUT paper|test` (rule in its docstring, hash e58debb1,
fixed before any price after 2023-03-17 was downloaded). Reports in `archive/rebalance/`.
- **The paper reproduces:** 1997 - Mar 2023 +10.2% a year, Sharpe 1.12 before costs (paper 10.20%, 1.11), 1.01 at 1 bp a leg each way.
- **Mar 20 2023 - Dec 24 2026 (947 days):** +0.8% a year +/- 2.6 (t 0.3), halves +3.7 / -2.2%, 3 bp -0.8%, 5 bp -2.4%; 2026 -3.7%. The fail is by a hair on the fixed bar (upper bound 4.98% vs 5%; with a
  yield-based bond price it would read inconclusive), but it is nowhere near a pass and lower than every 947-day stretch before.
- Even in the paper's sample it only works at the close (next open Sharpe 0.47), and it earns most in crises (2008 +54%, 2020 +35%).
- Details the paper leaves unclear, settled by its printed statistics: after a reset the weight drifts with the next day's return (not flat at 60%); "last week" and "first business day" name the day the
  return is earned. The other timing gives 8.2%, Sharpe 0.91.

## Volatility premium timing (research only; Dec 28 2026)

"The Volatility Edge" (Zarattini, Mele, Aziz 2025), version 4: short volatility when VIX is above 10-day realized volatility and below VIX3M, sized by VIX. **FAIL** after the paper's sample.
`research/volpremium/`: `fetch.py OUT END` (Yahoo, Cboe SHORTVOL / LONGVOL / VIX3M), `vol.py` (pure), `study.py OUT paper|test` (hash 39306455, fixed before any price after 2025-05-30 was used).
Reports in `archive/volpremium/`.
- **The paper reproduces:** Jan 2008 - May 2025 15.7% a year, Sharpe 0.98, worst drop -31.5% (paper 16.3%, 1.00, -31.0%). Sharpe 0.87 without 2008, 0.73 from 2012; the best 5 days made +68%.
- **Jun 2025 - Dec 24 2026 (395 days, real SVXY x2 / VXX, 5 bp):** +1.6% a year +/- 8.0 (t 0.2), alpha -6.8% (t -0.9), beta 0.50; SPY made +16.8%. Simply always being short made more (+9.9%).
- It is a short test: ~10% of earlier stretches this long did no better. It fails the fixed rule, but doesn't prove the edge is dead.
- Trap: SHORTVOL lost 30% on Feb 5 2018 while SVXY lost 32% and then 83% the next day. Check short-volatility ideas on the real product (this strategy was in cash by then).

## Closed-end fund discounts (research only; Dec 28 2026)

Buy closed-end funds whose discount to net asset value (NAV) is unusually wide, monthly, long only. **PASS by its rule, recorded as a LEAD, and not worth trading as it stands: it beats the funds, not index funds.**
`research/cef/`: `universe.py`, `fetch.py OUT END` (Yahoo price and NAV, symbol X<ticker>X), `panel.py`, `book.py`, `study.py OUT study|test` (hash 0341989d, fixed before any price after 2011
was used), `census.py` (SEC Form N-CEN, needs SEC_CONTACT), `extras.py` (checks after the verdict). Reports in `archive/cef/`.
- **Test Jan 2012 - Dec 24 2026 (180 months, ~37 funds, 0.35% per dollar traded):** A, against the same funds' NAVs, +4.06% a year +/- 0.98 (t 2.6 against the 1.5% bar); B, against holding every fund,
  +2.80% +/- 1.08 (t 2.6). Halves A +3.6 / +4.5%, B +1.4 / +4.2%. Study years 2000-2011: +7.6% / +4.6%.
- **Against index funds nothing is left:** alpha +0.5% a year (t 0.3) to SPY + LQD + HYG + MUB + EEM, -1.0% (t -0.5) to SPY alone. Book +10.7% a year, worst drop -26%; SPY +14.6%, -24%. The discount gain
  roughly pays for the funds' fees and weaker holdings.
- Fades fast: 1 day late +3.5 / +2.3%, 5 days +2.2 / +1.3%. Break-even cost 0.85-0.90% a dollar; real spreads weren't measured.
- **Missing funds** (Yahoo drops closed ones): 125 listed funds vanished 2018-2025, last seen at -6.7% on average, mostly mergers and liquidations. With every fund the wide-discount gain is about a quarter smaller.
- Traps: Yahoo restates old prices for later splits but only some NAVs (`panel.rescale`), and DHY / IGR prices jump 10x / 3x on Jan 2 2026 (never held).
