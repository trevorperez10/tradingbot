# Hedged quoting: adversarial audit

*Dec 27, 2026. The strategy and its settings were not changed. Every profit figure is simulated: no resting order has ever been sent.*

## Verdict

**The mispricing looks real. Whether we can collect it is still unproven, and only real orders can prove it.**

- **The result survives harsher fills.** Under six progressively harsher fill models the return stays between +1.1% and +2.8%. The rule I fixed before running them reads "robust to the fill model".
- **It is less comfortable than the headline.** Requiring trades to go past our price, limiting us to 15 requests a second and reacting in 1 second gives **+1.2% ± 0.6, about $18 a day**. Adding a rival who always beats us by 1c gives +0.7% ± 0.8, about $7 a day, which can't be told apart from zero.
- **We are picked off, heavily.** We buy 3.2c below global's price, and global then falls 2.1c within a minute. The profit is the 1.1-1.4c that remains.
- **It is market making.** It is not arbitrage: 37% of pairs cost $1 or more. It is not a hidden bet on direction either.
- **Recommendation: continue the frozen forward test unchanged. Don't fund it yet.** A pass there would still be a simulated pass.

| Your question | Answer |
|---|---|
| Does profit depend on pairing? | Pairing doesn't create it, but we can only show the profit with pairing. Without it the error is about four times larger |
| Do unpaired positions make money on their own? | Not shown. Leftovers lost $224, though they are leftovers *because* the price went against them |
| Are fills badly timed? | Yes. Global drops 1c+ within 5 seconds after 41% of our fills, against 9% at random moments |
| Is global a good anchor? | Good enough, but not better than US on its own. The value is in the *disagreement* between the two |
| What breaks it? | Slow reactions, slow or lost cancels at the wrong moment, or US buyers paying about 3c less |

## What was tested

- **Matches:** 693. The test period (Dec 13-26, 373 matches) and the second check (Dec 2-6, 320 matches). The exploration days, Dec 7-12, are left out.
- **Base case:** the frozen rule, with each fill capped at the size that actually traded, trades placed at the exchange's own time, and quotes refused if they would cross on arrival. It fills 56,648 contracts on 536 matches and returns **+2.67% ± 0.56 (t 4.8), $722 in total, $40 a day**.
- **Reported versus base:** the headline used looser fills. On the same clock those give +2.3% on the test period and +1.3% on Dec 2-6. The stricter version is higher (+3.0% and +2.2%) because the fills it drops lost money overall.
- **Errors** are clustered by match, so many fills on one match count as one piece of evidence. "t" is the result divided by its error; 2 is weak evidence and 3+ is strong.

## 1. Profit attribution

| | Dollars |
|---|---:|
| Discount to global when a position was opened, later paired | +851 |
| Global's price moving against us until the pair completed | −677 |
| Discount to global on the closing side | +772 |
| **Completed pairs** | **+946** |
| Discount on contracts never paired | +202 |
| Price moves from there to the result | −425 |
| **Unpaired contracts** | **−224** |
| **Total** (on $27,028 bought) | **+722** |

- **Where the 2.5% comes from:** every contract is bought about 3.2c under global's price. Price moves then take back about 1.9c by the result. The remaining 1.3c, on an average price of 48c, is the return.
- **Break-even is 1.3c a contract.** Any new maker fee or extra slippage of that size removes all of it. Polymarket US charges makers nothing today.
- **Pairs:** 25,277 pairs earn 3.7c ± 0.35 each. Only 63% cost less than $1, so completing a pair doesn't lock in a profit.
- **Fees** are zero for resting orders. The costs that matter are being picked off and waiting.

**What kind of strategy it is.** Mainly market making: it supplies quotes on both sides and earns part of the premium impatient US buyers pay. It has a relative-value element, because the quotes are set from another venue. It isn't structural arbitrage, since the two sides fill a median 7 minutes apart at prices that aren't locked. It isn't directional: price moves while holding *cost* it money.

## 2. Unpaired inventory

A "lot" is what one fill opens, matched first in, first out.

| Time after opening | 10 s | 1 min | 5 min | 15 min | 30 min | 1 h | 2 h |
|---|---:|---:|---:|---:|---:|---:|---:|
| Still unpaired | 97% | 89% | 67% | 46% | 34% | 25% | 20% |

- **Pairing:** 81% of opened contracts are eventually paired and **19% never are**. The reported 92% counts both sides of each pair, which makes it look higher. On that basis the base case is 89%.
- **Time to pair:** half within 7 minutes, 90% within 49 minutes.
- **Worst point before pairing or the result:** a median of 8.5c below cost. One lot in ten goes 32c below and one in a hundred 57c below.
- **Mark-to-market while still open:** +1.0c after 1 minute, about 0 after 5, −1.6c after 15 and −2.3c after 30. This worsens partly because the winners pair off and leave.
- **Capital:** open inventory averages $17, is under $49 for 95% of the time, and peaked at $100. Resting orders need cash on top of that. A dollar is tied up for a median of 11 minutes.

**Does it need the pairing?** Splitting lots by "paired later" uses hindsight, so I also valued every fill on its own:

| Value a contract | At the fill | 1 min | 5 min | 30 min | At the result |
|---|---:|---:|---:|---:|---:|
| Opening fills | +3.4c | +1.4c (t 8.0) | +1.4c (t 3.4) | +1.5c (t 1.7) | 0.0c ± 1.3 |
| Closing fills | +3.1c | +0.8c (t 3.6) | +1.0c (t 2.6) | +1.3c (t 1.5) | +2.5c ± 1.3 |

Both kinds of fill look worth about 1-1.5c within minutes. But held alone to the result, opening fills return +0.8% ± 2.5, which shows nothing. Pairing removes the noise of who wins and cuts the error to 0.6 points. This matches the two one-sided maker tests that failed earlier.

**Breakdowns** (descriptive; none may be used to change the rule):

| Group | Never paired | Median time to pair | Return |
|---|---:|---:|---:|
| Global fell 5c+ in the minute after | 24% | 5 min | −8.2% ± 0.9 |
| Global flat in the minute after | 22% | 15 min | +7.1% ± 1.3 |
| Global rose 5c+ | 15% | 3 min | +14.2% ± 1.2 |
| 0-30 min after the listed start | 16% | 19 min | +3.1% ± 1.3 |
| 3+ hours after it | 22% | 3 min | +3.7% ± 1.7 |
| Under 10 US contracts traded in 5 min | 29% | 27 min | +7.5% ± 2.2 |
| Over 1,000 traded | 14% | 4 min | +3.0% ± 0.9 |
| US spread 1c | 21% | 13 min | +3.8% ± 0.9 |
| US spread 7c+ | 21% | 3 min | +0.6% ± 1.4 |
| CS2 | 19% | 7 min | **+1.3% ± 0.7** |
| Dota 2 | 24% | 10 min | +5.3% ± 1.3 |
| Valorant | 17% | 8 min | +5.4% ± 1.3 |

- **Time to match start can't be studied:** only 87 of 31,371 opened contracts filled before the listed start.
- **CS2 is two-thirds of the money and the weakest game,** 4.1 points ± 1.2 below the other two. That is one gap found among about 20 breakdowns, so it needs watching, not a filter.
- **Tournaments:** the 10 biggest are all positive, from +0.6% to +7.7%, with errors of 1.5-2.6 points each. There is too little data to rank them.

## 3. Adverse selection

Change in global's price for the team we bought, in cents a contract:

| After the fill | 1 s | 5 s | 30 s | 1 min | 5 min | 30 min | Result |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Our simulated fills** (mid) | −1.04 | −1.86 | −1.99 | −2.14 | −2.03 | −1.78 | −1.94 |
| Our fills (global's best bid) | −1.12 | −1.89 | −1.97 | −2.11 | −1.94 | −1.41 | −1.94 |
| Random moments while quoting | +0.01 | +0.01 | +0.01 | +0.02 | −0.06 | −0.17 | +0.22 |
| Quotes that never filled | +0.01 | +0.02 | +0.04 | +0.03 | −0.01 | +0.04 | +0.35 |
| Real resting orders 2-5c under global, 10 contracts at most | −0.41 | −0.77 | −0.99 | −0.98 | −0.86 | −1.14 | −2.38 |

- **Yes, fills come just before bad moves.** The errors on our 1-second to 1-minute figures are under 0.15c, so this isn't chance. About 87% of the damage lands in the first 5 seconds.
- **Global hadn't moved yet when we were filled** (−0.18c in the 5 seconds before). The US seller moved first, so cancelling faster on global's changes can't avoid most of it.
- **Until pairing or the result:** the price moves −3.5c ± 0.5 against an opened contract while it stays open.
- **Jumps:** 17% of contracts are followed by a 5c+ drop within 5 seconds. Those fills lost $542 and the rest made $1,264. The worst single drop was 36c.
- **The comparison with real resting orders helps the case.** Other people's real orders at similar prices suffered about *half* the damage ours do. The simulator isn't giving us kinder fills than real makers got. Those traders may choose their moments better, though, and none of the orders were ours.

## 4. Fill model

| Assumption | How it is handled | Direction of the error |
|---|---|---|
| Orders ahead of us | Everything shown at our price on arrival is ahead | Fair |
| New orders arriving ahead | Behind us in the base case; always ahead of us in F2 | Tested |
| Cancellations ahead of us | Ignored, so they never help us | Conservative |
| Partial fills | Capped at the size traded | Fair |
| The market only touches our price | Never a fill in F3 | Tested |
| Placement and cancel delay | 0.25 s, then 1, 2 and 5 s; separate delays for cancels | Tested |
| Rate limits | One shared budget of 15, 5 or 2 requests a second | Tested |
| Stale quotes before a cancel lands | Stay fillable until it lands | Fair |
| Others reacting to our quotes | **Not modelled; no data** | Unknown |

| Fill model | Pooled | Dec 13-26 | Dec 2-6 | Contracts |
|---|---:|---:|---:|---:|
| F0: as reported | +1.9% (t 4.2) | +2.3% | +1.3% | 71,853 |
| F1: base | +2.7% (t 4.8) | +3.0% | +2.2% | 56,648 |
| F2: always last in line | +2.5% (t 4.0) | +2.7% | +2.3% | 49,704 |
| F3: only trades past our price | +2.6% (t 4.0) | +2.7% | +2.4% | 49,001 |
| F4: only trades 2c+ past it | +2.4% (t 2.7) | +2.9% | +1.5% | 31,816 |
| F5: F3, and half of it | +2.8% (t 3.7) | +3.0% | +2.6% | 36,564 |
| F6: F4 and a 1 s reaction | +1.1% (t 1.3) | +1.6% | +0.4% | 34,032 |
| F3, 15 requests a second | +2.3% (t 3.9) | +2.7% | +1.6% | 52,911 |
| F3, 2 requests a second | +2.3% (t 3.9) | +2.6% | +1.8% | 52,416 |
| F3, 15 a second, 1 s | +1.2% (t 2.2) | +1.7% | +0.5% | 55,230 |
| F4, 15 a second, 1 s | +0.7% (t 0.9) | +1.5% | −0.6% | 36,102 |

- **Why queue position matters less than expected:** 74% of contracts fill because a trade went *past* our price. In those cases everyone resting at our price is filled.
- **What the data can't show:** the log has the total size at each price, not individual orders. True queue position can't be recovered, so I bounded it instead of estimating it.
- **A weak spot:** when our quote would be the best price on its own (27% of contracts), the held return is −1.5% ± 2.2. That is also where others are most likely to react to us.

## 5. Global's price as the anchor

- **Neither venue simply leads.** Measured by the exchanges' own clocks, 1-second price changes line up mostly in the same second, and slightly in both directions.
- **When one jumps 2c+ and the other hasn't moved,** global went first 61% of the time and US 39%. US then follows 1.2c within a minute; global follows 0.8c.
- **They are equally accurate.** Average squared error against results is 0.1788 for global and 0.1789 for US. An older claim in our notes, that global is the more accurate venue for esports, doesn't hold on these matches.
- **Their disagreement is informative.** When they differ by 2c or more, results land 1.9c ± 0.9 from US's price toward global's (t 2.1). That supports the anchor, but only modestly.
- **The premium survives real prices.** US buyers paid 1.7c ± 0.15 over global's mid, 1.0c over global's best ask, and 1.8c once both venues' taker fees are included. 56% of US contracts were bought above global's ask.
- **Our discount shrinks at executable prices:** 3.2c under global's mid is 2.3c under its best bid. A minute later only 0.1c ± 0.1 is left against that bid, so we could not sell out on global for a profit. The money comes from the other side filling, or from the result.
- **Staleness:** about 10% of global's updates reached us more than 0.25 s late and 5.5% more than 1 s, against 0.4% and 0.1% for US. The simulation already uses the time *we* heard, so its results include this. Fills on a global price over 2 minutes old are 2% of contracts.
- **Depth:** we never logged global's order book sizes. Using its traded volume instead, results show no clear pattern (+1.0% to +5.9% across four groups).

## 6. Statistical robustness

| Check | Result |
|---|---|
| Errors by match, day, or tournament | ± 0.56, ± 0.51, ± 0.54 points |
| Resampling matches 10,000 times | +1.6% to +3.8% (95%) |
| Resampling whole days | +1.7% to +3.7% (95%) |
| Days that made money | 16 of 19 |
| Matches that made money | 54%; median +$0.42, best +$29, worst −$16 |
| Deepest fall in the running total | $76 |

| Share of matches | Best ones made | Worst ones lost | Without both |
|---|---:|---:|---:|
| 5% (27) | $506 (70% of the total) | −$304 | +$520 |
| 10% (54) | $816 (113%) | −$509 | +$415 |
| 20% (108) | $1,228 (170%) | −$794 | +$288 |

- **Concentration:** the top 5% make 70% of the net profit, but the losers are nearly as large. With both ends removed the middle still makes money, so it doesn't rest on a few lucky matches.
- **By week:** +2.6%, +0.6%, +2.6%, +3.8%. The second week is a single day.
- **By US volume:** +0.3%, +1.7% and +3.5% for the quietest, middle and busiest thirds.
- **By volatility over the match:** +10.8% in the calmest third, +1.5% in the wildest, which holds 61% of the money. You only know this afterwards.
- **By time until US trading ended:** −5.1% ± 2.1 in the last 15 minutes. That is also only known afterwards.
- **By price levels ahead of us:** no steady pattern.

**How independent is the evidence?** Less than "out of sample" suggests.

- **Exploration (Dec 7-12)** is fully excluded here. About 50 settings were tried on it.
- **Dec 13-26 had already been used** by at least five earlier studies: both one-sided maker tests, the reversal test, the esports part of the order-flow study and the breakout study. When the rule was written we knew one-sided 3c quotes gained value within 5 minutes on those dates. The two-sided simulation was new, but its short-term gain was not a surprise.
- **Dec 2-6 was new for two-sided quoting** but not untouched: the first maker test had already picked 3c using those days.
- **Many experiments:** the registry had 82 entries before this audit. Allowing for that many tries raises the bar to about t 3.4. The base case, F2 and F3 clear it. F4, every version with a 1 s reaction plus harsh fills, and Dec 2-6 alone (t 2.3) don't.

## 7. Stress tests

| Stress | Pooled return | Comment |
|---|---:|---|
| 1 s reaction | +2.0% (t 3.7) | |
| 2 s reaction | +1.4% (t 2.7) | |
| 5 s reaction | +0.6% (t 1.1) | The edge is mostly gone |
| Half / a quarter of the fills | +2.9% / +3.2% | Same return, fewer dollars |
| Net limit 50 / 100 | +3.0% / +2.4% | Worst match −$45 / −$69 instead of −$16 |
| Cancels and price cuts take 3 s | +1.2% (t 2.2) | |
| 10% / 50% of cancels lost | +2.4% / +2.2% | Sent again at the next price change |
| Nothing we send arrives for 2 min each hour | +2.3% (t 4.1) | |
| The same, at each match's biggest move | +1.5% (t 2.7) | |
| 10 minutes at the biggest move | +0.9% (t 1.5) | A third of the profit left |
| Global's feed drops at the biggest move | +2.7% (t 4.6) | Quotes are pulled after 20 s |
| US buyers pay 1c / 2c / 3c less | +2.5% / +2.3% / +0.8% | At 3c, Dec 2-6 loses money |
| Together: 1 s, F3, 10% lost, 1c less | +1.0% (t 1.2) | About $9 a day |

- **Largest loss by design:** 20 net contracts at up to about 82c is about $16 a match. Losses on many matches at once would add up; the most ever held open was $100.
- **Jumps, outages and lost cancels** shrink the profit but don't cause a blow-up at this size, because the net limit holds. That relies on the limit working, including for fills we hear about late.

## 8. What history can't answer

1. **Would a real order of ours get these fills?** Queue position and other traders' reactions aren't in the data.
2. **Do others respond?** Someone can step 1c ahead of us, or pull back when we appear.
3. **How do real order changes behave?** We haven't seen how the exchange answers a price change, or whether that keeps our place in line.
4. **Late fills.** An order can fill while its cancel is in flight. The live code would currently miss a fill on an order it had already replaced. This must be fixed before any pilot.
5. **Does the premium last?** We have 19 days of data. Taker fee rebates end Dec 31, which could change how US buyers behave.
6. **A crowded or broken day:** a long exchange outage, a disputed result, or many matches losing together.
7. **Global's depth** near our prices.

## 9. Recommendation

1. **Run the existing forward test exactly as frozen.** It covers matches from Dec 28 and looks once, at 300 matches with a fill. This audit found no flaw that invalidates it.
2. **Read its result next to F3 and F4 with a 1 s reaction.** Show those as information only. They can't change its verdict.
3. **Don't fund it on this audit.** The remaining question is about real fills, and more history can't settle it.
4. **If it passes,** the next step to discuss is a very small real-order test that measures fills, not profit. Size and limits would be your decision. Fix the late-fill gap first.
5. **What should stop it:** a fail in the forward test, or real reactions slower than about 1 second.

## Reproducing this

Code is in `research/hedge_audit/`: `sim.py` (fill models and the rule for reading them), `build.py`, `stress.py`, `extra.py`, `report.py`. Full tables are in `archive/hedge_audit/`. Tests are in `tests/test_hedge_audit.py`, including one that checks the base simulator gives the same fills as the original.
