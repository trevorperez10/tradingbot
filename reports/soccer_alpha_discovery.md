# Soccer alpha discovery: what our own data shows

Dec 29 2026, corrected the same evening. Research only: every fill is simulated, no orders were sent, no trading code changed. Ideas came from our own data. Code: `research/soccer_alpha/`. Full outputs: `archive/soccer/alpha_*`.

## 1. Summary

**No soccer strategy is ready to trade. One lead is worth a forward test.** I scanned about 75,000 combinations on 1,483 Kalshi matches, froze the two best ideas, and tried them on matches they weren't found on.

| Rule (resting orders on Kalshi, 10 contracts) | Found on, Nov 24 - Dec 10 | Check, Oct 1 - Nov 20 | Final test, Dec 11 - 28 | Verdict |
|---|---|---|---|---|
| **A. Offer a longshot team** at 5 - 15c when the spread is 2c+ (value at the result) | +2.8c (t 3.1) | +2.0c (t 1.2) | not opened | **Fail** at the check |
| **B. Goal-safe dip:** bid 5c behind the best price, only where the next goal can't hurt us (value after 5 minutes) | +3.4c (t 3.2) | +4.7c (t 3.2) | +2.2c (t 1.85, p 0.065 against 0.05) | **Fail**, narrowly |

- **B's 5-minute value is at the middle price, which nobody pays you.** Closing at the real quote and paying the fee leaves +0.7c (t 0.8) on the check and test matches together. As frozen, it isn't worth trading.
- **The lead: the same order 8c behind.** On those matches it keeps +3.5c after paying to get out (t 3.2) and +8.6c at the result (t 2.5). Deeper is better at every step from 3c to 10c, and the same order on the side a goal *can* hurt loses 5.8c. But I singled out 8c after seeing the results, there are only 172 matches, and it makes about $1.30 - 3 a day at 10 contracts.
- **Correction:** the first version said +4.3c for the 8c order and +1.2c for the 5c one. Fills whose market had no quote within 15c five minutes later were closed at the final result instead of the poor quote you would really get.
- **A forward test of the 8c order is set up** (`dip_forward.py`): kick-offs from Dec 30 2026, 19:15 UTC, one look at 200 matches with a fill.
- **The most useful fact is about losses:** what ruins resting orders in soccer is goals. On the side the next goal can hurt, orders at the best price lose 3.7c; on the other side 0.5c.
- **Buying at the quoted price never worked:** 0 of 29,695 combinations showed a reliable gain after costs over 5 minutes.

## 2. What data we have, and its limits

**Already here (kept in `/var/tmp`, which macOS cleans; the small results are copied to `archive/soccer/`)**

| Source | Covers | Detail | Main limit |
|---|---|---|---|
| Kalshi market list | 287,678 soccer markets on 8,518 matches since Oct 1 2026, 7.1 billion contracts | 40+ market kinds, result, volume, open / close times, maker fee | "Kick-off" is 3 hours before the listed expiry, checked against the close |
| Kalshi one-minute bars (new) | All 1,483 usable matches Nov 24 - Dec 10: 47,431 markets, 8.7 million market-minutes, 99 leagues. Plus 700 random matches Oct 1 - Nov 20 (winner, main totals, both teams score, team goals) and all 1,145 matches Dec 11 - 28 (the market types the goals model prices) | Open / high / low / close of the bid, the ask and trades; volume; open interest; from 3 h before kick-off to the end | **No sizes at any price.** No order inside a minute. Only markets that ever traded |
| Kalshi hourly bars (new) | The same 1,483 matches from listing to kick-off | As above, by the hour | Early quotes are often stale |
| Kalshi trades | 493,426 taker orders on 762 matches (Oct 1 - Nov 20), more around goals | Exact time, price, size, which side took | A sample, uneven by market kind |
| Kalshi + Polymarket US order books | 399 matches, Dec 3 - 15 | Every change of the US top 5 levels, Kalshi's best price about once a second, 403,602 US trades with who took | US lists only winner and draw; stopped Dec 15 |
| Kalshi play-by-play | 6,450 matches: goals, cards; shots and fouls for about a quarter | Timed by the feed | 9 - 13% have a wrong or missing goal |
| football-data.co.uk | 22 leagues, several seasons: results, shots, corners, cards, closing odds | One row a match | No in-play data |

**We can work out ourselves:** score and match minute (from prices, using only the past), time since the last jump, a goals-model fair price for every market of a match, what the next goal would do to each price, spread, volatility, one-sided flow, open-interest change, kick-off hour, how many matches run at once.

**Missing, and it matters:** sizes on Kalshi's book, our place in a queue, any fill of our own, order changes inside a minute, soccer on Polymarket US after Dec 15, lineups and injuries with times.

**Quality.** 0 failed downloads. No missing quotes in the rows used. Markets that never traded are left out by the download (winner, both-teams and half markets under 1%, totals 2%, team goals 10%, exact scores 28%, players 40 - 63%). A resting order can only fill in a market that trades, so fills are unaffected;
buying results for exact scores and players are too kind.

**How the data was split (written down before downloading):** ideas were found on Nov 24 - Dec 10 (EXPLORE), checked on random matches from Oct 1 - Nov 20 (CHECK), and Dec 11 - 28 (TEST) was to stay closed unless a rule passed the check. Rule B did, so it was opened once, for B only. No match is in two parts.

## 3. What the prices look like

- **Before kick-off the prices are fair.** Ten minutes before the start, winner, totals, both-teams and handicap prices sit within about 1 - 3c of how often they happen, in every price band. Buying at the ask loses 2 - 3c almost everywhere, about the fee plus half the spread.
- **The spread is where the money goes.** Typical spread before the start: 1c in the main markets, 2c for exact scores, team goals and scorers, 10 - 11c for shots and assists. In play one minute in ten is 7c+ wide in totals and handicaps and 11 - 14c in many side markets.
- **No quote we could buy at was cheap after costs over 5 minutes:** 0 of 29,695 cells (one or two features at a time) reached t = 3. Median: -2.4 to -2.6c.
- **Resting orders lose too, by less:** median -1.1c. Whoever trades with us usually knows something, most often that a goal has just been scored.
- **League, day, hour, matches at the same time:** nothing that holds across both halves and several horizons.

## 4. Patterns we didn't expect

1. **Whether the next goal can hurt you decides almost everything for a resting order.** Orders at the best price on the side a goal can hurt lose 3.7c within 5 minutes (t -17, 65,042 fills). On the side it can't hurt they lose 0.5c. The same split shows in Polymarket US's draw markets. This is the clearest regularity in the data; alone it removes a loss, it doesn't make a profit.
2. **In a wide market a longshot team is priced too high.** With a 1c spread, teams at 5 - 15c win as often as priced (9.7c, won 9.4%). With a spread of 3c or more they are priced about 10c and win 6 - 7%. This became rule A.
3. **Deep dips on the safe side bounce, and more the deeper they go:** 2c behind +1c, 5c behind +3.4c, 8c behind +6c after 5 minutes. This became rule B.
4. **Middle prices jump around much more than chance** (899 of 6,947 cells beyond t = 3, against a median of 12 with signs shuffled), mostly quotes flickering in wide markets. None of it can be bought: the flicker is smaller than the spread.
5. **Real trades on Polymarket US** (kick-offs Dec 3 - 10): sellers who rested on a team at 5 - 15c kept +4.4c at the result (t 1.7), resting buyers of the same teams lost 4.8c (t -1.9). No fill model there, but partly the same matches as EXPLORE, so it supports the reading rather than confirming it.

## 5. Hypothesis ledger

"Cells" counts every group looked at, for each way of trading and before counting horizons (1, 5, 15, 60 minutes and the result). About 75,000 in all, many overlapping. With that many, a few t = 3 results appear by luck alone, so nothing found here counts until it passes on other matches.

| # | Hypothesis | Where the idea came from | Data | Cells | In EXPLORE | On other matches | Status |
|---|---|---|---|---|---|---|---|
| H1 | Offering a longshot team (5 - 15c) in a wide spread keeps money | Two-feature scan, resting orders | 1-minute bars | one of 34,182 | +2.8c at the result, t 3.1, 1,011 matches | CHECK: +2.0c (t 1.2, 449 matches) | Fail at CHECK; inconclusive |
| H2 | A deep bid on the side no goal can hurt bounces | Goals model + "who gets hurt" idea | Bars + model | ~45 designs, picked on 920 matches | +3.4c at 5 min (t 3.2); result +1.3c (t 0.4) | 511 later EXPLORE matches: +1.9c (t 1.1), result -2.5c; CHECK +4.7c (t 3.2), TEST +2.2c (t 1.85) | Fail at TEST; the 8c neighbour is a lead |
| H3 | Resting at the best price on the safe side pays | Follows from H2 | Bars | 28 | -0.5c (t -3.7) | Same split on Polymarket US | Rejected (smaller loss, no profit) |
| H4 | Quoting both sides around the goals model's fair price | Market-making idea | Bars + model | ~250 | -1.9 to -2.9c at 5 min | - | Rejected |
| H5 | Offers on "player to score" in the last hour | One-feature scan | Bars, 170 matches | part of 25,781 | Spread 2c+: +1.9c at 5 min (t 5.4), result +2.6c (t 1.4) | Not tested | Inconclusive |
| H6 | Any single feature predicts enough to buy at the ask | Scan | Bars | 13,853 | 0 cells t >= 3 at 5 min; 2 at the result | - | Rejected |
| H7 | Any pair of features does | Scan | Bars | 15,842 | 0 at 5 min; 7 at the result, all but one selling 2 - 6c longshots | Same family as H1 | Rejected as taker trades |
| H8 | Late draws at 65 - 85c are underpriced | Early sample | Bars | ~60 | Vanished with more matches (-0.1 to -3.6c) | - | Rejected |
| H9 | First-half favourites at 85 - 98c | Early sample | Bars | ~40 | -1.5 to +1c | - | Rejected |
| H10 | Late "under" is cheap | Early sample | Bars | ~40 | Middle price 4c off, +0.5 - 1c after the spread, t < 1 | - | Rejected |
| H11 | Selling a leading team at 50 - 75c after clock minute 96 | Drift scan | Bars | ~30 | +4 to +6c, t about 1.1 | Oct - Nov trades disagree | Inconclusive, likely noise |
| H12 | Handicaps at 20 - 35c are too dear before kick-off | Calibration | Bars | 44 | -0.1c after costs (t -0.1) | - | Rejected |
| H13 | Kick-off hour, weekday, league, matches at once | Segment scan | Bars | 1,365 | Resting 3 of 740 at 5 min, taker 0 of 625 | - | Rejected |
| H14 | Quotes hours or days before kick-off | Segment scan | Hourly bars | 13,193 | Taker 0 at 6 h, 2 of 11,567 at the result | - | Rejected |
| H15 | Large, small, chasing or lone trades say something | Trade scan | 493,426 trades | 540 | Takers lose 2 - 3c on exact scores and players; nothing pays after costs | - | Rejected |
| H16 | Following or fading price jumps | Event study | Bars | ~80 | 15c+ jumps drift on a little, 2 - 8c "jumps" are quote flicker | - | Rejected |
| H17 | Boosted trees find a mix we missed | Model | Bars | 12 models | Bought or sold at the quote: never positive. Best resting group +1.9c (t 1.4) | Trained on 898 matches, scored on the other 585 | Rejected |
| H18 | Resting before kick-off on Polymarket US | Trade flow | 403,602 US trades | ~200 | +0.4 - 0.5c a contract, t 13 - 27 | Needs first place in a queue of ~17-25,000 | Requires other data |

Earlier soccer tests, not repeated: always-on bids 1 - 4c under fair, the quiet minute after a goal (US and Kalshi), drift after goals, 1,265 quote cells, model-based value buys, locked-in pairs, already-scored players, selling exact scores, shots / corners / cards / fouls. All failed or are recorded as leads in `CLAUDE.md`.

## 6. Method

- **Rules first.** `PLAN.md` set the date split and pass bars before the download. The two rules in `study.py` were frozen (fingerprint in `experiments.toml`) before any CHECK price was built.
- **Fills.** A resting order is set at the close of a minute and stands for the whole next minute. It fills only if somebody traded *past* its price, which means every order waiting there was used up first, or if the other side's best price reached it (after a goal in a thin market the price can leap past an offer with no trade printed; leaving those out made H1 look 0.4c better, so the rule was tightened before the CHECK data was built). At most 10 contracts, and never more than traded in that minute when a trade filled it. A buyer pays the ask one minute after the signal.
- **Costs.** Taker fee 0.07 x price x (1 - price); Kalshi's own maker fee for each series (zero in most, 0.0175 x price x (1 - price) in the biggest).
- **Errors by match,** contracts pooled. Every feature uses only the past; a test changes the future prices and checks that no feature moves.
- **Placebos.** The other side of the same trade; random signs by match; for H1 buying instead of selling, for H2 the side a goal can hurt.
- **What this can't show.** Bars don't say how the price moved inside a minute, and no real order of ours has ever rested in these markets. Everything here is a *simulated fill*, the second-weakest kind of evidence we use.

## 7. Results

Cents a contract, errors by match, 10 contracts an order. "Sold" = closed at the real quote 5 minutes later, whatever the spread, taker fee paid.

**Rule A, longshot offers, held to the result**

| | EXPLORE (found here) | CHECK |
|---|---|---|
| Trades / matches / days | 3,142 / 1,011 / 17 | 1,715 / 449 / 51 (random sample) |
| Gross / fees / net | $883 / $2 / $881 | $337 / $1 / $336 |
| Return on money spent (95% range) | +3.2% (+1.2 to +5.2) | +2.3% (-1.8 to +5.6) |
| Average / median trade | +3.3% / +12.4% | +2.4% / +13.6% |
| Win rate (price implied) | 91% (88%) | 90% (88%) |
| Profit factor / largest fall | 1.36 / $129 | 1.22 / $186 |
| Most / average money tied up | $692 / $56 | $383 / $10 |
| Median time held / average spread | 0.7 h / 3.7c | 0.7 h / 4.0c |
| 1c worse / 2c worse | +1.8c / +0.8c | +1.0c / 0.0c |
| Without the best five matches | $758 | $158 |

**Rule B, goal-safe dip, 5c behind**

| | EXPLORE | CHECK | TEST |
|---|---|---|---|
| Fills / matches | 663 / 311 | 290 / 143 | 427 / 219 |
| 1 min / 5 min / 15 min / result | +3.6 / +3.4 / +2.8 / +1.3c | +4.1 / +4.7 / +7.2 / +6.9c | +3.7 / +2.2 / +0.8 / +1.7c |
| t at 5 minutes | 3.2 | 3.2 | 1.85 |
| Halves at 5 minutes | +3.8 / +2.9 | +3.2 / +6.2 | +1.7 / +3.0 |
| Sold after 5 minutes | +0.7c (t 0.7) | +1.5c (t 1.0) | +0.2c (t 0.1) |
| Set one minute late | +1.6c (t 1.3) | +2.8c (t 1.7) | -0.5c (t -0.4) |
| Same orders, side a goal can hurt | -3.8c (t -15) | -2.4c (t -7) | -3.9c (t -14) |
| Fills with a real trade past our price (250 sampled) | not sampled | 93% | 90% |

Held to the result, CHECK and TEST together: 717 trades, 362 matches, $2,571 bought, net $271 ($3.92 a day), return on money spent +10.5% +/- 6.7 (95% range -2.8 to +22.9), won 40% (price implied 36%), average trade +14%, median -100% (cheap contracts that mostly lose), profit factor 1.22, largest fall $101, at most $103 tied up, $86 without the best five matches.

**How deep? (CHECK + TEST, seen after the verdict)**

| Behind the best price | Sold after 5 min | Held to the result | Matches |
|---|---|---|---|
| 3c | -2.0c (t -3.5) | +0.3c (t 0.1) | 719 |
| 5c (the frozen rule) | +0.7c (t 0.8) | +3.8c (t 1.6) | 362 |
| 6c | +1.7c (t 1.8) | +5.3c (t 2.0) | 274 |
| **8c** | **+3.5c (t 3.2)** | **+8.6c (t 2.5)** | 172 |
| 10c | +6.1c (t 4.4) | +10.8c (t 2.6) | 119 |
| 12c | +7.5c (t 4.4) | +10.6c (t 2.0) | 82 |

The 8c order in each sample, valued at the middle price after 5 minutes: +5.6c (t 3.9), +6.3c (t 3.6), +6.5c (t 4.0). Without the best five matches the sold profit falls from $88 to $45.

**Splits** (by league, price, minute, market, spread) are in the output files. No league has enough matches to say anything. For A, minor leagues and thin markets look best, but market volume is only known afterwards. For B, the draw and team-goal markets did badly at the result in TEST (-22% and -34%), totals and both-teams-score well (+14% and +16%): too few matches to act on.

## 8. Ranked opportunities

### Promising

**1. Deep goal-safe dips (8c or more behind)**
- **Inefficiency:** a hurried seller pushes a price 8c+ below its last quote although nothing happened in the match.
- **Evidence:** +5.6 to +6.5c after 5 minutes in all three samples; steady gain with depth; the opposite side loses heavily.
- **Conditions:** Kalshi soccer, in play. Goals model fits within 2.5c, no 5c jump in the winner market for 5 minutes, no single goal can cost our side more than half a cent (over, both teams score, team goals, against a level draw or the current exact score). Order 8c behind the best price and 2c+ better than the model's price.
- **Why it might exist:** thin books in play; someone takes everything on offer, and makers refill within minutes. Sellers here can't be reacting to a goal, because a goal would raise the price.
- **Sample:** 472 fills on 311 matches; 172 matches outside EXPLORE.
- **Gross / net edge:** +6.4c at the middle price; +3.5c after spread and fee (95% range about +1.4 to +5.7c).
- **Confidence:** low to medium. The depth was chosen afterwards, and the frozen 5c version failed.
- **Out of sample:** consistent, but not a clean test.
- **Execution:** hard. Orders in many markets at once, re-priced every minute, pulled quickly after a jump.
- **Capital:** at most about $44 tied up in fills at 10 contracts. Resting orders also reserve money, which wasn't measured.
- **Capacity:** about $1.30 - 3 a day at 10 contracts, $6 - 15 at 50. Bids weren't recorded with sizes, so more is a guess. (CHECK was a sample of matches, so a full calendar gives somewhat more.)
- **Durability:** weak protection; any other bot bidding deep takes it.
- **Why it may fail:** we may only be filled when the seller knows something the model doesn't; one-minute bars hide the worst moments; possible selection.
- **Data that would help:** order book changes with sizes during matches; our own resting fills.

### Inconclusive

**2. Longshot teams in wide spreads (rule A)**
- **Inefficiency / evidence:** in a 3c+ spread, teams priced at 10c win 6 - 7%. +2.8c and +2.0c in two samples, but t 1.2 in the second.
- **Conditions:** in play, team at 5 - 15c, spread 2c+, offer at the best price, hold.
- **Mechanism:** people like cheap long shots, and few sellers bother in minor leagues.
- **Sample / edge:** 1,460 matches; net +2.3 to +3.2% of money spent.
- **Confidence / out of sample:** low; failed its check. Real Polymarket US trades lean the same way (+4.4c, t 1.7).
- **Execution, capital, capacity:** simple; about 88c tied up a contract; $7 - 52 a day at 10 contracts in the simulation.
- **Durability:** fair, if small markets stay thin.
- **Why it may fail:** gone in the second sample if fills are 2c worse; one loss of 88c wipes out seven or eight wins.
- **Data that would help:** more matches. About 1,300 with a fill would settle a true +2c at t 2.

**3. Offers on "player to score" in the last hour before kick-off**
- **Evidence:** +1.9c after 5 minutes (t 5.4, spread 2c+), +2.6c at the result (t 1.4), 161 matches, one sample.
- **Mechanism:** buyers arrive with the lineups. **Edge after costs:** closing within 5 minutes costs more than it makes; holding is unproven.
- **Confidence:** low. **Execution:** easy. **Capital / capacity:** small markets. **Durability:** unknown.
- **Why it may fail:** a player who starts is worth more, and we'd be selling to people who know the lineup.
- **Data that would help:** lineup times and another month of matches.

### Requires additional data

**4. Being early in the queue before kick-off (Polymarket US)**
- **Evidence:** orders that did trade kept +0.4 - 0.5c (t 13 - 27) in 399 matches. **Mechanism:** pay for waiting in a long line.
- **Why it isn't tradable now:** 17 - 25,000 contracts wait at the best price, and joining late earns nothing. We don't record soccer there, and we have no fills to learn our place in line from. **Confidence that it exists:** high; **that we could collect it:** low.

I stop at four: nothing else had enough behind it to rank.

## 9. Rejected

Buying at the quote on any one or two features; quoting both sides around a model price; resting at the best price on the safe side; late draws; first-half favourites; late "under"; handicaps before the start; kick-off hour, weekday, league; early quotes; trade size, chasing and lone trades; following or fading jumps; boosted trees. Rule A and the 5c version of rule B failed as fixed. Reasons are in section 5.

The most instructive failures: four ideas that looked good on the first 335 to 700 matches (late draws, first-half favourites, late under, handicaps) were gone by 1,483.

## 10. Data gaps

1. **Sizes and order changes on Kalshi during matches.** Without them we can't tell how much we could sell back after a dip. Our old recorder (`mmk_logger.py`) covered this until Dec 15, but it filled the server's disk, so it would need a slimmer version.
2. **Any real resting fill of ours.** This can't be simulated away.
3. **Lineup and injury times**, for idea 3.
4. **Soccer on Polymarket US.** Recording stopped Dec 15.
5. Bars can always be downloaded later for free, so a forward test needs no recorder.

## 11. Next experiments

1. **Forward test of the 8c dip: set up Dec 29 2026** (`dip_forward.py`, rule in its docstring). Main measure = sold at the real quote after 5 minutes. Kick-offs from Dec 30 2026, 19:15 UTC, one look at the first 200 matches with a fill. Five to eight matches a day get one, so about 25 - 40 days. A true +3.5c passes about nine times in ten, a true +2c about half the time. No orders, no new recording.
2. **Rule A again, only on new matches,** in the same download. Kick-offs Dec 11 - 28 were never looked at for rule A, but using them now would be a second try, so new matches are cleaner.
3. **If the dip passes:** record books for a few weeks to measure how much we could sell back, before any talk of real orders.

**What I would not do:** trade any of this now, or search these matches again. All of EXPLORE, CHECK and (for rule B) TEST are used up.
