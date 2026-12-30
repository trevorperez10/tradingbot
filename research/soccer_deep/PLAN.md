# Soccer deep dive: ideas and date split

Written Dec 29 2026, before any price or result here was looked at. Everything is research on Kalshi's public data; nothing sends orders.

**Data split, by kick-off (UTC).** Quotes (1-minute candles, every market of a match): EXPLORE Nov 21 - Dec 10, TEST Dec 11 - Dec 28. Trades: EXPLORE Oct 1 - Nov 20, TEST Nov 21 - Dec 28.
TEST is opened once per idea, after its rule is frozen. World Cup markets are left out (one-off event). Errors are always clustered by match.

**Costs.** Taker: buy at the ask (YES) or 1 - bid (NO), fee 0.07 P (1 - P). Maker: 0.0175 P (1 - P) on the biggest winner markets, 0 on side markets.

| # | Idea | Who would be on the wrong side | How it is tested |
|---|---|---|---|
| 1 | Lottery tickets: exact scores, goalscorers, high totals | Casual buyers of cheap YES | What the resting seller of every YES purchase keeps, by market kind, price and time |
| 2 | Calibration at fixed times (before kick-off, each 15 min in play), all kinds | Fans of goals, favourites, "yes" | Buy every side at the quote, by kind and price |
| 3 | Do a match's markets fit together? | Whoever quotes thin side markets separately | Fit expected goals from winner + totals, price scores / both-score / team totals / halves, buy the cheap ones; also outright arbitrage between them |
| 4 | Game state: level or one goal apart, minute by minute, with goal times known from when totals markets close | People who expect a late goal, or the favourite to come back | Winner, draw and totals returns by score and minute |
| 5 | Big clubs, home teams, draws | Supporters | Pre-match returns by group |
| 6 | Drift in the last day before kick-off | Late casual money | Does the last move continue or reverse |

Not tested, needs data we don't have: shot-level (expected goals) feeds, team line-ups the minute they are published. No venue-lags-venue ideas (user's decision).

**What counts as a lead in EXPLORE:** t >= 3 by match after costs, 60+ matches, both halves positive, and not carried by five matches. At most a handful go to TEST, with a multiple-testing correction.
