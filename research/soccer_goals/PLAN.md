# How well does Kalshi price a goal? Plan and date split

Written Dec 30 2026, 10:52 PST, before any price below was downloaded. Research only; nothing sends orders. (Earlier soccer downloads in /var/tmp were wiped by a restart on Dec 30, so this data lives in archive/soccer/goals.)

**Two questions.** 1. After a goal, is the new price right: does the result, or the price some minutes later, lean one way given the size and direction of the jump? 2. If not, is anything left after the spread and the fee?

**Not repeated:** the race between venues (no lead / lag tests), bids in the quiet minute after a goal (failed), resting on the side a goal can't hurt (its forward test is running; none of its matches, kick-offs from Dec 30 2026 19:15 UTC, are read here).
Known already: on 1,374 goals the winner price neither drifted nor reversed from 15 seconds to 15 minutes afterwards.

**Split by kick-off (UTC)**
| Part | Dates | Seen before? |
|---|---|---|
| EXPLORE | Nov 26 - Dec 28 2026, every match | Yes, for other questions. Ideas are chosen here |
| HELD | Jan 1 - Sep 30 2026, random matches | Never downloaded for anything. Opened once, for at most three frozen rules plus the accuracy figures |

**When was the goal?** From Kalshi's play-by-play (who scored, match clock), not from the price: finding goals by big price moves would pick the moves that went too far. The feed's clock is turned into real time with panel.py's half starts, and the
minute is the one within 3 before to 4 after with the biggest move. Goals without a visible move are counted and kept, at the expected minute.

**Accuracy.** Per goal and market: price 2 minutes before, 1 / 2 / 3 / 5 / 10 / 15 / 30 minutes after, the result. (later - after) on (after - before): 0 = right on average, above = the first jump was too small, below = too big. Also the size of the jump
against the goals model's (soccer_deep/model.py) for a goal at that moment, and which of the two the result sides with. Errors by match.

**Ideas for a trade, all listed now:** A. buy what rose, or what fell, 1 - 10 minutes after a goal; B. the same only where the jump differs from the goals model; C. a match's quieter markets that no longer fit its winner and totals prices after a goal;
D. resting inside the wide spread after a goal; E. goals taken back by the referee. Splits: kind of market, first goal / equaliser / extending a lead, favourite or outsider scoring, minute, spread.

**Costs.** Taker: buy at the ask a full minute after the signal, fee 0.07 P (1 - P). Resting: filled only by a trade past the price or the other side's best price reaching it, series' maker fee. Closing early pays the quote and the fee again.

**Bars.** EXPLORE: t >= 3 by match after costs, 60+ matches, both halves positive, positive without the best five matches. HELD: same sign, t >= 2 (Holm if more than one rule). Every cell looked at is counted.
