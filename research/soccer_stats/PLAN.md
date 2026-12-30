# Soccer with real match statistics: ideas and date split

Written Dec 29 2026, before any price was put next to these statistics. Research only; nothing sends orders.

**New data.** football-data.co.uk (free, about 22 European divisions): goals, shots, shots on target, corners, cards, referee, expected goals where available, and bookmakers' closing odds.
Private, light use only (one slow pass over about 110 small files, by their terms).

| # | Idea | Who would be wrong | Test |
|---|---|---|---|
| 1 | Teams whose shots say more than their goals | People who bet on recent results | Do shot-based ratings add anything to the closing price? Tens of thousands of matches, then Kalshi |
| 2 | Corners | Casual buyers of a market few people model | Expected corners from past corners, shots and the match's favourite, against Kalshi's corner markets (EPL, La Liga and Champions League, listed since Oct 9) |
| 3 | Rest days and fixture pile-ups | Same | Extra terms in idea 1 |

**Split by kick-off date.**
- Statistics and bookmaker odds: FIT seasons 2021/22 - 2023/24, EXPLORE 2024/25, HELD-BACK 2025/26 and 2026/27 to Nov 20 2026 (opened once, after the design is fixed).
- Kalshi quotes: EXPLORE Nov 21 - Dec 10; TEST Dec 11 - 28 (already downloaded, never looked at), opened once for one frozen rule.

**Bar.** A forecast must beat the price's own log loss (t >= 2 by match day) before any betting rule goes to Kalshi's TEST. If nothing does, TEST stays closed for a later idea.
Bookmaker closing odds are a yardstick for "what the market already knows", not a venue to compare Kalshi with (no venue-lag ideas, user's decision).

**Update after idea 1 and 3 (same day).** Neither shots, corners nor rest days improve on the closing price in the held-back seasons (8,312 matches, every |t| <= 1.5). So no winner / totals rule goes to Kalshi.
**Corners split, set before any corner price was put next to a forecast:** EPL and La Liga only (the Champions League has no free statistics). EXPLORE kick-offs Oct 9 - Nov 20; TEST Nov 21 - Dec 28, opened once for
one frozen rule. (Corner quotes of Nov 21 - Dec 10 were part of the deep dive's price-and-time tables, never next to a forecast.) About 100 matches on each side: enough to see a large mispricing, not a small one.

**Update 2 (same day): Kalshi's own play-by-play.** `/milestones` + `/live_data/milestone/{id}/game_stats` (public, documented, no key) serve the official Genius Sports events for soccer: shots on / off target and blocked, corners,
cards, fouls, offsides, substitutions, stoppage time shown, goals, each with the match clock, finished matches included. That is new information next to prices we already have, so (written before any event was put next to a price):

| # | Idea | Who would be wrong | Test on EXPLORE (kick-offs Nov 21 - Dec 10) |
|---|---|---|---|
| 4 | Pressure the score doesn't show | People who watch the score only | At fixed minutes, does the balance or number of shots and corners so far add to Kalshi's winner and totals prices? |
| 5 | Long stoppage time | People who think 90 minutes is the end | Totals and winner prices just after the stoppage board, by minutes shown |
| 6 | Cards and early substitutions | Same | Extra terms in 4 |
| 7 | Corners in play | Quoters without a corner model | Forecast of the remaining corners against in-play corner prices |

Only events at least 60 seconds old count at each decision, the price paid is the quote one minute later, errors by match. Bar for one frozen rule on TEST (Dec 11 - 28): t >= 3 in EXPLORE after costs, both halves positive,
not carried by five matches. Not a venue-lag idea and not a race: nothing here depends on being first.

**Update 3 (same day), after ideas 2 and 4 - 7.** Nothing in EXPLORE cleared the bar for TEST (t >= 3). The best of about 112 in-play cells, "many fouls so far, buy under" (t 2.5), was fixed as a rule (`fouls_study.py`) and
is checked on matches it was not chosen on, kick-offs Oct 1 - Nov 20. Kick-offs Dec 11 - 28 are opened for it only if it passes there.
