# Systematic equity / ETF trading niches for a small US retail quant (Dec 2026)

Scope: US-listed equities and ETFs, $5k-$25k account, no colocation, holding periods intraday to months. Evidence
labels used below: **[Academic]** = peer-reviewed or NBER/Fed working paper; **[Practitioner]** = asset-manager /
blog / vendor research; **[Hypothesis]** = my own inference, not tested. Every number in "Cited Findings" comes from
the linked source; numbers I could not verify are in "Gaps". Most citations come from abstracts, publisher pages and
search summaries, not full texts. Treat exact figures as "check against the paper before relying on them".

Team context to weigh throughout: this team already found that (a) speed edges against professional market makers
fail at their latency, and (b) half-spread + fees usually exceed small statistical biases (Kalshi longshot, mention
markets, crypto, index markets). The equity literature below says the same thing for most niches.

## Cross-cutting: do published equity anomalies survive costs and publication? (frames every niche below)

### Takeaway
No, not on average. The best estimate of the average published anomaly's expected return after realistic trading costs,
post-publication decay and the post-2000s trading environment is about zero: 4 bps a month on average, at most ~10 bps
for the strongest. Most anomalies that look strong are concentrated in microcaps (about 3% of market cap but most of
the stocks) and disappear when value-weighted or once costs are charged. The ones that survive costs are
low-turnover (size, value, profitability, and to a lesser degree momentum), which are risk-premium-style tilts a small
trader can buy cheaply via ETFs. They are not niches where a small operator has an advantage.

### Cited Findings
- [Academic] Chen & Velikov (JFQA 2023), 204 long-short anomaly portfolios: after effective bid-ask spreads,
  post-publication decay and the modern (post-early-2000s) trading era, "the average anomaly's expected return is a
  measly 4 bps per month"; the strongest net at best ~10 bps after controlling for data mining. The 2020 Fed working
  paper version said 8 bps. — [Cambridge/JFQA](https://www.cambridge.org/core/journals/journal-of-financial-and-quantitative-analysis/article/zeroing-in-on-the-expected-returns-of-anomalies/945133D5A3ECEEAF466AEE91551FD225); [Fed FEDS 2020-039](https://www.federalreserve.gov/econres/feds/files/2020039pap.pdf)
- [Academic] Earlier version ("Accounting for the Anomaly Zoo", 2019): the average equal-weighted long-short quintile
  portfolio earns -3 bps a month post-publication net of costs. Cost-mitigating construction helps, and size, B/M and
  momentum did well net of costs. — [Wharton Jacobs Levy PDF](https://jacobslevycenter.wharton.upenn.edu/wp-content/uploads/2019/09/Accounting-for-the-Anomaly-Zoo.pdf)
- [Academic] Novy-Marx & Velikov (RFS 2016): trading costs reduce every strategy's profitability and significance. Most
  anomalies with **< 50% monthly turnover** still earn significant net spreads when built to reduce costs; few with
  higher turnover do. The best single cost-reduction tool is a **buy/hold spread** (stricter rule to open a position
  than to keep it). Capacity is inversely related to turnover; size, value and profitability have the most. — [NBER w20721](https://www.nber.org/papers/w20721)
- [Practitioner summary of Novy-Marx & Velikov] capacity estimates of roughly $170B for size, $50B for value, $5B for
  momentum (secondary; not checked against the paper). — [Alpha Architect](https://alphaarchitect.com/2017/05/trading-costs-destroy-factor-investing/)
- [Academic] Hou, Xue & Zhang "Replicating Anomalies" (RFS 2020): with microcaps controlled (NYSE breakpoints,
  value-weighted returns), **65% of 452 anomalies fail** |t| >= 1.96; with a multiple-testing hurdle of t = 2.78, **82%
  fail**. Microcaps are ~3% of NYSE-Amex-Nasdaq market cap but ~60% of the number of stocks. The NBER 2017 version had
  64% of 447 failing. — [IDEAS/RFS](https://ideas.repec.org/a/oup/rfinst/v33y2020i5p2019-2133..html); [NBER w23394](https://www.nber.org/papers/w23394)
- [Academic] McLean & Pontiff (JF 2016), 97 predictors compared in-sample vs out-of-sample-pre-publication vs
  post-publication: research doesn't destroy predictability but reduces it; their reading is that investors learn
  from publications and trade the mispricing away. — [EconPapers JF 2016](https://econpapers.repec.org/RePEc:bla:jfinan:v:71:y:2016:i:1:p:5-32); [CFA digest](https://rpc.cfainstitute.org/research/cfa-digest/2016/06/does-academic-research-destroy-stock-return-predictability-digest-summary)
- [Academic] Chen & Zimmermann, "Open Source Cross-Sectional Asset Pricing" (Critical Finance Review 2022): data and
  code reproducing most of 319 predictors (openassetpricing.com). Their earlier publication-bias paper estimates
  bias-adjusted returns only ~13% below in-sample, too small to explain the post-publication drop, which points to
  mispricing being traded away. — [SSRN 3604626](https://papers.ssrn.com/abstract=3604626); [Fed FEDS 2018-033](https://www.federalreserve.gov/econres/feds/files/2018033pap.pdf)
- [Academic] Chen, Lopez-Lira & Zimmermann (data-mining follow-up, 2025 version): pure data-mined strategies
  reproduce the post-sample decay of published ones, so the decay need not be arbitrage. — [arXiv 2212.10317](https://arxiv.org/html/2212.10317v6)

### Inferences
- [Hypothesis] For a $5k-25k account the binding cost is the **spread**, not commissions (commission-free brokers).
  Chen & Velikov's result (costs measured with effective spreads) therefore applies almost directly.
- [Hypothesis] The only anomaly families worth a small trader's time are those where (1) turnover is low (< 50% a
  month), (2) the edge holds in non-microcap, value-weighted tests, and (3) the counterparty is a constrained/forced
  trader rather than a "slow" investor whom quant funds can already front-run. Few niches below meet all three.
- [Hypothesis] Small size is a real advantage in exactly one way: capacity. A $10k account can trade microcap and
  small-cap names that institutions can't, but that is precisely where Hou-Xue-Zhang and Novy-Marx-Velikov show
  spreads eat the edge. Size advantage does not help if the spread is the cost.
- Data needed to test anything here honestly: CRSP-style survivorship-free daily prices incl. delisting returns,
  point-in-time fundamentals (Compustat with report dates), effective-spread estimates (e.g. from TAQ or the
  Chen-Velikov / openassetpricing spread estimates).

### Gaps
- The commonly quoted McLean-Pontiff figures (~26% lower out-of-sample, ~58% lower post-publication) could not be
  confirmed from the pages fetched; verify in the JF abstract (DOI 10.1111/jofi.12365).
- I did not find a 2024-2026 update of the Chen-Velikov net-of-cost estimate.

## 1. Statistical arbitrage / pairs trading (incl. ETF-vs-constituents, sector and country ETF relative value)

### Takeaway
Simple distance/cointegration pairs trading has decayed steadily since the 1960s-80s and, in recent replications, mostly
pays only in crises. ETF pairs earn less than stock pairs. Cointegration relationships break out of sample. Likely net
of costs for a retail trader: low.

### Cited Findings
- [Academic] Do & Faff (FAJ 2010), US 1962-2009: the top-20-pair portfolio's mean monthly excess return fell from
  ~0.86% (1962-88) to ~0.37% (1989-2002); up to ~70% of the decline is attributed to worsening arbitrage risks
  (non-convergence) rather than efficiency alone; the strategy does well in prolonged turbulence (incl. 2008). — [IDEAS](https://ideas.repec.org/a/taf/ufajxx/v66y2010i4p83-95.html); [CFA Institute](https://rpc.cfainstitute.org/research/financial-analysts-journal/2010/does-simple-pairs-trading-still-work)
- [Academic, working paper] Replication on US equities 1990-2020: profitability "has dropped significantly in recent
  periods"; strong in crises (incl. Covid-19), otherwise lags the market; Gatev-et-al.-level naive pairs "does not work
  well". — [arXiv 2010.01157](https://arxiv.org/pdf/2010.01157)
- [Academic] ETF vs stock pairs (NYSE Arca 2001-2016): up to ~27 bps a month excess, usually less profitable than
  stock pairs (per search summary). Chen & Alexiou (J. Asset Management 2025), ETFs 2000-2024: profitability depends
  on cointegration stability; short windows where cointegration holds limit long-run profitability; lower entry
  thresholds raise trades and Sharpe but also drawdowns. — [Springer, JAM 2025](https://link.springer.com/article/10.1057/s41260-025-00416-0)
- [Practitioner/aggregator] Quantpedia summarises a country-ETF pairs study claiming 27.29% annual abnormal return
  and 105.43% cumulative net profit; authors and cost assumptions not shown on the summary. Treat as unverified. — [Quantpedia](https://quantpedia.com/strategies/pairs-trading-with-country-etfs)
- [Academic, working paper] A 2026 critique of pairs trading: a 10 bp cost cut one pair's gross Sharpe from 0.51 to
  0.13; "stationary but not profitable". — [Pandini 2026 PDF](https://mma.prnewswire.com/media/2965868/2026_00G__StationaryButNotProfitable_ACriticalLookatPairsTrading_DavidePandini.pdf?p=pdf); case study of PEP-KO cointegration failing out of sample — [arXiv 2609.35359](https://arxiv.org/pdf/2609.35359)

### Inferences
1. Reason: temporary, uninformed price pressure on one leg (liquidity demand) that reverts; in effect a form of
   short-term-reversal / liquidity provision (see niche 3). [Hypothesis, consistent with Do-Faff's risk attribution]
2. Other side: liquidity demanders (index/flow traders, news traders). But also, increasingly, other stat-arb desks
   competing for the same reversion, and informed traders when the divergence is news (then it never converges).
3. Persistence: only as compensation for non-convergence risk and crisis liquidity; that is why it pays in crises.
4-5. Strongly decayed; ETF-vs-constituents arbitrage is done by authorized participants and HFT market makers at
   sub-second speed: not accessible. [Hypothesis grounded in the team's own speed-edge findings]
6. Retail capture: low. Two-leg spreads, short borrow on the short leg, and turnover typically > 50%/month
   (Novy-Marx-Velikov threshold above). Country-ETF pairs have wider spreads and non-synchronous closes.
7. Backtest traps: pair selection on the full sample (look-ahead), survivorship (delisted pairs that never converged
   drop out), stale closes for country ETFs whose underlying markets closed hours earlier (US-listed country ETFs
   trade while the home market is shut, so their NAV is stale: a "divergence" is often the US price being right),
   ignored borrow fees and recalls, and closing-price bounce (see closing-auction reversal in niche 5).
- Data needs: survivorship-free daily (or intraday) prices, borrow-fee history, ETF NAV/iNAV for ETF-vs-basket work.

### Gaps
- Did not fetch Gatev-Goetzmann-Rouwenhorst (RFS 2006) itself; its original figures are not quoted here.
- No 2020s peer-reviewed study of sector/country ETF relative value net of realistic spreads was found.

## 2. Short-term reversal (daily/weekly), intraday mean reversion, liquidity-provision returns

### Takeaway
Conventional 1-week/1-month reversal is a proxy for the returns to liquidity provision; it spikes in turmoil (high VIX)
and its gross alpha is large but turnover is enormous, so it is negative net of realistic costs in large caps.
Residual (factor-neutral) reversal was reported to survive costs in large caps post-1990 by its own authors. In the
most liquid stocks short-term returns now show continuation, not reversal. Retail capture: low, except possibly a
slow, crisis-conditional variant.

### Cited Findings
- [Academic] Nagel (RFS 2012) "Evaporating Liquidity": short-term reversal returns proxy liquidity-provision returns;
  expected returns and conditional Sharpe ratios spike in turmoil (2007-09) and track VIX; even industry reversal,
  which earns little on average, does well when VIX is high. — [NBER w17653](https://www.nber.org/papers/w17653)
- [Academic, working paper] Drechsler, Moreira & Savov: liquidity providers are short volatility; reversal return
  correlates ~46% with VIX in US large stocks; the premium is compensation for volatility risk. — [NBER conference PDF](https://conference.nber.org/conf_papers/f103855/f103855.pdf)
- [Academic] Blitz, Huij, Lansdorp & Verbeek (J. Financial Markets 2013): residual reversal earns about twice the
  risk-adjusted return of conventional reversal and remains significant net of trading costs even in large caps
  post-1990 (authors' own firm summary). — [IDEAS](https://ideas.repec.org:443/a/eee/finmar/v16y2013i3p477-504.html); [Robeco](https://www.robeco.com/en-uk/insights/2011/11/short-term-residual-reversal)
- [Academic/Practitioner] Blitz et al. (2022), MSCI World large caps: short-term signals have > 6%/yr gross six-factor
  alpha but turnover > 1,000%/yr gives net alpha < -2% at 25 bp one-way costs. — [Alpha Architect summary](https://alphaarchitect.com/2022/08/alpha-from-short-term-signals/)
- [Academic, via summary] Medhat & Schmeling: in highly liquid, high-turnover stocks short-term returns show
  momentum; the reversal comes from illiquid, low-turnover stocks. — [Alpha Architect summary](https://alphaarchitect.com/2022/08/alpha-from-short-term-signals/)
- [Academic] Lou, Polk & Skouras (JFE 2019): reversal profits are earned overnight (see niche 4). — [LSE](https://researchonline.lse.ac.uk/id/eprint/87481)

### Inferences
1. Reason: compensation for absorbing temporary order imbalances; it is a short-volatility/insurance premium.
2. Other side: impatient liquidity demanders. Today the main suppliers are HFT market makers and stat-arb desks
   with near-zero costs; a retail trader buying at the ask competes with them, not with the demanders.
3. Persists as a risk premium that pays mostly when market makers withdraw (crashes), i.e. exactly when a small
   account is most at risk of margin stress.
4-5. Unconditional reversal profit is gone net of costs in liquid stocks; it lives in illiquid stocks where spreads eat
   it (Medhat-Schmeling + Novy-Marx-Velikov).
6. Retail capture: low. [Hypothesis] Possible exception worth a cheap backtest: a low-frequency, VIX-conditional
   reversal in liquid ETFs (e.g. sector ETFs) entered with limit orders, so the trader is paid the spread rather than
   paying it. But the team's own maker tests (Kalshi, Polymarket US) found resting orders adversely selected; equity
   markets have far faster makers.
7. Traps: bid-ask bounce (a close at the bid looks like a loss that "reverts" to the mid: pure measurement artifact,
   worst in microcaps), using closing-auction prints that themselves revert (niche 5), ignoring that fills at the
   close are not guaranteed.
- Data: intraday bars or quotes (NBBO) to measure realistic fill prices; daily data alone overstates reversal.

### Gaps
- No post-2022 study found on whether the VIX-reversal relationship still holds; no peer-reviewed check of the
  Medhat-Schmeling result was fetched.

## 3. Momentum: time-series (trend) in ETFs, cross-sectional, industry

### Takeaway
Trend following across asset classes has century-long evidence, but its predictability is contested (asset-by-asset
tests show little), and the published long-history update stops at 2016. Cross-sectional stock momentum is one of the
few anomalies that survives costs (low-ish turnover) but suffers rare, severe crashes; its profitability dropped after
~2002. Industry momentum reportedly stopped working around 2000. Retail capture: moderate for a slow ETF trend
overlay (cheap to run, crisis-hedging), not as an "alpha" source.

### Cited Findings
- [Practitioner, AQR] Hurst, Ooi & Pedersen "A Century of Evidence on Trend-Following Investing": positive average
  returns in every decade 1880-2016 across 67 markets in 4 asset classes; positive in 8 of the 10 worst 60/40
  drawdowns (2017 version); the earlier version reported 14.3% annualized after simulated fees 1903-mid 2012. — [AQR](https://www.aqr.com/insights/research/journal-article/a-century-of-evidence-on-trend-following-investing); [TrendFollowing PDF](https://www.TrendFollowing.com/whitepaper/Century_Evidence_Trend_Following.pdf)
- [Academic] Huang, Li, Wang & Zhou (JFE 2020) "Time Series Momentum: Is It There?", 1985-2015: asset-by-asset
  regressions show little time-series momentum in or out of sample; the pooled regression of Moskowitz-Ooi-Pedersen
  is argued to be biased; a "time series history" rule that needs no predictability performs similarly. — [WUSTL profile](https://profiles.wustl.edu/en/publications/time-series-momentum-is-it-there/); [Alpha Architect](https://alphaarchitect.com/2020/03/30/an-empirical-challenge-for-trend-following/)
- [Academic] Moskowitz & Grinblatt (1999): industry returns predict industry returns, strongest at one month. A
  factor-momentum paper reports industry momentum "stops working" around 2000 while factor momentum continued.
  Hoberg & Phillips find text-based industry momentum robust and larger. — [Wharton/Rodney White PDF](https://rodneywhitecenter.wharton.upenn.edu/wp-content/uploads/2018/03/Juhani.pdf); [JFQA text-based industry momentum](https://resolve.cambridge.org/core/services/aop-cambridge-core/content/view/6E04891A7AD30C24C21CBDE37EC06BF4/S0022109018000479a.pdf/textbased_industry_momentum.pdf)
- [Academic] Daniel & Moskowitz "Momentum Crashes": infrequent, persistent strings of large losses linked to the
  momentum portfolio's changing market beta. — [NBER w20439](https://www.nber.org/system/files/working_papers/w20439/w20439.pdf)
- [Academic, NBER] A sizeable portion of the post-2002 drop in stock and factor momentum profitability is attributed
  to a structural break in a mutual-fund-flow channel. — [NBER w28624](https://www.nber.org/system/files/working_papers/w28624/revisions/w28624.rev2.pdf)
- [Academic] Lou, Polk & Skouras (JFE 2019): essentially all abnormal momentum return is earned overnight; intraday it
  is insignificant. — [LSE](https://researchonline.lse.ac.uk/id/eprint/87481)
- [Academic] Novy-Marx & Velikov / Chen & Velikov: momentum is among the few anomalies that do well net of costs with
  cost-aware construction. — [Wharton PDF](https://jacobslevycenter.wharton.upenn.edu/wp-content/uploads/2019/09/Accounting-for-the-Anomaly-Zoo.pdf)

### Inferences
1. Reason: under-reaction then over-reaction (behavioral), slow-moving capital, and for trend: hedging demand and
   central-bank/macro persistence. Momentum's crash risk suggests part is a risk premium.
2. Other side: contrarian institutions (Lou-Polk-Skouras: institutions trade against momentum intraday), rebalancers,
   value investors.
3. Persists because of crash risk and long dry spells that make managers abandon it (career risk).
4-5. Weakened: stock momentum since ~2002, industry momentum since ~2000; trend-following's long sample is strong but
   the published record I found ends in 2016.
6. Retail capture: [Hypothesis] a monthly-rebalanced trend/momentum rule on a handful of liquid ETFs (equity index,
   bonds, gold, sector) is cheap (turnover low, spreads ~1c on large ETFs) and is the most realistic "systematic"
   thing a $5-25k trader can run. Expect a diversifier/crisis hedge, not a reliable alpha; a single-asset trend rule on
   a few ETFs is far less diversified than the 67-market studies. Stock-level momentum with < 20-30 names has huge
   idiosyncratic noise. Note: wash-sale and short-term tax drag (out of scope here) matter.
7. Traps: pooled-regression significance (Huang et al.), using futures-based academic returns for ETF strategies
   (ETF expense ratios, leveraged/inverse ETF decay), survivorship in sector ETFs, ignoring crash periods by starting
   samples after 2009.
- Data: daily adjusted ETF closes (survivorship-free incl. closed ETFs), futures history for longer tests.

### Gaps
- I did not find an AQR or peer-reviewed update of trend-following performance covering 2017-2025 (the industry's weak
  2010s and strong 2022 are widely discussed, but I have no fetched source with numbers).

## 4. Overnight vs intraday returns ("overnight drift")

### Takeaway
Two distinct things: (a) the index futures "overnight drift" around the European open (a liquidity-provision premium),
which the NY Fed reports has **averaged close to zero since 2021**; ETFs launched to harvest overnight returns closed
after 14 months; (b) the cross-sectional fact that momentum/reversal profits accrue overnight. Neither looks capturable
net of costs for retail.

### Cited Findings
- [Academic] Boyarchenko, Larsen & Whelan "The Overnight Drift" (RFS 2023): US equity futures returns concentrated
  around the European open; explained as compensation to dealers absorbing end-of-day order imbalances; highest after
  sell-offs; positive in 20 of 23 years since 1998 (17 significant), per the working paper. — [NY Fed SR 917](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr917.pdf); [EconPapers RFS](https://econpapers.repec.org/RePEc:oup:rfinst:v:36:y:2023:i:9:p:3502-3547.); [Liberty Street 2021](https://libertystreeteconomics.newyorkfed.org/2021/05/the-overnight-drift-in-us-equity-returns)
- [Academic/Fed blog, July 2026] "The Disappearing Overnight Drift": the 2-3 a.m. ET window "previously generated
  roughly 3.7 percent per annum" and was "more than 60 percent of the contract's 5.9 percent annualized close-to-close
  return" (S&P E-mini 1998-2020), but "has averaged close to zero since 2021" (Jan 2021-Dec 2025), also in Nasdaq-100
  and Dow E-minis. Main driver: dispersion of closing order imbalance (std of end-of-day relative signed volume) fell
  from 6.5% to 2.9%; VIX barely changed (20.4 to 19.4). The NightShares ETFs (NSPY, NIWM), launched June 2022 to
  capture overnight returns, closed 14 months later (ETF costs likely contributed). The authors' model predicts the
  drift returns if closing-imbalance dispersion widens. — [Liberty Street Economics, Jul 2026](https://libertystreeteconomics.newyorkfed.org/2026/07/the-disappearing-overnight-drift/)
- [Academic] Lou, Polk & Skouras (JFE 2019): across 14 strategies, profits are earned either entirely overnight
  (momentum, reversal) or entirely intraday, typically with opposite signs; the overnight/intraday spread varies on
  the order of 2% a month with institutional rebalancing needs. — [LSE](https://researchonline.lse.ac.uk/id/eprint/87481); [FMG DP744](https://www.fmg.ac.uk/sites/default/files/publications/DP744.pdf)

### Inferences
1. Reason: dealers are paid to hold inventory overnight from closing imbalances; in the cross-section, retail/opening
   demand vs institutional intraday trading (tug of war).
2. Other side: closing-imbalance demanders (passive/rebalancing funds) and opening retail flow.
3-5. The index-level drift is gone post-2021 per the NY Fed; cause looks structural (algorithmic slicing of closing
   orders), so it may not return soon.
6. Retail capture: very low. Holding overnight only = buying at the close and selling at the open twice a day of
   turnover; spreads/auction slippage on ~250 round trips a year swamp a few % a year even when the drift existed (the
   NightShares failure is a real-money test). [Hypothesis]
7. Traps: open prices in daily databases are often the first print, not a tradable price; opening-auction vs first
   trade differ; overnight returns of individual stocks are contaminated by bid-ask bounce at the close.
- Data: official opening/closing auction prices, intraday bars; futures for the index version.

### Gaps
- No post-2021 cross-sectional (stock-level) update of Lou-Polk-Skouras was found.

## 5. End-of-day effects: closing auction, leveraged-ETF / gamma rebalancing, intraday momentum, last half hour

### Takeaway
There are documented end-of-day patterns (intraday momentum into the last 30 minutes, linked to short-gamma hedging by
option market makers and leveraged ETFs; closing-auction price deviations that revert), but the LETF part has weakened
over time, the gamma part is a crowded, widely watched flow, and the auction reversal is ~8 bps and mostly reverts
within 30 min after the close, which a retail trader cannot trade (after-hours spreads). Retail capture: low.

### Cited Findings
- [Academic] Baltussen, Da, Lammers & Martens (JFE 2021) "Hedging Demand and Market Intraday Momentum": in 60+ futures
  (equity, bond, commodity, FX) 1974-2020, the return in the rest of the day predicts the last-30-minute return; the
  effect is "economically and statistically highly significant", tied to short-gamma hedging by option market makers
  and leveraged ETFs, and reverts over the next days. — [EUR repository](https://repub.eur.nl/pub/131621); [EconPapers](https://econpapers.repec.org/RePEc:eee:jfinec:v:142:y:2021:i:1:p:377-403); [Alpha Architect](https://alphaarchitect.com/hot-topic-does-gamma-hedging-actually-affect-stock-prices/)
- [Academic] Barbon, Beckmeyer, Buraschi & Moerke (SSRN, 2021-22): LETF rebalancing and option delta-hedging induce
  end-of-day momentum and mean reversion in stocks; **gamma effects persistent through the sample, LETF effects have
  decreased over time**. — [SSRN 3925725](https://papers.ssrn.com/abstract=3925725)
- [Academic] Ivanov & Lenkey (2018), US equity ETFs 2006-2014: capital flows offset much rebalancing demand; after
  flows and risk factors, the effect of LETF rebalancing on late-day returns and volatility is economically
  insignificant. — [Penn State listing](https://pure.psu.edu/en/publications/do-leveraged-etfs-really-amplify-late-day-returns-and-volatility/); [Fed FEDS 2013-48 (Tuzun)](https://www.federalreserve.gov/pubs/feds/2013/201348/201348pap.pdf)
- [Academic] Bogousslavsky & Muravyev (J. Financial Markets 2023) "Who Trades at the Close?": closing-auction price
  deviations revert quickly and almost completely (fully for large stocks, mostly for small), even after half-spread;
  one-third to one-half of the reversal happens in the first half hour after the close; auction volume tracks ETF and
  passive ownership; little price discovery. Press coverage put the average auction move at ~8 bps. — [IDEAS](https://ideas.repec.org/a/eee/finmar/v66y2023ics1386418123000502.html); [draft PDF](https://thepluto.substack.com/api/v1/file/06bdf231-3aea-4e3a-8ca1-d5ef6ead54f9.pdf); [Bloomberg via BQ](https://www.bloombergquint.com/markets/noise-for-sale-in-giant-u-s-auctions-used-to-end-stock-sessions)
- [Academic] A later paper reports end-of-day **reversal** in the cross-section of stocks (in contrast to market-level
  momentum), with gamma hedging contributing when dealers are net long gamma. — [nd.edu EOD](https://www3.nd.edu/~zda/EOD.pdf)

### Inferences
1. Reason: mechanical, predictable flows (short-gamma hedging, LETF rebalancing, passive closing demand).
2. Other side: dealers and LETF sponsors who must trade at the close; but many CTAs/HFTs and vol desks already trade
   the same flow; "0DTE gamma" became a widely discussed retail theme after 2022. [Hypothesis]
3-5. LETF channel weaker (Barbon et al.), and flows are now partly netted by capital flows (Ivanov-Lenkey); closing
   imbalances have compressed (NY Fed, niche 4), which plausibly shrinks auction-related reversals too. [Hypothesis]
6. Retail capture: low. The intraday-momentum signal is at index level (trade via SPY/ES), one trade a day held ~30
   min: per-trade expected move is small relative to the 1c SPY spread only if the signal is strong; I found no
   recent net-of-cost study for SPY. The post-close reversal requires trading after 4 pm when spreads widen.
7. Traps: using closing prices as fills (they include the auction deviation that reverts, so any strategy whose
   signal is based on the close and trades at the next close is biased), using futures results for ETF trading, and
   regime dependence (net dealer gamma sign flips).
- Data: 1-minute bars (index ETF/futures), closing-auction imbalance feeds (Nasdaq NOII / NYSE imbalance), options
  open interest for dealer-gamma estimates.

### Gaps
- Could not retrieve Gao, Han, Li & Zhou (JFE 2018) directly or any out-of-sample check of it since publication;
  no fetched source on whether market intraday momentum in SPY survived after 2020.
- Did not fetch Cheng & Madhavan (2009) itself.

## 6. Post-earnings-announcement drift (PEAD), earnings-announcement premium, pre-earnings run-up

### Takeaway
PEAD is the best-known casualty: it disappeared from non-microcap stocks after ~2001-2006 (Martineau); a 2001-2024
replication finds it only with microcaps included (t 2.18 all stocks, 1.43 without microcaps). The US
earnings-announcement premium is reported to have disappeared in recent years in one working paper. Retail capture:
very low, and only in microcaps where spreads dominate.

### Cited Findings
- [Academic] Martineau (Critical Finance Review 2022) "Rest in Peace Post-Earnings Announcement Drift": drift began
  disappearing in non-microcap stocks in 2001 and was gone by 2006; prices now fully reflect the surprise on the
  announcement date for most large stocks. — [Now Publishers](https://nowpublishers.com/article/Details/CFR-0122); [CFR PDF](https://cfr.ivo-welch.info/published/papers/martineau2021rest.pdf)
- [Academic, via UCLA Anderson Review] Subrahmanyam's replication (Feb 2001-Dec 2024): PEAD factor t = 2.18 on all
  stocks, **t = 1.43 excluding microcaps** (bottom NYSE 20%); "the inclusion of the microcaps was the reason PEAD
  appeared"; the 2025 papers contradicting Martineau mostly reflect design choices. No net-of-cost figure given. — [Anderson Review](https://anderson-review.ucla.edu/is-post-earnings-announcement-drift-a-thing-again)
- [Academic] Counterpoint: a 2025 paper argues declaring PEAD dead is premature because drift may appear in overnight
  rather than close-to-close returns. — [Anderson Review](https://anderson-review.ucla.edu/is-post-earnings-announcement-drift-a-thing-again); [Columbia CEASA PDF](https://business.columbia.edu/sites/default/files-efs/imce-uploads/CEASA/Events%20Page/PEAD_Declined_over_time.pdf)
- [Academic] Earnings-announcement premium: Savor & Wilson (2016) report ~9.9% annualized abnormal return for firms
  scheduled to announce; Frazzini & Lamont tie the premium to attention-driven small-investor buying; a working paper
  "The Disappearing Earnings Announcement Premium" reports it has disappeared in the US in recent years (robust
  internationally) and links it to Form 8-K disclosure rules. — [IIMB PDF](https://www.iimb.ac.in/ARC2020/Papers/The_Disappearing_Earnings_Announcement_Premium.pdf); [NBER w13090 (Frazzini-Lamont)](https://nber.org/papers/w13090)

### Inferences
1. Reason: under-reaction to earnings news (limited attention); premium: attention buying / risk resolution.
2. Other side: slow investors; now algorithmic news traders parse releases in milliseconds, so the reaction completes
   on day 0 in non-microcaps. [Hypothesis consistent with Martineau]
5. Strongly decayed in tradeable stocks.
6. Retail capture: very low. Remaining PEAD is in microcaps, the segment where Hou-Xue-Zhang and Novy-Marx-Velikov show
   costs dominate. The team's general lesson (cost > small bias) applies directly.
7. Traps: using fiscal-quarter-end instead of actual announcement timestamps (pre/post-market matters: an after-close
   release's reaction is the next day), SUE computed with revised analyst data (look-ahead), equal-weighting
   microcaps, and ignoring the announcement-day gap that a retail trader cannot get in front of.
- Data: earnings dates with timestamps (BMO/AMC), point-in-time consensus (I/B/E/S-style), point-in-time fundamentals.

### Gaps
- No fetched source for the pre-earnings run-up specifically; and no peer-reviewed confirmation of the disappearing
  earnings-announcement premium (single working paper).

## 7. Calendar effects: turn-of-month, pre-FOMC drift, pre-holiday, options expiration

### Takeaway
Turn-of-month has a credible flow explanation (month-end institutional cash needs) and an RFS publication, but its
2020s strength is not established in sources I found. The pre-FOMC drift (Lucca-Moench) is reported to have
essentially disappeared after 2015, though one study disagrees. Pre-holiday and OPEX effects: no fresh evidence
found. Retail capture: possible only for turn-of-month (few trades a year in SPY, very low cost), but expect small and
noisy returns.

### Cited Findings
- [Academic] Etula, Rinne, Suominen & Vaittinen (RFS 2020) "Dash for Cash": month-end cash needs (e.g. pension funds
  selling by T-4 to have cash by the last trading day) depress returns in T-8 to T-4; reinvestment early in the next
  month produces the rebound; repo, Libor and fed funds rates rise on those dates. Turn-of-month high returns are
  documented in most developed markets (McConnell & Xu 2008) and in US index futures. — [OUP RFS](https://academic.oup.com/rfs/article/33/1/75/5494694); [Aalto](https://research.aalto.fi/en/publications/dash-for-cash-monthly-market-impact-of-institutional-liquidity-ne/)
- [Academic] Kurov, Wolfe & Gilbert (Finance Research Letters 2021) "The Disappearing Pre-FOMC Announcement Drift":
  the drift essentially disappeared after 2015 (meetings without press conferences earlier, with press conferences
  since Jan 2016); reduced uncertainty is a suggested cause. Ben Dor & Rosa (2019) reportedly find no change. — [IDEAS](https://ideas.repec.org/a/eee/finlet/v40y2021ics1544612320315956.html); [Skidmore PDF](https://www.skidmore.edu/economics/documents/KurovWolfeGilbert-TheDisappearingPre-FOMC-Announce-Drift-200914.pdf)

### Inferences
1. Reason: turn-of-month = predictable institutional liquidity flows (a forced counterparty: good sign);
   pre-FOMC = resolution of uncertainty / risk premium.
2. Other side: pension/mutual funds that must raise cash on a fixed schedule (they pay for immediacy).
3. TOM might persist because the cash calendar is institutional and hard to change; but it is extremely well known.
5. Pre-FOMC: reported gone post-2015. TOM: unknown recent strength (gap).
6. Retail capture: [Hypothesis] TOM in SPY is the cheapest anomaly to trade (~12 round trips a year, 1c spread), so
   costs are not the problem; the problem is statistical power: 12 observations a year means decades are needed to
   distinguish a few bps a day from noise, and the published in-sample returns likely overstate the future (McLean &
   Pontiff decay).
7. Traps: data-mined day windows (T-4..T+3 chosen in sample), multiple testing across many calendar rules, futures vs
   ETF dividend timing around month-end.
- Data: daily index ETF/futures returns, FOMC and holiday calendars, monthly OPEX dates.

### Gaps
- No fetched source on post-2015 performance of turn-of-month, pre-holiday or options-expiration-week effects in US
  equities. Lucca & Moench (JF 2015) original magnitude not quoted (not fetched).

## 8. Small-cap / microcap / less-followed stocks (limits to arbitrage)

### Takeaway
This is where anomalies live, and why they look strongest in backtests: microcaps are ~60% of stocks but ~3% of
market cap, and most anomalies fail once microcaps are controlled. The reason they persist is limits to arbitrage:
spreads, price impact, short-borrow cost and availability. Those same limits apply to a retail trader; small size
helps with price impact but not with the spread or borrow. Retail capture: low; long-only, low-turnover tilts are
the only plausible form.

### Cited Findings
- [Academic] Hou, Xue & Zhang (RFS 2020): microcaps ~3% of market cap, ~60% of stock count; 65% of 452 anomalies fail
  once microcaps are controlled. — [IDEAS](https://ideas.repec.org/a/oup/rfinst/v33y2020i5p2019-2133..html)
- [Academic] Novy-Marx & Velikov (RFS 2016): high-turnover anomalies don't survive costs; low-turnover ones can with
  buy/hold bands. — [NBER w20721](https://www.nber.org/papers/w20721)
- [Academic] Chen & Velikov (JFQA 2023): average anomaly ~4 bps/month net and post-publication. — [Cambridge](https://www.cambridge.org/core/journals/journal-of-financial-and-quantitative-analysis/article/zeroing-in-on-the-expected-returns-of-anomalies/945133D5A3ECEEAF466AEE91551FD225)
- [Academic] Subrahmanyam's PEAD replication: microcaps are the reason PEAD appears post-2001. — [Anderson Review](https://anderson-review.ucla.edu/is-post-earnings-announcement-drift-a-thing-again)

### Inferences
1-3. Reason: limits to arbitrage (costs, borrow, idiosyncratic risk, low analyst coverage); persists because the
   anomaly is smaller than the cost of arbitraging it for anyone.
6. Retail capture: [Hypothesis] The short side of microcap anomalies is mostly out of reach (hard-to-borrow, high
   fees, recalls). A long-only portfolio of the "good" side (e.g. cheap, profitable, non-distressed small caps)
   rebalanced annually with buy/hold bands is the only version consistent with the cost evidence, and it is close to
   what small-cap value/quality ETFs already offer at low cost.
7. Traps: bid-ask bounce in microcap returns (closing prices at bid/ask alternate, creating fake reversal and inflating
   equal-weighted returns), stale prices (no trade for days), survivorship and missing delisting returns (large
   negative returns on delisting omitted), short-borrow ignored, ignoring that the trader's own orders move thin books.
- Data: CRSP-quality data incl. delisting returns, effective spreads, borrow fee/availability history.

### Gaps
- No source fetched quantifying retail-realistic borrow costs on microcap shorts in 2020s.

## 9. Cross-asset / cross-firm lead-lag (customer-supplier, economically linked firms, ETF-futures, small vs large)

### Takeaway
Customer momentum (Cohen-Frazzini 2008) is a classic limited-attention result, but a later study finds value-weighted
customer-momentum returns not different from zero and negative in 2005-2018. ETF-vs-futures and large-vs-small
lead-lag at the intraday level is a latency game (the team's own finding: speed edges against pros fail). Retail
capture: low.

### Cited Findings
- [Academic] Cohen & Frazzini (JF 2008) "Economic Links and Predictable Returns": prices don't promptly incorporate
  news about linked customers when investors are attention-constrained ("customer momentum"). — [IDEAS](https://ideas.repec.org/a/bla/jfinan/v63y2008i4p1977-2011.html)
- [Academic, working paper] "Customer Momentum" (arXiv 2023): value-weighted long-short customer-momentum returns are
  not significantly different from zero; the factor's return is negative in 2005-2018; factor models can't explain it
  in the earlier sample. — [arXiv 2301.11394](https://arxiv.org/pdf/2301.11394)
- [Academic] Common mutual-fund ownership weakens customer-to-supplier predictability (Cohen-Frazzini); shared analyst
  coverage may speed diffusion (Ali & Hirshleifer). — [NBER w25201](https://www.nber.org/system/files/working_papers/w25201/revisions/w25201.rev0.pdf)
- [Academic, working paper 2026] LLM-embedding-based supply-chain signals propagated across firms are being studied
  as a new version of this idea (no net-of-cost claims checked). — [arXiv 2606.29290](https://arxiv.org/pdf/2606.29290)

### Inferences
1. Reason: limited attention / slow information diffusion across linked firms.
2. Other side: inattentive investors; now quant funds with supply-chain datasets (FactSet Revere, Bloomberg SPLC) and
   NLP. [Hypothesis]
5. Weakened post-publication (arXiv study). New NLP variants exist, which suggests the simple version is competed away.
6. Retail capture: low, and the required supply-chain data is costly.
7. Traps: using current customer links in historical tests (link data is not point-in-time; 10-K customer
   disclosures appear with a lag), small-firm concentration.
- Data: point-in-time customer-supplier links (Compustat segment files or commercial), daily returns.

### Gaps
- No recent source found on ETF-vs-futures or small-vs-large lead-lag net of costs; I treat these as latency
  strategies out of scope given the team's prior findings.

## 10. Index reconstitution (S&P 500 additions, Russell June/December recon)

### Takeaway
The S&P 500 addition effect has collapsed from ~7.4% in the 1990s to under 1% (Greenwood & Sammon, JF 2025), and
deletions from large negative to about -0.6% (2010-2020). Russell moved to semi-annual reconstitution in 2026 (first
December recon on Dec 11, 2026), and June 2026 closing volume was $553.9B. No current academic study of a retail-
capturable Russell recon edge was found. Retail capture: low; announcements are public, flows are pre-positioned by
specialized desks, and the residual is concentrated in the close (auction reversal, niche 5).

### Cited Findings
- [Academic] Greenwood & Sammon (JF 2025) "The Disappearing Index Effect": S&P 500 addition abnormal return fell from
  ~7.4% (1990s) to under 1% (NBER version: 3.4% 1980s, 7.6% 1990s, 0.8% past decade); deletion effect -0.6% in 2010-2020.
  Explanations: more additions are migrations from the S&P MidCap 400 (net demand shock smaller; > 70% of additions),
  better liquidity provision around events, and smaller additions relative to index cap. — [IDEAS JF 2025](https://ideas.repec.org/a/bla/jfinan/v80y2025i2p657-698.html); [NBER w30748](https://www.nber.org/system/files/working_papers/w30748/w30748.pdf); [Alpha Architect](https://alphaarchitect.com/2024/11/disappearing-index-effect/)
- [Practitioner, index provider] FTSE Russell moved the Russell US indexes to semi-annual reconstitution (June and
  December) from 2026; December 2026 recon effective after the close on Dec 11, 2026; $553.9B traded at the close of
  the June 2026 recon vs $217.2B in June 2025; December adds ~21 to Russell 1000 and ~125 to Russell 2000. CME argues it
  doubles friction and tracking-error risk. — [LSEG press release Nov 2026](https://www.lseg.com/en/media-centre/press-releases/ftse-russell/2026/ftse-russell-begins-december-2026-semi-annual-russell-us-indexes-reconstitution); [LSEG insights](https://www.lseg.com/en/insights/ftse-russell/looking-ahead-to-the-december-2026-russell-us-indexes-reconstitution); [CME](https://www.cmegroup.com/articles/2026/the-2026-russell-reconstitution.html)

### Inferences
1. Reason: forced, price-insensitive index-fund demand (a genuine forced counterparty).
2. Other side: index trackers; but on this side sit the event-driven desks that provide the liquidity and pre-position.
3-5. Decayed sharply for S&P; Russell recon now twice a year, possibly smaller per-event shocks. [Hypothesis]
6. Retail capture: low; the flow is fully public (preliminary lists weeks ahead), and the price impact is increasingly
   concentrated at the closing auction, which reverts.
7. Traps: using announcement-date prices that were not tradable (announcements after the close), ignoring migrations
   (net demand), measuring "effects" to the close that then revert overnight.
- Data: historical preliminary/final add-delete lists with timestamps, closing auction prices, float/rank data.

### Gaps
- No academic study of Russell recon returns after 2020 or of the first semi-annual events was found.

## 11. Retail order flow / attention / meme-stock dynamics

### Takeaway
Attention-driven retail herding predicts negative subsequent returns (Robinhood top buys: -4.7% 20-day abnormal
return), while marketable retail order imbalance (Boehmer et al.) predicts positive returns, partly from information;
a 2024 revisit reaches different conclusions. The tradable side is shorting attention spikes, which is exactly where
borrow costs, squeezes and meme-stock tails are worst. Retail capture: low and dangerous.

### Cited Findings
- [Academic] Barber, Huang, Odean & Schwarz (JF 2022): Robinhood users trade more on attention; intense Robinhood
  buying is followed by negative returns, average 20-day abnormal return **-4.7%** for top stocks bought each day;
  herding forecastable from lagged absolute returns and abnormal volume; the app's "Top Mover" list amplifies it; data
  May 2018-Aug 2020 (Robinhood stopped publishing holdings counts). — [WUSTL profile](https://profiles.wustl.edu/en/publications/attention-induced-trading-and-returns-evidence-from-robinhood-use/); [UC Davis](https://gsm.ucdavis.edu/news/what-effect-brokerage-robinhood-having-stock-market)
- [Academic] Boehmer, Jones, Zhang & Zhang (JF 2021) "Tracking Retail Investor Activity": identifies marketable
  retail trades from public TAQ data (sub-penny price improvement); about half of the imbalance's return
  predictability is order-flow persistence and liquidity provision, the rest potentially informed. A 2024 working
  paper (Ardia, Aymard & Cenesizoglu) revisits it with a recent period and alternative method and reaches "different
  conclusions" (content not checked). — [IDEAS](https://ideas.repec.org/a/bla/jfinan/v76y2021i5p2249-2305.html)
- [Academic] Frazzini & Lamont: the earnings-announcement premium linked to attention-driven small-investor buying. — [NBER w13090](https://nber.org/papers/w13090)

### Inferences
1. Reason: attention-driven buying pushes prices above value, then reverts.
2. Other side: the retail herd; but also wholesalers (PFOF market makers) who see the flow first, and short sellers.
3. Persists because shorting attention stocks is expensive and risky (squeezes), a classic limit to arbitrage.
6. Retail capture: low. Short side needs borrow (often hard-to-borrow, high fees, recalls) and tolerance for squeeze
   tails; long-side "ride the herd" has negative expected return per Barber et al. The BJZZ signal requires TAQ-level
   data and its recent validity is disputed. [Hypothesis]
7. Traps: Robinhood data ends 2020 (sample is the 2020 mania), short-sale constraints ignored, BJZZ retail
   identification misclassifies after 2020s market-structure changes (contested by Ardia et al.).
- Data: TAQ trade-level data with sub-penny prices (for BJZZ), attention proxies (volume, Google trends, top-mover
  lists), borrow fees.

### Gaps
- No post-2021 peer-reviewed evidence on meme-stock reversal returns net of borrow costs was fetched.

## Overall assessment for a $5k-25k solo US trader (synthesis)

### Takeaway
None of the niches shows convincing, recent, net-of-cost evidence of an edge that a small trader without special data
or speed can capture. The literature since 2015 is mostly decay studies: PEAD (gone outside microcaps), S&P index
effect (7.4% to < 1%), pre-FOMC drift (gone after 2015 per one study), index overnight drift (zero since 2021), customer
momentum (negative 2005-18), industry momentum (stopped ~2000), and the average anomaly (~4 bps/month net). What
remains either (a) is a risk premium that pays in crises (reversal, pairs, trend), or (b) lives in microcaps where the
spread is the cost.

### Cited Findings
- See sections above; the headline decay numbers come from Chen & Velikov (JFQA 2023), Martineau (CFR 2022) and the
  Subrahmanyam replication, Greenwood & Sammon (JF 2025), Kurov-Wolfe-Gilbert (FRL 2021), NY Fed Liberty Street
  (Jul 2026), arXiv 2301.11394, and the Wharton factor-momentum paper. — [Chen-Velikov](https://www.cambridge.org/core/journals/journal-of-financial-and-quantitative-analysis/article/zeroing-in-on-the-expected-returns-of-anomalies/945133D5A3ECEEAF466AEE91551FD225); [Martineau](https://nowpublishers.com/article/Details/CFR-0122); [Greenwood-Sammon](https://ideas.repec.org/a/bla/jfinan/v80y2025i2p657-698.html); [Kurov et al.](https://ideas.repec.org/a/eee/finlet/v40y2021ics1544612320315956.html); [NY Fed 2026](https://libertystreeteconomics.newyorkfed.org/2026/07/the-disappearing-overnight-drift/)

### Inferences (all [Hypothesis]; ranked by realism for this team)
1. **Slow ETF trend/momentum overlay** (monthly, a handful of liquid ETFs): cheapest to run, low turnover, documented
   long history, plausible crisis hedge. Edge contested (Huang et al.) and recent-decade performance unverified here.
   Value is diversification, not alpha.
2. **Turn-of-month in SPY**: forced counterparty (month-end cash), ~12 trades/year, costs negligible; problem is
   statistical power and likely decay. Cheap to paper-test with a rule fixed in advance (the team's usual method).
3. **Low-turnover long-only small-cap value/quality/profitability tilt with buy/hold bands**: consistent with
   Novy-Marx-Velikov; but available via ETFs, so a DIY version has little advantage.
4. **Crisis-conditional liquidity provision** (reversal / ETF pairs only when VIX is high, limit orders): theoretically
   grounded (Nagel), but pays exactly when a small account is most fragile, and maker fills get adversely selected
   (team's own Kalshi/Polymarket finding).
5. Everything else (PEAD, index recon, pre-FOMC, overnight drift, end-of-day gamma/LETF, customer momentum, meme-stock
   reversal, microcap shorts): evidence says decayed, crowded, latency-bound, or unshortable for retail.
- The pattern matches the team's prediction-market results: where a small trader has no information or speed
  advantage, the residual bias is smaller than half-spread + fees. The equity versions of these niches are more
  competed than Kalshi/Polymarket, not less.
- Backtest hygiene list that applies to every niche: survivorship-free data with delisting returns; point-in-time
  fundamentals and event timestamps; value-weight or exclude NYSE-bottom-20% microcaps; fill at realistic prices (not
  closing prints, not mid); charge effective spreads; charge borrow on shorts; fix the rule before looking and count
  variants tried (multiple testing: Hou-Xue-Zhang's t = 2.78 hurdle).

### Gaps
- No fetched 2024-2026 net-of-cost studies for: market intraday momentum, turn-of-month, options-expiration week,
  pre-holiday, sector/country ETF relative value, retail flow (post-Ardia et al.), Russell semi-annual recon.
- AQR's trend-following evidence I found ends in 2016; Gatev et al. (2006), Gao et al. (2018), Lucca & Moench (2015),
  Cheng & Madhavan (2009) were not fetched directly, so their original figures are not quoted.
