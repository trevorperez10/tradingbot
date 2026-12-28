# Consolidated research and hedged quoting strategy

December 26, 2026. Covers all 79 registered experiments plus the new work below.

## 1. The answer

**The largest inefficiency we have found is on Polymarket US esports.** Buyers there pay more than the same team costs on global Polymarket, all day, and the traders on the other side collect the difference. Our live bot takes the rare bargains in that market. The bigger flow is the opposite one: people overpaying.

**The proposed strategy is to be the seller, on both teams at once.** We call it hedged quoting. In simulation it passed a rule fixed before the test, then held up on a second set of matches:

| | Matches | Return, held to the result | A day, 10-contract quotes |
|---|---|---|---|
| Test (Dec 13-26), rule as frozen | 373 | +2.5% ± 0.6 (t 4.1) | $36 |
| Test, stricter fills and the exchange's request limit | 373 | +2.6% ± 0.6 (t 4.1) | $35 |
| Second check (Dec 2-6), stricter fills | 320 | +2.2% ± 1.0 (t 2.3) | $51 |
| Second check, stricter fills and request limit | 320 | +1.9% ± 0.8 (t 2.3) | $48 |

± is one standard error, by match. No taker or maker fee applies to resting orders there.

**These are simulated fills, not trades.** No order of this kind has ever been sent. Whether real resting orders get filled the way the simulation says is the one large open question, and history can't answer it.

## 2. Where the inefficiencies are

Ranked by the money involved and how well we have measured it. Evidence types are kept apart.

| Rank | Inefficiency | Size | Evidence | Can we take it? |
|---|---|---|---|---|
| 1 | Polymarket US esports buyers overpay against global | 81% of contracts trade above global's mid, at a cost of about 1.5-2c each: roughly $12,000-15,000 a day | Every trade, Dec 2-6; same pattern Dec 7-26 | **Yes, by quoting. Section 3** |
| 2 | Polymarket US lags global in esports | A 4%+ gap is worth ~4c, but it is 1.3% of contracts, lasts 0.2s and offers ~1 contract | Real money +4.3% ± 4.0 (774 matches); paper +3.2% ± 2.5, or +0.9% ± 2.5 at the full fee | Barely. The fee rebate ends Dec 31 and takes most of it |
| 3 | Pre-match prices on Polymarket US | Large gaps early on, few of them | Backtest +9.1%; paper +2.6% ± 8.3 (261 matches) | Unknown, still collecting |
| 4 | Kalshi leads Polymarket US outside sports | US does 96% of the catching up | Fixed test failed; US-only side +17% ± 9 was seen afterwards | Not shown, books are thin |
| 5 | Kalshi longshots are overpriced | About 2c at the extremes | 3,303 events | No, spread plus fee is as large |
| 6 | Kalshi lagged global in esports | 60-75% of small gaps closed on Kalshi's side | Real money broke even over 2.5 weeks | No, retired |
| 7 | Cross-venue arbitrage | $0-4 a day per group once frozen books are removed | 5.8 days of logged depth | No |

### What we have ruled out

- **Forecasting better than the market:** weather, hourly temperature, gas, crypto, indexes, mention markets. The market's price beat our model each time.
- **Chart patterns:** breakouts, compression, fading breakouts, order-flow signals. The signals predict, but by 0.1c against a 2c cost.
- **Copying winners:** esports and tennis wallets have real skill that is gone by the time a copy fills.
- **Tennis, soccer and US sports:** Polymarket US is as accurate as global there or better, so a gap is no bargain.
- **Exits:** stop-losses, floors, cutting losers and quick sales all did worse than holding.
- **Outside prediction markets:** crypto funding carry failed. Insider buying was inconclusive.

### The pattern across them

Three things separate the one good market from the rest:

1. **There is a better price elsewhere.** In esports, global Polymarket is ahead and public.
2. **The customers don't use it.** They pay above it in size.
3. **Being a taker is expensive.** Almost every failure died on spread and fees. Resting orders pay neither.

## 3. The strategy: hedged quoting

**What it does.** For each live CS2, Dota 2, LoL or Valorant match, keep a bid on both teams, each 3c below that team's global price. If global says 60/40, we bid 57c on one and 37c on the other.

- If both fill, we paid 94c for a pair that always pays $1. The result no longer matters.
- If only one fills, we hold a small position bought about 3c cheap, and lean our next bids away from it. We never hold more than 20 contracts net on a match.

In the test 92% of contracts ended up paired. The pairs made $800 and the unpaired leftovers lost $305.

**Why our earlier maker tests failed and this doesn't.** They quoted one team and held it to the result. Over the same dates that gave -1.0% ± 5.0: the edge may have been there, but match results buried it. Pairing removes most of that noise, so the error falls from about 5 points to 0.6. This is the main new idea.

**What is ours about it.** Market making is well known. The less obvious parts are the anchor and the inventory. The anchor is another venue's price, and only in the one category where that venue leads. The same two-sided design priced off *Kalshi* made nothing (-0.1%) across tennis and US sports. I can't tell you how many others already do this. Someone is earning that money, so it isn't empty. At this size we would take well under 1% of it.

## 4. How it was tested

1. **Explore** on matches from Dec 7-12 only: 52 quoting settings after a wide look at who earns what. Depths of 3-5c were positive throughout.
2. **Freeze** the middle of that region, not the best cell: 3c, 20 net, 0.25s delay. Rule fingerprint `3d76c09e`.
3. **Test once** on Dec 13-26. It had to clear seven conditions, including six stress versions. All seven passed.
4. **Attack it.** The results:

| Attempt to break it | Test | Second check |
|---|---|---|
| Stricter fills, exchange timestamps | +3.0% (t 4.4) | +2.2% (t 2.3) |
| Our reaction takes 1 second | +2.4% (t 3.5) | +1.5% (t 1.7) |
| Our reaction takes 2 seconds | +1.7% (t 2.5) | +1.1% (t 1.3) |
| Filled only when price trades through us | +2.7% (t 3.4) | +2.4% (t 2.2) |
| Only 8 requests a second for all matches | +2.8% (t 4.5) | +1.8% (t 2.2) |
| Placebo: quote off a price 10 seconds old | +0.8% (t 1.5) | -2.5% (t -3.3) |
| Placebo: quote off a price 60 seconds old | -1.4% (t -2.5) | -2.6% (t -3.7) |

The placebos matter most. If the simulator handed out free money, stale prices would profit too. They lose.

**Real makers agree.** On Dec 13-26, real resting orders filled 2-4c below global were worth +4.3% five minutes later (t 7.4). Those are actual trades, though not ours.

## 5. What it would take

- **Money:** positions peaked at $96, plus about $10 of resting bids for each live match, with up to 20 live at once. About $300 covers it.
- **Swings (rate-limited version, test):** 12 of 14 days up, worst day -$12, worst match -$18, largest drop $70.
- **Speed:** a normal server is enough. The edge survives a 1-second delay and is mostly gone by 10.
- **Request limit:** the simple version sometimes wants over 100 requests a second against a limit of 25. Sharing one queue, with price cuts first, fixes this at no cost to the result.
- **Growth:** in simulation 50-contract quotes made $187 a day in the test. I wouldn't rely on that. The simulation assumes nobody reacts to us, and that gets less true as we grow.

## 6. What could still be wrong

1. **Fills.** The simulation puts us behind every order shown, but other traders could step in front once we are there. Only real orders can show this.
2. **One month.** All of this is December 2026. The second check was weaker, and its 30-minute value alone (+1.3%, t 1.2) isn't convincing.
3. **Not a fully blind test.** I already knew that one-sided quotes on the same dates had positive short-term value. The two-sided results were unseen.
4. **It isn't riskless.** Pairs are locked, but in a fast collapse one side fills and the other doesn't. That is where the $305 went.
5. **Competition.** If better-funded makers narrow the spread, this shrinks quickly.
6. **4c looked better than 3c** in both sets. I kept 3c, because switching after seeing the results is how backtests go wrong.

## 7. Plan

| Step | What | Decides |
|---|---|---|
| 1 | **Forward test, rule already fixed** (`b934ef8e`): matches from Dec 28 on, scored once at 300 matches with a fill. Needs t of 2.5, both halves positive and $10 a day. At recent rates about 2-3 weeks | Whether the effect outlives December |
| 2 | **Shadow build:** add two-sided quoting to the maker pilot, which is one-sided today. It must also save each order before sending it. Sends nothing | Whether we can keep up with the quotes live |
| 3 | **Small real pilot**, only if 1 passes and only on your decision. Smallest quotes, a hard loss limit | Whether real fills match the simulation |

**Stop signs for a pilot,** proposed before it starts:

- real fills under half of the simulated count
- average value 5 minutes after a fill below zero over 200 fills
- the loss limit

**The current bot.** It stops itself when the fee rebate ends at midnight UTC on Dec 31. At the full fee its paper version is +0.9% ± 2.5, so I don't see evidence to extend it.

## Where everything is

Code is in `research/triangulation/`: `study.py` is the frozen test, `attack.py` and `budget.py` the stress tests, `forward.py` the forward rule. Every past result is in `experiments.toml`. Live and paper figures were read from the server on Dec 26-27.
