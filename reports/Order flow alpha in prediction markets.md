# Order flow alpha in prediction markets

Dec 26 2026. Research only: nothing here trades, and no production code changed. All trading results are **simulated fills on logged
books**, after fees and spread. Code: `research/orderflow/`. Raw outputs: `archive/orderflow_reports/`.

## Answer

**Order flow predicts the next minute of prices, reliably, but by far less than it costs to trade. I found no order-flow
strategy that passes on Polymarket US or Kalshi.**

- **Prediction is real.** On both venues the balance of buy and sell size at the best price predicts the next 60 seconds
  (t 13.8 on Polymarket US, 7.2 on Kalshi, on matches held back for testing). One standard deviation is worth 0.09-0.15 cents.
  Crossing the spread and paying the fee costs about 2 cents.
- **Resting orders don't rescue it.** Joining the best price for 30 seconds lost 2.7% to 3.1% of cost on both venues, and using the
  signals to choose sides or cancel only trimmed the loss.
- **Outside sports there is nothing to see.** On 449 random Kalshi events (politics, economics, crypto, weather and others) no
  trade-flow signal predicted prices at 1 to 60 minutes.
- **One lead is left.** In Polymarket US esports, global Polymarket's price *combined with* the US order book made +2.9% +/- 0.9
  (t 3.2, 287 matches, full fee) on matches the model had not seen. It was found among about 20 lines, not by a test fixed
  in advance, and it is small: about **$3 a day**. The next experiment is a proper forward test of it.

## 1. Infrastructure assessment

| Piece | State | Use here |
|---|---|---|
| Polymarket US books | WebSocket log: top 5 levels a side on every change, receive and exchange times | Main dataset: 74.7M updates Dec 3-15 (all sports), 11.3M Dec 7-26 (esports) |
| Polymarket US trades | Same log, with the taker's side | 4.06M + 0.72M trades |
| Global Polymarket | WebSocket log of best bid / ask (esports only) | 10.8M changes |
| Kalshi books | Best level only, polled about every 1s in play and 5s before the start | 24.0M changes |
| Kalshi trades | Public API, taker side and time | Downloaded for 1,481 random events (0 failures) |
| Backtest tools | Gap rules, queue-model maker simulator, event-clustered errors, experiment registry | Reused ideas; new vectorised code, about 40s a run |

Assumptions the older studies make that matter here: polling every 1-1.5s hides sub-second flow; fills assume our order does not
change anyone's behaviour. Real orders on Polymarket US got a fill 75% of the time but only about 34% of the contracts asked for,
so any simulated size is optimistic.

Earlier results that this study had to be consistent with: both resting-order tests failed; gaps between the venues last a median 0.2-0.3s
and hold about 1 contract; global Polymarket leads in esports and Kalshi leads in tennis, US sports and non-sports.

## 2. Signal catalog

"Predicts" = the 60-second slope has the same sign in the training and test periods, with |t| >= 3.5 on the test period both alone
and after recent returns, price level and spread. Size = cents per standard deviation at 60s on the test period.

| Signal | Idea | Equity origin | Polymarket US | Kalshi | Difficulty |
|---|---|---|---|---|---|
| A. Best-price imbalance | More size bidding than offering | Queue imbalance (Gould and Bonart) | **Yes**, +0.150 (t 13.8) | **Yes**, +0.093 (t 7.2) | Low |
| A. Five-level imbalance | Same, deeper | Multi-level imbalance | No (-0.005) | No data | Medium |
| A. Distance-weighted | Near levels count more | | Yes, +0.106 (t 6.5) | No data | Medium |
| A. Change in imbalance, 10s | Fresh pressure | | Yes, +0.079 (t 16.5) | Yes, +0.077 (t 13.6) | Low |
| A. 30s average (persistence) | Lasting pressure | | Yes, +0.093 (t 9.1) | No (t 3.4) | Low |
| B. OFI, 10s | Adds, cancels and trades at the best price | Cont, Kukanov, Stoikov | Yes, +0.030 (t 3.5) | No | Medium |
| B. OFI, 60s | | | No (t 1.8) | No | Medium |
| C. Net aggressive buying, 60s | Urgent buyers know something | Trade imbalance | Yes, +0.031 (t 3.8) | No (t 2.2) | Low |
| C. Run of same-side trades | Split-up orders | Sign autocorrelation | Yes, +0.035 (t 4.3) | No (t 3.5, just under) | Low |
| C. Unusually large trades | | Block trades | No (t 3.2) | No | Low |
| C. Absorbed / price-moving trades | | Kyle's lambda | No | No | Medium |
| D. Withdrawal, 10s | One side's depth disappears | Resiliency | No over all rows; yes as an event (section 5) | **Yes**, +0.068 (t 11.2) | Medium |
| D. Replenishment, 60s | Depth returns after trades | Resiliency | No | No | Medium |
| E. Lasting size (10s+) only | "Real" orders | | Weak: tails point the wrong way | Weak, same | Medium |
| E. Fleeting size only | "Fake" orders | Spoofing filters | **Yes**, +0.107 (t 14.6) | **Yes**, +0.093 (t 10.2) | Medium |
| E. Size away from the best price | | | No, wrong sign | No data | Medium |
| F. Gap to the other venue | Leader and follower | Price discovery | **Yes, strongest**, +0.355 (t 22.6) | **Yes, strongest**, +0.252 (t 15.3) | High |
| F. Soccer sides not summing to 100 | Related contracts | Index arbitrage | Yes, +0.098 (t 35) | Yes, +0.126 (t 26) | Medium |
| F. Sportsbook moves vs flow | | | **Not tested**: no sportsbook history at this speed | Not tested | High |

### What carries over from equities

| Finding in stocks | Here |
|---|---|
| OFI explains ~65% of price moves in the same 10s | 20% (US) and 17% (Kalshi) in the same minute, and **0.02% / 0.001% of the next minute**. It describes moves; it doesn't forecast them |
| Queue imbalance predicts the next tick | Carries over, best with a 1c tick and a deep queue |
| Buys follow buys | Strongly: median autocorrelation 0.70 at lag 1 and 0.10 at lag 20 (1,705 Kalshi markets). Orders are split across fills; prices barely follow |
| Kyle's lambda | Stable: 0.17-0.74c per best-level depth of OFI, by sport |
| Depth recovers after trades | Little use: replenishment predicts nothing |
| Drop "spoof" orders | **Reversed**: short-lived size predicts better than lasting size |

What breaks: prices jump on scores rather than drift; the tick is 1c on a 50c contract (2%); fees peak at 50c; many
markets go minutes without a trade (58-60% of in-play minutes in women's college basketball and soccer); depth runs from about 16 contracts
(esports) to 44,000 (NFL); and every contract dies at 0 or 100.

## 3. Data feasibility

| Data | History | Live | Free | Limit | Enough for a backtest? |
|---|---|---|---|---|---|
| Kalshi trades with taker side | Yes | Yes | Yes | About 4 pages of 1,000 a second | **Yes** |
| Kalshi 1-minute bid / ask | Yes | Yes | Yes | Same budget | Yes for minutes; no sizes |
| Kalshi full book, order by order | **No** | WebSocket snapshot + changes; needs a login | Yes | One connection can cover many markets | **Only from the day we start recording** |
| Kalshi best level, ~1s | Our log, Dec 3-15, sport | Stopped | Yes | | Yes, for 5s and longer |
| Polymarket US, 5 levels + trades | Our logs, Dec 2-26 | Yes | Yes (login) | 200 markets a socket | **Yes** |
| Polymarket US, before our logs | One price a minute | | Yes | | No |
| Global Polymarket trades | Yes | Yes | Yes | | Yes for trades |
| Global Polymarket books | Our log, esports only | WebSocket | Yes | | Yes, esports |
| Sportsbook odds at seconds | No | Paid | No | | No |

A current book snapshot can't stand in for past ones, so nothing here is backfilled. No venue publishes order ids, so a cancelled order
and a filled one are told apart only by matching trades to size changes. Kalshi's docs:
[history](https://docs.kalshi.com/getting_started/historical_data), [book changes](https://docs.kalshi.com/websockets/orderbook-updates),
[trades](https://docs.kalshi.com/websockets/public-trades), [limits](https://docs.kalshi.com/getting_started/rate_limits).

**Smallest useful collector for the gap in the data (Kalshi depth):** one process, one read-only connection, the `orderbook_delta` and
`trade` channels for about 150 markets chosen at random within each category; store the top 5 levels on change, trades, sequence gaps and
connection times; daily compressed files. At the rate of our earlier log this is well under 1 GB a day. I don't recommend building it now
(section 7).

## 4. Methodology

- **Rules were fixed first.** Three rule texts were written and hashed before the results they judge: the main study (`7a4f5a3c`), the
  cross-category study (`eb9a9d3f`) and the sweep study (`33fa0dfc`, written after seeing training and validation results but before the test period).
- **Rows:** every 10s in play, every 60s in the two hours before. Spread <= 10c, price 3-97c, both feeds up. Polymarket US 2.67M
  rows on 3,635 events; Kalshi 1.20M rows on 1,408 events; esports 363k rows on 555 matches.
- **No future data:** every signal uses data received by that moment. A test recomputes all of them with the future deleted and requires
  identical values (`tests/test_orderflow.py`).
- **Splits by date and whole event:** train Dec 3-7, validation Dec 8-10, test Dec 11-15. Second test: esports Dec 15-26, no overlap.
  Each sport is also predicted by a model that never saw that sport.
- **Labels:** mid change after 1, 5, 15, 60, 300 and 900s, or the result once settled. Errors cluster by event.
- **Execution:** orders arrive 0.7s after the signal; at most 10 contracts and only the size then shown. Resting orders join the back of
  the queue, only trades move them forward, a touch is not a fill, and a trade through our price fills us. Full taker fees
  (Polymarket US 0.0695, Kalshi 0.07, times p(1-p)), **no rebate**.
- **Choice of strategy:** the best of 10 taker and 20 resting variants per venue on validation, then one look at the test.
- **To pass:** positive with t >= 3, both halves positive, still positive without the five best events, held-to-result not
  significantly negative, and at least $2 a day.

## 5. Results

### Tested: prediction

Out-of-sample R2 (%) as signal groups are added, test period:

| Model | US 60s | US 300s | Kalshi 60s | Kalshi 300s | Esports + global, 60s | 300s |
|---|---|---|---|---|---|---|
| Recent returns, price, spread | 0.05 | 0.01 | 0.05 | 0.04 | 0.07 | 0.02 |
| + book imbalance | 0.44 | 0.10 | 0.28 | 0.07 | 2.58 | 1.24 |
| + OFI | 0.44 | 0.11 | 0.29 | 0.08 | 2.68 | 1.30 |
| + trades | 0.46 | 0.12 | 0.33 | 0.08 | 2.80 | 1.40 |
| + withdrawal | 0.46 | 0.12 | 0.34 | 0.08 | 2.81 | 1.40 |
| + fleeting / lasting size | 0.51 | 0.13 | 0.36 | 0.09 | 2.86 | 1.40 |
| + the other venue | **0.98** | **0.23** | **0.63** | **0.17** | **4.38** | **2.30** |

- Static imbalance does nearly all the work inside one book. **OFI adds almost nothing to it.**
- The other venue's price roughly doubles what the book knows. Flow and price together beat either alone.
- Signals peak within a minute and mostly fade by 15.
- Imbalance holds in most sports. The exceptions are soccer, where it has the wrong sign on Polymarket US (t -3.4) and nothing on Kalshi, and
  hockey on Kalshi (t 1.5). It is weakest before the
  start (0.03c) and stronger late in matches (0.30c).

### Tested: does liquidity leave before the price moves?

**Yes, on both venues, before any trade.** When one side's depth halves within 10 seconds with no trade and no price change, the price
then moves toward the emptied side:

| | 1s | 5s | 60s | 15 min | Cost to trade |
|---|---|---|---|---|---|
| Polymarket US (3,469 events) | +0.03c | +0.09c (t 16.8) | +0.15c (t 13.4) | +0.22c | 2.03c |
| Kalshi (1,296 events) | +0.03c | +0.09c (t 20.1) | +0.15c (t 12.8) | +0.29c | 1.99c |

It is a real early warning at about a tenth of the cost of acting on it. Its use is defensive: pull your own order.

### Tested: large orders that vanish

39,642 large orders on 283 events: **93% were pulled, 2% traded, 6% were still there after a minute; 43% were gone within 2 seconds.** Displayed
size is mostly not there to be traded. But it isn't a trick to bet against: price moved *toward* the order's side
by 0.32c +/- 0.04, and by 0.42c for those pulled within 2 seconds.

### Tested: trading

| Test period, after all costs | Polymarket US | Kalshi |
|---|---|---|
| No trade | 0 | 0 |
| Crossing the spread | **Fail**: no variant positive on validation | **Fail**: +2.3% +/- 2.6 (t 0.9); held to the result -6.9% +/- 3.9; negative without the 5 best events |
| Resting, no signal | -3.1% +/- 0.1 (69,282 fills) | -2.7% +/- 0.1 (46,061 fills) |
| Resting, signal-chosen, with cancelling | **Fail**: no variant positive on validation; test -1.8% to -3.2% | **Fail**: no usable variant positive on validation; test -0.8% to -3.2% |
| Resting 1-5c behind the best price | **Fail**: -2.3% to -2.9% | Not run (one level only) |
| Buying against a 2-5c sweep | **Fail**: -5.7% to -6.2% | Not run |

Why resting loses when makers as a group win: real makers gained 0.56c a contract on Polymarket US, but that came from trades that swept
*through* the best price (+1.9c). An order left for 30 seconds is instead filled mainly as the price falls past it (-1.6c a contract).
Making money there means repricing faster than we do. Latency of 0.25s or 2s instead of 0.7s changed the taker results by under 1 point.

### Tested: outside sports (Kalshi)

106,358 market-minutes on 449 events in 11 categories. **None of the trade-flow signals predicted anything** (largest |t| 1.3 at 15 minutes). Trading
their extremes lost 2.7% to 7.8%, about the cost of crossing. This rules out effects much above 0.3c per standard deviation; it does not test
order-book signals, whose history doesn't exist there. Economics, elections, entertainment and mentions had only 2-7 test events each, so those are
not settled one by one.

### Tested: overlooked ideas (descriptive, no pass rule)

| Idea | Finding |
|---|---|
| A 2c+ gap to the leading venue **and** the book leaning the same way | Largest effect: esports +2.65c after 5 min (t 22.7) vs 2.36c average cost; all US sport +1.98c vs 2.49c; Kalshi +1.12c vs 2.84c |
| Moves of 3c+ with no trades behind them | Partly reverse: -0.7c (US) and -0.8c (Kalshi) in 60s vs 3.0-3.3c cost. Moves with trades continue by about 0.1c |
| Soccer sides 2c+ away from summing to 100 | Close by 1.0c in a minute, nearly always, vs 3.4-3.7c cost |
| Thin markets | Same signals, wider spreads: no better after costs |
| Prices under 10c or over 90c | Nothing special |
| Large trades: informed or noise? | Nearly noise: +0.05c (US) and +0.03c (Kalshi) after a minute |

### The one lead (found after looking, so not a pass)

A model fitted on Polymarket US esports Dec 7-15, using global Polymarket's price and the US book, buying when it predicts 1c+ after
costs, on 310 later matches:

| Check | Result |
|---|---|
| Value after 5 min, full fee | +2.86% +/- 0.90 (t 3.2), 1,479 fills, 287 matches |
| Halves | +3.9% / +1.9% |
| Held to the result | +3.3% +/- 3.6 (not proven) |
| Gap alone, without the US book | +1.5% +/- 1.3 |
| Price 1c worse | +0.7% +/- 0.9: **the edge is about one cent** |
| Size | Median 0.3 contracts. Fills of 1-10 contracts make +3.6%, full 10-contract fills +1.0% +/- 2.7 |
| Money | $36 on $1,245 in 11 days, about **$3 a day**; $20 of it without the best 5 matches |

The same idea as a filter on the gaps the live trader already takes: with the book agreeing +2.1% +/- 1.1, against it -1.2% +/- 2.6. The
difference, 3.3 points +/- 2.9, is not significant.

### Hypotheses, not findings

- Order-by-order Kalshi depth might show more than its best level does. Five levels added little on Polymarket US, so I doubt it.
- Flow right after scheduled news (jobs, CPI) could be informative; the sample had too few such events.
- Sportsbook moves combined with flow could work like the global price does in esports. No data to test it.

### Limits and biases

- One 12-day period for the main test, all in December. The logs had been used in earlier resting-order tests, both failures.
- Kalshi outside sports: only settled markets with 1,000+ contracts. 66 of 2,785 series lookups failed under rate limits and were skipped,
  including some large crypto series, so crypto is under-represented.
- About 100 signal looks per venue. The 3.5 threshold allows for that; the lead in esports has no such protection.
- Our own live orders are in the esports data. They are about 1% of gap contracts.
- Simulated fills assume nobody reacts to us.

## 6. Strategy shortlist

| Rank | Strategy | Evidence | Expected edge | Capital | Competition | Complexity |
|---|---|---|---|---|---|---|
| 1 | Esports: global gap + US book agreement, small taker orders | Unproven lead | 0-3% of cost, about $0-3 a day | $200 | Fast bots on some gaps | Low: the logger already runs |
| 2 | Withdrawal and imbalance as a **cancel trigger** for any resting order | Prediction proven, no profit shown | Saves up to ~0.3c a contract; not a strategy alone | None | | Low |
| - | Rejected: imbalance / OFI taker, resting at or behind the best price, fading sweeps, soccer sum gaps, trade flow outside sports | Tested, lose after costs | Negative | | | |

I found one candidate, not two. The second row is an execution rule.

## 7. The next experiment

**A forward test, on future matches only, of the esports lead.** It has the highest value because it is the only live candidate, it costs
nothing (the logger already records everything needed), and it answers a decision that is due: whether any version of the gap
strategy survives the full fee once the rebate ends on Dec 31.

Proposed rule, **not yet frozen**:

1. Freeze the model already fitted on Dec 7-15 and the 1c threshold. No refitting.
2. Count only matches starting after the freeze. No real orders.
3. Main measure: value after 5 minutes, full fee, 10-contract cap, 0.7s delay, clustered by match.
4. Looks at 500 and 1,000 matches (about 18 and 36 days at the current 28 a day).
5. Pass: t >= 3, both halves positive, positive when every price is 0.5c worse, held-to-result t > -2, at least $2 a day.
   Fail: upper 95% bound below 1%, or no pass at the second look.
6. Report beside it: the gap alone, and the live rule's gaps split by whether the book agrees.

At 1,000 matches the error should be about 0.5%, so a true edge of 1.5% would have about an even chance of passing and 2.5% a very
good one. Even a pass is worth roughly $100 a month at today's sizes, so it would decide whether to keep a small trader running, not
whether to scale one.

## Sources

- Cont, Kukanov and Stoikov, [The price impact of order book events](https://arxiv.org/abs/1011.6402): the ~65% is same-window, not a forecast.
- Gould and Bonart, [Queue imbalance as a one-tick-ahead price predictor](https://arxiv.org/abs/1512.03492): predictive, no trading profit shown.
- Bartlett and O'Hara, [Adverse selection in prediction markets: evidence from Kalshi](https://law.stanford.edu/publications/adverse-selection-in-prediction-markets-evidence-from-kalshi/): one-sided flow predicts maker losses in single-name markets (abstract read).
- Qin and Yang, [Polymarket trade-level study](https://arxiv.org/html/2606.04217v1): guessing trade direction from prices is no better than a coin flip, so the true taker side matters. We used the true side.
- Burgi, Deng and Whelan, [Makers and takers](https://www.ucd.ie/economics/t4media/WP2025_19.pdf): takers lose more than makers on Kalshi.

None of these shows a profit from order flow after fees.
