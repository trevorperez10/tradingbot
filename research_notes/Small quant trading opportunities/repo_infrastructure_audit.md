# Audit of the existing tradingbot repo: infrastructure, research process, verdicts, and fit with new asset classes

Scope: read-only audit of the repo root as of Dec 7-8 2026 (branch feat/research-workspace). Sources are
repo files, cited as `file:line`; links point to the local file. CLAUDE.md (1,863 lines) is the project's own memory and
the richest source. Nothing was run except read-only listing/grep and a TOML parse of experiments.toml. ~16.7k lines of
top-level Python (39 test files), plus ~70 scripts in research/.

## 1. What components exist, and are they market-agnostic or prediction-market-specific?

### Takeaway
The repo is a mature *research and execution harness for $1-payout binary contracts* on Kalshi and Polymarket US. The
statistical and process layer (experiment registry, clustered-SE stats, frozen-rule/look schedule, paper -> shadow -> live
staging with hard stops, read-only dashboard, systemd ops) is largely market-agnostic. The pricing/sizing math, the
fill simulators, the order executor, and the data models are hard-wired to binary contracts priced in [0.01, 0.99] with
Kalshi/Polymarket fee formulas and per-match clustering, and would need rewriting, not adapting, for equities, options,
futures or FX. The one non-prediction-market study (crypto funding carry) was written as a standalone research script
that reuses none of the trading modules.

### Cited Findings
**Core pricing / sizing (binary-specific)**
- `engine.py` is pure math (no I/O, clocks, randomness): odds conversion, multiplicative devig, Kalshi fee, edge, Kelly,
  book-walking sizing. Its docstring fixes the convention "prices are dollars per contract on a $0.01 grid, 0.01..0.99. A
  YES contract pays $1.00" — [engine.py:1-12](engine.py)
- Fee is hard-coded Kalshi `0.07 * C * P * (1-P)` rounded up to $0.0001 (`KALSHI_TAKER_FEE_RATE`, `FEE_TICK`), checked
  against 1,155 real fills — [engine.py:20-27, 79-94](engine.py)
- `kelly_fraction` is the binary-only form f* = (q - c)/(1 - c), "we never size a short from here"; `limit_price_for_edge`
  loops over cents 99..1 — [engine.py:105-134](engine.py)
- `size_order` walks asks cheapest-first, caps at quarter Kelly at each level's cost and at min(max_stake, bankroll) incl.
  rounded fees; `SizingResult.reason` names the binding limit — [CLAUDE.md:1503-1511](CLAUDE.md)

**Simulation / backtest engines**
- `paper_trader.py` `PaperTrader`: scan, size, simulated latency (per-signal draw), re-read book, re-size as limit order,
  log; pluggable `OddsClient`/`KalshiClient` Protocols plus hooks `recheck`, `on_quote`, `on_execute` — [paper_trader.py:130-160](paper_trader.py); execution model described at [CLAUDE.md:123-125](CLAUDE.md)
- `PaperTrade` model fields are betting-specific: `sharp_odds` (>1.0 decimal odds), `fair_prob` in (0,1), `outcome_index`,
  `sport`, `contracts:int` — [database.py:319-347](database.py)
- `lag_replay.py`: offline variant grid over logged quotes; fills at the first logged quote >= latency later if no worse,
  capped by logged ask size; `consume=True` stops re-using the same visible contracts; split by match start, pick by train
  t-stat, report test — [CLAUDE.md:1320-1345](CLAUDE.md), functions at [lag_replay.py:46-494](lag_replay.py)
- `mm_sim.py`: event-driven maker simulator with queue position: joins behind shown size (`queue_at`), fills only from
  trades at our price after the queue is consumed, or fully on a trade through the price; re-quote latency LAT; post-only
  check against the ask seen LAT earlier — [mm_sim.py:148-206](mm_sim.py). It is generic
  limit-order-book logic but its `Match`/`Team` structure assumes two complementary outcomes, one side per market, held to
  a $1/$0 settlement.
- `mmk_sim.py` reuses `mm_sim.simulate` unchanged with Kalshi mid as fair; adds `simulate_two_sided` (both teams bid =
  round trip paying exactly $1) with inventory caps — [CLAUDE.md:1167-1176](CLAUDE.md); [mmk_sim.py:111-185](mmk_sim.py)
- `shadow.py` `simulate_ioc` fills an IOC bid against asks cheapest-first up to a limit, Kalshi fee per level;
  `order_payload` builds the Kalshi Create Order V2 body — [shadow.py:51-81](shadow.py)

**Statistics (mostly agnostic)**
- `pmus_paper.stats`: pooled ROI = sum(pnl)/sum(cost), SE clustered by match (`groupby("cid")`), t = r/se; `halves` splits
  by median match start; `verdict` applies fixed looks (PASS t>=threshold and both halves positive; FAIL if 95% upper bound
  < 0 or last look fails) — [pmus_paper.py:118-159](pmus_paper.py)
- `webapi/data.py` `clustered_roi` (same ratio estimator with n/(n-1) correction) — [webapi/data.py:192-201](webapi/data.py)
- `metrics.py` `summarize`, `per_run`, `distribution`, `max_drawdown` (pure pandas) — [metrics.py:19-104](metrics.py)
- `experiments.py` registry: rule fingerprints (hash of docstring or marked region), statuses (pass / fail /
  not_supported / collecting / lead / pass_not_replicated / retracted / void / stopped / descriptive), evidence levels,
  variants count, Bonferroni view — [experiments.py:1-60, 163-200](experiments.py)

**Execution (venue-specific)**
- `executor.py` is "the only module in the repo that may place orders": `DemoTrader` (Kalshi demo hosts only), `LiveTrader`
  (production only, `real_money=True`), `PmusTrader` (Polymarket US, Ed25519 signing), host allow-lists `DEMO_HOSTS`,
  `PROD_HOSTS`, `PMUS_HOSTS` — [executor.py:1-85](executor.py)
- Safety layer: stop file, per-UTC-day order cap, consecutive-error breaker, never retry a POST, market pause on definite
  rejections, `reconcile` vs exchange fills — [executor.py:24-34](executor.py)
- `LiveLimits` hard caps (Kalshi stage): $5.25/order, $20/match, $100 open, $20 daily loss, total-loss floor, max price
  0.97, 200 orders/day, 3 errors — [executor.py:423-436](executor.py); `_blocked` only allows
  "an IOC buy" (side bid, no reduce_only), price 0.01..0.97, integer counts — [executor.py:455-485](executor.py)
- `pmus_trader.py` `PmusLimits`: sizing "first" (1% of equity on the first gap of a match), $5 order/match caps, $100 open,
  $20 daily, $150 total stop since `stage_start`, quotes older than 3s never sent, `rebate_until` Jan 1 2027 —
  [pmus_trader.py:59-97](pmus_trader.py)
- Tests enforce the boundary: `test_only_executor_can_place_orders_and_only_on_demo`, `test_nothing_can_send_an_order`,
  `test_the_logger_cannot_trade`, `test_neither_module_can_trade` — [CLAUDE.md:1520-1525, 780, 885](CLAUDE.md)

**Data capture (loggers)**
- `pmus_logger.py`: 1.5s polls of Polymarket US event list + global CLOB `/books`, one row per linked live match, results,
  scoring every 10 min, ~40 MB/day — [CLAUDE.md:883-896](CLAUDE.md)
- `mm_logger.py`: sub-second WebSocket log of global Polymarket best prices and Polymarket US top-5 books + trades with
  taker side (median receive delay ~43-47 ms) into SQLite (`mm_g`, `mm_us`, `mm_us_trades`, `mm_conn`) — [CLAUDE.md:1112-1131](CLAUDE.md)
- `mmk_logger.py`: Kalshi batched REST books (~1s in-play) + Polymarket US sockets split at 200 markets/socket; token-bucket
  rate-limit handling; ~2.3 GB/day — [CLAUDE.md:1150-1160, 695](CLAUDE.md)
- `arb_logger.py`: two-venue arbitrage depth log with per-IP token budgets, stale/paused-market flags (`k_stale`); retired
  Dec 6 — [CLAUDE.md:596-631, 690](CLAUDE.md)
- `matcher.py` entity resolution (rapidfuzz, alias table, orientation and roster safety rules) linking events across venues
  — [CLAUDE.md:127-137](CLAUDE.md)

**Accounting**
- `tax_ledger.py` (Kalshi) archives fills/settlements (venue moves old records to `/historical`), writes per-position ledger,
  monthly summary, open positions, checks — [CLAUDE.md:866-873](CLAUDE.md); `positions(fills, settlements, bot_orders)` at [tax_ledger.py:69](tax_ledger.py)
- `pmus_tax_ledger.py` (read-only `PmusReader` can only GET): activities archive, per-resolved-market ledger, rebates and
  bonuses as separate cash income — [CLAUDE.md:1229-1237](CLAUDE.md)
- `kalshi_attribution.py`: deterministic bot vs manual attribution by exact exchange `order_id` match, sha256-pinned
  inputs; 1,873 bot / 104 manual fills — [CLAUDE.md:268-281](CLAUDE.md)

**Dashboards and ops**
- `webapi/` FastAPI, GET-only, DBs opened `mode=ro` + `PRAGMA query_only`, 15s cache; `web/` React+TS+Vite+Tailwind+ECharts
  built on the laptop; research pages render the registry and the paper account (`webapi/research.py`) — [CLAUDE.md:214-266](CLAUDE.md)
- `health()` returns per-component ok/stale/down/idle/unknown; "healthy" only if every required one is ok — [CLAUDE.md:241-244](CLAUDE.md)
- `dashboard.py` (Streamlit, 2,366 lines) with chunked loads and SQLite triggers for summary tables after OOM incidents —
  [CLAUDE.md:732-744](CLAUDE.md)
- deploy/: rsync-based `deploy.sh`, systemd units with `MemoryMax` (pmus-logger 400M, mm-logger 300M, mmk-logger 700M,
  sims 500M, web 400M, Streamlit 900M), timers (hourly sims, 06:30/06:40 UTC tax), enable/disable scripts that require
  typing "REAL MONEY", stop files, SSH-tunnel-only dashboards — [deploy/*.service](deploy); [CLAUDE.md:700-731, 1215-1220](CLAUDE.md)
- requirements: requests, websockets, pandas, pydantic, numpy, streamlit, rapidfuzz, cryptography, fastapi, uvicorn (no
  scipy, no broker SDKs, no options/greeks library) — [requirements.txt](requirements.txt)

**Research scripts**
- ~70 one-off studies in research/, each with a rule in its docstring; fetchers are resumable, write parquet into
  `/var/tmp/<study>`, and print a fetch report — e.g. [research/funding_fetch.py:1-14](research/funding_fetch.py)
- `research/funding_carry.py` (crypto spot-perp carry, Binance evidence venue + Hyperliquid/Kraken) implements its own
  position, funding, margin-reset, 1-minute liquidation check, outage stress replay, weekly-clustered t-stats; it imports
  nothing from engine/paper_trader — [research/funding_carry.py:1-60](research/funding_carry.py)

### Inferences
- Agnostic / reusable as-is: experiments.py + experiments.toml (registry, fingerprints, Bonferroni view), the ratio-estimator
  stats with clustered SE (`pmus_paper.stats`, `webapi/data.clustered_roi`), `metrics.py`, the look/verdict pattern, the
  executor's safety *pattern* (host allow-lists, stop file, daily caps, breaker, no-POST-retry, reconcile), webapi read-only
  pattern and health model, systemd/deploy scripts, SQLite-WAL logging conventions, tax-archive pattern (archive raw venue
  records first, derive ledgers deterministically).
- Needs adapters: `mm_sim.simulate` queue logic (generalize from two complementary teams + $1 settlement to a single
  instrument with mark-to-market P&L); `shadow.simulate_ioc` (fee function and lot size as parameters); `lag_replay`
  (fill model is generic, `Variant`/scoring assume settled binaries); loggers (WebSocket/REST capture loop is generic,
  schemas are venue-specific).
- Not appropriate: `engine.py` Kelly/edge/limit-price math (binary payoff, cents grid, long-only), `PaperTrade` model,
  `matcher.py` (team-name resolution), Kalshi/PMUS fee formulas, per-match clustering (needs a different cluster unit:
  day/week/instrument), settle-to-$1 logic in `settle_live_trades`/`settle_shadow`.
- Specific gaps for each new asset class (none of this exists anywhere in the repo, per a grep of modules and requirements):
  equities/ETFs (corporate actions, dividends, splits, borrow/short locate, Reg T margin, PDT, market hours/halts,
  survivorship-free universes), options (chains, greeks, IV surfaces, expiries, assignment/exercise), futures (rolls,
  multipliers, exchange margin, settlement calendars), FX (pip conventions, swap/rollover). Crypto is closest: funding_carry
  already handles 24/7 data, fractional sizes, venue taker fees, funding settlements, margin and liquidation, but only in a
  research script, not in a live/paper path.

### Gaps
- I did not read dashboard.py, lagtrader.py, arb_logger.py or the web/ TypeScript in full; claims about them rest on CLAUDE.md.
- Test pass status not verified (instructed not to run tests); CLAUDE.md states the full suite passes on Python 3.14 on the server.

## 2. Research process and statistical standards

### Takeaway
The project runs an unusually strict pre-registration discipline for a solo operation: rules frozen in docstrings before
data, hashed and checked by tests, time-ordered train/test splits, pooled returns with match-clustered SEs, "both halves
positive" replication checks, fixed look schedules, an explicit multiple-testing ledger, never pooling evidence levels, and
a paper -> shadow -> demo -> tiny-live rollout with automatic loss stops that only the user can raise.

### Cited Findings
- Registry rule: "add an entry for every new study, with its rule fingerprint once the rule is fixed ... `tests/test_experiments.py`
  fails when a frozen rule's text changes ... Never pool evidence levels (backtest, simulated fill, price log, paper, shadow,
  real) in one result." — [CLAUDE.md:1514-1518](CLAUDE.md)
- Evidence levels weakest to strongest: historical_backtest, descriptive, simulated_fill, price_log, paper, shadow, real —
  [experiments.py:20-21, 38](experiments.py)
- Registry contents (parsed Dec 7-8): 69 experiments; status: 28 not_supported, 10 fail, 10 descriptive, 6 collecting, 5 lead,
  5 stopped, 2 pass, 1 pass_not_replicated, 1 void, 1 retracted; evidence: 38 historical_backtest, 10 simulated_fill, 6
  descriptive, 6 paper, 5 price_log, 2 shadow, 2 real; 487 variants recorded on experiments with a count — [experiments.toml](experiments.toml)
- Multiple-testing view prints "~5% of variants significant by chance" and the Bonferroni |t| needed over all recorded
  variants — [experiments.py:182-200](experiments.py)
- Example frozen rule (pmus_score): "Rules FIXED Nov 25 2026, before the logger wrote its first row ... Pooled over buys,
  standard errors clustered by match. Never one vote per match ... A PASS only earns a paper test on match results" —
  [pmus_score.py:1-26](pmus_score.py)
- Weighting lesson: "Never average returns with one vote per match, or scale a match's total down to a cap" (on no-edge
  simulated matches that average reports +2.7%); "Use pooled sums with match-clustered errors, and cap in time order" —
  [CLAUDE.md:1417-1421](CLAUDE.md)
- Data-integrity lesson: "never analyse a partial download whose failures can correlate with the outcome" (a tennis +8.1%
  favourites result was a sampling artifact and was retracted) — [CLAUDE.md:486-492](CLAUDE.md)
- Look-ahead lesson: Polymarket US price-history timestamps label the minute's start; the pre-set run was invalid, and returns
  that rise with the offset were treated as a look-ahead warning — [CLAUDE.md:1471-1480](CLAUDE.md)
- Typical pass bar: train/test by time; PASS needs t >= 2.5-3 (by match), positive in both halves, sometimes $/day minimum;
  FAIL if the 95% upper bound < 0 — e.g. mm_sim rule [CLAUDE.md:1132-1137](CLAUDE.md), funding carry rule [research/funding_carry.py:40-52](research/funding_carry.py)
- Funding carry used weekly clusters ("funding is persistent day to day") and stress replays of venue outages as pass
  conditions — [research/funding_carry.py:36-46](research/funding_carry.py)
- Staging: "paper -> shadow -> demo -> tiny live"; Kalshi live decision rules fixed Nov 16 2026 before any real fill: auto-stop
  at loss limit, stop if real ROI trails paper by ~2 SE after ~150 matches, scale only at t >= 3 by match and by the user's
  explicit decision — [CLAUDE.md:804-806, 876-881](CLAUDE.md)
- Polymarket US live rules fixed Nov 28 before any real order: $150 total stop, $20/day, rebate-expiry stop Jan 1 2027,
  "STOP RULE MET" if real trails shadow by 2+ SE at 50+ matches, real fill rate under half of shadow's "is a finding, not a
  reason to loosen limits", no limit increase without t >= 3 — [CLAUDE.md:1249-1261](CLAUDE.md)
- Mock-world guidance: judge changes across 50 seeds; mock results are an upper bound; also check under quote noise —
  [CLAUDE.md:1528-1530](CLAUDE.md)

### Inferences
- This process layer is the most transferable asset: it is independent of instrument type and directly fits any new asset
  class study (only the cluster unit changes: match -> day/week/instrument/episode).
- 487+ recorded variants imply a Bonferroni |t| hurdle around 3.9-4 across the program; most "leads" sit at t 1-3.

### Gaps
- I did not compute the exact Bonferroni t the script prints (did not run it); the ~3.9-4 figure is my estimate for 487 variants at two-sided 5%.

## 3. What edges worked or failed, and the general lessons

### Takeaway
Out of 69 registered experiments, only two passed their fixed rule (the Polymarket US price-persistence rule on price
evidence, and the pre-match US-vs-global backtest), and neither has yet shown a significant profit at the paper or real level.
Everything that pitted a laptop/small server against a market priced by professional makers (Kalshi crypto, index, weather,
gas, mentions, longshots, maker screens, crypto funding carry) failed. The only live real-money edge is a thin retail venue
(Polymarket US) lagging an informed venue (global Polymarket) in esports, and its capacity is a few contracts per gap.

### Cited Findings
**Kalshi esports lag bot (stopped)**
- 90-day backtest: in-play Kalshi prints 0-4% below Polymarket paid +2.4% / +6.8% at 2s (t 2.5 / 3.9) — [CLAUDE.md:395-397](CLAUDE.md)
- Forward: "The claimed ~2% edge at fill is not an expected return"; real +0.7% (288 matches, t 0.3), paper +0.7% (637, t 0.5)
  — [CLAUDE.md:1399-1406](CLAUDE.md)
- Real money stopped for good Dec 3 2026 by the $0 total-loss floor, settled P&L -$1.58 since Nov 16 — [CLAUDE.md:858-860](CLAUDE.md); attribution: 838 bot positions closed P&L -$1.56 — [CLAUDE.md:278-279](CLAUDE.md)
- Frozen forward test A/B both FAIL (Dec 4) — [CLAUDE.md:1389-1395](CLAUDE.md); bot, shadow and arb logger retired Dec 6 for disk — [CLAUDE.md:690-696](CLAUDE.md)

**Polymarket US vs global, esports (the live strategy)**
- Price rule look 1 PASS: value left 60s after a fill +6.94% ± 1.04% (t 6.71), 1,807 buys, 177 matches — [CLAUDE.md:902-904](CLAUDE.md)
- Paper hold-to-result: +$154, +1.45% ± 2.89% (t 0.5) at the Dec 7 audit (412 settled matches); with full fee -0.75% —
  [CLAUDE.md:254-262](CLAUDE.md); registry on Dec 6: +$174 on 385 matches (+1.7% ± 3.0), collecting — [experiments.toml:336](experiments.toml)
- Real money stage 2: +$30.05 on $561 cost (+5.4% ± 6.3), 326 matches, fill rate 79% (Dec 6); stage 1 -$54.12 per registry —
  [experiments.toml:573](experiments.toml); CLAUDE.md gives stage 1 as -$50.91 in one place and -$54.12 in another —
  [CLAUDE.md:1289](CLAUDE.md) vs [CLAUDE.md:231](CLAUDE.md) (unresolved discrepancy)
- Capacity: ~10 contracts at the best ask (quartiles 3 / 38), "capacity is tiny even if it passes" — [CLAUDE.md:901](CLAUDE.md)
- Speed: gaps last a median 0.20s with ~1 contract on offer; a 0.25s trader vs 1.5s poll adds ~+$5 ± 5/day; "the constraint
  is size on offer, not speed" — [CLAUDE.md:1048-1055](CLAUDE.md)
- Why esports: US catches up only where global is the informed venue; in US sports/soccer US is more accurate and global is
  stale — [CLAUDE.md:971-984](CLAUDE.md); leader/follower screen confirms (METHOD VALID) — [CLAUDE.md:1814-1820](CLAUDE.md)

**Failures against professionally made markets**
- Kalshi crypto (BTC/ETH 15m and hourly): 15M pick test -14.4% (t -3.25); "priced off spot within about a second by market
  makers" — [CLAUDE.md:1580-1594](CLAUDE.md)
- Kalshi index (S&P/NDX): train +12.5% -> test -0.7%; "No lag" at minute resolution — [CLAUDE.md:1650-1658](CLAUDE.md)
- Kalshi weather: 0 of 24 variants positive in test; market Brier 0.080-0.096 vs model 0.128-0.138 — [CLAUDE.md:1545-1555](CLAUDE.md)
- Kalshi gas: test -16.1%, "the market is far more accurate" — [CLAUDE.md:1626-1630](CLAUDE.md)
- Longshot bias: real but ~2c, "smaller than half-spread + fee" — [CLAUDE.md:1721-1723](CLAUDE.md); mentions: market beats base rates — [CLAUDE.md:1795-1797](CLAUDE.md)
- Maker variants: Polymarket US maker fills adversely selected at every offset — [CLAUDE.md:1073-1086](CLAUDE.md); Kalshi 90-day maker in-play loses 1-6% history, 8-13% live — [experiments.toml kalshi_maker_90d](experiments.toml); Kalshi liquidity rewards roughly cancel pick-off losses — [CLAUDE.md:1453-1462](CLAUDE.md)
- Copy trading: picked wallets beat the field but net -0.6% to -1.1% after costs; edge shrinking — [CLAUDE.md:351-360](CLAUDE.md)
- Cross-venue arbitrage: Kalshi + PM US realistic ~$10-40/day, legging risk, void-rule differences; non-sports ~0.6% margin
  — [CLAUDE.md:575-595, 1727-1745](CLAUDE.md)

**First non-prediction-market study: crypto funding carry (FAIL, Dec 8 2026)**
- Picked H 20% (train 2020-23 +6.2%/yr over T-bills, t 5.6) -> test 2024-Nov 2026 +0.9%/yr ± 0.4 (t 2.45), all in 2024,
  never in since mid-2025; always-in test -0.7%/yr; stress replays (60-min perp outage) lose BTC 3.5-9.8%, ETH up to 42%,
  SOL up to 32% of capital; US retail fees lose in every variant; Binance-Hyperliquid cross-venue -14% to -44%/yr —
  [CLAUDE.md:1838-1863](CLAUDE.md); registry [experiments.toml:827-842](experiments.toml)
- Access facts: from US IPs Binance API 451s and Bybit 403s, but data.binance.vision, Hyperliquid, Kraken Futures (~1 year),
  OKX (~3 months), FRED work; Coinbase US perp-style futures have no public funding history (candles from Jul 18 2025) —
  [CLAUDE.md:1844-1850](CLAUDE.md)

### Inferences
- General lessons the repo's own evidence supports: (1) edges appear only where a thin retail venue follows an informed
  venue (PM US following global in esports), never where professional makers price off a liquid underlying (crypto, index,
  gas, weather); (2) capacity, not speed or bankroll, binds (Kalshi books cap ~$5-10k/day; PM US ~1-10 contracts a gap);
  (3) costs (spread + fee + rebates) are the same order as any edge found, so fee rebates (PM US 70% through Dec 31 2026)
  are load-bearing; (4) apparent edge at fill overstates realized edge (~0.5x lambda); (5) promising in-sample results
  usually fail forward (wait-recheck, underdog floor, sizing first-signal, maps).
- Implication for new asset classes: a solo operator with this toolkit has no demonstrated advantage in speed or in
  forecasting liquid underlyings; its demonstrated strengths are rigorous falsification, cheap data capture, and safe staging.

### Gaps
- No verdict yet for the mm/mmk sub-second maker tests (looks at day 7/14/21; mmk first look Dec 10) or the pre-match paper account.

## 4. Capital and operational facts

### Takeaway
Real capital at risk has been tiny (Kalshi ~$160, Polymarket US ~$118 then ~$67 restart, $5 orders), run from one
2 vCPU / 2 GB / 38 GB Hetzner box in Ashburn VA with ~20-110 ms latency to venues; disk and RAM, not CPU, have been the
operational constraints.

### Cited Findings
- Kalshi tiny live: starting balance $159.98; first order Nov 16 2026; $5 shadow-sized orders; caps in `LiveLimits` —
  [CLAUDE.md:833-865](CLAUDE.md)
- Polymarket US real money on since Nov 28 2026 19:25 UTC, balance $118.11; stage 2 from Nov 28 21:55 UTC with $5/match,
  $150 total stop, $67.20 equity at restart; since Nov 30 sizing = 1% of equity on the first gap of each match — [CLAUDE.md:1262-1312](CLAUDE.md)
- Server: Hetzner Ashburn VA since Nov 28 2026, Ubuntu 26.04, Python 3.14, 2 vCPU, 2 GB RAM, 38 GB disk; Kalshi ~22 ms,
  Polymarket CLOB ~110 ms, Polymarket US gateway ~60 ms; `/tmp` is a 955 MB RAM disk — [CLAUDE.md:764-771](CLAUDE.md)
- Live order round trips: Kalshi 308 ms first order; PM US 185-303 ms; PM US trader reacts 0.70s median after a gap (order
  round trip 0.06s) — [CLAUDE.md:862, 1263-1264, 1053](CLAUDE.md)
- Data volumes: lag quotes ~260 MB/day; pmus.db ~40 MB/day; mmk ~2.3 GB/day; server disk hit 91% at ~3 GB/day and lag_trades.db
  reached 13.7 GB before archiving — [CLAUDE.md:772, 896, 690-696](CLAUDE.md)
- Memory: Streamlit OOM-killed repeatedly before chunked loads; replays of the whole server DB need ~1 GB, so they run on the
  laptop — [CLAUDE.md:732-738, 1370-1371](CLAUDE.md)
- No credentials on the server for market data (public); real-money keys installed only by the user into
  `/etc/tradingbot/*.env` root:bot 0640 — [CLAUDE.md:772, 1215-1218](CLAUDE.md)

### Inferences
- The box is sized for event-driven logging of a few hundred markets; full-depth equity/options feeds (OPRA) or many-symbol
  tick capture would exceed its 2 GB RAM / 38 GB disk.

### Gaps
- No information on broker accounts (equities/futures/FX) or their KYC status; the repo has none.

## 5. Reuse map for a new asset class

### Takeaway
Directly reusable: the research/process layer and ops shell. Reusable with adapters: maker queue simulator, IOC fill sim,
replay harness, loggers, executor safety wrapper, tax-archive pattern. Not appropriate: binary pricing/sizing math, data
models, matcher, venue fee formulas.

### Cited Findings
- Process: `experiments.py` / `experiments.toml` / `tests/test_experiments.py` (fingerprints, statuses, evidence levels) —
  [experiments.py](experiments.py)
- Stats: `pmus_paper.stats/halves/verdict` (pooled ROI, clustered SE, fixed looks) — [pmus_paper.py:118-159](pmus_paper.py); `metrics.max_drawdown/distribution` — [metrics.py](metrics.py); `webapi/research.py` `ratio_stats`, `drawdown`, `sensitivity` — [webapi/research.py:38-205](webapi/research.py)
- Execution safety pattern: host allow-lists (`require_demo`, `require_live`, `require_pmus`), `LiveLimits`/`PmusLimits`,
  stop files, breaker, reconcile — [executor.py:111-178, 423-543](executor.py)
- Hook architecture: `PaperTrader(on_execute=...)` -> `ShadowExecutor.on_execute` -> `DemoExecutor`/`LiveExecutor` wrap shadow so
  shadow decides and live re-checks limits on real fills — [executor.py:339-460](executor.py), [shadow.py:84-170](shadow.py)
- Crypto research data path already built: `research/funding_fetch.py` (data.binance.vision funding + 1m klines, Hyperliquid,
  Kraken, FRED T-bills), `research/funding_carry.py` (margin, liquidation, outage stress) — [research/funding_fetch.py:1-35](research/funding_fetch.py)

### Inferences
| Component | Equities/ETFs | Options | Futures | Crypto spot/perps | FX |
|---|---|---|---|---|---|
| experiments.py registry, frozen-rule tests | reuse | reuse | reuse | reuse | reuse |
| pmus_paper.stats / clustered_roi (change cluster key) | adapt (day/ticker) | adapt | adapt | adapt (week, as funding_carry) | adapt |
| engine.py edge/Kelly/size_order | rewrite (continuous P&L, shorts) | rewrite (greeks, premium) | rewrite (multipliers) | rewrite | rewrite |
| mm_sim queue-position maker sim | adapt (single instrument, MTM) | adapt (wide chains, low fills) | adapt | adapt (closest fit: L2 websockets) | adapt |
| shadow.simulate_ioc | adapt (fee/lot params) | adapt | adapt | adapt | adapt |
| lag_replay harness | adapt fill model, replace settlement | same | same | same | same |
| executor safety shell | reuse pattern, new broker client | same + assignment handling | same + roll logic | same + 24/7 daily-loss clock | same |
| loggers (WS/REST to SQLite WAL) | adapt; volume likely too big for 2 GB box | likely too big (OPRA) | adapt | adapt (already 24/7 style) | adapt |
| tax ledgers | new (wash sales, 1099-B) | new | new (Section 1256 60/40) | new | new |
| matcher.py, PaperTrade, settle-to-$1 | not applicable | n/a | n/a | n/a | n/a |
| webapi / web dashboard, health, systemd deploy | reuse | reuse | reuse | reuse | reuse |

(The tax-treatment notes in the table, e.g. wash sales or Section 1256, are general knowledge, not from the repo; the repo
has no code for them.)

### Gaps
- No broker/exchange client exists for any equity, options, futures or FX venue; no corporate-action, calendar/holiday,
  contract-roll, borrow or greeks code anywhere in the repo (grep of module names and requirements found none).
- Whether the user's accounts or jurisdiction permit perps (Binance/Bybit blocked from US IPs; Coinbase US perp-style futures
  exist but lack funding history) is documented only for crypto.
