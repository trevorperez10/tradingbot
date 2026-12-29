# ORB and volatility breakout research

December 26, 2026. Research only: no trading code changed, no orders sent.

## Summary of findings

**None of the three strategies passes.** Opening-range breakouts, volatility-compression breakouts and failed-breakout reversals were each tested on three separate sets of markets. All nine tests failed.

| Strategy | Kalshi, 15 categories | Polymarket US esports | Polymarket US other sports |
|---|---|---|---|
| Opening-range breakout | Fail: +5.4% ± 5.2 on test (t 1.0) | Fail: −5.3% ± 2.4 | Fail: no variant qualified |
| Compression breakout | Fail: −0.8% ± 5.3 | Fail: −8.0% ± 4.3 | Fail: no variant qualified |
| Failed-breakout reversal | Fail: no variant qualified | Fail: no variant qualified | Fail: no variant qualified |

Returns are on dollars bought, after full fees and the spread paid at entry; ± is one standard error. "No variant qualified" means nothing made money in both the training and validation periods.

1. **Breakouts move prices too little.** The average follow-through is −0.4¢ to +1.3¢, measured 6 hours later on Kalshi and 15 minutes later on Polymarket US. Buying costs 2–4¢ in half-spread and fee.
2. **Compression doesn't help.** Breaks after quiet periods did no better than other breaks in any of the three sets, and the moves that followed were smaller, not larger.
3. **Failed breakouts don't reverse enough.** The average move back is −0.6¢ to +0.5¢, against a cost of 2–3¢.
4. **The other venue's price matters more than the breakout.** On Polymarket US, a break is followed by a further move when the leading venue is already 2¢+ ahead, and by a reversal when it is 2¢+ behind.
5. **Cheaper execution doesn't rescue it.** With no fee at all, plain breakouts still lose 1.5–2.5%. Resting orders lose less than market orders but still lose.

**The one positive test result isn't evidence of an edge.** Kalshi opening ranges after first activity, on high volume, made +5.4% ± 5.2. Five of 146 events supplied $37 of the $44 profit, and only 31% of similar variants made money.

## Data availability

| Set | Markets | Dates (2026) | Detail | Other venue |
|---|---|---|---|---|
| Kalshi | 3,698 markets, random events from 14 categories plus the few Companies events | Closed Oct 1 – Dec 25 | 1-minute bid, ask and volume; no sizes | Not available |
| Polymarket US esports | 559 markets | Dec 7–26 | Every best-price change, top 5 levels, trades with side | Global Polymarket |
| Polymarket US other sports | 4,046 markets, 3,128 events | Dec 3–15 | Same | Kalshi |

No candle download failed. The three sets are never pooled.

- **Kalshi sample:** needs 1,000+ contracts traded over a market's life. That is known only afterwards, so the sample leans towards markets that became active. Signals also wait until 1,000 contracts have traded.
- **Large Kalshi series:** the biggest crypto and index series have too many markets to list in full. They were read in random time windows from Nov 14, plus the newest older pages, so they are thin in the training period.
- **Long markets:** for markets open more than 14 days, only the first 3 and last 11 days were downloaded.
- **Not available:** historical Kalshi order-book depth, and esports quotes well before match start. Only 109–114 esports matches have a match-start opening range.

## Methodology

- **Rule fixed first.** Definitions, filters, choice rule and pass bar were frozen before any return was seen (`research/breakout/study.py`, fingerprint bc8ed20c).
- **Chronological split.** Kalshi: October to train, Nov 1–21 to validate, from Nov 22 to test. Polymarket US sets are split the same way over shorter windows. The test period was run once per set.
- **Choice.** For each strategy, the variant with the best validation t-statistic among those positive in both earlier periods.
- **Pass bar.** On test: t ≥ 3, both halves positive, positive without the best 5 events, positive when held to the result, t ≥ 2 by day, and two-thirds of similar variants positive.
- **Errors by event.** Trades on the same event move together, so events are the unit of evidence, not trades.
- **Execution.** 10 contracts at the quote on arrival: the next minute's close on Kalshi, 0.7 seconds later on Polymarket US and limited to the size shown. The limit is 1¢ above the quote seen, with the full taker fee and no rebate.
- **Kalshi fills are optimistic.** With no size history, all 10 contracts are assumed available.
- **Measure.** The main figure is the position's mid value after the holding period, minus price and fee. It flatters a trader who sells, so the round trip (sell at the bid, second fee) is shown too.

## Strategy definitions

A breakout is a mid price at least 1¢ outside the range. Only markets with a spread of 10¢ or less and a price of 3–97¢ count.

**A. Opening range.** The high and low of the first 5, 15 or 30 minutes after an anchor; buy the first break.
- Kalshi anchors: listing, the 1,000th contract, the spread staying at 3¢ or less for 30 minutes, or a 5¢+ jump.
- Polymarket US anchors: match start, a 5¢+ jump, or a 5¢+ jump on the other venue.

**B. Compression.** Buy a new high or low of the last 1, 6 or 24 hours on Kalshi (5, 15 or 30 minutes on Polymarket US). It counts only when the range or the realised volatility was in the lowest fifth of that market's own history.

**C. Failure.** After any break, the price returns 1¢+ inside the range within 60 minutes (Kalshi) or 5 minutes (Polymarket US). Buy the opposite side.

**Filters, one at a time:** stays outside, high volume, the quote itself outside the range, a large break, taker flow, and the other venue agreeing. Failures had their own: quiet volume, unsupported quotes, repeat failure, a 4¢+ break, and the other venue not moving.

**Holding periods:** 1, 6 and 24 hours on Kalshi; 5, 15 and 60 minutes on Polymarket US; and to the result on both. Shorter horizons and stop/target exits are descriptive.

**Not tested separately:** Bollinger-band width and an ATR equivalent, which measure much the same thing as the range and realised-volatility versions; and combinations of filters.

## Results

### Chosen variants on the test period

| | Kalshi A | Kalshi B | Esports A | Esports B |
|---|---|---|---|---|
| Variant | First activity, 5 min, high volume, 24h | 24h compressed, quote outside, 24h | After a jump, 15 min, taker flow, 60 min | 15 min compressed, stays outside, 60 min |
| Trades / events | 153 / 146 | 78 / 60 | 543 / 161 | 188 / 123 |
| Return at mid value | +5.4% ± 5.2 | −0.8% ± 5.3 | −5.3% ± 2.4 | −8.0% ± 4.3 |
| Round trip | +5.3% ± 5.4 | −5.1% ± 5.5 | −7.6% ± 2.4 | −10.3% ± 4.3 |
| Held to the result | +2.8% ± 6.2 | −11.5% ± 9.5 | −5.6% ± 3.1 | −13.1% ± 5.8 |
| Win rate | 51% | 38% | 57% | 55% |
| Average winner / loser | +29.4¢ / −24.7¢ | +18.9¢ / −12.6¢ | +18.4¢ / −29.7¢ | +21.0¢ / −30.3¢ |
| Largest drawdown / dollars bought | $34 / $817 | $27 / $452 | $133 / $2,324 | $61 / $669 |
| Most money tied up at once | $45 | $37 | $94 | $40 |
| Round trip on that money | +97% | −62% | −187% | −171% |
| Median holding time | 6.8h | 24h | 1h | 1h |
| Similar variants positive | 31% | 18% | 8% | 17% |

The return on money tied up looks extreme because the same small sum is reused many times. It has the same uncertainty as the round trip.

**Capacity wasn't established.** All tests use 10 contracts. Kalshi history has no depth, and there is no profitable variant to scale.

### Every variant on the test period

| Variants positive on test | Kalshi | Esports | Other sports |
|---|---|---|---|
| Opening range | 9 of 132 | 11 of 132 | 2 of 162 |
| Compression | 5 of 90 | 7 of 96 | 11 of 123 |
| Failure | 2 of 48 | 1 of 54 | 2 of 69 |

The best t-statistic among all 906 is 2.0, which luck alone would easily produce.

### Baselines on the test period

| | Kalshi, 6h | Esports, 15 min | Other sports, 15 min |
|---|---|---|---|
| Random entry | −6.1% ± 0.7 | −5.1% ± 1.2 | −3.2% ± 0.3 |
| Momentum, middle window, no range | −5.2% ± 0.6 | −3.6% ± 0.8 | −3.4% ± 0.3 |
| 3¢ gap to the other venue | Not available | −0.2% ± 1.1 | −4.6% ± 0.7 |
| No trade | 0% | 0% | 0% |

Plain breaks over all dates returned −4.4% ± 0.4 on Kalshi, −4.3% ± 0.4 on esports and −3.3% ± 0.2 on other sports. The earlier order-flow strategy was not rerun here; its taker and resting variants also failed (`reports/Order flow alpha in prediction markets.md`).

### Sensitivity to trading costs

| Plain breaks, all dates | As tested | No fee | 1¢ worse fill |
|---|---|---|---|
| Kalshi | −4.4% | −2.5% | −6.0% |
| Esports | −4.3% | −2.5% | −5.8% |
| Other sports | −3.3% | −1.5% | −4.8% |

| Way in or out | Kalshi | Esports | Other sports |
|---|---|---|---|
| Market order, sold later | −8.4% | −8.0% | −6.1% |
| Stop and target | −9.7% | −7.7% | −6.0% |
| Held to the result | −5.1% | −2.7% | −2.9% |
| Resting at the best bid (15–18% filled) | −3.2% | −2.7% | −2.1% |
| Resting at the broken edge (15–48% filled) | −3.1% | −3.8% | −4.0% |

### Is confirmation worth waiting for?

No confirmation covers the cost. These are average moves after a break, over all dates.

| Move with / without | Kalshi, 6h | Esports, 15 min | Other sports, 15 min |
|---|---|---|---|
| High volume | +0.74¢ / +0.20¢ | −0.45¢ / +0.28¢ | −0.05¢ / −0.23¢ |
| Quote itself outside the range | +0.55¢ / +0.25¢ | +0.07¢ / +0.13¢ | +0.01¢ / −1.20¢ |
| Taker flow agrees | Not available | +0.42¢ / −0.62¢ | +0.07¢ / −0.44¢ |
| Other venue agrees | Not available | +0.21¢ / −0.75¢ | −0.13¢ / −0.56¢ |

The clearest effect is a warning. On other sports, breaks where only one side pulled its quotes reversed by 1.2¢ (t −5.9).

### Cross-market confirmation

| Where the other venue's price is when the break happens | Esports, 5 min | Other sports, 5 min |
|---|---|---|
| 2¢+ behind the break | −1.71¢ (t −5.1) | −1.73¢ (t −9.3) |
| Within 2¢ | +0.37¢ (t 2.5) | +0.09¢ (t 1.7) |
| 2¢+ ahead | +2.54¢ (t 6.8) | +1.79¢ (t 2.8) |
| Cost of buying when 2¢+ ahead | 2.83¢ | 3.74¢ |

With the gap accounted for, the break itself adds +0.22¢ (t 1.0) on esports and −0.05¢ (t −0.4) on other sports. **A breakout rule adds nothing measurable to following the leading venue.**

On other sports, breaks with the other venue 2¢+ ahead moved +4.7¢ (t 3.0) after 60 minutes, more than the 3.7¢ entry cost. That is one of many splits, seen across all dates, and the plain 3¢ gap baseline there lost 6.4% at 60 minutes. It isn't a result to act on.

### By category, price, spread and time

- **Category:** no Kalshi category's average move after a break covers its cost. Tennis (+1.7¢ against 2.0¢) and commodities (+1.2¢ against 3.0¢) came closest at 6 hours; neither is statistically clear.
- **Price:** moves are largest at 25–75¢ on Kalshi (+0.6¢), where fees are also highest.
- **Spread and liquidity:** tight-spread markets show no larger moves. Breaks in wide-spread sports markets reverse by about 1¢.
- **Time to resolution:** on Kalshi, breaks in the last 3 hours moved +1.4¢ (t 2.0) against a 2.5¢ cost. With more than a day left, the move is about zero or slightly negative.
- **Range width:** Kalshi breaks from ranges wider than 5¢ moved +1.7¢ (t 3.2) against a 2.9¢ cost. This is the opposite of the compression idea.

### Follow-up: resting against unsupported breaks

The 1.2¢ reversal on other sports suggested resting an order against those breaks. The rule was frozen before any fill was simulated (`fade.py`, fingerprint 8ad583dd), but the idea came from the same data. It failed: nothing qualified on other sports, and the esports pick lost 3.9% ± 2.8.

## Adapting breakouts to binary contracts

- **Ranges at the extremes mean little.** Near 0 or 100¢ the price can only move one way, and a 1¢ break is a large relative move. Prices outside 3–97¢ were excluded.
- **Compression is measured against the market's own past,** because a quiet 90¢ market and a quiet 50¢ market aren't comparable.
- **Log-odds don't change the answer.** On that scale the move after a break is +0.014 on Kalshi (t 1.9), −0.014 on esports (t −1.0) and −0.022 on other sports (t −3.3). This checks outcomes only; ranges were not rebuilt in log-odds.
- **Holding to the result removes the exit cost** but adds the full win-or-lose swing.

## Statistical limitations

- **The evidence is stronger against the average breakout than against every version.** Across all dates, the 95% range for plain breaks is −5.1% to −3.7% on Kalshi. For the Kalshi opening-range pick alone it is about −5% to +16%, so a modest edge there can't be ruled out.
- **Compression over a full day is the least settled.** Kalshi breaks after a compressed 24 hours moved +1.9¢ ± 1.0 in the next day, against a 3.1¢ entry cost, on 262 events. The filtered version chosen from it failed on test.
- **Holds of several days were only seen as "held to the result".** No fixed exit beyond 24 hours was tested.
- **Short windows.** The Polymarket US sets cover about three weeks and two weeks. Earlier studies used the same data, though none looked at ranges.
- **Descriptive tables use all dates,** including the test period. They explain the failures and can't be used as new tests.
- **Cross-market checks weren't possible on Kalshi's non-sport categories.**

## Ranked opportunities

The brief's hypotheses, ordered by how well the data supports them. None supports a trade by itself.

1. **Less-liquid markets lag a leading market: supported.** This is the only strong effect, and it doesn't need a breakout.
2. **Real and false breakouts differ: partly supported.** The other venue's price separates them best, then whether the quote itself moved. This is useful for avoiding trades.
3. **Timing relative to the event matters: weak.** Moves are larger in a Kalshi market's last hours, but below cost.
4. **Prices underreact after quiet periods: not supported,** except for the unsettled 24-hour case above.
5. **Liquidity providers adjust slowly after a breakout: not supported.** Orders resting at the broken edge lose 3–4%.
6. **Ranges in thin markets carry information: not supported.** On Kalshi, breaks did no better than momentum over the same window with no range (−0.19¢ ± 0.16).
7. **Compression leads to directional repricing: not supported.** The direction isn't predictable and the later moves are smaller.

## Recommended next experiment

**No breakout strategy earned a forward test, so none is recommended.** I'd stop work on breakouts.

The better use of the next few weeks is the lead from the order-flow study: on Polymarket US esports, follow global Polymarket's price when the Polymarket US order book agrees. It made +2.9% ± 0.9 on 287 later matches after full fees, but it was found after looking at the data and is worth only about $3 a day.

- Freeze the model, thresholds and pass bar before any new match is scored.
- Score only matches that start after the freeze, from the log already running. No orders are needed.
- Use the full fee, because the rebate ends December 31.

## Reproducing this

Run from the repo root with `arch -x86_64 .venv/bin/python`. `OUT` was `/var/tmp/breakout` and `FLOW` was `/var/tmp/orderflow`; macOS clears both over time.

1. `research/breakout/fetch.py sample OUT`, then `fetch.py candles OUT`. This takes about 2 hours because of Kalshi's rate limit.
2. `research/breakout/events.py kalshi|us|esports OUT FLOW`
3. `research/breakout/study.py dev OUT`, then `study.py final OUT`
4. `research/breakout/answers.py OUT`, then `capital.py OUT`
5. `research/breakout/fade.py fills us|esports OUT FLOW`, then `fade.py run OUT`

Raw outputs are in `archive/breakout_reports/`. Tests are in `tests/test_breakout.py`.
