# Systematic futures, commodity, FX and cross-asset strategies for a small US retail quant (Dec 2026)

Scope note for the report writer: 15 web tool calls were used. Items marked **[background, not re-verified this session]**
come from the researcher's prior knowledge of the literature. They are labelled so the writer can decide whether to use
them, and none of them carries a return figure. Every number in "Cited Findings" comes from the linked source. Several
pages (CME's micro product list, SG index pages) timed out or were not returned, so some specs and index figures are gaps.

Evidence labels used below: **ACADEMIC** (peer-reviewed or major working paper), **PRACTITIONER** (fund, index provider,
broker or exchange material), **HYPOTHESIS** (the researcher's own reasoning).

---

## 1. Time-series momentum / trend following across futures

### Takeaway
Trend following has the deepest long-run evidence of any niche here (ACADEMIC + PRACTITIONER), but its statistical case is
weaker than the original papers suggest, and the 2023-2025 live record was poor: the SG Trend Index had its worst
12 months in 25 years (to April 2025) and systematic CTAs made about +1.7% in 2025. It is still the most plausible niche
for a $5k-$25k account, and only because micro contracts exist. Even then, below about $25k the portfolio is a handful of
markets with lumpy position sizes. A managed-futures ETF (DBMF, KMLM) is the realistic benchmark, and possibly the better
implementation.

### Cited Findings
- **ACADEMIC.** Hurst, Ooi & Pedersen, "A Century of Evidence on Trend-Following Investing" (Journal of Portfolio Management, Fall 2017) uses monthly returns for 67 markets in four asset classes since 1903. It reports positive returns and low correlation to traditional assets in every decade, a "trend smile" (best results in extreme up or down equity years), and good results in 8 of the 10 largest crisis periods — [AQR](https://www.aqr.com/insights/research/journal-article/a-century-of-evidence-on-trend-following-investing); [Alpha Architect summary](https://alphaarchitect.com/2018/02/time-series-momentum-aka-trend-following-the-historical-evidence/)
- **PRACTITIONER.** A summary of the trend-following evidence notes drawdowns of up to about 25% over extended periods — [Alpha Architect](https://alphaarchitect.com/2020/04/23/trend-following-is-everywhere/)
- **ACADEMIC, a challenge.** Huang, Li, Wang & Zhou, "Time series momentum: Is it there?" (JFE 135(3), 2020, pp. 774-794):
  - Asset-by-asset regressions show little evidence that the past 12 months' return predicts the next month, in or out of sample.
  - The pooled t-statistic (4.34 in Moskowitz, Ooi & Pedersen 2012) falls below bootstrap critical values once fixed-effects bias, persistent predictors and volatility scaling are accounted for.
  - The TSMOM strategy's profits are "virtually the same" as those of a strategy based on each asset's historical sample mean, which needs no predictability.
  — [RePEc](https://econpapers.repec.org/RePEc:eee:jfinec:v:135:y:2020:i:3:p:774-794); [Alpha Architect](https://alphaarchitect.com/2020/03/30/an-empirical-challenge-for-trend-following/)
- **PRACTITIONER, recent performance.**
  - SG Trend Index: -18.7% over the 12 months to April 30 2025, the worst 12 months in its 25-year history (per Virtus AlphaSimplex, quoted secondhand) — [Top Traders Unplugged / search summary](https://www.toptradersunplugged.com/?p=20381); [Alternatives Watch, June 2025](https://www.alternativeswatch.com/2025/06/02/trend-following-hedge-funds-endure-more-pain-societe-generale-indices/)
  - Barclay CTA Index: 2025 provisional +3.16% (85% of funds reporting), 2023 -0.39%.
  - Barclay Systematic Traders: 2025 +1.66%. Barclay Discretionary: +8.72%. MPI/Barclay Elite Systematic: 0.00%.
  - BTOP50: 2025 estimated +3.22%.
  — [The Full FX, "CTAs End 2025 on a Positive Note"](https://thefullfx.com/ctas-end-2025-on-a-positive-note/)
- **PRACTITIONER, ETF proxies.**
  - DBMF (iMGP DBi Managed Futures, a replication of CTA returns): +13.84% in 2025 against a category +3.70% (Yahoo snapshot of Oct 19). One commentator attributes this mostly to long short-duration US Treasury positions — [Yahoo Finance](https://ca.finance.yahoo.com/quote/DBMF/performance/); [Seeking Alpha](https://seekingalpha.com/article/4836506-dbmf-a-portfolio-idea-to-boost-risk-adjusted-performance)
  - KMLM (KFA Mount Lucas, a rules-based trend index): weak in 2024 — [Seeking Alpha](https://seekingalpha.com/article/4750792-kmlm-last-year-was-unprofitable-heres-what-we-learned)
  - Maximum drawdowns: KMLM -31.01% (Oct 2022 peak to Jun 20 2025 trough), DBMF -20.39% (Oct 2022 peak to Mar 2023) — [TotalRealReturns](https://totalrealreturns.com/n/KMLM,DBMF,SPY). PortfoliosLab gives KMLM -29.10% — [PortfoliosLab](https://portfolioslab.com/tools/stock-comparison/DBMF/KMLM). The sources disagree slightly.
  - DBi's Andrew Beer said 2025 was "very difficult" for many managed futures funds — [Morningstar](https://www.morningstar.com/markets/why-managed-futures-funds-are-here-stay-says-dbis-andrew-beer)
- **Contract granularity (CME, the small-account constraint):**
  - Micro E-mini S&P 500 (MES) $5 × index (one tenth of ES); Micro Nasdaq-100 (MNQ) $2 × index; Micro Dow (MYM) $0.50 × index; Micro Russell (M2K) $5 × index — [CME Micro E-mini overview](https://www.cmegroup.com/education/courses/micro-e-mini-futures/micro-e-mini-futures-products-overview.html)
  - Micro WTI (MCL) 100 barrels, $0.01 tick = $1, financially settled — [CME Micro WTI](https://www.cmegroup.com/education/courses/basic-principles-of-micro-wti-crude-oil-futures/micro-wti-crude-oil-futures-overview.html)
  - Micro Gold (MGC) 10 troy oz, $0.10 tick = $1 — [CME micro gold & silver](https://www.cmegroup.com/trading/metals/files/PM264-e-micro-gold-and-silver-futures.pdf); [MetroTrade](https://help.metrotrade.com/kb/micro-gold-futures-mgc-contract-specifications)
  - Micro 10-Year Yield (10Y) $10 per basis point, quoted in yield, tick 0.1 bp = $1 — [CME 10Y specs](https://cmegroup.com/markets/interest-rates/us-treasury/micro-10-year-yield.contractSpecs.html)
  - CME also lists Micro Treasury futures, launched 2024 — [CME](https://www.cmegroup.com/articles/2024/understanding-micro-treasury-futures.html)
  - Micro EUR/USD (M6E) €12,500, 0.0001 tick = $1.25 — [CME M6E specs](https://cmegroup.com/trading/fx/e-micros/e-micro-euro_contractSpecs_futures.html)
  - CME micro metals are 1/5 or 1/10 of the standard contract, and micro FX is 1/10 — [CME Microsuite](https://www.cmegroup.com/markets/microsuite)
  - A CME release from June 2026 mentions a new 10-barrel WTI contract and 24/7 trading in WTI and gold — [CME press release 2026-06-11](https://www.cmegroup.com/content/cmegroup/en/media-room/press-releases/2026/6/11/cme_group_to_expand247tradingforwticrudeoilandgold.html). Only the headline was seen; launch date and specs are unverified.

### Inferences
- **Why it exists (ACADEMIC consensus, [background, not re-verified]):** behavioural under-reaction then over-reaction, slow-moving central bank and hedger flows, and insurance-like payoffs in crises (the "trend smile"). The other side is mostly hedgers and discretionary investors who trade for non-speculative reasons, plus late trend chasers.
- **Has it weakened? (HYPOTHESIS):** the post-2012 record (2012-2019 mediocre, 2022 strong, 2023-25 weak) fits a real but low-Sharpe premium with long flat stretches. Huang et al. suggest much of the "predictability" is cross-sectional mean differences, i.e. being long assets that went up over the sample (equities, bonds until 2020). A small trader should expect a single-digit Sharpe-like edge at best, with multi-year droughts.
- **Small-account math (HYPOTHESIS, notionals derived from the cited multipliers × approximate prices, not sourced):**
  - Rough notionals: MES ≈ $30k+ at an S&P near 6,000. MNQ ≈ $40k+. MCL ≈ $6-8k at $60-80 oil. MGC ≈ $20k+ at gold above $2,000. M6E ≈ $14k. Micro 10Y ≈ $10 per bp, or roughly $800 a day on an 8bp move, about $10k of 10y-duration-equivalent risk.
  - Vol-targeting each market to, say, 0.5% of equity a day on a $10k account allows about $50 of daily risk per market. One MES contract moves about $300 a day at 1% equity vol. **An equity-index micro is already ~6x too big for equal-risk weighting at $10k.**
  - At $25k: roughly 5-8 micro markets can hold 1 contract each at sane risk, mostly the low-vol FX and rates micros. Equity index and gold micros still dominate the risk.
  - Practitioner rule of thumb from Carver-style position-sizing literature ([background]): 100k+ for 10-15 diversified markets even with micros. Diversification at $5k-$25k is therefore poor, and rounding to whole contracts adds tracking error and turnover.
- **Costs (HYPOTHESIS):** micros are cheap per contract in exchange fees but expensive per dollar of notional relative to full-size contracts, so commission drag in bp of notional is several times the full-size equivalent. Roll costs: about 4 equity rolls a year and monthly energy rolls, each crossing a 1-tick spread twice. Fine for slow trend, which turns over maybe 10-20x notional a year, but it adds up for micro crude.
- **Backtest pitfalls:**
  - Back-adjusted continuous contracts can go negative (crude in April 2020), which breaks percent returns.
  - Ratio versus difference adjustment changes historical vol estimates.
  - Rolling on a calendar the trader couldn't have known (e.g. front-month-by-volume decided with hindsight) is look-ahead.
  - Micro contracts only exist from 2019-2021, so backtests have to use full-size history with micro costs grafted on.
  - The market universe is survivor-biased (only markets still listed today).
  - Lookback windows are routinely data-snooped. Huang et al. show the headline t-stat is fragile.
- **Implementation advice (HYPOTHESIS):** below ~$25k, DBMF / KMLM / CTA (Simplify) or a blend probably beats DIY on diversification. DIY with micros becomes reasonable around $50-100k+. A DIY system at $10-25k is a learning project with concentrated risk.

### Gaps
- No official SG Trend Index calendar-year figure for 2025 (SG pages not returned). Only the trailing -18.7% to April 2025 and Barclay/BTOP50 provisional figures were found.
- No AQR or Man AHL update of the "century" study post-2017 was found.
- Current CME exchange fees per micro contract and current margins were not retrieved (CME microsuite page timed out).
- KMLM's full-year 2025 return was not confirmed.

---

## 2. Carry across asset classes; commodity term structure / roll yield; momentum + basis; spread seasonality

### Takeaway
Cross-asset carry (ACADEMIC: Koijen, Moskowitz, Pedersen & Vrugt) and commodity basis/term-structure premia (ACADEMIC:
Gorton & Rouwenhorst; Erb & Harvey; Szymanowska et al.; Bakshi, Gao & Rossi) are well documented over long samples.
Commodity curve carry had a long positive run, then was hurt badly in 2021-22 when curves flipped into super-backwardation.
The cross-section needs many commodities long and short at once, which micros cover only partly (crude, gold, silver,
copper, nat gas, some grains). At $5k-$25k a proper long-short commodity carry book is not feasible; at best a tilted
trend book.

### Cited Findings
- **ACADEMIC.** A 2016 NBER working paper using 1877-2015 data finds positive commodity futures premia "both in early and later subperiods of the last 139 years" — [NBER w22793](https://www.nber.org/system/files/working_papers/w22793/w22793.pdf)
- **ACADEMIC.** A three-factor commodity model (average commodity, carry, momentum) describes both cross-sectional and time-series commodity returns and rejects a carry-only model attributed to Szymanowska and coauthors — [NBER conference paper](https://conference.nber.org/conf_papers/f69874/f69874.pdf)
- **PRACTITIONER/ACADEMIC (FAJ 2018, "Reassessing the Drivers of Commodity Futures Returns").** Average returns were 7.7% in backwardation periods versus 1.8% in contango. Spot price changes, not carry, are argued to be the bigger driver — [CFA Institute RPC](https://rpc.cfainstitute.org/research/financial-analysts-journal/2018/ip-v3-n1-7-reassessing-drivers-of-commodity-futures-returns)
- **PRACTITIONER.** A curve-carry strategy was positive in all but one of the prior 19 years, then hit "historic spikes" in prices (pandemic recovery, Ukraine war) that flipped curves — [Risk.net "Super backwardation trips up commodity carry trade"](https://www.risk.net/7940666) (paywalled; summary only)
- **PRACTITIONER.** Two Sigma (2017): roll costs, not spot declines, have been the largest drag on long-only commodity index returns since 2007 — [Two Sigma](https://www.twosigma.com/wp-content/uploads/SV_10_17.pdf)
- **ACADEMIC, adjacent.** A 2025 thesis replicating commodity time-series momentum reports strong pre-2009 and weaker later results (student work, weak evidence) — [search summary of RUN/UNL thesis](https://run.unl.pt/bitstreams/3a74d44e-542e-440d-83b5-b5f44247f18f/download)
- CME's own review of empirical commodity futures relationships — [CME PDF](https://www.cmegroup.com/trading/agricultural/files/an-update-on-empirical-relationships-in-the-commodity-futures-markets.pdf) (not read in full)

### Inferences
- **Why it exists [background, not re-verified]:**
  - Commodity carry: Keynes/Hicks "normal backwardation". Producers hedging forward pay speculators an insurance premium, and the theory of storage ties the basis to inventories (low inventory → backwardation → higher expected return). The other side is producer hedgers, consumers with fixed needs and passive index longs paying roll.
  - Koijen et al. "Carry" (JFE 2018) defines carry as the futures return if prices don't change. They find it predicts returns in equities, bonds, commodities, FX, options and credit, and that a diversified carry portfolio has crash exposure in bad times.
- **Persistence (HYPOTHESIS):** a hedging-pressure premium persists as long as hedgers need balance-sheet capacity. Capacity is shared with commodity index funds and CTAs, so the premium likely varies with speculative capital (same mechanism as Mou, below).
- **Small-trader capture (HYPOTHESIS):**
  - A cross-sectional long-top / short-bottom carry book across ~20 commodities needs many full-size contracts. Ags (corn, soy, wheat full size ≈ 5,000 bu, $20-60k notional), softs, livestock and nat gas mostly have no liquid micro. CBOT does list mini grains (1,000 bu) — [background; specs not verified].
  - With $25k, a realistic approximation is a carry tilt inside a trend system using MCL, MGC, micro silver, micro copper and micro nat gas, if available and liquid. Not a diversified carry factor.
  - ETF substitutes: optimized-roll commodity ETFs (e.g. PDBC, or ETFs tracking roll-optimized indices) capture part of the "avoid contango" effect long-only, but not the long-short premium.
- **Calendar, crack and crush spreads:** exchange spread margins are much lower than outright margins, which helps small accounts, but the spreads use full-size legs (CL/RB/HO for cracks, ZS/ZM/ZL for crush) because micros generally don't have all legs. Seasonal-spread "edges" sold by vendors are textbook data-snooping: few independent years per seasonal (one observation a year), many spreads screened, and selection on past win rate. **No academic out-of-sample evidence for retail seasonal spread systems was found (gap).** Treat them as HYPOTHESIS / vendor claim.
- **Backtest pitfalls specific to carry:**
  - Carry has to be measured from contracts tradable at the time (the specific front/next pair), using settlement prices observed before the trade.
  - Generic "second-month" series with roll dates chosen ex post leak information.
  - Thin deferred contracts have stale settlements, which overstate backwardation signals.
  - Continuous back-adjusted series embed the roll yield in price, so roll yield must not be added a second time.

### Gaps
- No post-2010 out-of-sample decay study for commodity carry specifically was found. Risk.net's 19-years-positive claim was seen only as a summary.
- Bakshi, Gao & Rossi and Szymanowska et al. subsample results were not retrieved.
- Erb & Harvey ("The Strategic and Tactical Value of Commodity Futures", FAJ 2006) and Gorton & Rouwenhorst ("Facts and Fantasies", FAJ 2006) are [background, not re-verified]. Their headline numbers are not reported here.
- Specs and liquidity for micro copper, micro silver, micro nat gas, micro grains and the 10-barrel WTI were not verified.

---

## 3. Volatility products: VIX futures term structure / roll yield, short-vol risk, VIX ETP flows

### Takeaway
The VIX futures curve is usually in contango, so short-VIX-futures positions earn roll-down most of the time (ACADEMIC: Simon
& Campasano 2014 [background]; a 2019 thesis finds roll-down the largest source of long-VIX-futures losses). The premium
is real compensation for crash risk, and its tail is catastrophic: short-vol ETPs lost over 90% in one day on Feb 5
2018. For a $5k-$25k account the binding problem is that even one VIX future is too big and too gappy for safe sizing. A
small trader can capture it only through tiny positions, defined-risk options, or ETPs (SVIX, SVXY at -0.5x/-1x) where the
tail can still wipe out the allocation.

### Cited Findings
- **ACADEMIC (FAJ 2021, Augustin, Cheng & Van den Bergen, "Volmageddon and the Failure of Short Volatility Products").**
  - A sudden rise in volatility on Feb 5 2018 caused a one-day loss of more than 90% in short-volatility ETPs (XIV, SVXY).
  - The collapse is attributed to market concentration plus hedge and leverage rebalancing, i.e. ETP rebalancing flows in VIX futures.
  — [CFA Institute RPC](https://rpc.cfainstitute.org/research/financial-analysts-journal/2021/volmageddon-failure-short-volatility-products)
- **PRACTITIONER (S&P DJI, March 2020).** Since 2005 there were only four periods when the VIX futures roll yield was more than 1% backwardated: the financial crisis, the Aug 2011 US downgrade, Feb 2018 and March 2020 — [S&P Global](https://www.spglobal.com/en/research-insights/articles/the-vix-futures-curve-is-in-backwardation)
- **ACADEMIC, thesis.** Decomposing VIX futures returns, roll-down is the largest source of their negative returns (Ruetz 2019, University of Minnesota MS thesis) — [UMN](https://conservancy.umn.edu/bitstream/11299/206143/1/Ruetz_umn_0130M_20427.pdf)
- **ACADEMIC, student work.** Rising vol-of-vol eroded short-vol returns around 2018, and actively timed VIX futures premium strategies outperformed passive short-vol in-sample (CBS thesis 2019) — [CBS](https://research-api.cbs.dk/ws/portalfiles/portal/59794995/612561_Actively_Managed_Volatility_Strategies.pdf)
- **ACADEMIC.** Term-structure trading signals in VIX futures — [arXiv 2103.02016](https://arxiv.org/pdf/2103.02016) (not read in full)
- NBER working paper on VIX/vol ETP effects — [NBER w24575](https://www.nber.org/papers/w24575.pdf) (not read in full)

### Inferences
- **Why it exists / who is on the other side [background]:** investors buy portfolio insurance (VIX calls, long-VIX ETPs, index puts) and pay a variance risk premium. Long-VIX ETP holders (VXX-type) are structurally on the other side of the contango roll. Simon & Campasano (2014) show the VIX futures basis predicts futures returns, not spot VIX changes, so selling futures in contango earns the basis, with large tail losses unless hedged.
- **Persistence (HYPOTHESIS):** a durable insurance premium, but capacity-sensitive. After 2018 short-vol ETP AUM collapsed, then partly regrew. The "who rebalances at 4pm" flow mechanics in leveraged/inverse ETPs remain predictable, but trading against them intraday is a near-low-latency game and outside scope.
- **Small-account feasibility (HYPOTHESIS):** a standard VIX future (VX) is $1,000 × VIX, so about $15-20k notional at VIX 15-20. A 10-point VIX spike is a $10k loss on one contract: a full wipe-out at $10k. Cboe launched Mini VIX futures (VXM, $100 × VIX) [background, not verified this session], which makes sizing possible but tails remain gap-risky over weekends. Defined-risk versions (put spreads on SPX/XSP, short VIX call spreads) cap the tail but give up much of the premium.
- **Backtest pitfalls:**
  - Using spot VIX instead of tradable futures (spot VIX is not investable).
  - Constant-maturity series that assume daily rebalancing at settlement with no cost.
  - Starting samples after 2009 (bull market).
  - Ignoring that 2018 and 2020 losses arrive overnight, so stop-losses don't fill.
  - Survivorship of ETPs (XIV terminated).

### Gaps
- No peer-reviewed post-2018 (2019-2026) performance study of short-VIX-futures roll strategies was found.
- Mini VIX (VXM) specs and liquidity were not verified this session.
- The Simon & Campasano (Journal of Derivatives 2014) and Johnson (2017, JFQA, VIX term-structure slope predicts returns) results are [background, not re-verified]. No figures are reported from them.

---

## 4. FX: carry, momentum and value; what US retail can trade

### Takeaway
FX carry is one of the best-documented premia (ACADEMIC: Lustig & Verdelhan, Lustig-Roussanov-Verdelhan; Brunnermeier, Nagel
& Pedersen on crash risk) and it has negative skew. August 2024 was a live yen carry unwind, which the BIS called large but
not outsized by historical standards. G10 rate differentials have compressed and re-widened since 2022, and the
small-account problem is again granularity and breadth. CME micro FX exists for only a few majors. US retail spot FX
carries NFA restrictions: 50:1 majors / 20:1 minors leverage caps, FIFO and no hedging. These matter less for systematic
carry than the dealer spreads and swap markups (gap).

### Cited Findings
- **PRACTITIONER/official (BIS Quarterly Review, Sept 2024).** Carry trades unwound in the early-August 2024 sell-off. The funding currency (mainly yen) appreciated sharply, and investment currencies such as MXN and other EM currencies fell. The moves were "large but not outsize" relative to past carry crashes, and FX volatility rose much less than equity volatility — [BIS "Carry off, carry on"](https://bis.org/publications/qr-202409/carry-off-carry-on)
- **PRACTITIONER.**
  - The yen rose about 6% within days in August 2024 — [WisdomTree](https://www.wisdomtree.com/ch/en/insights/blog/positioning-for-a-stronger-yen)
  - Yen-denominated credit to non-residents was up 6% y/y in Q1 2025 to JPY 65.6 trillion (BIS data cited by WisdomTree) — [WisdomTree](https://www.wisdomtree.com/ch/en/insights/blog/positioning-for-a-stronger-yen)
  - Late-2025 commentary frames the question as "how", not "if", the yen carry unwinds as the BoJ tightens — [WisdomTree](https://www.wisdomtree.com/ch/en/insights/blog/positioning-for-a-stronger-yen); [Amundi](https://research-center.amundi.com/article/jpy-carry-trade-what-s-next)
- **Regulation (secondary sources; primary text not retrieved).** US retail forex leverage is capped at 50:1 on major pairs and 20:1 on minors under the 2010 CFTC/NFA rules (NFA Notice I-10-18 / Compliance Rule 2-43). FIFO and a no-hedging rule (no simultaneous long and short in the same pair) apply. Sources disagree on exotic caps and on whether FIFO derives from NFA 2-43(b) or CFTC 5.14 — [BrokerChooser](https://brokerchooser.com/safety/leverage-margin-limits-us); [Forex Peace Army](https://ForexPeaceArmy.com/r/forex-articles/168/us-forex-trading); [CFTC final rule 2010-21729](https://www.cftc.gov/LawRegulation/FederalRegister/finalrules/2010-21729.html)
- **Regulatory effect.** Risk.net reported the CFTC retail FX rules failed to curb offshore trading — [Risk.net](https://risk.net/foreign-exchange/1731427/cftc-retail-fx-rules-fail-to-curb-offshore-trading)
- Micro EUR/USD (M6E) €12,500 (one tenth of 6E). CME micro FX is 1/10 of standard — [CME M6E](https://cmegroup.com/trading/fx/e-micros/e-micro-euro_contractSpecs_futures.html); [CME Microsuite](https://www.cmegroup.com/markets/microsuite)

### Inferences
- **Why it exists [background]:** uncovered interest parity fails. High-yield currencies on average don't depreciate enough to offset the rate differential. Lustig & Verdelhan explain it as compensation for consumption-growth / global risk exposure. Brunnermeier, Nagel & Pedersen (NBER Macro Annual 2008) show carry has negative skew, crashes when funding liquidity dries up, and that VIX rises and speculator unwinds coincide with crashes. On the other side: funding-currency borrowers, central-bank-driven flows, and insurers / hedgers of the investment currencies.
- **FX momentum and value [background]:** Menkhoff, Sarno, Schmeling & Schrimpf (JFE 2012) document cross-sectional currency momentum, largely in less liquid currencies with high transaction costs. FX value (PPP deviation) works over multi-year horizons. Both are slow, and a small account can only express them across a handful of micros.
- **Small-trader feasibility (HYPOTHESIS):**
  - CME micros cover EUR, GBP, AUD, JPY, CHF, CAD and some others (only EUR verified this session). That is not enough breadth for a cross-sectional carry portfolio, and the high-carry EM currencies (MXN, BRL, ZAR, INR) mostly have full-size CME contracts only (e.g. 6M MXN 500,000 pesos ≈ $25-30k notional [background]).
  - A single-pair carry position (e.g. long MXN) at $10k is a concentrated bet on a negatively skewed asset.
  - Futures embed carry in the futures-spot basis automatically, so no swap markup applies, which is an advantage over retail spot FX.
  - Retail spot FX: the leverage caps don't bind a sensibly sized carry book. FIFO / no-hedge rules only complicate overlapping systems in one account. Broker rollover (swap) markups can consume much of a G10 carry differential (gap: no data found).
- **Has it weakened?** (HYPOTHESIS) The 2008-2021 ZIRP era compressed G10 differentials. Carry came back with 2022-24 rate divergence, followed by the Aug 2024 crash. No 2024-25 carry-factor return series was found.
- **Backtest pitfalls:**
  - Using forward-implied carry from data with look-ahead in fixing times.
  - Ignoring EM capital controls and devaluations (survivorship: currencies replaced by the euro, pegs).
  - Using interbank mid rates instead of the retail swap rates actually charged.

### Gaps
- No 2024-2025 return series for a currency carry factor (e.g. Deutsche Bank G10 FX carry, AQR) was found.
- Primary NFA/CFTC rule text on current caps and FIFO was not retrieved. Secondary sources conflict on details.
- Retail FX broker swap markups versus interbank rates: no data.
- The list of CME micro FX contracts and their liquidity (beyond M6E) was not verified.

---

## 5. Treasury futures and rates: curve trades, FOMC / data-release patterns, cross-asset lead-lag

### Takeaway
Curve trades are accessible with CME micro yield futures ($10/bp), which make DV01-matched 2s10s positions feasible for
small accounts. Evidence for a systematic *edge* in curve or FOMC timing that a retail trader can capture net of cost was not
found this session. The known academic FOMC effect concerns equities ([background]: Lucca & Moench 2015 pre-FOMC drift,
which later work reports weakened after publication). Futures leading ETFs and overnight futures predicting ETF opens are
arbitraged within seconds by market makers. Not available to a non-low-latency trader.

### Cited Findings
- Micro 10-Year Yield futures: $10 per basis point, quoted directly in yield, 0.1 bp tick = $1 — [CME 10Y specs](https://cmegroup.com/markets/interest-rates/us-treasury/micro-10-year-yield.contractSpecs.html); [CME Introducing Yield Futures](https://www.cmegroup.com/education/articles-and-reports/introducing-yield-futures)
- CME launched Micro Treasury (price-based) futures in 2024 and publishes a comparison with yield futures — [CME Micro Treasury vs Yield futures](https://www.cmegroup.com/articles/2024/micro-treasury-futures-vs-yield-futures.html)
- **PRACTITIONER.** DBMF's 2025 outperformance is attributed mainly to long short-duration US Treasury positions — [Seeking Alpha](https://seekingalpha.com/article/4836506-dbmf-a-portfolio-idea-to-boost-risk-adjusted-performance). This illustrates that rates trend was a major 2025 driver.
- **Analogous evidence from this repository (not external):** the project's own Kalshi S&P/Nasdaq index study found Kalshi prints best fit the underlying index at a +0s delta, i.e. no exploitable lag at minute resolution. The crypto study found Kalshi priced off spot within about a second. Both are in `CLAUDE.md` ("Kalshi index markets", "Kalshi crypto"). This supports the view that liquid derivatives-vs-underlying lead-lag is gone at retail speeds.

### Inferences
- **Curve trades (HYPOTHESIS):**
  - Steepener/flattener bets are macro views, not a documented premium. The systematic versions with evidence are bond carry/roll-down (part of Koijen et al. "Carry" [background]) and bond trend, both best accessed through a diversified trend/carry book.
  - Micro yield futures are cash-settled and some have thinner liquidity than ZN/ZF. Slippage per bp may be a material share of a carry/roll-down edge of a few bp a month.
- **FOMC / data releases:** [background] Lucca & Moench (JF 2015) found most US equity excess returns 1994-2011 came in the 24h before FOMC announcements, and subsequent studies reported the effect shrank after 2015. Not re-verified this session, and no Treasury-futures-specific release pattern with net-of-cost evidence was found.
- **Lead-lag:** an ETF priced off futures by authorised participants and HFT market makers leaves no edge for a retail trader without co-location. Overnight futures moves "predicting" ETF opens is a mechanical identity (the ETF opens where futures traded), so there is nothing to buy at the old price. HYPOTHESIS, consistent with the repo's own findings above.
- **Backtest pitfalls:**
  - Treasury futures back-adjustment around CTD switches and quarterly rolls.
  - Mixing price and yield series.
  - Using release-time data stamped at publication instead of the actual receipt time.

### Gaps
- No recent (2015-2026) study of systematic curve or FOMC-timed Treasury futures strategies net of costs was found.
- Liquidity and spreads of the micro yield / Micro Treasury contracts were not retrieved.

---

## 6. Event / seasonal: roll-period effects (GSCI roll front-running), month-end and quarter-end rebalancing

### Takeaway
Front-running the published commodity index roll is documented (ACADEMIC: Mou 2010/2011). The estimated cost to index
investors was about 3.6% a year over 2000-2010, and the paper itself predicts the profit shrinks as arbitrage capital grows
or index AUM falls. No post-2010 measurement was found. Index providers and ETFs have since spread rolls out, and the trade
needs calendar spreads in full-size energy/ag contracts. Month-end and quarter-end pension rebalancing flows are a
practitioner claim; no net-of-cost evidence was gathered this session.

### Cited Findings
- **ACADEMIC.** Mou, "Limits to Arbitrage and Commodity Index Investment: Front-Running the Goldman Roll" (SSRN 2010):
  - Front-running profitability rises with index investment size and falls with the arbitrage capital chasing it.
  - Index investors forwent about 3.6% annual return over Jan 2000-Mar 2010 to price impact, plus a 48% higher Sharpe ratio for the front-running strategies.
  — [SSRN abstract](https://papers.ssrn.com/abstract=1716841); 3.6% repeated by [Morningstar UK](https://morningstar.co.uk/uk/news/69401/conventional-commodity-indices-may-disappoint.aspx)
- **Secondary.** Up to $26bn was made from front-running the Goldman roll 2000-2009 (Wikipedia; treat with caution) — [Wikipedia](https://en.wikipedia.org/wiki/Goldman_roll)
- **PRACTITIONER, a counter-view.** Two Sigma (2017) argues Mou's explanation is incomplete: a simple, published, persistent arbitrage is hard to square with efficient markets, so other factors matter. Roll costs have been the largest drag on index returns since 2007 — [Two Sigma](https://www.twosigma.com/wp-content/uploads/SV_10_17.pdf)
- **Official.** CFTC staff report on commodity index trading — [CFTC OCE](https://www.cftc.gov/idc/groups/public/@economicanalysis/documents/file/oce_commodityindextrading.pdf) (not read in full)

### Inferences
- **Who's on the other side:** passive index funds that publish roll windows (GSCI 5th-9th business day [background]) and roll mechanically regardless of price.
- **Has it weakened (HYPOTHESIS):**
  - Mou's own mechanism predicts it. Commodity index AUM is well below its 2008-2011 peak, roll-optimized and enhanced indices spread or vary their rolls, and the strategy has been public for 15 years.
  - Expect a much smaller, noisy effect today. A small trader would need to verify it fresh with exact historical roll schedules (look-ahead risk: index roll calendars and weights change annually).
- **Implementation (HYPOTHESIS):** calendar spreads in CL / NG / grains benefit from low spread margins, but legs are full-size (1,000 bbl CL ≈ $60-80k notional per leg). Whether MCL calendar spreads are liquid enough is unknown (gap).
- **Month-end / quarter-end rebalancing (HYPOTHESIS / practitioner claim):** pension and balanced-fund rebalancing after large equity-bond divergence is widely discussed by sell-side desks. No peer-reviewed net-of-cost evidence was retrieved. Flow estimates are model-based and widely published, so any edge is likely crowded. The turn-of-the-month equity effect [background] is an old anomaly with mixed post-publication evidence.
- **Backtest pitfalls:** using today's index roll rules for past years; using the settlement price on the roll day itself (not achievable); ignoring that the spread widens precisely when everyone front-runs.

### Gaps
- No post-2010 measurement of GSCI/BCOM roll front-running profitability was found.
- No academic net-of-cost evidence on month-end / quarter-end pension rebalancing trades was retrieved.

---

## 7. Diversified alternative risk premia via ETFs; managed-futures ETFs as benchmarks

### Takeaway
For $5k-$25k, managed-futures and risk-premia ETFs are the realistic way to get diversified trend/carry exposure: daily
liquidity, no contract lumpiness, and embedded futures execution. Their 2022-2025 record shows the premia are real but
volatile. KMLM fell about 30% from its Oct 2022 peak to June 2025 while DBMF returned about +14% in 2025 to October.
Implementation choices (replication vs rules-based trend) drive large dispersion between funds, so "managed futures" is
not one exposure.

### Cited Findings
- DBMF 2025 +13.84% vs category +3.70% (Oct 19 2025 snapshot) — [Yahoo Finance](https://ca.finance.yahoo.com/quote/DBMF/performance/)
- KMLM max drawdown -31.01% (Oct 14 2022 peak → Jun 20 2025); DBMF -20.39% (Oct 20 2022 → Mar 24 2023) — [TotalRealReturns](https://totalrealreturns.com/n/KMLM,DBMF,SPY); since-inception figures differ slightly at [PortfoliosLab](https://portfolioslab.com/tools/stock-comparison/DBMF/KMLM)
- KMLM struggled in 2024 — [Seeking Alpha](https://seekingalpha.com/article/4750792-kmlm-last-year-was-unprofitable-heres-what-we-learned)
- 2025 was "very difficult" for many managed futures funds (Andrew Beer, DBi) — [Morningstar](https://www.morningstar.com/markets/why-managed-futures-funds-are-here-stay-says-dbis-andrew-beer)
- Barclay Systematic Traders +1.66% in 2025 against Discretionary +8.72% — [The Full FX](https://thefullfx.com/ctas-end-2025-on-a-positive-note/)
- KraneShares managed futures product pages (KMLM issuer) — [KraneShares](https://kraneshares.com/?p=7899)

### Inferences
- **As a benchmark (HYPOTHESIS):** any DIY micro-futures trend or carry system for a small account should be judged against a DBMF/KMLM blend after costs and taxes. DIY only makes sense if it beats that or teaches something.
- **Tax note [background, verify]:** US futures get Section 1256 60/40 treatment. Many managed-futures ETFs are structured to pass through or distribute gains differently, and the difference can matter as much as the edge for a taxable small account. Not researched here.
- **Dispersion:** fund-level dispersion (DBMF vs KMLM in 2025) shows model choice (lookbacks, asset mix, replication) dominates. A small trader's single system carries the same model risk, without diversification across models.

### Gaps
- Full-year 2025 returns for DBMF and KMLM, and 2026 YTD, were not confirmed from issuer fact sheets.
- Multi-premia ETFs (e.g. AQR or other alternative risk premia funds available to US retail) were not researched.

---

## Cross-cutting notes for the report writer

- **Data each niche needs:**
  - Individual contract settlement prices (not only continuous series) with expiry and last-trade dates.
  - Explicit, ex-ante roll rules.
  - Full term structures for carry (at least front + next; the whole curve for VIX and commodity curve carry).
  - Spot rates or forwards for FX carry.
  - Index roll calendars (historical versions) for roll front-running.
  - VIX futures settlement history plus Cboe/CFE specs.
  - Contract multiplier history (micros only exist from 2019-2021).
- **Common backtest failure modes across all niches:**
  - Back-adjusted series used for percent returns or negative prices (WTI April 2020).
  - Roll yield counted twice or ignored.
  - Roll dates chosen with hindsight (volume or open-interest switch).
  - Today's market list applied historically (survivorship).
  - Lookbacks and thresholds tuned on the full sample (Huang et al. show even the canonical TSMOM t-stat is fragile).
  - Micro-contract costs applied to full-size history without whole-contract rounding.
  - Ignoring overnight gaps for short-vol and carry crash risk.
- **Consistency with this repo's own experience (HYPOTHESIS):** the project's Kalshi and Polymarket studies repeatedly found that apparent edges evaporate once data is cleaned of look-ahead and evaluated with fixed rules. The same discipline (fixed rule, train/test split, clustered errors) applies here, and the published futures premia are small, low-Sharpe, multi-year-drawdown premia, not fast arbitrage.
