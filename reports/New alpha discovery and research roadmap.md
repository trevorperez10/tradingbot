# New alpha discovery and research roadmap

December 29, 2026. Research only: no orders were sent, and no live setting, frozen rule or running service was changed.

**How to read the numbers.** Results are cents per contract or percent of money staked. ± is one standard error, and t is the result divided by that error: about 2 is suggestive, 3 is solid for a single test. "Held-back" means later games I didn't look at until the rule was written down. Each claim is marked:

- **[Fact]** counted directly from records.
- **[Pattern]** a statistical relationship, with its test.
- **[Guess]** an explanation or idea nobody has tested.

## 1. Executive summary

**The new finding is who is on the other side of our quotes.** Polymarket US's trade feed carries a field we had recorded and never used. It appears to separate traders connected directly to the exchange from people using the app or the public API.

| Our simulated hedged-quote fills, held-back matches (Dec 15-27, 250 matches) | Share of contracts | Worth 30 min later | At the result |
|---|---|---|---|
| Hit by ordinary traders | 74% | +3.3c | +3.1c |
| Hit by connected traders | 26% | -2.4c | -3.6c |
| **Difference** | | **+5.7c (t 4.3)** | **+6.6c (t 3.4)** |

So the strategy's whole simulated profit comes from ordinary traders, and about a quarter of its fills give part of it back. [Pattern, confirmed]

**We can partly see the bad fills coming.** A simple model using only what is visible beforehand ranks them well on held-back matches (0.76, where 0.5 is a coin flip and 1.0 is perfect). Avoiding them helped after 5 minutes (+2.1c, t 3.7) but not clearly after 30 (+0.7c, t 0.6), so **it failed the rule I set for it**. It is a strong lead, not a strategy.

**Update, later on December 29: experiments 1 and 2 were started.**

- **Experiment 2 (get in line early) failed.** All six versions lost.
- **Experiment 1 (dodge connected traders) is locked** and counts matches from December 31. Tried first on already-used matches, the filter earned about the same dollars from half the contracts. Those matches inspired the idea, so only the new ones can confirm it.

**What else came out:**

- **The easy money before games belongs to the front of the queue.** Before kickoff, resting orders keep about 0.2-0.5c a contract on 4-5 million contracts a day. An order that joins at the back loses 0.3-0.5c.
- **Selling Kalshi parlays looked excellent, then didn't hold.** Sellers kept 20% of what buyers paid on Dec 1-16 and 0% on Dec 17-27. After fees the true margin on different-game parlays is about 0.2c a contract.
- **Three more simple quoting and following ideas were rejected** (section 5).

**I did not find a second proven strategy.** What remains: the connected-trader test on matches not yet played, then same-game parlays with a proper correlation model.

## 2. What all earlier work says

The registry holds 101 experiments, seven added today, with at least 2,056 recorded variants. At that count, chance alone would produce about 100 "significant" results, so an unreplicated t of 2 means little here. The full table, with what each verdict settles, is in the appendix.

| Family | Best evidence | Verdict | Why |
|---|---|---|---|
| Hedged quotes, both teams, esports | Simulated: +2.5% ± 0.6 on 373 matches, +2.2% ± 1.0 on an earlier 320 | **Open.** Best supported | Ordinary buyers overpay. Real fills are untested |
| Buying Polymarket US when it lags global | Real money: +$46.74 over 788 matches this stage | **Open,** stops Dec 31 | The gap is real, but offers about 1 contract and lasts 0.2s. The rule assumes a fee rebate that ends Dec 31; the paper version falls from +3.2% to +0.9% without it |
| Kalshi lagging Polymarket | Real money: about break-even over 2.5 weeks | Rejected | Signals were partly noise in Polymarket's own price |
| One-sided resting quotes | Simulated: +1.8% ± 4.4 | Rejected at this size | Unpaired positions swing too much to show a profit |
| Same quotes on Kalshi | Simulated: -2.0% ± 0.5 on 383 matches | Rejected | Sellers there are ahead of global's price |
| Same quotes, other sports | Tennis +0.7% ± 0.4, the rest zero or worse | Rejected; tennis open | No sport reached its bar |
| Forecasting better than the market (weather, gas, crypto, indexes, mentions, CS2 ratings) | Market's price beat ours every time | Rejected | Public data is already in the price |
| Copying winning wallets | Skill is real, gone after 10-60 seconds | Rejected | Their edge is speed |
| Breakouts, order-flow signals | They predict 0.1c against a 2c cost | Rejected | Cost |
| Arbitrage across venues or brackets | $0-15 a day | Rejected | Frozen prices, thin size |
| Kalshi longshots, liquidity rewards | About 2c of bias | Rejected | Spread plus fee is as large |
| Stocks and funds (5 studies) | Closed-end funds beat their peers, not index funds | One lead | Decay after publication |

**Checked again today against the raw data:** the hedged-quote return (+2.67% ± 0.56 on 536 matches of the audit), its pairing rate (81%), and the overpayment by esports buyers all reproduce.

**Not settled for lack of data:** real resting fills; anything needing order-book depth on global (recording since Dec 28); tennis (recording stopped Dec 15); minor esports and darts (too few matches); stocks that were delisted.

## 3. Where the money is

### Who pays whom

What takers handed to resting orders on Polymarket US, valued 5 minutes later. [Fact for the flows, Pattern for the values]

| | Contracts | Resting side keeps | About, a day |
|---|---|---|---|
| **Esports** (24 days) | 545,000 a day | | |
| Ordinary taker, connected maker | 58% | +1.90c (t 12.9) | +$6,000 |
| Ordinary taker, ordinary maker | 28% | +0.86c (t 3.7) | +$1,300 |
| Connected taker, ordinary maker | 14% | -1.69c (t -5.3) | -$1,300 |
| **Other sports** (12 days) | 37.7 million a day | | |
| Ordinary taker, connected maker | 88% | +0.38c (t 5.7) | +$125,000 |
| Ordinary taker, ordinary maker | 5% | +0.39c (t 3.2) | +$7,700 |
| Connected taker, ordinary maker | 7% | -0.85c (t -4.0) | -$22,000 |

**Ordinary makers as a group earn about nothing in esports and lose in other sports.** What they gain from ordinary takers, connected takers take back. That is the clearest statement of our problem: a small maker has to avoid the second group.

These are 5-minute values. Held to the result they are the same sign but mostly too noisy to confirm, and in esports the 5-minute gain partly fades.

### The eight questions about overpaying

First half of the data unless marked confirmed. "Overpaying" is what an ordinary buyer paid above the leading venue's price.

1. **Is it concentrated?** By game, yes. Live esports 1.8c, other live sports 0.7c, before games 0.4c.
2. **At which prices?** It rises from 1.2c under 10c to about 2.0c between 35c and 90c.
3. **Does it change towards the start?** It is small before a game and larger once play begins.
4. **Is it predictable?** By game, yes: Valorant buyers overpay 0.56c more than the others (t 3.0, **confirmed**). College basketball before tip-off runs 0.61c above the NFL (t 18, **confirmed**). By team, no: a team's premium in one set of matches says nothing about the next (correlation -0.07 ± 0.08, 180 teams).
5. **On both teams?** Yes. Favourites are about 42-48% of buys. That is why quoting both sides works.
6. **At the extremes?** Smaller, and quoting there loses (section 5).
7. **Where does it disappear?** Against connected takers it reverses. On Kalshi and on wide spreads there is nothing to collect.
8. **Can we know before quoting?** The game, yes. Time of day looked useful (evenings 2.2c against 1.6c in the morning) but **vanished on held-back matches** (2.5c in both).

**Why would people overpay?** [Guess] They pay for immediacy in a live game, on a venue where many never see the global price. Valorant may simply have fewer people comparing prices.

### Toxic flow

- After the exchange-connected takers trade, the price keeps going their way. After ordinary takers, it doesn't. [Pattern, confirmed in both esports and other sports]
- What warns of one: a recent hit by another connected trader, a thin five-level book on our side, and a high share of them in this match so far.
- Pausing after being hit by one doesn't help. The damage is inside the same burst.
- Two simple cut-offs (thin book, high share) helped +4.1c in the first half and only +1.5c (t 1.1) on held-back matches: **failed**.
- **The public trade feed leaves some trades out.** The exchange's volume counter ran a median 1.46 times the feed's total across 27 esports markets, more where connected traders are active. [Fact] Trades between two connected members are probably what's missing. [Guess]

### Inventory and capital

From 536 matches of simulated fills. [Pattern, simulated]

| Quote opened at | Paired later | Return per contract |
|---|---|---|
| 35-65c | 87-88% | +2.5 to +3.9c |
| 65-80c | lower | +0.15c |

- 81% of contracts pair, half within 7 minutes and 90% within 49. Pairs earned $946, leftovers lost $224.
- A position still unpaired after 15-30 minutes is worth about -2c and doesn't recover on average.
- Matches are independent of each other, so running more at once does smooth results. Capital isn't the limit at this size (about $300).

### Competition

- A new best bid with room above it is beaten within 1 second 40% of the time, and within a minute 83%.
- Connected makers rest 58% of esports contracts and 88% elsewhere.
- So being first in line for long isn't realistic in live play. Being choosy might be.

Polymarket US shows no trader identities, so nothing finer than these groups can be studied. Global wallets are public and were covered by the copy-trading work.

## 4. Data we have

| Data | Covers | Good for | Limits |
|---|---|---|---|
| Polymarket US + global, every price change and trade (`mm.db`) | Esports, Dec 2 on, still recording | All esports questions, with trader labels | Matches from Dec 28 are reserved for frozen tests |
| Polymarket US + Kalshi, all sports (`mmk.db`, 24.7 GB) | Dec 3-15 | Queue and pre-game questions, 8 sports | 12 days; Kalshi read about once a second |
| Global order-book depth (`depth.db`) | Esports, since Dec 28 | Early warning of price moves | Too new |
| Kalshi parlay trades, results and leg prices | 150 random 10-second windows, Dec 1-28 | Parlay margins | Only quotes that won; leg prices by the minute |
| Our own orders and fills | Nov 28 on | Real fill rates for buying, labels of our own orders | No resting orders |
| Global wallets, Kalshi lag quotes, tennis (archived) | Aug - Dec | Past studies | Raw folders for several older studies are gone; their reports remain |

**The label is an inference.** The exchange doesn't document it. Evidence for it: all 1,365 of our own API fills carry a label, the unlabelled value never appears on ours, and it appears on both sides of only 1 trade in 4.2 million.

**Data handling, in full.** Splits were set before looking: esports before / after Dec 15, sports before / after Dec 9, parlays before / after Dec 17. While comparing the volume counter with the feed I read the trade *sizes* of one Dota 2 match from the reserved period, never its prices or result.

## 5. What I tested today

| # | Question | Tried | First half | Held-back | Verdict |
|---|---|---|---|---|---|
| P1 | Do resting orders win against ordinary takers and lose to connected ones? | 1 | +1.4c / -1.9c | +1.5c (t 9.7) / -1.2c (t -6.4) | **Confirmed** |
| P2 | Does our simulated profit split the same way? | 1 | +6.5c (t 5.4) | +5.7c (t 4.3) | **Confirmed** |
| P3 | Do two simple cut-offs help? | 6 | +4.1c (t 3.1) | +1.5c (t 1.1) | Failed |
| P4 | Does a model that predicts connected hits help? | 2 | ranks 0.72 | ranks 0.76; +0.7c at 30 min (t 0.6) | Failed; lead |
| M1 | Do evening buyers overpay more? | 1 | +0.7c (t 5.4) | 0.0c | Failed |
| M2-M4 | Valorant; college basketball before tip-off (premium, and what resting orders keep) | 3 | all positive | +0.56c, +0.61c, +0.50c | **Confirmed** |
| C1-C2 | Do parlay sellers profit on different games? | 1, after about 60 cuts | +19.7% (t 6.5) | +0.0% ± 7.7% | Failed |
| - | Quote inside wide spreads | 24 | -0.9 to -2.3c | not used | Rejected |
| - | Rest at 95-99c on near-certain sides | 8 | -0.3 to -0.4c, about 90% run over | not used | Rejected |
| - | Follow labelled traders half a second later | 24 | all 24 lose | not used | Rejected |
| - | Get in line 1-3c behind, hours before a game | 6 | -0.2 to -0.6c | not used | Failed |
| - | Join the best price on both teams before a game | 4 | -0.3 to -0.5c (t -7 to -11) | not used | Rejected |

Beyond these I looked at well over 100 descriptive slices (price, time, spread, depth, sport). Treat any single one as a hint.

**A mistake worth recording.** The first version of the prediction model scored 0.85. That was a leak: one feature could see the order it was predicting. Fixed, it scored 0.72, and a test now guards it.

### The parlay result

Parlays ("combos") were 19% of Kalshi's trades in the sample. [Fact] Per contract, trades capped at $50 of the seller's money:

| | Price above independent legs | Seller's fee | Left | Kept at the result |
|---|---|---|---|---|
| Different games | 0.42c | 0.26c | 0.16c | +0.9c ± 0.5 |
| Same game | 1.52c | 0.22c | 1.30c | +0.7c ± 0.6 |

- For different games, 0.16c is about +0.2% on the money the seller locks up. The strong first half was mostly luck: the daily result swings by 18% while the margin is about 3%.
- For the same game, the 1.3c isn't all profit. Legs in one game move together, so the parlay really is worth more than independent legs. How much more is the open question.
- The seller's fee is charged at the maker rate ([Kalshi's filing](https://www.cftc.gov/filings/orgrules/rules0712269458.pdf)). I used half the taker rate, a third-party figure I couldn't confirm.
- Winning quotes only: a small seller tends to win the parlays others priced better. One firm reportedly [lost about $185,000 on a single run](https://www.covers.com/industry/prediction-market-parlays-market-makers-rfq-problems-profit-potential-october-2026).

### The pre-game result

Resting orders before college basketball keep 0.50c after 5 minutes (t 36, confirmed), about the full half-spread. Joining behind the queue gets those fills only when the price is about to drop through: 53% of simulated fills are of that kind. Outside college basketball, ordinary makers keep about zero after 5 minutes too, so nearly all of the $8,500-13,000 a day goes to connected makers.

## 6. Map of inefficiencies

| Inefficiency | Size | Who gets it now | Can we? |
|---|---|---|---|
| Ordinary esports buyers overpay | ~$7,300 a day | Mostly connected makers | Yes in simulation, by quoting both teams |
| Connected takers pick off ordinary makers in esports | ~$1,300 a day | Connected takers | **Avoidable cost. New today** |
| Pre-game spread, all sports | ~$8,500-13,000 a day | Front of the queue | No. Joining late and resting early both lose |
| Ordinary takers in other sports, live and pre-game | ~$130,000 a day | Connected makers | No rule of ours has worked there |
| Same-game parlays | 1.3c a contract before correlation | Professional quoters | Unknown |
| Different-game parlays | ~0.2c a contract | Professional quoters | No |
| Polymarket US lagging global | 1.3% of esports contracts | A few bots, us | Barely, and less without the rebate |
| Longshot bias | ~2c | Spread and fees | No |

## 7. The five best hypotheses

Scores run 1 (poor) to 5 (good). They are judgments, not measurements. For competition and difficulty, 5 means little competition and easy to build.

| Rank | Hypothesis | Evidence | Net edge | Novelty | Competition | Data | Capital use | Capacity | Ease | Durability | Total |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | Dodge connected takers | 4 | 3 | 5 | 3 | 5 | 5 | 2 | 4 | 3 | **34** |
| 2 | Arrive early in the pre-game queue | 2 | 2 | 4 | 2 | 5 | 4 | 5 | 3 | 3 | **30** |
| 3 | Go where buyers overpay most | 3 | 3 | 3 | 4 | 3 | 4 | 1 | 4 | 3 | **28** |
| 4 | Same-game parlays with real correlation | 2 | 3 | 5 | 2 | 3 | 1 | 4 | 1 | 3 | **24** |
| 5 | Tennis quotes, filtered by trader type | 2 | 2 | 3 | 2 | 2 | 4 | 4 | 3 | 2 | **24** |

### 1. Dodge connected takers

- **Hypothesis:** pulling a hedged quote when the model says a connected trader is likely to hit it raises profit per contract.
- **Why:** they trade on information we get late. Ordinary traders don't.
- **For:** the split is confirmed twice (P1, P2), and hits are predictable on held-back matches. **Against:** P4 missed its bar at 30 minutes. The label is inferred, and these fills had already been cut twice.
- **Data:** esports, Dec 2-27: 554 matches in the first half, 323 held back.
- **New because:** earlier filters used prices and book size. None knew who was trading.
- **Logic:** same frozen quotes. Score each quote on every change, pull above the first-half median, restore below it.
- **Assumptions:** 0.25s to react, back of the queue, no maker fee, 10 contracts a quote. **Capital** about $300. **Capacity** is small: roughly half the contracts of a strategy simulated at $36 a day.
- **Confounders:** the model may just find quiet matches, so compare on the same matches only.
- **Fails if:** connected traders change behaviour, the exchange drops the field, or pulling costs more pairs than it saves.
- **Smallest test:** experiment 1 below.

### 2. Arrive early in the pre-game queue (tested the same day: failed)

- **Hypothesis:** an order placed before a price level becomes busy earns part of the half-cent that late arrivals miss.
- **Why:** before a game there is little news, so what matters is place in line, not information.
- **For:** the resting side's half-cent is confirmed. Ordinary makers did earn +0.45c (t 14.6) in college basketball in the first half. **Against:** joining the back loses, short queues at the best price didn't rescue it, and ordinary makers elsewhere earn about zero.
- **Data:** 8 sports, Dec 3-15. **New because:** all our quote tests were in live play or joined the current best price.
- **Logic:** hours before the start, rest on both teams one to three cents behind the best price and never move. Pull everything a minute before the start.
- **Assumptions:** queue counted from the five recorded levels, no maker fee, unpaired contracts held to the result. **Capital:** each pair locks about $1 until the game ends. **Capacity** is large.
- **Fails if:** deeper orders fill only on news (injuries, line moves), which is the most likely outcome.
- **Smallest test:** experiment 2 below.

### 3. Go where buyers overpay most

- **Hypothesis:** hedged quotes earn more in games with a small, less price-aware crowd: Valorant now, then minor esports.
- **For:** Valorant's higher premium is confirmed. Simulated hedged quotes earned +4.8c there and +4.4c in Dota 2, against +1.1c in CS2. **Against:** those splits were seen after the fact, and volume is thin.
- **Data:** esports, Dec 2-27. Minor esports have almost no sub-second data. **New because:** the frozen strategy treats all games alike.
- **Logic:** unchanged quotes, more size where the past premium is higher. **Capital** under $300. **Capacity** is the smallest of the five.
- **Fails if:** the premium only reflects wider spreads, or few matches are listed.
- **Smallest test:** split the already-frozen forward test by game at its one look. No extra work or data.

### 4. Same-game parlays with real correlation

- **Hypothesis:** buyers of same-game parlays pay more than the legs' true joint chance.
- **For:** prices sit 14% above independent legs, and sellers kept +8.3% ± 5.2% over 27 days. **Against:** the periods disagree (-0.2%, then +16%), correlation is unmeasured, and professionals quote within seconds.
- **Data:** 31,087 trades with leg prices, Dec 1-28. **New because:** every earlier Kalshi study left parlays out.
- **Logic:** [quotes are requested and answered privately](https://docs.kalshi.com/getting_started/rfqs.md). Answer only when the asked price beats a correlation-adjusted fair value by the fee plus a margin.
- **Assumptions:** we win some requests at the going price, which nothing here shows. **Capital use is poor:** the seller locks the full payout, and one bad night can hit many parlays at once.
- **Fails if:** measured correlation explains the premium.
- **Smallest test:** experiment 3 below.

### 5. Tennis quotes, filtered by trader type

- **Hypothesis:** the unproven tennis lead (bids on both players 4c under the lower of two venues) works once connected takers are avoided.
- **For:** the lead was positive in both halves (+5.3%, then +1.3% ± 1.4), and connected takers cost makers 0.85c in sports overall. **Against:** tennis is the one sport where the pre-game half-cent fades, and every recorded match is used up.
- **Data:** 1,802 markets, Dec 3-15, all used. **New because:** of the filter only, so this is the least original of the five.
- **Logic and assumptions:** as the frozen tennis rule, plus the pull from hypothesis 1. **Capital** under $300.
- **Fails if:** the edge was chosen by luck from about 80 designs.
- **Smallest test:** needs a new recording of about 4 weeks. Only worth starting if hypothesis 1 passes.

## 8. Three experiments

None sends an order. Experiments 1 and 2 are written up below as proposed, followed by what happened.

### Experiment 1: does dodging connected takers pay on future matches?

| | |
|---|---|
| Question | On the same matches, do hedged quotes with the filter earn more per contract than without it? |
| Data | The esports recording already running. Matches starting from Dec 31 |
| Design | Model weights and cut-off frozen as fitted on matches before Dec 15. Simulate the frozen quotes with and without the pull |
| Baseline | The frozen 3c rule, plus a placebo that pulls the same share of quotes at random |
| Split | Fit before Dec 15. Everything since is spent. One look at 300 new matches |
| Success | 5-minute difference with t of at least 2, positive at 30 minutes and at the result, better than the placebo, and dollars a day no worse than 80% of the baseline |
| Failure | Anything else. No second version on the same matches |
| Needs | No new logging. The trader labels are already saved |
| Time | A few minutes of my time to freeze it. About 300 matches: mid-January at the usual pace, up to Jan 31 at the holiday pace |

The 5-minute measure leads because, at today's error sizes, 300 matches can detect a gain of about 0.6c a contract there. At the result they would need roughly three times that. The look should happen together with the two frozen forward tests, so none is read early.

**Status: locked on December 29** (`dodge_forward.py`, fingerprint 414520ff). Two changes from the plan: the filter now scores every resting quote rather than each fill, and it must beat the placebo with t of at least 2.

Before locking it, I ran it on matches already used. Gain over the unchanged rule, in points of return, on Dec 15-26 matches the model wasn't fitted to (252 matches):

| | 5 min | 30 min | At the result |
|---|---|---|---|
| Filter | +2.5 (t 4.1) | +3.2 (t 3.0) | +3.1 (t 3.1) |
| Filter, everything 1 second late | +2.3 (t 3.4) | +3.0 (t 2.5) | +2.5 (t 2.5) |
| Placebo, same time away at the wrong moments | +0.2 (t 0.5) | +0.1 (t 0.2) | +0.2 (t 0.4) |

- Connected traders fell from 26% to 11% of its contracts. Dollars a day were about the same ($36 against $33) from half the contracts.
- **Why this isn't proof:** the idea came from these matches' fills. The first half of them gained nothing at 5 minutes, the second +4.4 points.
- It sends about 40-65% more requests, which matters for the exchange's limit.

### Experiment 2: is there money in arriving early?

| | |
|---|---|
| Question | Do orders rested 1-3c behind the best price, hours before a game, earn anything? |
| Data | `mmk.db`, already on the laptop: five levels of the book, every trade, Dec 3-15 |
| Design | Three distances by two start times (6 hours, 2 hours), both teams, never moved. Six variants, all reported |
| Baseline | Joining the best price (already measured: -0.3 to -0.5c) |
| Split | Choose on games before Dec 9, one look at Dec 9-15. **Those later games' pre-game trades were already summarised today,** so a pass must repeat on new data |
| Success | At least +0.3c just before the start with t of at least 3, not negative at the result, positive without the best sport |
| Failure | Zero or less at every distance in the first half. Then the held-back games stay unused |
| Needs | No new data. A pass would need all-sports recording again: about 2.3 GB a day, too much for the server as it stands, so record pre-game hours only |
| Time | Minutes, in one session |

**Result: FAIL** (`early.py`, fingerprint ae92debb). Every version lost on the earlier games, so the later ones were never read.

| Behind the best price | Placed 6 hours before | Placed 2 hours before |
|---|---|---|
| 1c | -0.46c (t -4.8) | -0.55c (t -5.0) |
| 2c | -0.40c (t -2.8) | -0.47c (t -2.6) |
| 3c | -0.18c (t -0.8) | -0.31c (t -1.1) |

Cents a contract against the price just before the start. About 60-70% of contracts were filled only because the price fell through the bid, and few were paired (7-17%). An early place in line doesn't help when the order waits behind the market: it mostly fills on bad news.

### Experiment 3: are same-game parlays overpriced after correlation?

| | |
|---|---|
| Question | How much of the 14% premium is real correlation? |
| Data | Kalshi's public trades, results and leg prices |
| Design | Two- and three-leg parlays in one game. Estimate the joint chance for each pair type (such as team wins with total over) from settled games, then price later parlays |
| Baseline | Independent legs, and the parlay's own traded price |
| Split | Fit on Dec 1-28, which is all spent. Test on random windows from Dec 30 to Jan 26 |
| Success | Price above the correlated value by more than twice the fee, with t of at least 3 by day, and positive at the result |
| Failure | The correlated value explains the premium, or no pair type has 300 settled examples |
| Needs | Public data only. **If it passes,** the next step would be logging, read-only: every quote request, its legs, time and size, our would-be price, and whether it traded and at what price. That shows whether we could win at all, and needs your existing Kalshi key |
| Time | About 20 minutes of downloads and fitting for each batch. Four weeks of calendar time for the test |

## 9. Roadmap

| When | What | Decision |
|---|---|---|
| Done Dec 29 | Experiment 1 locked, experiment 2 run | Hypothesis 2 dropped |
| Jan 1 | The real-money bot stops by itself as the rebate ends | Review its results |
| Mid-January to Jan 31 | One look at the hedged-quote forward test, the pause test and experiment 1, together | If the forward test fails, hypotheses 1, 3 and 5 lose their base |
| Late January | Experiment 3's test. A first study of global depth | Whether to log parlay requests |
| After a pass | Real resting orders at the smallest size | Yours alone. Simulation can't settle fills |

**What would change my mind.** If the forward test fails, the esports maker idea is probably finished, whatever today's labels show. If it passes and experiment 1 passes too, the next dollar of effort belongs in a tiny real-fill test, not in more backtests.

## 10. What is known, and how well

- **Facts:** the trader field exists and splits esports flow about 86 / 14 by taker. The feed omits some volume. Parlays were 19% of sampled Kalshi trades. New best bids are quickly beaten.
- **Statistical relationships, confirmed on later data:** resting orders beat ordinary takers and lose to connected ones. Simulated hedged-quote profit splits the same way. Valorant and college basketball premiums persist.
- **Statistical relationships, not confirmed:** avoiding predicted hits raises profit. Quotes opened at 35-65c are better. Same-game parlays are overpriced.
- **Speculation:** what the label means, why people overpay.
- **Never tested by anything here:** whether a real resting order of ours gets the fills the simulation gives it.

## 11. Reproducing this

Scripts are in `research/alpha_discovery/`, tests in `tests/test_alpha_discovery.py`, and rules are fingerprinted in `experiments.toml`.

| Script | Does |
|---|---|
| `panel.py` | Builds one row per trade with labels, books and later prices |
| `who.py`, `before.py`, `demand.py`, `pool.py`, `hidden.py` | Descriptive tables |
| `our_fills.py`, `predict_pro.py`, `confirm.py`, `confirm_map.py` | Labels on our fills, the model, and the held-back checks |
| `inside.py`, `late.py`, `follow.py`, `pregame.py`, `early.py` | Rejected ideas |
| `dodge.py`, `dodge_forward.py`, `dodge_model.json` | The filter and its locked forward test |
| `combos_fetch.py`, `combos.py`, `combos_check.py`, `combos_fee.py` | Kalshi parlays |
| `inventory.py` | The appendix |

Intermediate data sits in `/var/tmp/alpha` (1.8 GB), which macOS may clean. The sources are `archive/mmk.db.gz` and the server's `mm.db`.

## Appendix: every registered experiment

"What it settles" is my reading: whether the data were good enough to reject the idea, or whether it is still open.

| Experiment | Markets | Evidence | Tried | Verdict | What it settles | Result |
|---|---|---|---|---|---|---|
| Kalshi in-play prints below the Polymarket price, 90 days (`kalshi_lag_backtest_90d`) | kalshi, polymarket | backtest |  | lead | settled by the forward tests | In-play 0-4% below Polymarket paid +2.4% / +6.8% at 2s (t 2.5 / 3.9); bigger gaps ~0. Prints are asks someone took, so it needed a forward test. |
| Who moves after a lag signal; is it a favourite bias (`kalshi_lag_diagnostics`) | kalshi, polymarket | descriptive |  | descriptive | describes, no verdict | Kalshi closes 60-75% of the gap; favourites 65-85% at 1-4% cheaper +4.1% (t 2.2); underdogs lose at every gap. |
| Lag bot paper trades (lagtrader.py), rules since Nov 12 (`kalshi_lag_paper`) | kalshi, polymarket | paper |  | stopped | settled | Retired Dec 6 (user's decision, server disk): replay +0.7% (t 0.57) on 516 matches since Nov 23; forward test failed. Data in archive/lag_trades.db.gz. |
| Lag bot shadow orders (shadow.py) (`kalshi_lag_shadow`) | kalshi | shadow |  | stopped | settled | Simulated IOC fills against production books for every signal; ~80% fill rate in Nov. |
| Lag bot tiny real-money stage (`kalshi_lag_real`) | kalshi | real |  | stopped | settled: about break-even | Stopped for good by the $0 total-loss floor at -$1.58 settled since Nov 16; the user decided to leave it stopped. |
| Follow-up replay grid: band, match cap, hold (`kalshi_lag_followup_grid`) | kalshi, polymarket | simulated fills | 8 | not supported | settled | In-sample every effect small, t ~0; hold30s alone worse (-4.6%). Live rules unchanged. |
| Skip sides Polymarket rates under 35% (`kalshi_lag_underdog_floor`) | kalshi, polymarket | simulated fills |  | lead | settled: strategy retired | Underdogs won 7% vs 24% priced; every ask -24% (t -2.5); adopted live Nov 12 on in-sample evidence. |
| Frozen forward test: A skip sides under 50%, B skip gaps over 3% (`kalshi_lag_forward_ab`) | kalshi, polymarket | simulated fills | 2 | fail | settled | Both FAIL at the 150th settled match (to Nov 26 13:00 UTC): the every-ask buys they remove made money (A +46.7%, B +74.5%, t < 1.3). Same on all 516 matches to Dec 4. Live rules unchanged. |
| Wait-and-recheck filter on 90 days (`kalshi_lag_wait_recheck_90d`) | kalshi, polymarket | backtest |  | pass not replicated | settled | Passed its rule on history (kept +10.3%, t 3.6) but didn't replicate on live matches (paper -3.8% vs +2.0%). |
| Retune / pivot search: static taker cells, linear model, maker variants (`kalshi_lag_retune_search`) | kalshi, polymarket | backtest | 65 | fail | settled | 41 taker cells none at train t >= 3; linear model FAIL; 24 maker variants lose in-play. Nothing passed. |
| History vs live disagreement (`kalshi_prints_vs_quotes`) | kalshi, polymarket | descriptive |  | void | void | Pre-set verdict used biased equal weighting and is void; unbiased, first $20 of each match +0.8% +/- 1.5. |
| Sizing study for the Kalshi lag bot (`kalshi_lag_sizing`) | kalshi | simulated fills |  | not supported | settled | Keep quarter Kelly; every rule lost in test; no first-signal effect. |
| Per-map version of the lag backtest (`kalshi_lag_per_map`) | kalshi, polymarket | backtest |  | not supported | settled | Map +0.7% (t 0.41) vs match +2.2% (t 1.06) on the live rules; not better. |
| Does the match price lag map results / map prices (`maps_vs_match`) | kalshi, polymarket | backtest |  | not supported | settled | Kalshi pick train +10.0% -> test -4.1%; Polymarket +4.2% -> +4.8% (t 1.1). First run's pass was selection-biased. |
| Pre-match maker on Kalshi, tennis and esports (`kalshi_prematch_maker`) | kalshi, polymarket | backtest |  | not supported | settled | Tennis every variant loses; esports pick train +6.4% -> test -1.3%. |
| Kalshi liquidity rewards vs pick-off losses (`kalshi_liquidity_rewards`) | kalshi | backtest |  | fail | settled | Rewards roughly cancel pick-offs; the 'quiet third' passed only by look-ahead, loses chosen on week 1. |
| Maker variants on 90 days (Polymarket- or Kalshi-anchored) (`kalshi_maker_90d`) | kalshi, polymarket | backtest | 24 | fail | settled | In-play loses 1-6% on history, 8-13% live. |
| Same-match hedging and Kalshi + global Polymarket arbitrage (`kalshi_hedging_arb`) | kalshi, polymarket | descriptive |  | not supported | settled | Kalshi-only pairs vanish after fees; cross-venue ~$160/day upper bound, global not open to US persons. |
| Lag bot capacity by bankroll (`kalshi_capacity`) | kalshi | simulated fills |  | descriptive | describes, no verdict | Books cap deployment around $5-10k a day. |
| Live game-state feeds (`esports_feed_study`) | polymarket, kalshi | descriptive |  | not supported | settled | Free feeds carry the spectator delay; undelayed data is licensed to sportsbooks. No-go at this scale. |
| Copy Polymarket esports wallets as a taker on Kalshi (`copy_trading_esports`) | polymarket, kalshi | backtest |  | fail | settled | Picked wallets beat the field by ~12.5 points but net -0.6% to -1.1% after costs; edge shrinking. |
| Copy Polymarket tennis wallets (`copy_trading_tennis`) | polymarket | backtest |  | fail | settled | Picked wallets negative before costs (-1.3% to -2.3%). |
| Tennis version of the lag backtest (`tennis_lag_backtest`) | kalshi, polymarket | backtest |  | not supported | settled | Every gap band loses (live rules -2.3%, t -2.7): Kalshi is right, Polymarket stale. |
| Kalshi tennis favourites win +4-5% (`tennis_favourites_backtest`) | kalshi | backtest |  | retracted | retracted | Artifact of a partial download whose failures correlated with outcomes. |
| Kalshi tennis favourites paper trader (`tennis_favourites_forward`) | kalshi | paper |  | stopped | void with the result it was built on | Built on the retracted result; service stopped Nov 25 with the user's OK before its 14-day look. |
| Other Kalshi tennis approaches (momentum, maker side, reverse lag, pre-match 90-97c) (`tennis_other_approaches`) | kalshi, polymarket | backtest |  | not supported | settled | Pre-match 90-97c passed dollar-weighted but loses equal-weighted (informed flow); rest negative or t < 1. |
| Pre-match 90-97c with 5+ prints in 10 min (`tennis_informed_flow`) | kalshi | backtest |  | lead | open: seen after the fact, never recorded live | Post-hoc: won 98.7-100% at ~93c; never tested forward (needs a live trade-tape log). |
| Polymarket US vs global 1-minute history (`pmus_backtest`) | polymarket_us, polymarket | backtest |  | lead | settled by the live price log | +2.8% / +4.7% at 60 / 70s offsets; rises with offset (look-ahead risk); worth logging live, nothing more. |
| Value left 60s after a gap fill (frozen rule) (`pmus_price_rule`) | polymarket_us, polymarket | price log | 1 | pass | settled for prices, not for results | Look 1 PASS: +6.94% +/- 1.04% (t 6.71), 1,807 buys, 177 matches. Price evidence only, not match results. |
| Paper account: every filled gap held to the result (frozen) (`pmus_paper_hold`) | polymarket_us | paper | 1 | collecting | open: running to 1,000 matches or day 60 | Undecided: +$513 on 734 settled matches (+3.2% +/- 2.5; +0.9% +/- 2.5 at the full fee) on Dec 26; last look at 1,000 matches or day 60. |
| Quick-sell account: sell at the US bid after ~3 min (frozen) (`pmus_quick_sell`) | polymarket_us | paper |  | fail | settled | FAIL by its rule; the bid minus the price paid only covers the two fees. |
| Cut-losers account (frozen) (`pmus_cut_losers`) | polymarket_us | paper | 6 | fail | settled | FAIL by its rule (seen Dec 6): -$27.56 on 352 matches (-0.3% +/- 2.4). Picked from six policies on 30 matches; the backtest also said no. |
| Cut-losers on history (`pmus_cut_backtest`) | polymarket_us, polymarket | backtest |  | not supported | settled | HOLD +3.1%, CUT -2.3% (t -4.6): cutting sells into the spread. |
| Stop-losses on history (`pmus_stop_backtest`) | polymarket_us, polymarket | backtest | 4 | not supported | settled | Every stop 2.6-5.3 points below HOLD. |
| Fixed-price floors on history (`pmus_floor_backtest`) | polymarket_us, polymarket | backtest | 4 | not supported | settled | Every floor below HOLD; sides touching a floor won about what the price said. |
| Per-match cap on history (`pmus_cap_backtest`) | polymarket_us, polymarket | backtest |  | descriptive | describes, no verdict | First buys of a match earn the most per dollar (seen, not tested); losses bounded by the cap. |
| The US-follows-global gap in other sports (`pmus_other_sports`) | polymarket_us, polymarket | backtest |  | not supported | settled | Esports control +3.5% (t 3.75); every other sport negative or t < 1. |
| The gap in niche leagues (`pmus_niche_leagues`) | polymarket_us, polymarket | backtest |  | not supported | open for minor esports and darts (few, thin matches) | No lead; minor esports and darts positive but concentrated in a few stale matches. |
| The gap in soccer (three-way) (`pmus_soccer`) | polymarket_us, polymarket | backtest |  | not supported | settled | -0.6% +/- 2.3 (1,399 matches); US is the more accurate venue. |
| Why esports and not other sports (`pmus_why_esports`) | polymarket_us, polymarket | backtest |  | descriptive | describes, no verdict | The US price catches up only where global is the informed venue (esports 17% of the close at 15 min). |
| Pre-match gaps on history (`pmus_prematch_backtest`) | polymarket_us, polymarket | backtest |  | pass | open: history has no sizes, paper test running | PASS +9.1% (t 6.7); about half the profit is gaps over 50% (likely thin early quotes); <= 20% gaps +3.6% (t 2.5). |
| Pre-match paper account (frozen) (`pmus_prematch_paper`) | polymarket_us | paper | 1 | collecting | open: running | Looks at 150 / 300 / 500 settled matches; +$90 on 261 matches (+2.6% +/- 8.3; +0.1% at the full fee) on Dec 26. |
| Resting bids on Polymarket US at 1.5s re-quotes, on the price log (`pmus_maker_history`) | polymarket_us, polymarket | simulated fills |  | not supported | settled | Fills adversely selected: negative markouts at every offset up to 4c; train pick -> test -2.3%. |
| Resting bids priced off global, sub-second log (frozen) (`pmus_maker_subsecond`) | polymarket_us, polymarket | simulated fills | 16 | fail | settled for one-sided quotes at this size | FAIL at the last look (day 21; read Dec 26 2026 at day 24.5, 832 matches): picked 3c, test half (369 matches) held +1.8% +/- 4.4 (t 0.40, bar 2.5), 300s markout +1.6% +/- 0.6 (t 2.89, bar 3.0), $9.40/day (bar $10). All three bars missed. |
| Global-anchored maker, forward check on 30-min markouts (3c, 0.25s) (`pmus_maker_forward_markout`) | polymarket_us, polymarket | simulated fills | 1 | fail | settled for one-sided quotes at this size | FAIL at the last look (first 300 matches; run Dec 26 2026): 30-min markout +3.59% +/- 1.67 (t 2.15, bar 3.0), halves +1.2% / +5.9%, 300s markout +2.33% (t 3.67), calibration term -4.60% +/- 4.43 (t -1.04), $24.91/day; held (info) -1.01% +/- 4.95. Only the primary bar missed. One cell: 3c, 0.25s, matches from 2026-12-10 12:00 UTC. |
| Resting bids on Polymarket US priced off Kalshi, one- and two-sided (frozen) (`pmus_maker_kalshi_anchor`) | polymarket_us, kalshi | simulated fills | 24 | stopped | open: stopped at day 12.5 by a full disk | Ended early at day 12.5 (Dec 15, user's decision: its log filled the server disk); no formal verdict. One-sided 3c test held -2.5% (t -1.07), 300s markout -1.3% (t -2.84); two-sided 4c held -0.1% (t -0.10), markout +0.4% (t 1.09). |
| Sizing on history: 1% of equity on the first gap (`pmus_sizing_study`) | polymarket_us, polymarket | backtest |  | lead | open: test t 2.0 | Rule picked by its fixed criterion; test ROI +7.1% (t 2.04), drawdown 16.4%. First-gap edge +6.5% (t 3.4) was seen, not pre-set. Live sizing since Nov 30. |
| Quarter Kelly vs flat on history (`pmus_kelly_backtest`) | polymarket_us, polymarket | backtest |  | descriptive | describes, no verdict | Quarter Kelly +6.2% / +10.5% at 60 / 70s; flat $5 went broke at 70s. |
| Polymarket US trader, shadow mode (`pmus_trader_shadow`) | polymarket_us | shadow |  | collecting | open: as the real stage | +7.5% +/- 4.1 over the real stage (Dec 26); real trails it by about 3 points (0.6 SE). |
| Polymarket US trader, real money (stage 2) (`pmus_trader_real`) | polymarket_us | real |  | collecting | open: stops Dec 31 with the rebate | +$56.60 on $1,312 (+4.3% +/- 4.0), 774 matches, fills 75% (Dec 26); stage 1 -$54.12. Stops: $150 total, $20/day, Dec 31 rebate end. |
| Would a faster trader help (`pmus_latency`) | polymarket_us, polymarket | simulated fills |  | descriptive | describes, no verdict | Gaps last 0.2s median with ~1 contract on offer; 0.25s vs 1.5s poll is +$5 +/- 5 a day. Not worth building. |
| Who takes Polymarket US gaps (order flow) (`pmus_orderflow`) | polymarket_us, polymarket | descriptive |  | descriptive | describes, no verdict | Gap-priced takers are 1.5% of US contracts and gain ~4c/ct vs global; 31% react in < 0.5s (bots), half the contracts come > 5s. 67% of gaps vanish by global flickering back; we were beaten to 14% of gaps. |
| Does Polymarket US lag Kalshi in US sports (`pmus_us_sports_kalshi`) | polymarket_us, kalshi | backtest |  | fail | settled | FAIL in every league and pooled; at 70s the venues agree to 0.6c. |
| Buying the decided side below $1 (`post_match_stale`) | kalshi, polymarket_us | price log |  | not supported | settled | 'Decided' sides lost 1.4-1.9%, about what 97-99c implies. Not worth trading. |
| Kalshi + Polymarket US arbitrage on logged prices (`kalshi_pmus_arb_backtest`) | kalshi, polymarket_us | price log |  | not supported | settled | Upper bound $140/day assumes full simultaneous fills; realistic $10-40/day; not worth building. |
| Arbitrage depth log, all sports (`arb_depth_log`) | kalshi, polymarket_us | price log |  | descriptive | describes, no verdict | Stopped Dec 6 (question answered): after the paused-Kalshi flag $0-4 a day per group over 5.8 days. |
| Kalshi vs Polymarket US, non-sports (`kalshi_pmus_nonsports`) | kalshi, polymarket_us | backtest |  | not supported | open: US-only side seen afterwards, books thin | Train +9.0% -> test -5.8%; Kalshi leads (US does 96% of the closing); arbitrage ~0.6% margin. |
| Buy Polymarket US tennis when cheaper than Kalshi (`kalshi_pmus_tennis`) | kalshi, polymarket_us | backtest |  | not supported | settled | -0.5% +/- 0.6 (2,559 matches); a 0.6c follow is too small to pay spread and fee. |
| Which venue leads, every linkable pair (`leader_follower`) | kalshi, polymarket, polymarket_us | backtest |  | descriptive | describes, no verdict | Controls hold; new candidate: tennis PM US follows Kalshi (later backtested: not supported). |
| Where Polymarket leads Kalshi by volume (`venue_volume`) | kalshi, polymarket | descriptive |  | descriptive | describes, no verdict | Only esports has Polymarket clearly leading; EPL / CBA / KBL roughly even, untested. |
| Model forecasts vs Kalshi daily highs (`kalshi_weather`) | kalshi | backtest | 24 | not supported | settled | Pick train -13.3% -> test -23.2% (t -3.0); 0 of 24 positive in test; the market forecasts far better. |
| Kalshi BTC / ETH markets vs spot (`kalshi_crypto`) | kalshi | backtest |  | not supported | settled | 15M pick test -14.4% (t -3.25); priced off spot within ~1s. |
| Kalshi S&P / Nasdaq markets vs the index (`kalshi_index`) | kalshi | backtest |  | not supported | settled | Pick train +12.5% -> test -0.7%; no lag at minute resolution. |
| Gas price model vs Kalshi's daily ladder (`kalshi_gas`) | kalshi | backtest | 36 | not supported | settled | Pick train +14.6% -> test -16.1%; 1 of 36 positive in test; the market is far more accurate. |
| Favourite-longshot bias across categories (`kalshi_longshot`) | kalshi | backtest | 164 | not supported | settled | Registered 'passes' had zero losing trades; bias ~2c at the tails, smaller than half-spread + fee. |
| Maker flow by Kalshi category (`kalshi_maker_screen`) | kalshi | backtest | 87 | not supported | settled | Sports 85-98c pick failed on 28 test events; 45 of 87 cells positive in test (chance). |
| Mention markets vs word base rates (`kalshi_mentions`) | kalshi | backtest | 16 | not supported | settled for base rates; rare-word NO is an untested lead | 0 of 16 positive in train; the market beats base rates. Rare-word NO is a post-hoc lead. |
| Buying every leg of a mutually exclusive event (`kalshi_bracket_sums`) | kalshi | price log |  | not supported | settled | 0 positive reads in 1.6 live hours; weather history positive at 0.07-0.08% of event-hours. |
| Devigged sharp sportsbook prices vs Kalshi asks (OddsPapi) (`sharp_book_arb`) | kalshi | simulated fills |  | stopped | open: the free odds feed covers too few matches | Mock simulations only; OddsPapi's free tier covers too few Kalshi matches; no full live hour completed. |
| Consistent winners on Polymarket tennis: do they persist, and how do they trade? (`tennis_consistent_wallets`) | polymarket | backtest | 1 | descriptive | describes, no verdict | Skill shown by the fixed check: 200 of 2,243 active wallets selected on the first 60% of matches; 98% of the 195 with 20+ later matches were positive (44% of the rest), pooled +0.96% of volume (t 8.1 by day). But 177 were 95c+ snipers earning +0.03% (t 0.4). The other 18 are fast in-play takers (15), makers (2) and one mixed. Copying the two biggest takers 10-60s later loses before fees in the first period; at $10 a copy no fee level is significant in the second. |
| Do Kalshi's hourly temperature markets lag the airport readings they settle on? (`kalshi_hourly_temperature`) | kalshi | backtest | 20 | not supported | settled for free data; a faster index feed untested | NOT SUPPORTED. 6,805 city-hours (4 cities, Sep 10 - Dec 14 2026), free one-minute readings 3 min old. Pick T-10, edge >= 15c: train -4.3% (t -1.4) -> test -1.9% +/- 2.9 (t -0.6, 1,700 buys), halves -3.3 / -0.6%, a minute later -2.3%. 0 of 20 variants positive in train or test. Kalshi's implied temperature is more accurate than ours at every time (test rms 0.34 vs 0.54 F two minutes out). |
| Crypto funding carry: spot-perp on Binance, cross-venue perp spread vs Hyperliquid (`crypto_funding_carry`) | binance, hyperliquid | backtest | 4 | fail | settled | FAIL. Picked H 20% (train +6.2%/yr over T-bills, t 5.6) -> test +0.9%/yr +/- 0.4 (t 2.45), second test half never in (funding under 20% since mid-2025), stress replays lose 3.5-42% of capital (BTC 3.5-9.8%). Always-in: test -0.7%/yr. US retail costs lose in every variant. Cross-venue vs Hyperliquid: churn costs > funding, -14% to -44%/yr. |
| Opportunistic insider buying (CMP 2012), 2010-2026, survivors only (`insider_buying_survivors`) | us_equities | backtest | 4 | descriptive | open: no prices for delisted companies | Fixed reading: INCONCLUSIVE. Test 2018 - Mar 2026 spread opportunistic minus routine +0.62% a month +/- 0.41 (t 1.49, 100 months), halves +0.55 / +0.68%, 2x cost +0.58%; train +0.18% (t 0.5). Opportunistic vs SPY is negative even on survivors (-0.46% a month test, -1.26% at 2x cost). The spread sits in small caps (+1.37%, t 1.85); NYSE-median and up +0.04%. 49% of candidate tickers had no Yahoo data (delisted), so survivors only. |
| Polymarket US gaps opened by a US price drop vs gaps opened by a global move (`pmus_reversal`) | polymarket_us, polymarket | simulated fills | 1 | not supported | settled; skipping US-drop gaps has only 50 real fills | NOT SUPPORTED. 19.7 days (Dec 7-26), full fee: REVERSAL gaps 30-min markout -2.48% +/- 2.37 (t -1.04, 294 matches, halves -7.4 / +1.5%), OTHER gaps +0.07% +/- 1.38; difference -2.5% +/- 2.4. After 60s REVERSAL -3.9% (t -5.6): global falls to the US price. |
| Order-book and order-flow signals on Polymarket US and Kalshi sport (`orderflow_sports`) | polymarket_us, kalshi, polymarket | simulated fills | 60 | not supported | settled as a trade | NOT SUPPORTED as a trade. Best-price imbalance predicts 60s (test t 13.8 US, 7.2 Kalshi) but +0.09-0.15c per SD vs ~2c cost. No taker or resting variant positive on validation on Polymarket US; Kalshi taker pick +2.3% +/- 2.6 (t 0.9) on test, held -6.9%; resting orders -2.7 to -3.1%. |
| Polymarket US: resting behind the best price, or fading sweeps (`orderflow_sweeps`) | polymarket_us | simulated fills | 11 | not supported | settled | NOT SUPPORTED. All 11 variants lose on validation and test: resting 1-5c behind the best price -2.3 to -2.9%, buying against 2-5c sweeps -5.7 to -6.2%. |
| Trade-flow signals on Kalshi across categories (`orderflow_kalshi_categories`) | kalshi | backtest | 8 | not supported | settled | NOT SUPPORTED. 449 random settled events in 11 categories: no trade-flow signal predicts the mid at 1-60 minutes (largest \|t\| 1.3 at 15 min); tail trades lose 2.7-7.8%. |
| Opening-range, compression and failed-breakout strategies on Kalshi and Polymarket US (`breakouts`) | kalshi, polymarket_us, polymarket | simulated fills | 1005 | not supported | settled | NOT SUPPORTED: nine tests (3 strategies x 3 books), nine FAILs. Test picks: Kalshi ORB +5.4% +/- 5.2 (t 1.0, 5 events carry it), Kalshi compression -0.8% +/- 5.3, esports ORB -5.3% +/- 2.4, esports compression -8.0% +/- 4.3; the other five had nothing positive on train and validation. |
| Polymarket US: resting against breaks the quotes don't support (`breakout_fade`) | polymarket_us | simulated fills | 16 | not supported | settled | NOT SUPPORTED. Other sports: no variant positive on train and validation. Esports pick (1c better, 30s) test -3.9% +/- 2.8. |
| Three venues, one price: buy the venue the other two disagree with (esports) (`triangulation_taker`) | polymarket_us, kalshi, polymarket | price log |  | descriptive | describes, no verdict | Discovery only (matches before Dec 13). In play a second reference doesn't help (US cheapest by 4%+: held +0.9% +/- 7.5); Kalshi is too slow. Pre-match gaps look real but are rare (30-36 matches). |
| Hedged quoting on Polymarket US esports: bids on both teams 3c under global, 20 net a match (frozen) (`hedged_quotes`) | polymarket_us | simulated fills | 52 | pass | open: no real resting order has tested the fills | PASS on Dec 13-26 (373 matches): held +2.46% +/- 0.60 (t 4.09), 30 min +3.2% (t 4.3), $36/day, every stress positive. Dec 2-6 (320 unseen matches, stricter fills) replicates: +2.2% +/- 1.0 (t 2.3). Simulated fills only. |
| Hedged quoting, forward: matches from Dec 28 2026 under a 15-a-second request budget (frozen) (`hedged_quotes_forward`) | polymarket_us | simulated fills | 1 | collecting | open: from Dec 28, one look | One look at 300 matches with a fill (or Jan 31 2027, at least 150): held t >= 2.5, 30 min t >= 2, both halves positive, $10+ a day. No matches yet. |
| Hedged quoting, live shadow: the frozen rule on live prices, no orders sent (`hedged_quotes_shadow`) | polymarket_us | shadow | 1 | collecting | open: measures speed, not profit | Running since Dec 28 2026. Measures whether we keep up in live matches (wait before a request, busiest second, feed delay). Its fills are simulated. The verdict is the forward test's, not this one's. |
| Hedged quoting: adversarial audit of the frozen rule's fills, inventory, anchor and stresses (`hedged_quotes_audit`) | polymarket_us | simulated fills | 40 | descriptive | open: same fill question | ROBUST TO THE FILL MODEL by its reading rule (693 matches, Dec 2-6 and 13-26): base +2.67% +/- 0.56, last in line +2.5%, only trades past our price +2.6% (t 4.0), 2c+ past it +2.4% (t 2.7). With 15 requests/s and 1s: +1.2% (t 2.2) and +0.7% (t 0.9). |
| Hedged quoting on Kalshi esports: the frozen two-sided rule on Kalshi's books and trades, Dec 3-15 (`hedged_quotes_kalshi`) | kalshi | simulated fills | 1 | fail | settled | FAIL (383 matches): held -2.03% +/- 0.50 (t -4.1), 30 min -1.9% (t -3.1), both halves negative, -$43 a day, both stresses negative. Same matches and settings on Polymarket US +1.8% (t 2.9). Kalshi fills start 2.9c under global and the gap is gone in 5s. |
| Why hedged quoting works in esports, and the same rule in 8 other sports priced off Kalshi (Dec 3-15) (`hedged_quotes_transfer`) | polymarket_us, kalshi | simulated fills | 8 | not supported | open for tennis only (t 1.8); NFL and college football too few games | TRANSFER: no sport passes. Tennis closest: +0.69% +/- 0.37 (t 1.8, Holm p 0.20), second half -0.3%. NHL -4.8% (t -3.0); the rest about 0 or negative. Esports priced off Kalshi +0.9% (t 1.3). WHY (real trades): 2 of 4 predictions hold: more is kept after sweeps (+2.1c, t 6.5) and on Polymarket US than Kalshi (+1.6c, t 3.8); not for quiet matches (reversed) or an unmoved leader (t 1.6). |
| Tennis on Polymarket US: resting bids 4c under the lower of Kalshi's and Polymarket US's price (Dec 3-15) (`tennis_two_venue_quotes`) | polymarket_us, kalshi | simulated fills | 80 | lead | open: all recorded matches are used up | INCONCLUSIVE (404 later matches): held +1.27% +/- 1.36 (t 0.9), 30 min +0.6%, halves +3.4 / -0.4%, $16 a day, vs +5.3% (t 3.3) on the matches it was picked on. Value 5s after a fill +2.0% (t 5.9), then it fades. Prices 60s old lose 3.4%. |
| Three stand-aside filters for the esports hedged quotes: thin book, venues apart, just after a jump (`esports_quote_timing`) | polymarket_us, polymarket_global | simulated fills | 24 | pass | open: forward test running | On 292 later matches, 30-min value vs the base rule: A (pull when the US book is under half its usual size) +1.02 points (t 2.5, Holm p 0.020) PASS; C (pause 2s after a 2c+ jump) +1.33 (t 2.1, p 0.036) PASS; B (venues within 2c) +0.38 (t 0.5) FAIL. Held +3.3% / +3.5% vs +2.5%; dollars a day about the same ($38 / $34 vs $33). Simulated fills; the frozen strategy is unchanged. |
| Tennis: order patterns, jump timing, player ratings and set-winner prices as better ground truth (`tennis_other_truths`) | kalshi, polymarket_us | backtest | 75 | descriptive | describes, no verdict | No trade found. 18 order patterns together forecast 0.6-0.9c against ~2.5c cost. Ratings from 73,698 matches add nothing to the pre-match price (t 0.3; betting on them loses 3-4c). Set-1 prices add nothing. Jumps are predictable in time (5% vs 19-35% in 5s) but not in direction; quoting only in calm moments reaches break-even. |
| Hedged quoting with a 2s pause after a jump, forward: matches from Dec 29 2026 (frozen) (`hedged_quotes_pause_forward`) | polymarket_us | simulated fills | 1 | collecting | open: from Dec 29, one look | One look at 300 matches (or Jan 31 2027, at least 150): the pause's return minus the base's, 5 min t >= 2, 30 min and result > 0. No matches yet. |
| Trading ahead of 60/40 rebalancing (Harvey, Mazzoleni & Melone), stocks vs 10-year Treasuries (`rebalance_front_run`) | us_equities, us_treasuries | backtest | 1 | fail | settled | FAIL, by a hair on the fixed bar (95% upper bound 4.98% vs 5%), nowhere near a pass. Mar 20 2023 - Dec 24 2026 (947 days), 1 bp: +0.8% a year +/- 2.6 (t 0.3, Sharpe 0.14), halves +3.7 / -2.2%, 3 bp -0.8%, next open +2.1%. The paper's sample reproduced: +10.2% a year, Sharpe 1.12 before costs (paper 10.20%, 1.11). |
| Timing the volatility premium with VIX products (The Volatility Edge, version 4) (`volatility_premium_timing`) | us_equities | backtest | 1 | fail | open: 395 days is short | FAIL (alpha below 0). Jun 2 2025 - Dec 24 2026 (395 days), SVXY / VXX, 5 bp: +1.6% a year +/- 8.0 (t 0.2, Sharpe 0.13), alpha -6.8% (t -0.9), beta 0.50, 20 bp -0.2%; SPY +16.8% a year. The paper's sample reproduced: 15.7% a year, Sharpe 0.98, worst drop -31.5% (paper 16.3%, 1.00, -31.0%). |
| Buying closed-end funds at unusually wide discounts to NAV (`cef_discounts`) | us_equities | backtest | 20 | lead | open: beats the funds, not index funds | PASS by its rule, recorded as a LEAD (surviving funds only). Jan 2012 - Dec 24 2026, 180 months, after costs: +4.06% a year +/- 0.98 against the funds' own NAVs (t 2.6 against the 1.5% bar), +2.80% +/- 1.08 against holding every fund (t 2.6); both halves, double cost and 5 days late positive. But no gain over index funds: alpha +0.5% (t 0.3) to SPY, LQD, HYG, MUB and EEM; +10.7% a year vs SPY +14.6%. |
| CS2 team ratings from past results against Kalshi's pre-match price (`cs2_ratings`) | kalshi | backtest | 1 | not supported | settled | NOT SUPPORTED. Oct 1 - Dec 27 2026, 2,225 matches: ratings saved 0.00055 +/- 0.00044 of log loss over the price alone (t 1.2, bar 2); 620 bets -0.6% +/- 1.9 (t -0.3), halves +2.3 / -3.9%. Accuracy: price 66.0%, ratings 63.5%; Brier 0.2116 vs 0.2218. |
| Who is on the other side: exchange-connected traders against app and API traders on Polymarket US (`alpha_trader_labels`) | polymarket_us | price log | 3 | lead | settled that the split exists; open whether it can be used | P1 and P2 SUPPORTED on held-back events, P3 NOT. Resting orders keep +1.47c (t 9.7) from ordinary opening takers and lose 1.24c (t -6.4) to exchange-connected ones in esports; +0.55c / -1.20c in other sports (5 minutes later). The hedged rule's simulated fills: ordinary minus connected +5.7c at 30 min (t 4.3), +6.6c at the result (t 3.4); connected traders are 26% of contracts. Gates on book depth and past share (P3): +1.5c (t 1.1). |
| Can we tell before a fill that an exchange-connected trader is about to hit our quote? (`alpha_pro_risk_model`) | polymarket_us, polymarket_global | simulated fills | 2 | not supported | open: needs future matches | NOT SUPPORTED by its rule, prediction itself works: AUC 0.764 on held-back matches. Low-risk minus high-risk half of fills +2.07c at 5 min (t 3.7), +0.69c at 30 min (t 0.6, bar missed), +2.71c at the result (t 1.8). |
| Where ordinary Polymarket US buyers overpay: does the map persist? (`alpha_demand_map`) | polymarket_us, polymarket_global, kalshi | price log | 4 | lead | settled as a pattern, not a trade | Three of four hold on held-back events: Valorant buyers overpay 0.56c more than other esports (t 3.0); college basketball before the start 0.61c more than the NFL (t 18); resting orders there keep +0.50c at 5 min (t 36). The evening premium did not (difference 0.00). |
| Selling Kalshi combos (parlays): what winning quotes earned (`alpha_kalshi_combos`) | kalshi | backtest | 60 | not supported | settled for different games; open for same-game | NOT SUPPORTED. Different-game combos: sellers kept +19.7% of what buyers paid Dec 1-16 (t 6.5), +0.0% +/- 7.7 Dec 17-27. Over all 27 days the price is 0.42c above the product of the legs, 0.16c after a seller's fee of half the taker rate (+0.18% on the seller's money). Same-game combos: 1.5c above independent legs, but how much of that is real correlation is unknown; kept +8.3% +/- 5.2 of the price. |
| Four simple ideas on Polymarket US: quote inside wide spreads, rest at 95c+, follow labelled takers, join the best price before a game (`alpha_simple_quotes`) | polymarket_us | simulated fills | 60 | not supported | settled | All rejected on the first half of the data, so the held-back half was not used. Inside wide spreads -0.9 to -2.3c; resting at 95-99c -0.3 to -0.4c, about 90% run over; following any labelled taker 0.5s later loses in all 24 cells; joining the best price on both teams before the start -0.3 to -0.5c (t -7 to -11), although resting orders as a group keep about +0.5c there: that money belongs to the front of the queue. |
| Getting in line early: bids 1-3c behind the best price, 2 or 6 hours before a game, never moved (`pregame_early_queue`) | polymarket_us | simulated fills | 6 | fail | settled | FAIL on the earlier games (Dec 3-8, 8 sports), so Dec 9-15 was not read. All six versions lose against the price just before the start: -0.18c to -0.55c a contract (best t -0.8, worst -5.0); at the result -1.8c to +0.8c, \|t\| < 1. 59-69% of contracts were filled by the price falling through the bid, only 7-17% paired. |
| Do the esports hedged quotes earn more when they stand aside for connected traders? Future matches (`hedged_quotes_dodge_forward`) | polymarket_us, polymarket_global | simulated fills | 1 | collecting | open: from Dec 31, one look | Matches from 2026-12-31, one look at 300 matches (or Jan 31, at least 150), after the two earlier forward tests' looks. Before it, on used matches: Dec 15-26 (252, not fitted) +2.5 points at 5 min (t 4.1), +3.2 at 30 min (t 3.0), +3.1 at the result (t 3.1) over the frozen rule, about the same dollars from half the contracts; placebo +0.2 (t 0.5). |
