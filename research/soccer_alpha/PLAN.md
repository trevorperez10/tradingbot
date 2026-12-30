# Soccer alpha discovery: plan and date split

Written Dec 29 2026, before the new data below was downloaded. Research only; nothing sends orders. Ideas come from our own data, not from papers or betting articles.

**New here.** Earlier soccer work used Kalshi quotes at fixed minutes, trades of small samples, and Polymarket US ticks of Dec 3 - 15. Not used so far: the full one-minute bars (high and low of the bid, the ask and
the trades, volume, open interest) of every market of a match, and the hourly bars from listing to kick-off. They show what happens after a surge, a jump or a one-sided minute, and whether a resting order would have been traded through.

**Split by kick-off (UTC)**
| Part | Dates | Seen before? |
|---|---|---|
| EXPLORE | Nov 24 - Dec 10 | Fixed-minute quotes were studied (deep dive); the bars themselves were not. (Nov 21 - 23 left out: no longer served in batches) |
| CHECK | Oct 1 - Nov 20, random matches | Only trades of ~70 events a market kind and "under" quotes of 543 matches |
| TEST | Dec 11 - 28 | Never. Opened once, for the rules frozen at the end |

CHECK is earlier than EXPLORE, so it is an independent sample, not a forecast in time; TEST is the only later one.

**Bars for going on.** EXPLORE: t >= 3 by match after costs, 60+ matches, both halves positive, still positive without the best five matches. CHECK: same sign and t >= 2. At most three rules go to TEST, with a Holm correction.
Every cell looked at is counted in the ledger, whatever it showed.

**Execution.** Taker: signal at the close of a minute, buy at the ask (or 1 - bid) at the close of the NEXT minute, fee 0.07 P (1 - P). Resting: an order set from the quote at the close of a minute stands for the whole
next minute and can't be pulled inside it; it fills only if somebody traded PAST its price (trade low under a bid, trade high over an offer), up to 10 contracts and the minute's volume. The series' own maker fee applies.

**Added Dec 29 2026, 21:15 PST, with 960 of the 1,483 EXPLORE matches downloaded (random order).** The leading idea is the goal-safe dip (`dips.py`). One version is fixed now, before the other matches were looked at: 5c behind the
best price, at least 2c better than the goals model's fair price, no 5c jump in the winner market for more than 5 minutes, side no goal can hurt by more than half a cent. The remaining EXPLORE matches are its first check
(`first960.csv` lists the ones it was picked on). CHECK now takes the 6 busiest totals and 2 team totals instead of 5 totals and 2 spreads, because no spread idea survived.
A labelling bug was fixed at 21:09: `mine.py` had put team and draw markets in one group; every scan was rerun after it.

**Added Dec 29 2026, 21:56 PST: CHECK result.** Rule A failed (+2.0c at the result, t 1.2). Rule B passed (+4.7c after 5 minutes, t 3.2; +6.9c at the result; 143 matches). TEST is now downloaded for rule B only: just the kinds of market the goals model prices, from an hour
before kick-off. Rule A isn't computed on it.
