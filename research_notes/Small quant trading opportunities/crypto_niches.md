# Systematic crypto trading niches for a small US retail quant (beyond spot/perp funding carry), Dec 2026

Scope note: research run Dec 7 2026, about 22 web searches and fetches. Every number below comes from the cited source. Labels used:
**[Academic]** = peer-reviewed or NBER/central-bank research; **[Practitioner]** = exchange, vendor, market-maker or media analysis;
**[Hypothesis]** = my inference, not evidenced. Search snippets were summarised by a tool; where I couldn't open the full paper, that is
said. No return figure here is invented. Where a number couldn't be found, it is listed under Gaps.

Team context, from the project's own records ([CLAUDE.md](file://CLAUDE.md), research run before this note):
- Spot-perp funding carry on Binance 2020-2026 **failed** the team's pre-registered rule: +0.9%/yr over T-bills on test 2024-26, with large stress losses during outages. This is from the brief; the study files are `research/funding_carry.py` / `funding_fetch.py`.
- Kalshi BTC/ETH markets are priced off spot within about 1s. 15-minute and hourly markets: candle backtest **not supported** (15M pick test -14.4%, t -3.25). Kalshi prints fit fair value best at 0s lag, and takers who paid below fair lost 8-13%.
- Across many Kalshi / Polymarket studies, the one edge that survived pre-registration (Polymarket US esports) was a **leader/follower** structure: a thin follower venue copying an informed leader venue. Liquid crypto venues look like the opposite case: tightly arbitraged by market makers.
- Retail fees on US venues at entry tiers are roughly 0.1-0.9% a trade. That alone kills most short-horizon signals (see Microstructure).

---

## 1. Cross-exchange relative value / price dispersion (US CEXs and DEXs)

### Takeaway
The large cross-exchange gaps in Makarov & Schoar (2020) were mostly **cross-border** and caused by capital controls. Within one country, gaps were about 1% even in 2017-18. The follow-up literature finds the opportunities shrank greatly after April 2018 and were "hardly possible to exploit" after that. Among US-accessible venues, a solo trader is unlikely to capture anything net of 0.1-0.6% taker fees and transfer times. The remaining dislocations are cross-border (Korea) or appear in outages and crashes, when execution is hardest.

### Cited Findings
- [Academic] Makarov & Schoar (JFE 2020) found large, recurrent arbitrage gaps that often lasted for weeks. The US-Korea price ratio was above 15% in early 2018, while price gaps between exchanges in the same country typically did not exceed 1% on average. — [LSE working paper PDF](https://personal.lse.ac.uk/makarov1/index_files/CryptocurrencyMarkets.pdf); [RePEc JFE record](https://econpapers.repec.org/RePEc:eee:jfinec:v:135:y:2020:i:2:p:293-319)
- [Academic] Makarov & Schoar's explanation: transaction costs can't explain the spreads. Capital controls and too little arbitrage capital do. Gaps widen when bitcoin rises, and more in countries with higher premia. — [CFA Digest summary](https://rpc.cfainstitute.org/research/cfa-digest/2020/10/dig-v50-n10-4); [Harvard Law School Forum](https://corpgov.law.harvard.edu/2019/09/21/trading-and-arbitrage-in-cryptocurrency-markets)
- [Academic] Crépellière, Pelster & Zeisberger, "Arbitrage in the market for cryptocurrencies" (J. Financial Markets 2023): opportunities existed, but their size "decreased greatly from April 2018 onward," and trading-strategy tests found it "hardly possible to exploit existing price differences since then." Informed trading is correlated with fewer opportunities. — [Paderborn TAF WP 067](https://wiwi.uni-paderborn.de/fileadmin-wiwi/cetar/TAF_Working_Paper_Series/TAF_WP_067_CrepellierePelsterZeisberger2022_rev.pdf); [UZH Blockchain Center](https://www.blockchain.uzh.ch/publication/arbitrage-in-the-market-for-cryptocurrencies/); [Decrypt summary](https://decrypt.co/245963/professor-coin-free-lunch-cryptocurrency-markets)
- [Academic] Later work (cited in a 2024 Finance Research Letters paper) also reports arbitrage opportunities fell substantially after 2018. — [Cardiff ORCA PDF](https://orca.cardiff.ac.uk/173664/1/1-s2.0-S154461232401393X-main.pdf)
- [Practitioner] The Korean "kimchi premium" still opens up. It reached 9.7% on Feb 2 2025 (a 10-month high) and was above 13% in April 2024. It persists because Korean capital controls and AML rules make the trade hard to execute; one source cites a $10,000-per-transaction remittance cap. — [The Block](https://www.theblock.co/news/markets/2025-02-02-south-koreas-bitcoin-kimchi-premium-soars-to-10-month-high-amid-trump-led-tariff-war-concerns-338432)
- [Practitioner] The kimchi premium was about 1-2% in late Nov 2025 and is reported near 1% by early 2026. Sources disagree on exact dates. — [CryptoSlate](https://cryptoslate.com/bitcoins-kimchi-premium-is-on-life-support-after-south-korea-targets-bithumb/)
- [Practitioner, non-peer-reviewed] Price gaps can reappear during sudden volatility or exchange outages, 2021-2025. — [Medium post](https://medium.com/@gwrx2005/high-frequency-arbitrage-and-profit-maximization-across-cryptocurrency-exchanges-4842d7b7d4d9)
- [Practitioner] Coinbase Exchange's standard fee schedule: $0-10K monthly volume pays 60 bps taker / 40 bps maker. Fees fall to 12 / 3 bps only at $75M-250M a month. — [Coinbase Exchange fees help page](https://support.coinbase.com/en/exchange/trading-and-funding/exchange-fees)

### Inferences
- [Hypothesis] Who is on the other side: on liquid US venues, professional market makers who quote across all of them with pre-positioned inventory, so no transfer is needed. At $5-25k, a retail trader has to pre-fund every venue, splitting a small bankroll, and pays retail taker fees on both legs. A 2-leg round trip at 40-60 bps a leg needs a gap above ~1-2% just to break even.
- [Hypothesis] Why the remaining gaps persist: they come from barriers a US retail trader can't cross either (Korean capital controls) or appear in outages when withdrawals are paused. The Oct 10 2025 crash (section 3) is the template: the gaps are real, but unexecutable.
- [Hypothesis] DEX vs CEX: on-chain gaps are contested by MEV searchers and block builders with priority access. A solo trader without private orderflow is structurally last in line.
- Likelihood a $5-25k US retail trader captures it net of costs: **very low** on BTC/ETH. Slightly better on thin alt pairs, but those are the pairs where wash trading and withdrawal pauses distort backtests.
- Backtest pitfalls: last-trade prices on stale books show phantom gaps. Reported volume on some venues is wash-traded. Backtests ignore withdrawal and network fees, confirmation times and deposit holds. Using Binance.com prices assumes a venue US persons can't use. Simultaneous fills on both legs are assumed. Downtime minutes are dropped, and those are exactly when gaps appear.
- Data needed: tick or top-of-book L2 data from each venue, with timestamps synced; deposit and withdrawal status histories; fee tiers. The team's own `arb_logger` method (both books read at each episode, stale-book flags) carries over directly.

### Gaps
- No peer-reviewed estimate found for dispersion among **US-only** venues (Coinbase, Kraken, Gemini, Binance.US, Bitstamp, Crypto.com, Robinhood) for 2024-2026. Binance.US's thin liquidity after 2023 (and any resulting dislocations) was not checked.
- Robinhood crypto is payment-for-order-flow with spread-embedded pricing. Whether it ever prices off-market wasn't researched.
- Current fee schedules for Kraken, Gemini and Bitstamp weren't fetched. Coinbase's current fees differ across sources: a third-party review dated March 2026 gives 0.00-0.40% maker and 0.05-0.60% taker. — [CryptoSlate review](https://cryptoslate.com/crypto-exchanges/coinbase-exchange-review/)

---

## 2. Basis on dated futures (CME, CME micro, Coinbase Derivatives) and cash-and-carry after spot ETFs

### Takeaway
The CME basis was very rich in 2024, near 25% annualized in Feb 2024 and over 20% in Nov 2024. Spot-ETF-long / CME-short trades by hedge funds then compressed it. By 2026 it was **below T-bill and two-year Treasury yields**: about 3% annualized, below the two-year yield for 157 days as of Aug 2026. Hedge funds cut CME net shorts 89% from the Dec 2024 peak. The trade is legal and accessible to US retail (CME micros plus spot or ETF, or Coinbase Derivatives), but on 2026 evidence it is not an edge. It is a pro-cyclical carry that pays only in euphoric regimes, and it closely resembles the funding carry the team already rejected.

### Cited Findings
- [Practitioner/CF Benchmarks] CME BTC basis (annualized): approached 25% in Feb 2024; above 20% in Nov 2024; 15-20% after the late-2024 election; briefly below zero in Mar 2025; under 10% in Apr 2025; near 10% in May 2025. In "extreme greed" periods, contango is 15-30%. — [CF Benchmarks, Oct 16 2025](https://www.cfbenchmarks.com/blog/revisiting-the-bitcoin-basis-how-momentum-sentiment-impact-the-structural-drivers-of-basis-activity)
- [Practitioner/CF Benchmarks] Drivers: mainly price momentum and sentiment, not storage or financing as in commodities. A MACD Z-score and the 90-day Z-score of the 30-day return correlate 0.50 and 0.54 with the CME basis. Most US spot ETFs strike NAV off BRRNY, and CME settles on BRR. Who trades it: institutional investors and leveraged funds (long spot or ETF, short CME). — [CF Benchmarks](https://www.cfbenchmarks.com/blog/revisiting-the-bitcoin-basis-how-momentum-sentiment-impact-the-structural-drivers-of-basis-activity)
- [Practitioner/CF Benchmarks] Its own one-year backtest of a basis overlay (harvest when the basis exceeds SOFR + 300 bps) raised Sharpe from 1.33 to 1.51. The source carries a vendor disclaimer and is a single year. — [CF Benchmarks](https://www.cfbenchmarks.com/blog/revisiting-the-bitcoin-basis-how-momentum-sentiment-impact-the-structural-drivers-of-basis-activity)
- [Practitioner/CME] CME describes the 2024-25 rise of spot-ETF-versus-CME basis trading. — [CME OpenMarkets, 2025](https://www.cmegroup.com/openmarkets/equity-index/2025/Spot-ETFs-Give-Rise-to-Crypto-Basis-Trading.html)
- [Practitioner/media] Hedge funds cut their CME BTC net short 89% from the Dec 2024 peak. CME BTC open interest fell below $8B in March 2026 and to $7.2B in early April 2026 (a 14-month low) as the ETF basis trade unwound. — [The Block, Apr 9 2026](https://www.theblock.co/news/business/2026-04-09-cme-bitcoin-futures-activity-slumps-to-14-month-low-as-basis-trade-unwind-drains-institutional-demand-396722); [Hedgeweek](https://hedgeweek.com/news/hedge-funds-unwind-bitcoin-basis-trades-as-cme-short-positions-fall-89)
- [Practitioner/media] "Wall Street pulls back from bitcoin's money-spinning basis trade." — [Bloomberg, Jan 21 2026 (paywalled)](https://www.bloomberg.com/news/articles/2026-01-21/wall-street-pulls-back-from-bitcoin-s-money-spinning-basis-trade); [Advisor Perspectives](https://www.advisorperspectives.com/articles/2026/01/22/wall-street-pulls-back-bitcoin-trade)
- [Practitioner/CoinDesk via FXStreet, citing Glassnode] Carry returned 20%+ in the 2021 bull market. It was about 3% as of Aug 3 2026, with the three-month basis below the two-year Treasury yield (about 3.8%) for 157 days, the longest stretch apart from Aug 2022-Jan 2023. — [FXStreet/CoinDesk, Aug 3 2026](https://www.fxstreet.com/cryptocurrencies/news/the-bitcoin-futures-yield-collapse-once-over-20-now-less-than-treasury-notes-202608031149)
- [Practitioner/Coinbase] Coinbase Financial Markets (a CFTC-registered FCM) launched US "perpetual-style" futures in July 2025. They have 5-year expiries, trade 24/7 and pay funding hourly: longs pay shorts when the premium is positive. — [Coinbase Help: US perpetual-style futures](https://help.coinbase.com/coinbase/derivatives/us-perpetual-futures-overview); [FOW, Jul 22 2025](https://www.fow.com/insights/coinbase-hails-arrival-of-perpetual-style-futures-in-us); [Interactive Brokers FAQ](https://www.interactivebrokers.com/support/faq/articles/coinbase-perpetual-style-contracts-1291721814)

### Inferences
- [Hypothesis] Why the edge existed: in 2021 and 2024 there were too few arbitrageurs to meet leveraged retail long demand. Spot ETFs (cheap, custody-free spot for hedge funds) brought in arbitrage capital, and the basis compressed. That is classic decay through crowding. Who is on the other side: leveraged directional longs, via CME and offshore perps. Since 2025 the basis's own arbitrageurs are on the other side too.
- [Hypothesis] Would it persist? Only as a regime trade: rich in euphoric bull phases (15-30% per CF Benchmarks), near or below the risk-free rate otherwise. A rule like "carry only when basis > T-bill + X" works out as a long-sentiment timing rule, and its returns come in the same states the team's funding-carry study found most dangerous (crashes, margin calls).
- US-legal routes: (a) long spot BTC or ETF plus short CME micro BTC futures through a futures broker; (b) long spot plus short Coinbase dated or perp-style futures. Practical issues at $5-25k: contract granularity (a micro contract is a fraction of 1 BTC, so hedge ratios are lumpy); futures margin on one account and spot on another, so no cross-margining at retail; and monthly rolls with spread costs. Unlike offshore perps, there are no outages to worry about on CME. That is a real improvement over the team's failed Binance version.
- Likelihood net of costs: **low as alpha, possible as cash management** when the basis is well above T-bills. The 2026 evidence (below T-bills) says don't build it now. It's worth monitoring the CME basis against SOFR as a free, low-maintenance signal.
- Backtest pitfalls: annualized basis quoted on the front month ignores roll costs and the bid-ask on both legs. It also ignores margin calls in rallies: the short futures leg loses cash daily while the spot gain is unrealized. The spot leg's tracking: ETF NAV uses BRRNY, CME settles on BRR, and ETFs trade only in US hours. Survivorship isn't an issue here (BTC/ETH only).

### Gaps
- Exact current CME micro BTC/ETH contract sizes, margin requirements and fees were not fetched this session (check CME product pages).
- No data on the Coinbase dated-futures basis or recent Coinbase US perp-style funding levels (Coinglass lists a COINBASE funding page that wasn't opened).
- No peer-reviewed study of the post-ETF CME basis was found; all basis evidence here is practitioner.
- CME ETH basis levels for 2024-26 weren't found.

---

## 3. Liquidation cascades, post-liquidation reversal or continuation, funding / OI extremes as signals

### Takeaway
There is **no rigorous academic evidence** (found this session) that liquidation cascades or funding / OI extremes predict returns net of costs. The literature measures leverage and liquidations but doesn't test trading rules. Practitioner "leverage flush" studies are anecdotal. The Oct 10-11 2025 crash (~$19B liquidated officially; one source says real losses may exceed $50B) shows the event can be huge, but also that liquidity, oracles and venues fail during it. Venues were down (dYdX ~8h), auto-deleveraging closed even hedged shorts, and most liquidation volume was on offshore or DeFi venues US persons can't use. A US retail trader could at most trade a post-cascade reversal on spot, CME or Coinbase, with no evidence base.

### Cited Findings
- [Practitioner/CoinShares] About $19B of liquidations on Oct 10 2025 followed the 100% China tariff announcement. That is 9x the Feb 2025 crash and 19x the March 2020 and FTX events. The official total is "likely understated: real losses could exceed $50 billion." BTC fell from about $122,574 to about $104,782 (>14%) on Oct 10-11. — [CoinShares](https://etp.coinshares.com/insights/knowledge/billions-in-liquidations-what-happened/)
- [Practitioner/FTI Consulting] Auto-deleveraging (ADL) turned the sell-off into a spiral: "some of the best-hedged shorts found their positions reduced or entirely closed to maintain exchange solvency." Market makers pulled bids or hit risk limits. — [FTI Consulting](https://www.fticonsulting.com/insights/articles/crypto-crash-october-2025-leverage-met-liquidity)
- [Practitioner/Substack, CoinGecko] Hyperliquid had over $10B of positions force-closed, the most of any venue. Some oracles misfired, dYdX was reportedly offline nearly 8 hours, and Binance reportedly used ~$188M to cover bad debt. These are secondary sources, not verified. — [insights4vc Substack](https://insights4vc.substack.com/p/inside-the-19b-flash-crash); [CoinGecko explainer](https://www.coingecko.com/learn/october-10-crypto-crash-explained)
- [Academic, arXiv] A BTC futures liquidation and leverage paper estimates the leverage of liquidated traders. Average daily long and short liquidations are 3.51% and 1.89% of open interest. It doesn't test return prediction. — [arXiv 2102.04591](https://arxiv.org/pdf/2102.04591)
- [Academic, arXiv] A BitMEX funding-rate paper suggests funding could help forecast trends, but leaves testing a funding-based strategy against buy-and-hold to future work. — [arXiv 1912.03270](https://arxiv.org/pdf/1912.03270)
- [Practitioner] CryptoQuant's "leverage flush" event studies (OI drops conditioned on funding) are anecdotal. Its highlighted example (7-day funding ~0.0014%, "nobody was crowded") was followed by further decline. — [CryptoQuant blog](https://cryptoquant.com/blog/6b00240125900016f06619dd-Bitcoin-Funding-Rates-and-Open-Interest-How-to-Read-a-Leverage-Flush)
- [Practitioner/Glassnode] Infers leveraged opening and closing from price and OI. Descriptive. — [Glassnode](https://research.glassnode.com/leverage-position-openings-and-closures/)

### Inferences
- [Hypothesis] Why a reversal edge could exist: forced sellers are price-insensitive, so liquidity providers who buy from them earn a premium (classic liquidity provision, as in equity flash crashes). Who is on the other side: liquidated leveraged traders and ADL'd hedgers. Why it might persist: the people best placed to provide liquidity (market makers) hit their risk limits at exactly that moment (FTI). Why it might not: these events are rare (a handful a year at most), so any backtest has only a few independent observations. Continuation is as plausible as reversal: the Oct 2025 event was preceded by "dangerous setups" (BeInCrypto, practitioner) and its trigger was news.
- [Hypothesis] Funding and OI extremes are mostly a **sentiment / positioning** variable. Section 2's CF Benchmarks finding (basis tracks momentum and sentiment) suggests they are largely a function of recent returns. Any predictive content has to be tested net of momentum.
- US-legality: liquidation data comes mostly from offshore perps (Binance, Bybit, OKX, Hyperliquid). Reading that public data as a signal is fine. Trading those venues is generally not permitted for US persons (see Gaps). A signal from offshore data executed on Coinbase spot or CME is technically doable. CME is closed on weekends, and Oct 10 2025 was a Friday evening US time going into the weekend.
- Likelihood net of costs: **unknown, low confidence**. Too few events for a pre-registered test with t >= 3. If tested, use a fixed rule (e.g. buy spot after liquidations exceed X% of OI within 1h, hold N hours) over the whole history, and count events, not bars.
- Backtest pitfalls: liquidation totals are exchange-reported and known to be incomplete (Binance reported only one liquidation per second per symbol for years, a widely cited practitioner claim not verified here). Last-trade prints during the crash are unfillable: wicks to near zero on some alt pairs. Exchange downtime removes the bars where the "entry" would happen. ADL means even a "hedged" backtest position may have been closed. Look-ahead in event selection is the biggest risk (choosing "big cascades" after the fact).
- Data needed: liquidations by venue (Coinglass-type aggregates, of uncertain completeness), OI and funding by venue, 1-min OHLCV including outage periods, and venue status histories.

### Gaps
- No peer-reviewed study testing liquidation-cascade reversal or funding / OI extreme rules net of costs was found. A targeted SSRN / Google Scholar search ("perpetual futures funding rate predictability", "liquidation cascade return reversal") is the next step.
- Binance's liquidation-reporting cap and its change date weren't verified from a primary source.
- The legal status of each offshore venue for US persons wasn't fetched from primary sources (venue terms of service, CFTC enforcement actions). The brief's premise ("offshore perps generally barred to US persons") was not independently verified here.

---

## 4. Order-flow and microstructure: book imbalance, trade-flow toxicity, maker rebates

### Takeaway
Book imbalance and order-flow features have **real but tiny short-horizon predictive power** (R² of ~0.1 in one study's imbalance regressions). Several papers find the patterns consistent across assets. But the horizon is seconds to minutes, and the size is far below a retail fee of 40-60 bps taker / 0-40 bps maker. Maker economics on Coinbase only become favourable at very high volume tiers, or in the Liquidity Program, which is set by share of exchange volume. A $5-25k account will never reach those tiers. The team's own Polymarket US maker tests found adverse selection (fills right after the leader moves), and the same mechanism applies here. **Not capturable at retail scale.**

### Cited Findings
- [Academic, arXiv 2026] "Explainable Patterns in Cryptocurrency Microstructure": order-book and trade features show "remarkably similar predictive importance and SHAP dependence shapes across assets." It is validated with a conservative top-of-book taker backtest and a maker backtest. The returns weren't visible in what I retrieved. — [arXiv 2602.00776](https://arxiv.org/html/2602.00776)
- [Academic, arXiv] Imbalance regressions on Bybit and HBDM BTC/USD books: classical imbalance R² about 0.12 / 0.09, proposed measure about 0.16 / 0.13. — [arXiv 2506.05764](https://arxiv.org/html/2506.05764v2)
- [Academic] Albers & Cucuringu, "Fragmentation, Price Formation and Cross-Impact in Bitcoin Markets": sub-second cross-venue price formation, with PnL calculations that include transaction costs. The net-of-cost answer wasn't found in the retrieved text. — [arXiv 2108.09750](https://arxiv.org/pdf/2108.09750)
- [Practitioner/Coinbase] Coinbase Exchange's standard fee tiers: 60 bps taker / 40 bps maker at $0-10K a month, down to 12 / 3 bps at $75M-250M. — [Coinbase Exchange fees](https://support.coinbase.com/en/exchange/trading-and-funding/exchange-fees)
- [Practitioner/Coinbase] The Coinbase Exchange Liquidity Program has four tiers with taker fees of about 0.0115-0.0375%. Qualification depends on a client's share of Coinbase's total maker or taker volume, evaluated monthly. Stablecoin pairs: makers pay 0.00%. — [Liquidity Program overview PDF](https://coinbase.bynder.com/m/2ffb9e1d7bd41fc9/original/Coinbase-Exchange-Liquidity-Program-Overview.pdf); [Coinbase blog: stable pair trading](https://www.coinbase.com/blog/coinbase-exchange-unlocks-stable-pair-trading)
- [Team result] Polymarket US maker simulation: fills were adversely selected (negative markout at every offset up to 4c), because the follower's ask dropped through a stale bid after the leader moved. Kalshi crypto: the market reprices off spot within ~1s. — [CLAUDE.md](file://CLAUDE.md)

### Inferences
- [Hypothesis] Why the signal exists: inventory and queue dynamics. A thin side of the book gets eaten first. Who is on the other side: HFT market makers who see the same book with sub-millisecond latency and co-located or cloud-region-adjacent infrastructure. Why it persists: it is an edge for the fastest, cheapest participants. It is their compensation for capital, technology and rebates, not a free lunch.
- [Hypothesis] For retail without colocation, the only plausible microstructure angle is **passive execution to cut costs** (post-only limit orders for an otherwise slow strategy), not a stand-alone strategy. Even then, the adverse-selection finding means a maker fill isn't really "fee saved": fills come disproportionately when the price is about to move against you.
- Likelihood net of costs: **near zero** as a strategy; modest as an execution improvement.
- Backtest pitfalls: assuming fills at the touch without queue position; ignoring that your resting order changes the book; mid-price "returns" that can't be captured across the spread; latency of a home or cloud connection (the team measured 22-110 ms to various venues from Ashburn); exchange-reported book snapshots with gaps; wash-traded venues showing fake depth.

### Gaps
- Net-of-cost results of the cited microstructure papers weren't extracted (full text not read).
- Kraken, Gemini and Bitstamp maker programs weren't checked. Some venues have had maker rebates (negative maker fees) at top tiers; not verified for 2026.
- Coinbase Derivatives (CDE) maker or market-maker programs weren't researched.

---

## 5. Time-series momentum, trend following, cross-sectional factors, volatility management, seasonality

### Takeaway
Liu & Tsyvinski (RFS 2021) and Liu, Tsyvinski & Wu (JF 2022) establish **in-sample** that crypto has strong time-series momentum and that market, size and momentum factors span crypto returns. Later evidence is mixed. Time-series momentum looks more robust than cross-sectional momentum, but it is concentrated in bull markets and prone to severe crashes. Cross-sectional momentum is weak in several replications; size is the most consistent factor, but small coins are the least tradable on US venues. Volatility management has only weak (blog-level) crypto evidence. Calendar and hour-of-day effects are documented but not persistent over time. Of all the niches, **slow (daily/weekly) BTC/ETH trend following with volatility scaling is the most practical for US retail**: low turnover, so fees matter little, and executable on Coinbase spot or CME micros. But the evidence that it beats buy-and-hold risk-adjusted out of sample is not strong, and it is a beta-timing strategy, not an arbitrage.

### Cited Findings
- [Academic] Liu & Tsyvinski, "Risks and Returns of Cryptocurrency" (RFS 34(6), 2021): crypto returns have no exposure to most stock-market and macro factors. A strong time-series momentum effect and investor-attention proxies forecast returns. Returns load on network (adoption) factors, not production-cost factors. Sample: BTC, XRP, ETH. — [NBER w24877](https://nber.org/papers/w24877); [RePEc RFS](https://ideas.repec.org/a/oup/rfinst/v34y2021i6p2689-2727..html)
- [Academic] Liu, Tsyvinski & Wu, "Common Risk Factors in Cryptocurrency" (JF 77(2), 2022): a three-factor model (crypto market, size, momentum) accounts for the excess returns of all nine successful zero-investment strategies. The momentum effect is stronger among larger coins; the below-median-size momentum strategy gives an insignificant 0.6% weekly. — [NBER w25882](https://www.nber.org/papers/w25882.pdf); [RePEc JF](https://econpapers.repec.org/RePEc:bla:jfinan:v:77:y:2022:i:2:p:1133-1177)
- [Academic, working paper] Han, Kang & Ryu: time-series momentum evidence is strong, cross-sectional momentum weak. Buying the market after it falls gives negative profits in most cases, so the effect is concentrated in bull markets. — [AUT PDF](https://acfr.aut.ac.nz/__data/assets/pdf_file/0009/918729/Time_Series_and_Cross_Sectional_Momentum_in_the_Cryptocurrency_Market_with_IA.pdf)
- [Academic] Grobys & Sapkota (Economics Letters 2019), 143 coins 2014-2018: no strong support for momentum; some strategies have negative payoffs. — as summarised in search results; original not opened. Related: [arXiv 1903.06033](https://www.arxiv.org/pdf/1903.06033)
- [Academic, Springer 2025] Crypto momentum is subject to severe crashes. Ambiguous results across studies may reflect sample specificity and outliers. — [Springer s11408-025-00474-9](https://link.springer.com/article/10.1007/s11408-025-00474-9)
- [Academic, arXiv] "Cryptoasset Factor Models" (out-of-sample tests): cap, momentum and high-low-volume factors add value, momentum by a large margin; volatility is not a good predictor in out-of-sample Fama-MacBeth tests. — [arXiv 1811.07860](https://arxiv.org/pdf/1811.07860)
- [Student theses, not peer-reviewed] An Erasmus thesis finds size and market robust but momentum (conventional and TS) not. A 2026 Aalborg thesis finds a size premium and regime-dependent momentum, and concludes the factors capture common variation but are not priced sources of cross-sectional risk. — [Erasmus thesis](https://thesis.eur.nl/pub/62670/Thesis.pdf); [Aalborg thesis 2026](https://projekter.aau.dk/projekter/files/839386480/master_thesis_final2026.pdf)
- [Practitioner/blog] Volatility-managed crypto portfolios had more than 3x the Sharpe and 1/3 the drawdowns of equal-weight. The author flags the small sample and asks whether the BTC result is "a fluke." No peer-reviewed crypto-specific vol-management study was found. — [Medium/Coinmonks](https://medium.com/coinmonks/whats-vol-got-to-do-with-it-886b57c2d762)
- [Academic] Baur et al. (Finance Research Letters 2019), more than 15M observations across 7 exchanges: time-of-day, day-of-week and month effects in returns exist in some periods, with "no persistent effects across time." — [IDEAS/RePEc](https://ideas.repec.org/a/eee/finlet/v31y2019icp78-92.html); [UWA repository](https://research-repository.uwa.edu.au/en/publications/bitcoin-time-of-day-day-of-week-and-month-of-year-effects-in-retu/)
- [Academic] Time-of-day effects in BTC activity and volatility have strengthened over time while diminishing at the weekend. This is about activity and volatility, not returns. — [Cardiff ORCA PDF (FRL 2022)](https://orca.cardiff.ac.uk/151082/1/1-s2.0-S1544612322003269-main.pdf)
- [Practitioner/Quantpedia] Quantpedia examined simple Bitcoin calendar effects (title "Are There Any Simple Calendar Effects in Bitcoin Market?"); content not read. — [Quantpedia](https://quantpedia.com/are-there-any-simple-calendar-effects-in-bitcoin-market/?a=6080)

### Inferences
- [Hypothesis] Why TS momentum might exist: slow diffusion of attention and adoption (Liu & Tsyvinski's attention result), retail trend chasing, and few short sellers in early years. Who is on the other side: late or contrarian retail, and in a crash, the momentum holders themselves. Why it might persist: limits to arbitrage (crash risk deters capital) and a behavioural source. Why it may have weakened: institutional entry via ETFs (2024+), CME and options markets, and the publication of the effect. No study found covers 2024-2026 out of sample.
- [Hypothesis] Cross-sectional momentum and size are **largely uncapturable for a US retail trader**: the coin universe in those papers includes many tokens not listed on US venues. Small-cap legs require shorting, which is unavailable on US spot venues (no shorting of alts at retail; perp-style futures on Coinbase cover only a few assets). Long-only top-N tilts on Coinbase are feasible but are mostly market beta.
- [Hypothesis] Vol-scaling is theoretically motivated (Moreira & Muir) and practically cheap. Its main documented benefit in crypto (blog-level) is drawdown reduction. Treat as risk management, not alpha.
- Seasonality: weekend and hour effects should be treated as decayed or unstable (Baur et al. "no persistent effects"). Shifts after ETF launches are plausible (US-hours price discovery via ETF creation and redemption and CME), but no 2024-26 study was found.
- Likelihood net of costs for US retail: **TS trend on BTC/ETH: feasible to run, low turnover; edge vs buy-and-hold uncertain.** Cross-sectional factors: low. Seasonality: low.
- Backtest pitfalls (big here): **survivorship** (coin lists from today's CoinGecko/CMC omit dead coins; using them biases momentum and size); **wash-traded volume** inflating liquidity filters; prices from Binance.com for coins not listed on US venues; 24/7 data with gaps or bad prints; "weekly" rebalancing at a close that isn't a real close in a 24/7 market; ignoring the 0.4-1.2% round-trip retail cost on high-turnover factor portfolios; multiple-testing over lookbacks and thresholds (the team's registry and fixed-rule practice is the right defence).
- Data needed: survivorship-free daily (or hourly) OHLCV for every coin listed historically, with listing and delisting dates per US venue; market caps; risk-free rate.

### Gaps
- No peer-reviewed out-of-sample test of the LTW factors on 2022-2026 data was found.
- No quantitative 2024-26 evidence on BTC trend following after ETFs (CTAs now trade CME BTC futures; their share is unknown).
- Grobys & Sapkota and the Springer crash paper's specific numbers weren't read.
- No study on day-of-week or hour-of-day effects after Jan 2024 (post-ETF) was found.

---

## 6. Cross-asset lead-lag (BTC to alts, crypto vs equity futures, ETF flows, stablecoin flows)

### Takeaway
BTC-to-altcoin lead-lag is documented at **seconds to about a minute** (one tick study: 16-118s, mean about 57s, BTC leading ADA). At tick level the direction can reverse, and lead-lag weakens at the US equity open. That horizon belongs to HFTs, and the retail fee alone is larger than the move. ETF flows mostly **follow** price (practitioner analysis: correlation 0.54 with the prior week, 0.03 with the next week). One study claims flows predict prices, unverified. Crypto vs equity-index-futures lead-lag at minute frequency and stablecoin-mint signals had no rigorous evidence found. This is the niche most analogous to the team's one surviving edge (leader/follower), but on liquid crypto venues the follower catches up in seconds, as the team's Kalshi crypto study found.

### Cited Findings
- [Academic] Tick-by-tick BTC vs Cardano: BTC leads by 16-118 seconds, about 57s on average. — [CBS thesis: High-Frequency Lead-Lag Relationships in the Bitcoin Market](https://research-api.cbs.dk/ws/portalfiles/portal/59795067/612646_High_Frequency_Lead_Lag_Relationships_in_The_Bitcoin_Market.pdf)
- [Academic] Kurihara & Matsumoto: lagged BTC-to-altcoin transmission at 1-minute intervals, pronounced in small caps, with trading strategies tested. They say predictability "remains inconclusive." — [Tokyo Tech repository](https://t2r2.star.titech.ac.jp/rrws/file/CTT100941776/ATD100000413/)
- [Academic, thesis] Tick-level order-book data: BTC "often assumes a lagging position" in high-frequency relationships, contrary to lower-frequency studies. Lead-lag weakens during US stock-market opening hours. — [Southampton thesis](https://eprints.soton.ac.uk/504578/1/Final_Thesis_for_archive.pdf)
- [Practitioner/DWF Labs] Over 694 trading days, BTC ETF flows followed prices: correlation 0.54 with the preceding week's return, 0.03 with the next week's. Only 8 major corrections in the sample. Market-maker research, not peer-reviewed. — [Cointelegraph](https://cointelegraph.com/news/bitcoin-etf-flows-follow-price-trends-dwf-labs); [Forklog](https://forklog.com/en/dwf-labs-questions-whether-etf-flows-predict-bitcoins-future-price-moves/)
- [Contradicting, unverified] Mazur & Polyzos reportedly find "strong predictive power of net flows to Bitcoin spot ETFs." I couldn't verify it from the original. — [Cryptonews summary](https://cryptonews.com/exclusives/how-bitcoin-etfs-inflows-and-outflows-impact-btc-price/)
- [Academic, Ledger journal] Guliyev & Ahmadova test cointegration of ETF flows and BTC price. Result not retrieved. — [Ledger](https://ledger.pitt.edu/ojs/ledger/article/download/393/333?inline=1)
- [Practitioner] Commentator backtests disagree: one contrarian flow strategy "beats buy and hold," another piece says flows reinforce momentum rather than lead it. — [Nasdaq/Bitcoin Magazine](https://www.nasdaq.com/articles/easy-bitcoin-etf-flow-strategy-beats-buy-and-hold-40); [Bitcoin Magazine](https://bitcoinmagazine.com/markets/bitcoin-etf-strategy-btc-buy-hold)
- [Team result] Kalshi crypto: after 5 bp/s spot jumps, Kalshi had moved ~40% of the model's fair move by 1-2s and 85% by 5s. Takers who paid below fair lost. — [CLAUDE.md](file://CLAUDE.md)

### Inferences
- [Hypothesis] Why lead-lag exists: price discovery is concentrated in the deepest instruments (BTC perps offshore, CME during US hours). Followers are thin books whose market makers re-quote with a delay. Who is on the other side: stale resting quotes, which belong to market makers who are themselves racing to re-quote. Why it persists: only for whoever is fastest. Retail at 40-60 bps taker against a move that typically lasts seconds can't win.
- [Hypothesis] Daily ETF flow data is published after the close (issuers / aggregators), so by construction it is a lagging indicator for a 24/7 asset. The DWF result fits that.
- [Hypothesis] The one structural analog to the team's esports edge would be a **thin US venue that copies an offshore leader with a delay** (e.g. a small alt pair on Gemini or Binance.US against Binance.com perps). That is a testable, pre-registrable hypothesis using the team's leader/follower screen (follower share of gap closure, Brier, follower tradable by a US person). Expect thin size and wide spreads, as in Polymarket US.
- Likelihood net of costs: **very low for BTC-to-alt and ETF flows at retail**; unknown but testable for thin-US-venue-follows-offshore.
- Backtest pitfalls: non-synchronous timestamps across venues create spurious lead-lag (the team's "minute label" lesson on Polymarket history); bar-close vs real time; using the leader's mid while the follower's ask is what you pay; ETF flow data timestamps (published T+0 evening or T+1).

### Gaps
- No rigorous study found on crypto vs equity-index-futures (ES/NQ) lead-lag after ETFs.
- No study found on stablecoin mints and burns, or exchange stablecoin inflows, as a return predictor. Only practitioner dashboards exist (Glassnode, CryptoQuant), none read.
- The Mazur & Polyzos paper wasn't located.

---

## 7. Options and volatility: VRP (Deribit) and what US persons can trade

### Takeaway
Academic work using Deribit options finds a BTC variance risk premium **larger than the S&P 500's** and regime-dependent. But Deribit isn't available to US persons. US routes are listed options on the spot ETFs: IBIT options from Nov 19 2024 (position limits raised from 25,000 to 250,000 contracts in 2025), CME options on BTC/ETH futures, and CBOE-listed options on other crypto ETFs. Selling volatility is a premium-for-crash-risk trade. It earns in calm periods and loses in events like Oct 10 2025. Whether the premium survives in US-listed products, net of the wider spreads retail pays on options, is **not established** by anything found here. It is plausible and testable, but a short-vol book at $5-25k has severe tail risk unless spreads are defined-risk.

### Cited Findings
- [Academic, arXiv 2024] "Risk Premia in the Bitcoin Market": the first study of BTC risk premia from option data (Deribit). The BTC VRP is higher than the S&P 500's and varies between low- and high-volatility regimes. Investors appear more concerned about variance and downside risk when volatility is low. — [arXiv 2410.15195](https://arxiv.org/html/2410.15195v2)
- [Academic] Alexander & Imeraj, "The Bitcoin VIX and its Variance Risk Premium" (J. Alternative Investments 2020): a BTC implied-vol index from 15-minute Deribit prices, Mar 2019-Mar 2020, compared with 30-day realized variance. — [Sussex repository](https://sro.sussex.ac.uk/id/eprint/91094/)
- [Practitioner] Deribit Insights compares 30-day implied vol with later realized vol. A separate note finds the BTC premium's measured size depends heavily on how realized vol is estimated. — [Deribit Insights](https://insights.deribit.com/?p=21765); [practitioner note](https://bryanvine.github.io/alpha-research/paper1.html)
- [Regulatory] IBIT options began trading on Nov 19 2024 with a 25,000-contract position limit, the lowest for equity options. In 2025 the limit was raised to 250,000 contracts (Cboe rule change, SEC notice). Nasdaq sought further increases in Nov 2025. — [Cboe SR-CBOE-2025-056](https://cdn.cboe.com/resources/regulation/rule_filings/approved/2025/SR-CBOE-2025-056.pdf); [Federal Register, Aug 2025](https://www.federalregister.gov/documents/2025/08/13/2025-15321/self-regulatory-organizations-cboe-exchange-inc-notice-of-filing-and-immediate-effectiveness-of-a); [Cboe circular RC26-011](https://cdn.cboe.com/resources/regulation/circulars/regulatory/RC26-011-Position-and-Exercise-Limit-Increases-for-Options-on-iShares-Bitcoin-Trust-IBIT-.pdf); [Cointelegraph, Nov 27 2025](https://cointelegraph.com/news/nasdaq-ibit-bitcoin-etf-options-1-million?rand=50490)
- [Practitioner] Glassnode publishes IBIT ATM implied-vol metrics; TradingView shows IBIT IV term structure. — [Glassnode](https://research.glassnode.com/ibit-options-metrics-live-on-glassnode/); [TradingView](https://in.tradingview.com/symbols/NASDAQ-IBIT/options-volatility)

### Inferences
- [Hypothesis] Why VRP exists: buyers of crash protection and upside lottery tickets (retail calls, miners and treasuries hedging) pay a premium to the few willing to warehouse jump risk. Who is on the other side: hedgers and retail call buyers; in IBIT, also covered-call ETF writers (a growing product category), whose systematic supply could **compress** the premium in US-listed options in particular. This is a hypothesis; supply wasn't measured.
- [Hypothesis] Persistence: VRP is the most durable premium across asset classes, because it is compensation for crash risk, not a mispricing. It is not "free." October 2025 (a 14% BTC drop in hours, worse in alts) is the kind of event a short-vol book pays for. IBIT options trade only in US equity hours, so weekend gaps can't be hedged: a short-vol position in IBIT carries weekend jump risk that Deribit sellers can hedge 24/7.
- US retail feasibility: IBIT/ETHA options are available in a standard brokerage account with options approval. Defined-risk structures (put spreads, iron condors) fit a $5-25k account. CME options on futures need a futures account and have larger notional. Retail options commissions and spreads (several percent of premium on wings) may consume much of a VRP that is a few vol points.
- Likelihood net of costs: **moderate-plausible, unproven.** It's the niche with the best theoretical support for an ongoing premium that a US retail trader can legally access. A pre-registered backtest on IBIT option history (Nov 2024 onward: short, about 2 years) with realistic bid-ask fills is the needed next step. The sample will contain few crash events, so the backtest will **understate** tail risk.
- Backtest pitfalls: using mid prices (retail fills near the bid when selling); Deribit IV as a proxy for IBIT IV (different hours, fees and participants); ignoring early assignment on American-style ETF options; weekend gap risk; short history (survivorship of the "calm" period); volatility-estimator choice (the practitioner note's point).
- Data needed: IBIT/ETHA option chains with NBBO history (OPRA-derived), CME options settlement data, spot ETF prices, and realized vol from BRR/BRRNY.

### Gaps
- No study of VRP in **IBIT or CME** options (as opposed to Deribit) was found.
- Coinbase Derivatives options for US persons: not checked (unknown whether offered as of Dec 2026).
- ETHA options listing date and limits weren't checked.
- The numerical size of BTC VRP (vol points) from the arXiv paper wasn't extracted.

---

## 8. Token events: exchange listings, unlocks, airdrops, stablecoin depegs

### Takeaway
Listing announcements carry large short-run abnormal returns: one 2025 working paper reports a mean announcement-day return of **32.8% for Coinbase** and 22.7% for Binance. But the return is at the **announcement**, so capturing it requires owning the token beforehand, i.e. predicting listings or being first to react, which is a speed race. Post-listing returns turn negative in a cross-listing study. Unlocks show mostly negative price pressure in practitioner studies (Keyrock: about 90% of 16,000+ unlocks), with weakness starting ~30 days before, but trading it means shorting, which US retail mostly can't do on alts. Stablecoin depegs (USDC, March 2023) were caused by bank-run news, and the people who profited were redemption-capable arbitrageurs (521 on average a month for USDC, per one paper), mostly institutional.

### Cited Findings
- [Academic, working paper] Li, Luo, Wang & Wei (2025): positive short-run abnormal returns around listings on both venues. Average first-day return around announcement: Coinbase 32.8%, Binance 22.7%. They interpret it as certification, given Coinbase's more selective listing policy. — [Loyola conference PDF](https://loyola.edu/_media/sellinger-business/documents/academics/departments/finance/wealth-management-conference/speakers/J_Li.pdf)
- [Practitioner/Messari 2021] New Coinbase listings averaged a 91% gain over 5 days (headline). Controlling for outliers, returns ranged 0-66%, averaging 29%. The effect varies by token. — [CoinDesk](https://www.coindesk.com/markets/2021/04/07/coinbase-effect-means-average-91-token-price-gain-in-5-days-messari-says/); [Cointelegraph](https://cointelegraph.com/news/messari-new-coinbase-listings-really-do-outperform-rival-exchanges)
- [Practitioner/Coin Metrics 2020, contradicting] Average and median performance of new Coinbase markets: between -1% and +14% from 10 days before to 10 days after listing. — [Cointelegraph](https://cointelegraph.com/news/coinmetrics-finds-the-coinbase-effect-is-actually-pretty-lame)
- [Student thesis] 390 cross-listings across 11 exchanges (2020-21): positive abnormal returns before the event that turn negative from day 1 after. Listing-day abnormal return 2.35% (constant-mean model) / 2.02% (market model). — [Erasmus thesis](https://thesis.eur.nl/pub/59675/Final-Draft.pdf)
- [Academic, AFT 2025 (LIPIcs)] A conference paper on exchange listings was among the results; content not read. — [LIPIcs AFT 2025](https://drops.dagstuhl.de/storage/00lipics/lipics-vol354-aft2025/html/LIPIcs.AFT.2025.11/LIPIcs.AFT.2025.11.html)
- [Practitioner/Keyrock, market maker] Over 16,000 unlocks, ~90% create negative price pressure. Bigger unlocks move prices more (up to 2.4x). Team unlocks are the worst (-25%). Weakness often starts 30 days before the unlock. — [Keyrock](https://keyrock.com/from-locked-to-liquidity-what-16000-token-unlocks-teach-us/)
- [Practitioner/Offchain Data] Linear vesting has lower volatility than cliff vesting. Larger initial unlocks have less negative impact than smaller ones (beta-adjusted vs the Bloomberg Galaxy Crypto Index). — [Offchain Data substack](https://offchaindata.substack.com/p/the-optimal-token-vesting-schedule)
- [Practitioner, secondhand] Downside is statistically significant only when the unlock exceeds 5% of circulating supply (attributed to Gate via Streamflow). — [Streamflow](https://streamflow.finance/blog/token-unlock-report)
- [Fed] FEDS Note (Dec 17 2025): the SVB run triggered the USDC depeg; hourly volume reached nearly $2B on Mar 11 2023; net redemption requests reached $2B on Mar 10. — [Federal Reserve FEDS Note](https://www.federalreserve.gov/econres/notes/feds-notes/in-the-shadow-of-bank-run-lessons-from-the-silicon-valley-bank-failure-and-its-impact-on-stablecoins-20251217.html)
- [Academic] Ma, Zeng & Zhang, "Stablecoin Runs and the Centralization of Arbitrage": concentrating arbitrage trades run risk off against price stability. USDC arbitrage is more competitive, with 521 redeeming arbitrageurs in an average month. — [NBER conference paper](https://conference.nber.org/conf_papers/f188661/f188661.pdf)
- [Practitioner/Kaiko] Analysis of USDC depeg trading on DEXs and Curve, including bots. — [Kaiko](https://research.kaiko.com/insights/usdc-depeg-bots)

### Inferences
- [Hypothesis] Listings: the edge sits with whoever knows or reacts first: insiders, the exchange's own market makers, and bots that parse Coinbase's listing blog, X account and roadmap API. Retail on the other side buys after the announcement, near the top (the cross-listing thesis's post-listing reversal). A US retail trader could only (a) race the announcement (speed game, likely lost) or (b) short the post-listing drift (hard on US venues for new tokens). Prediction of listings from public signals (e.g. assets added to Coinbase's "roadmap" or custody) is a hypothesis with no evidence found.
- [Hypothesis] Unlocks: the information is public in advance (unlock calendars), so a pure "short before unlock" effect should get arbitraged by perp shorts offshore, and Keyrock's "starts 30 days before" fits that. For US retail without alt shorting, the usable form is **avoidance** (don't hold, or reduce, tokens ahead of large team or investor unlocks) inside a long-only strategy. Keyrock is a market maker with a commercial interest; its methodology isn't peer-reviewed.
- [Hypothesis] Depegs: buying a depegged fiat-backed stablecoin at a discount is a bet on the issuer's reserves and on redemption access. In March 2023 the payoff came on Monday when the government backstopped SVB depositors. Who is on the other side: panicking holders and DeFi positions being liquidated. Events are rare and idiosyncratic (algorithmic stablecoins like UST went to zero), so this is unbacktestable as a systematic strategy. Retail generally can't redeem directly (min sizes, institutional onboarding), so it is a long-the-discount trade on secondary markets.
- Airdrops: no systematic evidence was searched this session (see Gaps). Airdrop "farming" is effort-intensive and partly a sybil game, and many airdrops are geofenced to exclude US persons.
- Backtest pitfalls: listing studies use exchange-announced timestamps at daily resolution (the move happens in minutes); survivorship (delisted tokens dropped); returns measured on offshore venues where the token traded before its US listing (not accessible to a US person); outliers dominating means (Messari's 91% vs 29%).
- Data needed: Coinbase and other US venue listing and delisting announcements with exact timestamps; minute prices on venues where the token already trades; unlock calendars (with circulating supply at the time); stablecoin issuance and redemption data.

### Gaps
- No academic study of **airdrops** as a trading or return-event niche was searched or found.
- No 2023-2026 evidence on whether the Coinbase listing effect has decayed (Coinbase moved to listing far more assets since ~2024, which would erode certification, per the paper's own mechanism; hypothesis).
- Keyrock's methodology (abnormal-return model, windows) wasn't read.
- US-person eligibility for specific airdrops wasn't checked.

---

## 9. Exchange-specific behavioural inefficiencies and smaller, less efficient markets

### Takeaway
The best-documented persistent inefficiencies sit behind **barriers a US person can't legally or practically cross** (Korean capital controls; offshore-only venues). Within reach, the most promising pattern, by analogy with the team's one surviving edge, is a **thin, US-regulated follower venue copying a liquid offshore leader** (e.g. alt pairs on Binance.US, Gemini or Crypto.com vs Binance.com or Bybit). No study of that pattern for crypto spot was found. Testing it needs a pre-registered leader/follower screen. Expect tiny size at the best price and wide spreads, the same capacity ceiling the team hit on Polymarket US (median ~10 contracts at the best ask).

### Cited Findings
- [Academic] Gaps within one country were about 1% or less in 2017-18; large gaps were cross-border, explained by capital controls. — [Makarov & Schoar LSE PDF](https://personal.lse.ac.uk/makarov1/index_files/CryptocurrencyMarkets.pdf)
- [Practitioner] Korean capital controls and AML rules, plus a $10k-per-transaction remittance cap, limit kimchi-premium arbitrage. Korea is closed to foreign investors. — [The Block](https://www.theblock.co/news/markets/2025-02-02-south-koreas-bitcoin-kimchi-premium-soars-to-10-month-high-amid-trump-led-tariff-war-concerns-338432)
- [Practitioner] One analysis finds BTC had positive returns the following week and month when the kimchi premium approached zero. Small sample, not a guarantee. — [CryptoSlate](https://cryptoslate.com/does-thes-kimchi-premium-still-front-run-btc/)
- [Academic] Tick-level BTC lead-lag weakens during US equity opening hours, suggesting venue- and session-specific price discovery. — [Southampton thesis](https://eprints.soton.ac.uk/504578/1/Final_Thesis_for_archive.pdf)
- [Team result] The leader/follower screen generalises: the follower venue does most of the gap closing only where the leader is the informed venue (esports: global Polymarket leads US; non-sports: Kalshi leads US). Where the follower is quoted off sharper sources, "gaps" mean the leader is stale. — [CLAUDE.md](file://CLAUDE.md)

### Inferences
- [Hypothesis] A US retail edge could exist where: (1) a US venue has its own retail-heavy order book (not internalised against a global market maker's quote), (2) its market makers re-price slowly from the offshore leader, and (3) the leader is more accurate. Candidates: smaller alt pairs on Binance.US (liquidity drained since 2023), Gemini and Crypto.com. Who is on the other side: slow US-venue market makers and retail. Expected size: small. Why it might persist: too small for professional arbitrageurs to bother with, the same logic as Polymarket US esports.
- [Hypothesis] Kalshi crypto markets were already checked by the team: priced within ~1s, no edge.
- [Hypothesis] Robinhood and other PFOF / RFQ venues quote from wholesalers with spreads built in. Behavioural mispricing there is not capturable because the venue's price is the dealer's quote.
- The kimchi-premium "signal" (premium near zero, then BTC up) is a single-source, small-sample practitioner claim. Treat it as a hypothesis for a pre-registered test, not a finding.
- Backtest pitfalls: same as section 1, plus checking that the follower venue's displayed book is real (not stale or paused, as the team found with Kalshi paused markets) and that withdrawals and deposits are open.

### Gaps
- No academic or practitioner study found of price leadership between offshore venues and specific **US-regulated** venues (Binance.US, Gemini, Crypto.com, Kraken US) in 2024-2026.
- Liquidity and depth of alt pairs on US venues weren't measured.
- Legal detail: which venues and products are available to US residents by state (e.g. New York BitLicense restrictions) wasn't researched.

---

## Cross-cutting summary for the report writer (inferences, not new facts)

- **Ranked by realistic capture odds for a $5-25k US solo trader** (my judgement from the evidence above):
  1. Options VRP via IBIT/ETHA/CME options with defined risk: strongest theory, legal and accessible; unproven in US-listed products; tail risk.
  2. Slow BTC/ETH time-series trend with vol scaling: academically supported in-sample, low cost to run, mixed out-of-sample evidence; beta timing, not arbitrage.
  3. CME/Coinbase dated-futures basis: legal, mechanically simple, but below T-bills in 2026. Monitor only; carry pays when the basis is rich.
  4. Thin-US-venue-follows-offshore-leader: testable hypothesis matching the team's only surviving edge; probably tiny capacity.
  5. Listings, unlocks and depegs: real effects, but either a speed race, needing shorts US retail lacks, or too rare to test.
  6. Cross-exchange arbitrage, microstructure, BTC-to-alt lead-lag, liquidation reversal: evidence of decay or HFT-only, or no rigorous evidence.
- **Recurring reasons backtests mislead** in this domain (each sourced in its section): survivorship of delisted coins; wash-traded volume and fake depth; prices from venues a US person can't trade (Binance.com, Deribit, offshore perps); outage and downtime minutes dropped exactly when signals fire (Oct 10 2025); unfillable crash wicks; withdrawal pauses, network fees and confirmation times; non-synchronous timestamps creating spurious lead-lag; mid-price fills; ignoring the 0.4-1.2% round-trip retail fee; few independent events (cascades, depegs) and multiple testing over thresholds.
