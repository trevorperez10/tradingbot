# US retail execution, capital, regulatory and tax constraints for a $5k–$25k systematic operation (as of Dec 2026)

Scope: a US-resident, non-professional individual automating trades in US equities/ETFs, listed options, futures, crypto and FX. Public documentation only. Research date: 2026-12-07. Several broker pricing pages (Interactive Brokers) returned HTTP 403 to automated fetches, so some IBKR figures come from search-result extracts of IBKR's own pages rather than full-page reads. Each such case is flagged.

## 1. Brokers and APIs for automated trading by individuals

### Takeaway
An individual can automate trading at low cost in every asset class except retail spot FX. The tools are IBKR (one API for stocks, options, futures and FX; paid market data), Alpaca (commission-free stocks and options, crypto at 15–25 bps), Schwab Trader API (no sandbox), Tradier (options-focused) and the crypto exchanges' native APIs. For a $5–25k account, market-data fees and per-contract option costs matter more than per-share equity commissions.

### Cited Findings
**Interactive Brokers (IBKR)**
- IBKR Pro Fixed: USD 0.005/share, minimum USD 1.00 per order. One US-region page shows a lower USD 0.35 minimum, so the minimum differs by page. — [IBKR Commissions Stocks](https://investors.interactivebrokers.com/en/pricing/commissions-stocks.php?re=amer) (search extract; the page returned 403 when fetched)
- IBKR Pro Tiered: USD 0.0035/share at ≤300,000 shares a month, falling to USD 0.0015 at the top volume band. Exchange, clearing and regulatory fees are passed through on Tiered. — [IBKR Commissions & Fees](https://investors.interactivebrokers.com/en/pricing/commissions-home.php) (search extract)
- IBKR Pro options: USD 0.15–0.65/contract tiered, USD 0.65/contract fixed. — [IBKR Commissions & Fees](https://investors.interactivebrokers.com/en/pricing/commissions-home.php) (search extract; the layout makes it unclear which figure belongs to which plan)
- IBKR Lite: $0/share on US-listed stocks and ETFs, US residents only. Lite options pay a fixed-rate commission on the first 1,000 US contracts a month, then the Pro tiered rate. — [IBKR Commissions & Fees](https://investors.interactivebrokers.com/en/pricing/commissions-home.php) (search extract)
- Directed API orders can't use Tiered pricing. SmartRouted API orders can use Tiered or Fixed. — [IBKR Commissions Stocks](https://www.interactivebrokers.com/en/index.php?f=49637) (search extract)
- Market data (non-professional): the "US Securities Snapshot and Futures Value Bundle" is USD 10.00 a month, waived at USD 30 of monthly commissions. OPRA Top of Book (L1) is USD 1.50. USD 60 of commissions waives all four waiver-enabled services. Waivers are not cumulative. The bundle is for non-professional subscribers only. — [IBKR Market Data Pricing](https://investors.interactivebrokers.com/en/pricing/market-data-pricing.php?menu=B) (search extract); [IBKR FAQ on bundle waiver](https://www.interactivebrokers.com/support/faq/content/31753168)
- Portfolio Margin at IBKR: USD 110,000 to open, USD 100,000 to maintain. Below USD 100,000 net liquidating equity the account may only enter trades that reduce margin. — [IBKR KB: risk-based margin considerations](https://ibkb.interactivebrokers.com/article/3560); [IBKR FAQ: PM below USD 100,000](https://www.interactivebrokers.com/support/faq/content/happens-if-net-liquidating-equity-45152905)
- IBKR documents its Web API pacing limits on a dedicated page. — [IBKR Web API Pacing Limitations](https://www.interactivebrokers.com/docs/web-api/trading/usage-and-availability/pacing-limitations) (located in search, not read; no figures verified)

**Alpaca**
- Crypto spot fees, by 30-day crypto volume: Tier 1 ($0–100k) 15 bps maker / 25 bps taker; Tier 2 ($100k–500k) 12 / 22 bps; Tier 3 ($500k–1M) 10 / 20 bps. Equity volume doesn't count toward the tier. Fees post at end of day (Activities API, CFEE/FEE). — [Alpaca Crypto Spot Trading Fees](https://docs.alpaca.markets/docs/crypto-fees). The same schedule appears in Alpaca's March 2023 maker/taker terms ([Alpaca T&C PDF](https://files.alpaca.markets/disclosures/library/20230306+New+Maker_Taker+Pricing+Promotion+T&C.pdf)), so it may simply be unchanged since then.
- Stocks are commission-free for retail self-directed accounts, but regulatory fees may apply. Alpaca Elite lists US exchange-listed options at $0 and an all-in equity plan at $0.0040/share (excluding regulatory fees). — [Alpaca Elite](https://alpaca.markets/elite)
- Fractional orders: short sales aren't supported, and all fractional sells are marked long. Fractional orders are day-only. In extended hours only limit day orders are accepted. Alpaca's own pages conflict on whether fractional orders work in extended hours. Fractional shares work in both live and paper accounts. — [Alpaca Fractional Trading docs](https://docs.alpaca.markets/docs/fractional-trading); [Alpaca blog: fractional limit/extended hours](https://alpaca.markets/blog/fractional-shares-trading-supports-limit-orders-and-extended-hours/)
- Alpaca has a 24/5 trading product. — [Alpaca 24/5 Trading docs](https://docs.alpaca.markets/us/v1.1/docs/245-trading) (not read in detail)

**Schwab Trader API (successor to the TD Ameritrade API)**
- Individual developers register an app under the "Individual" product on the Schwab Developer Portal. — [QuantVPS Schwab API guide](https://www.quantvps.com/blog/schwab-api-thinkorswim-guide) (secondary)
- Throttles: 120 requests/min for non-order calls at the application level. Order throttles are 0–120/min, set per account at app registration. — [TD Ameritrade/Schwab API forum post](https://apiforums.tdameritrade.com/node/116) (old forum post, may be outdated)
- There was no sandbox at launch. — [hex.pm schwab package readme](https://readme.hex.pm/dp_exchange_schwab/0.2.1) (secondary, may be outdated)
- Schwab stopped counting day trades in margin accounts as of June 8, 2026. — [Schwab: Updates Day Trading and Margin Rules](https://www.schwab.com/learn/story/schwab-changes-rules-around-day-trading)

**Tradier / tastytrade / Robinhood / Webull**
- Tradier: the free Lite plan charges $0.35 per options contract. The $10/month Pro plan makes equity options commission-free, but index options (SPX, NDX, XSP, RUT, VIX) stay at $0.35/contract. API access comes with both plans. — [Tradier pricing](https://tradier.com/individuals/pricing); [Tradier join page](https://join.tradier.com/)
- tastytrade: $1.00 per options contract to open, $0 to close (per third-party listings). — [Option Alpha integrations](https://optionalpha.com/integrations) (secondary)
- Robinhood: Option Alpha said Robinhood had no commercial API integration with options support. — [Option Alpha integrations](https://optionalpha.com/integrations) (secondary, possibly outdated)

**Crypto venue APIs**: see section 6.

### Inferences
- At $5–25k, IBKR's $10/month data bundle (waived at $30 of commissions) is a real fixed cost: $120 a year is 0.5–2.4% of capital before any trading. Commission-free brokers (Alpaca, IBKR Lite) avoid it, but Lite routes for PFOF (section 5).
- The "$0.65/contract" (IBKR) or "$1 to open" (tastytrade) option commission is large next to option premiums in a small account. For short-dated, low-premium options it can be several percent of premium per round trip.
- Fractional shares at Alpaca suit long-only allocation strategies, not short or long/short books.

### Gaps
- IBKR pages (commissions, market data, paper-trading terms) returned 403, so exact current IBKR figures come from search extracts and should be checked by hand.
- I didn't verify the paper-trading terms or realism (fill models, whether paper data needs a live subscription) for IBKR, Alpaca, Schwab or Tradier. Prior knowledge, unverified: IBKR's paper account shares the live account's market-data subscriptions, and Alpaca's paper account fills against its own quote data without queue or market impact.
- Current Schwab Trader API limits and sandbox status were not confirmed from Schwab's own developer portal.
- tastytrade API details and per-leg caps; Webull OpenAPI availability and terms (only an Option Alpha note about a planned integration); Robinhood's crypto trading API: not verified.
- Alpaca options regulatory fee pass-throughs and current crypto fees (unchanged since 2023?) were not confirmed.

## 2. Pattern day trader (PDT) rule and cash-account workarounds

### Takeaway
**The PDT rule is gone at the FINRA level.** The SEC approved SR-FINRA-2025-017 on April 14, 2026, effective June 4, 2026. It replaces the $25k PDT minimum with an intraday-margin-deficit standard. But firms may phase it in until **October 20, 2027**, so a given broker may still apply PDT-style limits in Dec 2026; Schwab dropped day-trade counting June 8, 2026. The $2,000 minimum equity for margin (Rule 4210(b)(4)) still applies.

### Cited Findings
- The SEC approved the Rule 4210 amendments on April 14, 2026, effective June 4, 2026. Firms needing more time may phase in over 18 months, ending October 20, 2027. — [WilmerHale client alert, Apr 23 2026](https://www.wilmerhale.com/en/insights/client-alerts/20260423-sec-approves-amendments-to-finra-rule-4210-replacing-day-trading-margin-requirements-with-a-modernized-intraday-margin-standard); [SEC Release 34-105226](https://www.sec.gov/rule-release/34-105226)
- The amendments remove all day-trading concepts from Rule 4210: the "pattern day trader" definition, its account equity requirements ($25,000) and "day trading buying power". — [WilmerHale](https://www.wilmerhale.com/en/insights/client-alerts/20260423-sec-approves-amendments-to-finra-rule-4210-replacing-day-trading-margin-requirements-with-a-modernized-intraday-margin-standard); [FINRA weekly archive 04/15/2026](https://www.finra.org/compliance-tools/weekly-archive/04152026)
- The new standard: on any day with an "IML-reducing transaction", the firm must determine whether an "intraday margin deficit" exists, whether or not the customer day traded.
  - Firms may monitor in real time and block trades that would create or increase a deficit, or run an end-of-day calculation and issue a margin call.
  - A deficit can be met by net deposits or by raising the intraday margin level by the end of a later day. An unmet deficit stays outstanding up to the close of the 15th business day.
  - A customer who habitually fails to meet deficits gets a 90-day freeze on new credit.
  - Good-faith accounts and portfolio margin accounts are excluded. Maintenance requirements (Rule 4210(c)) are unchanged.
  — [WilmerHale](https://www.wilmerhale.com/en/insights/client-alerts/20260423-sec-approves-amendments-to-finra-rule-4210-replacing-day-trading-margin-requirements-with-a-modernized-intraday-margin-standard)
- FINRA Regulatory Notice 26-10 (Apr 20, 2026) announced the change. One compliance summary also cites interpretive Notice 26-11 (May 19, 2026). — [FINRA weekly archive](https://www.finra.org/compliance-tools/weekly-archive/04152026); secondary: [QuantInsti summary](https://www.quantinsti.com/articles/finra-pdt-rule-removal-2026/)
- The separate $2,000 minimum equity for margin in Rule 4210(b)(4) was not removed. — [StockTitan article](https://www.stocktitan.net/articles/pattern-day-trader-rule-eliminated-2026) (secondary)
- Schwab stopped counting day trades in margin accounts as of June 8, 2026, and notes firms have up to 18 months to implement. — [Schwab](https://www.schwab.com/learn/story/schwab-changes-rules-around-day-trading)
- Cash accounts:
  - Freeriding (selling a security bought with unsettled funds) violates Regulation T and can bring a 90-day freeze, during which purchases must be fully paid on the trade date. — [Investor.gov: freeze / freeriding](https://www.investor.gov/introduction-investing/investing-basics/glossary/freeze-brokerage-account); [SEC "Trading in Cash Accounts"](https://www.sec.gov/investor/alerts/cashaccounts.pdf)
  - Brokers set their own thresholds. Fidelity restricts for 90 days after 3 good-faith violations, 3 cash-liquidation violations or 1 freeride in 12 months. Vanguard: 3 violations in 52 weeks. E*Trade: 90 days settled-cash-only after a freeride. — [Fidelity FAQ](https://www.fidelity.com/trading/faqs-trading-restrictions); [Vanguard](https://investor.vanguard.com/investing/online-trading/trading-penalties); [E*Trade](https://us.etrade.com/knowledge/library/stocks/understanding-cash-account-violations)

### Inferences
- In Dec 2026 a $5–25k margin account can day trade without the $25k minimum at brokers that have implemented the new rule. A strategy-selection report should still check each broker's implementation status, since lagging brokers may keep PDT counting until Oct 2027.
- Under the new standard, intraday leverage is limited by the broker's intraday margin calculation. Brokers may choose stricter real-time blocking.
- A cash account remains a fallback with no day-trade limit, but capital can only be recycled after T+1 settlement. A strategy that turns over its whole capital daily can use about half of it on alternate days.

### Gaps
- I didn't read the SEC release or Notices 26-10/26-11 themselves, only a law-firm summary and FINRA's weekly digest.
- Implementation status at IBKR, Alpaca, Tradier and tastytrade was not found.
- I didn't fetch a primary source for T+1 (effective May 28, 2024). It is well established but not re-verified here.

## 3. Margin: Reg T, portfolio margin, options levels, futures (micros)

### Takeaway
Securities margin stays Reg T-based for accounts under ~$110k (portfolio margin is out of reach for a $5–25k account). Futures are the capital-efficient route for small accounts: one Micro E-mini S&P 500 (MES) needs roughly $2.3–2.9k overnight initial margin, and brokers offer day margins as low as ~$40–50. Low day margins mean very high leverage and are broker-set, not exchange-set.

### Cited Findings
- Portfolio margin needs USD 110,000 to open and USD 100,000 to maintain at IBKR. — [IBKR KB 3560](https://ibkb.interactivebrokers.com/article/3560); [IBKR FAQ](https://www.interactivebrokers.com/support/faq/content/happens-if-net-liquidating-equity-45152905)
- Portfolio margin accounts are excluded from the new intraday-deficit determination, and Rule 4210(c) maintenance requirements are unchanged. — [WilmerHale](https://www.wilmerhale.com/en/insights/client-alerts/20260423-sec-approves-amendments-to-finra-rule-4210-replacing-day-trading-margin-requirements-with-a-modernized-intraday-margin-standard)
- MES margin figures:
  - CME puts initial margin for one MES at about $2,300–2,500. — [CME Group article (2026)](https://www.cmegroup.com/articles/2026/the-goldilocks-of-equity-futures-why-contract-size-matters-in-todays-markets.html)
  - Barchart shows $2,752 / $2,502 margin / maintenance for the Sep 2026 MES. — [Barchart MES specs](https://www.barchart.com/futures/quotes/ET*0/profile)
  - One broker lists $2,862.88 overnight and $50 intraday. Lincoln Park lists $50 day and $2,584 overnight. Day margin ranges from $40 to $2,385 across brokers. — [BrokerChooser: intraday vs overnight margin on micros](https://brokerchooser.com/education/options-and-futures/intraday-vs-overnight-margin-micro-futures); [LP Futures MES](https://lpfutures.com/micro-emini-mes-futures-contract/)
  - CME sets exchange minimums, and brokers layer their own day and overnight schedules on top. — [BrokerChooser](https://brokerchooser.com/education/options-and-futures/intraday-vs-overnight-margin-micro-futures)
- Coinbase's nano BTC/ETH perpetual-style futures allow up to 10x leverage. — [The Block](https://www.theblock.co/news/business/2025-07-22-coinbase-launches-perpetual-futures-363796)

### Inferences
- With $5k, an MES overnight position (~$2.5k margin, ~$34k notional at S&P ≈ 6,800 if the multiplier is $5; index level not verified) is already ~7x notional leverage. One micro is the minimum granularity, so position sizing is coarse below ~$10k.
- Single-stock naked option selling is effectively impractical. It typically needs the broker's highest options level and enough margin that one position would use most of a $5–25k account. Defined-risk spreads (max loss = width × 100 − credit) are the usable form.

### Gaps
- I didn't fetch a Reg T primary source. The 50% initial / 25% FINRA minimum maintenance figures are standard but not re-verified here (Reg T 12 CFR 220.12; FINRA 4210(c)).
- Current CME exchange margins for Micro Gold (MGC), Micro WTI (MCL), Micro FX (e.g. M6E), Micro 10Y Yield, Micro Bitcoin (MBT) and Micro Ether (MET) were not retrieved: the CME margin pages weren't fetched.
- Broker options approval levels (IBKR / Schwab / tastytrade level definitions) and naked option margin formulas were not verified.

## 4. Short selling: locates, borrow fees, Reg SHO

### Takeaway
Reg SHO Rule 203(b)(1) requires a locate before every short sale. Hard-to-borrow names can't reuse a locate intraday. I couldn't verify current borrow-fee ranges or IBKR's borrow-data tools from primary sources; they change daily.

### Cited Findings
- Rule 203(b)(1): a broker-dealer must borrow, or have reasonable grounds to believe it can borrow, the security before effecting a short sale. Market makers have a bona fide market-making exception (203(b)(2)). — [SEC Reg SHO FAQ](https://www.sec.gov/files/divisions/marketreg/mrfaqregsho1204.htm); [SEC Reg SHO investor page](https://sec.gov/investor/pubs/regsho.htm)
- A locate is normally good all day for later short sales of the same quantity, but for hard-to-borrow or threshold securities a broker can't reapply a locate to intraday buy-to-cover trades. — [FINRA 2023 Exam Report: Reg SHO](https://www.finra.org/rules-guidance/guidance/reports/2023-finras-examination-and-risk-monitoring-program/regulation-sho)
- Pending: a November 20, 2026 request for exemptive relief from the locate requirement outside regular hours (PTG). It's a petition, not a rule, and no decision was found. — [SEC 34-106971 (FR notice)](https://www.sec.gov/files/rules/other/2026/34-106971.pdf)
- Alpaca doesn't support short sales in fractional orders. — [Alpaca Fractional Trading](https://docs.alpaca.markets/docs/fractional-trading)

### Inferences
- Short-side strategies in small caps carry an unknown and time-varying borrow cost, plus recall risk. Market-neutral equity strategies need per-name borrow data before backtests can be trusted.

### Gaps
- Typical hard-to-borrow fee ranges, IBKR's Short Stock Availability / borrow-fee data access (TWS shortable tick, FTP feed), and short availability statistics for small caps: no reliable sources found in this pass.
- I didn't verify the Rule 201 alternative uptick (circuit breaker) details.

## 5. Trading costs: commissions, regulatory fees, spreads, PFOF

### Takeaway
Regulatory fees on equity sales are small but changed in 2026:
- **SEC Section 31: $20.60 per million of sales from April 4, 2026** (it was $0.00 before).
- **FINRA TAF: $0.000195/share, max $9.79 per trade for 2026**, with a proposed pause for Oct–Dec 2026 (status unverified).
- **Options ORF**: a new industry methodology from July 1, 2026 charges customer-range trades only (Cboe $0.01248 per contract side, proposed).
- **OCC clearing**: $0.025/contract.
- **Micro futures**: about $0.35 exchange fee per side plus ~$0.01 NFA fee.

On PFOF, a peer-reviewed 2025 Journal of Finance paper found large execution differences across retail brokers that PFOF doesn't explain.

### Cited Findings
**SEC Section 31**
- FY2026 rate: $20.60 per million dollars for covered sales with charge dates on or after April 4, 2026. Before that it was $0.00 per million. The rate stays until 60 days after the FY2027 appropriation is enacted. The security-futures assessment is $0.0042 per round turn. — [SEC Fee Rate Advisory 2026-2](https://www.sec.gov/rules-regulations/fee-rate-advisories/2026-2); [SEC Release 34-104909](https://www.sec.gov/files/rules/other/2026/34-104909.pdf); [FINRA Information Notice 3/17/26](https://www.finra.org/rules-guidance/notices/information-notice-20260317)
- As of Dec 2026, the SEC's advisory list shows no newer Section 31 advisory than FY2026 (Feb 27, 2026). The FY2027 advisory listed (Aug 21, 2026) is for Section 6(b) filing fees. — [SEC Fee Rate Advisories](https://sec.gov/rules-regulations/fee-rate-advisories)

**FINRA TAF**
- 2026 rate for covered equity: $0.000195/share, max $9.79 per trade. 2024–25 was $0.000166 / $8.30. The schedule steps up through 2029. — [FINRA fee adjustment schedule (SR-FINRA-2024-019)](https://www.finra.org/rules-guidance/rule-filings/sr-finra-2024-019/fee-adjustment-schedule)
- SR-FINRA-2026-021 proposes pausing TAF for transactions from Oct 1 to Dec 31, 2026, because volumes ran above budget. — [FINRA rule filing SR-FINRA-2026-021](https://www.finra.org/rules-guidance/rule-filings/sr-finra-2026-021)
- SR-FINRA-2026-020 would hold fees at 2026 rates for 2027–2028. — [Alston & Bird, Oct 26 2026](https://www.alston.com/en/insights/publications/2026/10/offering-review-fee-change-delay-2029)

**Options fees**
- Cboe ORF was $0.0023 per contract side through June 30, 2026. A new methodology from July 1, 2026 proposes $0.01248 per contract side (Cboe Options) and $0.01417 (C2), applied only to on-exchange trades clearing in the customer range. — [Cboe RC26-009](https://cdn.cboe.com/resources/regulation/circulars/regulatory/RC26-009-New-Methodology-for-Assessment-and-Collection-of-the-Options-Regulatory-Fee.pdf); [SR-CBOE-2026-058](https://cdn.cboe.com/resources/regulation/rule_filings/approved/2026/SR-CBOE-2026-058.pdf); [SR-C2-2026-018](https://cdn.cboe.com/resources/regulation/rule_filings/approved/2026/SR-C2-2026-018.pdf)
- MIAX ORF was $0.0014 for Mar 1–Jun 30, 2026. — [SR-MIAX-2026-11](https://www.miaxglobal.com/sites/default/files/filing-files/SR_MIAX_2026_11_1.pdf)
- OCC clearing fee: $0.025 per contract for all transactions. An OCC filing references a December 2026 fee holiday, with rates reverting in January 2027. — [OCC Schedule of Fees](https://www.theocc.com/membership/schedule-of-fees/); [SEC 34-106912 (OCC)](https://www.sec.gov/files/rules/sro/occ/2026/34-106912.pdf)
- IBKR passes ORF through per contract on buys and sells, on top of commission. — [IBKR ORF FAQ](https://www.interactivebrokers.com/support/faq/content/options-regulatory-fee-orf-1112364993)

**Futures fees**
- MES exchange fee: $0.35 per side per contract (non-member, TradeStation pass-through table). Non-members also pay an NFA regulatory fee of $0.01 per contract. — [TradeStation exchange & clearing fees](https://tradestation.com/pricing/exchange-execution-and-clearing-fees/)
- CME charges per side per contract. The latest schedule found is dated Oct 1, 2026. — [CME fee schedule 2026-10-01](https://www.cmegroup.com/company/files/cme-fee-schedule-2026-10-01.pdf)
- IBKR charges a USD 0.011 regulatory fee recovery for non-members. — [IBKR CME fee page](https://investors.interactivebrokers.com/en/accounts/fees/CME.php) (search extract)

**PFOF and execution quality**
- Schwarz, Barber, Huang, Jorion and Odean, "The 'Actual Retail Price' of Equity Trades", *Journal of Finance* 80(5):2507–2541 (Oct 2025). They placed ~85,000 simultaneous market orders across six accounts at five brokers. Execution prices varied widely across brokers; PFOF variation doesn't explain it; and wholesalers give different prices to different brokers for the same trades. — [RePEc entry](https://ideas.repec.org/a/bla/jfinan/v80y2025i5p2507-2541.html); [SSRN abstract](https://papers.ssrn.com/abstract=4189239)
- Huang, Jorion, Lee and Schwarz ("Who Is Minding the Store?") study 150,000 actual trades in the broker-wholesaler market. — [working paper](https://damore-mckim.northeastern.edu/wp-content/uploads/2024/05/order_routing_huang_jorion_schwarz_lee.pdf)

### Inferences
- For a $10k equity sale: Section 31 ≈ $0.21; TAF ≈ $0.0195 per 100 shares, capped at $9.79. Both are negligible next to the spread for liquid ETFs. They matter only for very high-turnover strategies.
- For options, per-contract costs are commission ($0–0.65), ORF (~$0.01) and OCC ($0.025, often bundled by brokers). Spreads dominate for anything but the most liquid underlyings.
- One MES round trip costs about $0.72 in exchange and NFA fees plus the broker commission. MES ticks are $1.25, so a one-tick spread plus fees costs roughly 1–2 ticks per round trip.
- Because execution quality varies so much across brokers, a small systematic trader should measure realized price improvement or slippage per broker, not assume "commission-free = cheap".

### Gaps
- Whether SR-FINRA-2026-021 (the Q4 2026 TAF pause) and the July 2026 ORF methodology are approved and in effect: not confirmed.
- Whether a FY2027 SEC appropriation has changed the Section 31 rate: no advisory found, so assume $20.60 per million until one is published.
- Typical bid-ask spreads for liquid ETFs vs small caps vs options: no primary measurements gathered this pass.
- Ernst & Spatt PFOF options paper: not retrieved.
- The current CME non-member fee lines for each micro contract were not read from CME's own PDF (the text extraction was garbled).

## 6. Crypto for US persons

### Takeaway
US persons can trade crypto legally at:
- **Spot**: Coinbase, Kraken, Gemini, Alpaca.
- **CME crypto futures**: through FCMs (including Kraken Derivatives US).
- **CFTC-regulated perpetual-style futures**: Coinbase Financial Markets nano BTC/ETH since July 2025; Bitnomial since April 2025; Kraken via Bitnomial in 2026.

Low-volume spot taker fees are high: Coinbase Advanced entry tier reportedly 0.50% maker / 0.90% taker, Kraken Pro 0.40% / 0.80%. Alpaca is 15/25 bps. Offshore perps remain off-limits.

### Cited Findings
**Perpetual-style futures**
- Coinbase Financial Markets launched nano Bitcoin (0.01 BTC) and nano Ether (0.10 ETH) perpetual-style futures for US customers on July 21, 2025. Details: 5-year expiry, 24/7 trading, funding-rate mechanism, up to 10x leverage, fees from 0.02%. — [The Block](https://www.theblock.co/news/business/2025-07-22-coinbase-launches-perpetual-futures-363796); [CryptoSlate](https://cryptoslate.com/coinbase-starts-cftc-regulated-perpetuals-for-us-traders-offering-10x-leverage-and-0-02-fees/)
- Bitnomial listed the first US-regulated perpetual futures in April 2025. — [FOW](https://www.fow.com/insights/coinbase-hails-arrival-of-perpetual-style-futures-in-us)

**Kraken**
- Kraken Derivatives US launched in July 2025 with CME-listed crypto futures in Kraken Pro, via the NinjaTrader acquisition. Kraken Derivatives US is a CFTC-registered FCM and NFA member. Initial rollout covered VT, WV, ND, MS and DC. — [BusinessWire, Jul 15 2025](https://www.businesswire.com/news/home/20250715200422/en/Kraken-Launches-US-Regulated-Derivatives-Offering-Creating-Unified-Access-to-Futures-and-Crypto-Spot-Markets); [Kraken blog](https://blog.kraken.com/product/kraken-derivatives/us-regulated-derivatives)
- Kraken later added CFTC-regulated perpetuals for US clients, listed on Bitnomial (owned by Kraken's parent Payward): BTC, ETH, SOL, XRP. — [Kraken blog: first CFTC-regulated perps](https://blog.kraken.com/product/kraken-derivatives-us/first-cftc-regulated-perpetual-futures-for-us-traders); [Kraken: US futures eligibility](https://www.kraken.com/learn/futures-trading-us-futures-compliance)

**Spot fees**
- Coinbase Advanced (US), sources conflict:
  - Third-party guides describe a schedule effective Sept 16, 2026: entry 0.50% maker / 0.90% taker, Advanced 1 (from $10k 30-day volume) 0.35% / 0.75%. — [cryptoresearch.news](https://cryptoresearch.news/guides/coinbase-advanced-fees)
  - Older guides cite 0.60% / 1.20%. — [Datawallet](https://www.datawallet.com/crypto/coinbase-fees)
- Kraken Pro entry tier: 0.40% maker / 0.80% taker after a July fee rebuild. — [CoinLaw fee comparison](https://coinlaw.io/crypto-exchange-fees/) (secondary)
- Alpaca crypto: 15/25 bps (Tier 1). — [Alpaca docs](https://docs.alpaca.markets/docs/crypto-fees)

**Tax reporting (Form 1099-DA)**
- Brokers report gross proceeds on Form 1099-DA for digital-asset sales from 2025. Basis reporting covers assets acquired in the account on or after Jan 1, 2026. Earlier or transferred-in assets are "noncovered". — [TSCPA Tax article](https://tscpatax.com/articles/crypto-wash-sale-2026); [Mercer Street](https://mercerst.com/blog/crypto-tax-lot-selection-before-december-31-2026) (secondary)

### Inferences
- At $5–25k a month of volume, spot crypto taker fees of 0.75–0.90% per side at Coinbase/Kraken (third-party figures) would sink most short-horizon strategies. Alpaca's 25 bps taker, maker-only execution, or the regulated perps (0.02%+) are the only cost-viable routes for active trading.
- The CME Micro Bitcoin (0.1 BTC) and Micro Ether contracts and the nano perps let a small account trade crypto under Section 1256 (CME futures) or futures treatment. Whether the Coinbase/Bitnomial perps qualify as Section 1256 "regulated futures contracts" was not verified.

### Gaps
- Official current fee pages for Coinbase Advanced, Kraken Pro and Gemini were not read; third-party sources conflict.
- New York BitLicense: which venues and products are available to NY residents was not found. Other state restrictions were not researched.
- Kraken Derivatives US's current state coverage, after the initial 5-jurisdiction rollout, was not found.
- No primary source was fetched on offshore perps (Binance.com, Bybit, etc.) barring US persons. It's standard in their terms but not cited here.
- Gemini's derivatives offering for US persons was not researched.

## 7. Retail forex (CFTC/NFA) vs CME FX micros

### Takeaway
US retail spot FX is available only through CFTC-registered RFEDs/FDMs:
- **Leverage**: minimum security deposits of 2% on major pairs (50:1) and 5% on others (20:1), set by CFTC rule and NFA.
- **FIFO and no hedging**: NFA Rule 2-43(b).

CME FX micros trade on an exchange with central clearing and Section 1256 treatment (see section 8). That is the usual argument for them, but I didn't fetch their contract specs or margins this pass.

### Cited Findings
- The CFTC's 2010 final rule replaced a fixed leverage cap with a security-deposit mechanism: 2% of notional for major pairs and 5% for others. NFA sets specific levels within those parameters and can raise them. — [CFTC retail forex final rule Q&A](https://cftc.gov/CFTC/PressRoom/PressReleases/forexfinalrule_qa); [CFTC final rule fact sheet](https://cftc.gov/CFTC/PressRoom/PressReleases/forexfinalrulefactsheet); [17 CFR 5.9 (eCFR)](https://www.ecfr.gov/current/title-17/chapter-I/part-5/section-5.9); [Federal Register 2010-21729](https://www.federalregister.gov/documents/2010/09/10/2010-21729/regulation-of-off-exchange-retail-foreign-exchange-transactions-and-intermediaries)
- NFA has raised deposits for particular currencies: GBP pairs to 5%, and MXN pairs at 6%. Sources differ on which currencies count as "major" (one regulatory text lists 5; NFA refers to 10). — [National Law Review](https://natlawreview.com/article/nfa-increased-required-minimum-security-deposit-forex-transactions); [FX News Group](https://fxnewsgroup.com/forex-news/regulatory/nfa-changes-required-minimum-security-deposits-for-fx-transactions/)
- NFA Rule 2-43(b) requires FDMs/RFEDs to close positions first-in-first-out, which in effect bans same-account hedging. — [OANDA on NFA FIFO rule](https://www.oanda.com/us-en/skills-and-insights/education/trading-asset-classes/forex/nfa-fifo-rule-challenges-expert-advisors/); [NFA rulebook](https://www.nfa.futures.org/rulebooksql/rules.aspx?Section=4)

### Inferences
- Retail FX brokers are counterparties to their clients (dealer model). CME micro FX futures are centrally cleared, with transparent exchange fees and 60/40 tax treatment.
- Spot retail FX gains fall under Section 988 (ordinary) by default, unless an opt-out election is made. This is from prior knowledge and not verified here (see Gaps).

### Gaps
- The NFA's current list of major currencies and current deposit percentages was not read from NFA directly.
- CME Micro FX contract specs (e.g. Micro EUR/USD = €12,500) and margins: not verified this pass.
- Section 988 vs 1256 for spot FX, and the 988(a)(1)(B) opt-out mechanics: not verified this pass.

## 8. Taxes

### Takeaway
- **Short-term trading** gains are ordinary income, and wash sales apply to securities.
- **Section 1256** contracts (regulated futures, broad-based cash-settled index options like SPX/XSP/NDX/RUT/VIX) get 60/40 long/short-term treatment and year-end mark-to-market. SPY/QQQ options are generally *not* 1256.
- **Section 475(f)** mark-to-market requires trader tax status. The election is due by the original due date of the prior year's return, and late elections aren't allowed. It removes wash-sale and capital-loss limits but makes gains ordinary.
- **Crypto** is still outside the wash-sale rule as of Dec 2026. H.R. 10357 (Digital Asset Tax Certainty Act), which would extend wash-sale rules to digital assets, passed Ways and Means 38–5 on Sept 16, 2026 but hasn't been enacted.
- **Form 1099-DA**: gross proceeds from 2025, basis from 2026.

### Cited Findings
**Trader tax status and 475(f)**
- Trader status requires all three: seeking profit from daily price movements (not dividends, interest or appreciation); substantial activity; continuity and regularity. Relevant factors are holding periods, frequency and dollar amount of trades, whether it's a livelihood, and time devoted. — [IRS Topic 429](https://www.irs.gov/taxtopics/tc429)
- The 475(f) election is due by the due date (not including extensions) of the prior year's return, by attaching a statement. New taxpayers place a statement in their records within 2 months and 15 days of the first day of the election year. "Late section 475(f) elections aren't allowed." — [IRS Topic 429](https://www.irs.gov/taxtopics/tc429)
- Without the election, capital-loss limits and wash-sale rules apply. With it, "the limitations on capital losses, the wash sale rules, and certain other rules do not apply". Gains and losses are ordinary, reported on Form 4797 Part II. — [IRS Topic 429](https://www.irs.gov/taxtopics/tc429)

**Section 1256**
- Contracts open at year end or closed during the year are 60% long-term / 40% short-term, whatever the holding period. They're reported on Form 6781 (which also covers §1092 straddles). — [IRS Form 6781](https://irs.gov/pub/irs-prior/f6781--2024.pdf); [IRS About Form 6781](https://www.irs.gov/ru/forms-pubs/about-form-6781)
- Section 1256 contracts include regulated futures, foreign currency contracts, non-equity options (including broad-based stock index options), and dealer equity options. — [26 USC 1256 (govinfo)](https://www.govinfo.gov/link/uscode/26/1256)
- tastytrade lists DJX, NDX, NQX, OEX, RUI, RUT, SPX, VIX, XEO and XSP as broad-based cash-settled index options reported as 1256. — [tastytrade support](https://tastyworks.freshdesk.com/support/solutions/articles/43000561348-how-to-report-section-1256-contracts-futures-and-cash-settled-index-options-)
- ETF options (SPY, QQQ, IWM) are generally treated as equity options, not 1256. The IRS hasn't explicitly ruled. — [Nasdaq/SmartAsset explainer](https://www.nasdaq.com/articles/section-1256-contracts-what-they-are-and-how-report); contrasting view: [Wikipedia: 1256 Contract](https://en.wikipedia.com/wiki/1256_Contract)

**Crypto wash sales and 1099-DA**
- H.R. 10357, the Digital Asset Tax Certainty Act, passed Ways and Means 38–5 on Sept 16, 2026. It would apply wash-sale rules (and constructive-sale rules) to digital assets other than certain qualified stablecoins. It now goes to the full House, with no floor timing announced. — [EY Tax News 2026-1972](https://taxnews.ey.com/news/2026-1972-ways-and-means-approves-digital-assets-tax-bill); [PwC Tax Insight](https://www.pwc.com/us/en/services/tax/library/ways-and-means-committee-advances-digital-asset-tax-legislation.html); [KPMG](https://kpmg.com/us/en/taxnewsflash/news/2026/09/house-ways-means-digital-asset-efin-bills-jct.html); [bill text](https://www.govinfo.gov/content/pkg/BILLS-119hr10357ih/html/BILLS-119hr10357ih.htm)
- One secondary source says the bill would reach sales after mid-September 2026 if enacted. — [CollectiveShift](https://collectiveshift.io/us/crypto-wash-sale-rule/) (secondary; I didn't confirm the effective-date clause in the bill text)
- Form 1099-DA reports gross proceeds from 2025 transactions, and basis for covered assets acquired from Jan 1, 2026. — [TSCPA Tax](https://tscpatax.com/articles/crypto-wash-sale-2026) (secondary)

### Inferences
- For a small systematic trader, index futures (MES) and SPX/XSP options carry a structural after-tax advantage over SPY/ETF trading: 60/40 cuts the blended federal rate on short-term gains. Mark-to-market also removes wash-sale bookkeeping for those instruments.
- Trader tax status is a facts-and-circumstances test. A fully automated, part-time operation may struggle to show "substantial" activity and time devoted. Treat 475(f) as optional, and decide it by the prior-year deadline.
- If H.R. 10357 is enacted with a retroactive effective date, crypto loss harvesting done in late 2026 could be affected. Treat that as an open risk.

### Gaps
- The IRS Pub 550 text on 1256 / SPY classification wasn't read.
- I didn't verify Section 1256 status of CFTC-regulated perpetual-style crypto futures (Coinbase/Bitnomial).
- I didn't fetch an IRS primary source for the 1099-DA timeline; secondary only.
- 2026 federal short-term rate brackets were not retrieved.

## 9. Operational constraints: hours, auctions, order types, minimum sizes

### Takeaway
- **NYSE**: MOC/LOC entry closes at 3:50 pm ET. Cancels are allowed only for legitimate errors from 3:50 pm, and none after 3:58 pm.
- **Nasdaq**: MOC entry closes before 3:55 pm. LOC timing rules have changed over time.
- **Fractional shares** (at least at Alpaca) are day-only and long-only.
- **Options**: the standard ×100 multiplier makes one contract on a $500 underlying a $50k notional exposure. Mini/XSP-type products and defined-risk spreads are the only granular choices for $5–25k.

### Cited Findings
- NYSE: MOC and LOC orders can be entered until 3:50 pm. After that, only on the contra side of a regulatory imbalance until 4:00 pm, and cancellable only for legitimate errors. From 3:58 pm, no cancels of MOC/LOC/CO orders. — [NYSE Opening and Closing Auctions Fact Sheet](https://WWW.NYSE.COM/publicdocs/nyse/markets/nyse/NYSE_Opening_and_Closing_Auctions_Fact_Sheet.pdf); [NYSE Auctions](https://www.nyse.com/trade/auctions)
- Nasdaq: MOC must be received before 3:55 pm. — [Nasdaq open/close quick guide](https://www.nasdaqtrader.com/content/technicalsupport/specifications/TradingProducts/openclosequickguide.pdf)
- Nasdaq FAQ shows LOC accepted until 3:55 pm. A 2022 filing describes late LOC entry between 3:55 and just before 3:58 pm, which I couldn't confirm is in effect. — [Nasdaq Closing Cross FAQ](https://www.nasdaqtrader.com/content/productsservices/Trading/ClosingCrossfaq.pdf); [Federal Register 2022-01-05](https://www.federalregister.gov/documents/2022/01/05/2021-28519/self-regulatory-organizations-the-nasdaq-stock-market-llc-notice-of-filing-of-proposed-rule-change)
- Alpaca fractional orders: no short sales, day orders only, limit-only in extended hours. — [Alpaca Fractional Trading](https://docs.alpaca.markets/docs/fractional-trading)
- XSP (Mini-SPX, cash-settled) is among the index options treated as 1256. — [tastytrade support](https://tastyworks.freshdesk.com/support/solutions/articles/43000561348-how-to-report-section-1256-contracts-futures-and-cash-settled-index-options-)
- Schwab API throttles: 120/min for non-order calls; orders configurable up to 120/min (old forum post). — [Schwab/TDA API forum](https://apiforums.tdameritrade.com/node/116)

### Inferences
- MOC strategies should submit by about 3:45 pm ET to clear both NYSE and Nasdaq cutoffs with network margin, and can't rely on cancelling after 3:50 (NYSE).
- With the ×100 multiplier, a $10k account can hold ~1–4 short-dated SPY/SPX-equivalent defined-risk spreads at prudent sizing. Diversified options books aren't feasible at this size.

### Gaps
- I didn't fetch primary sources for regular, pre- and post-market session times (NYSE 9:30–16:00 ET core; extended-hours windows vary by broker) or for 24-hour equity venues.
- Whether MOC/LOC can be sent with fractional quantities at IBKR or Alpaca was not confirmed.
- IBKR TWS API message limits (prior knowledge: ~50 messages/second) and Alpaca API rate limits (prior knowledge: 200 requests/min) were not verified this pass.
- I didn't verify options contract specs for mini products other than XSP, e.g. whether Cboe still lists mini options on single stocks (prior knowledge: delisted).
