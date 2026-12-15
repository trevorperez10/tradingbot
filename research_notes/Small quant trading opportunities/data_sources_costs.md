# Market-data sources and costs for a small US quant operation (as of Dec 7 2026)

Scope: historical and live data for US equities/ETFs, listed options, futures, crypto, corporate events and macro. Evaluation
only: no accounts were created and nothing was bought. Prices come from public pages read on Dec 7 2026 unless marked
"secondhand" (third-party review or aggregator) or "unverified". Several official pricing pages render client-side and
returned no prices to the fetch tool (Databento /pricing, parts of Massive /pricing, FMP /pricing, IBKR market-data pricing).
Those are flagged where they matter.

## 1. US equities / ETFs: daily history (survivorship-free), intraday bars, ticks

### Takeaway
Survivorship-free daily US equity history with delistings is inexpensive: Norgate Platinum ($630/yr, back to 1990) or Diamond
($787.50/yr, back to 1950) include delisted securities and historical index constituents, and Sharadar via Nasdaq Data Link is
reportedly $39/mo or $399/yr (secondhand). Intraday bars are cheap to free: Alpaca's free plan serves historical bars since 2016
(SIP restricted to data older than 15 minutes), EODHD sells 1-minute US bars back to 2004 for $29.99/mo, and Massive (formerly
Polygon.io) Stocks Advanced is $199/mo with 20+ years of history.

### Cited Findings
**Massive (formerly Polygon.io)**
- Polygon.io rebranded as Massive.com effective Oct 30 2025. api.massive.com runs alongside api.polygon.io, which keeps working
  "for an extended period", and polygon.io redirects to massive.com — [Massive blog](https://massive.com/blog/polygon-is-now-massive); [FISD](https://fisd.net/polygon-io-is-now-massive). (A GitHub listing says "early 2026"; the company's own post says Oct 2025.)
- The public pricing page (Dec 2026) shows **Stocks Advanced $199/mo, "real-time stock data, 20+ years of history, websockets",
  individual use only**; Financials & Ratios $29/mo; **NYSE Order Imbalances $49/mo** (open, close and intraday auctions);
  partner datasets (Benzinga, TMX corporate-event calendar, ETF Global) $99 each; annual billing saves 20%; business pricing on a
  separate page — [Massive pricing](https://massive.com/pricing). The Basic / Starter / Developer tiers did not render.
- Secondhand (Sep 2026): Free 5 calls/min with EOD and 15-min-delayed data; Stocks Starter $29/mo; Developer $79/mo; Advanced
  $199/mo; billing per asset class (stocks, options, forex/crypto separately) — [apicostcalc.com](https://apicostcalc.com/blog/polygon-massive-rebrand-api-pricing.html). Another aggregator gives different tier prices (Options Developer $99, Options Advanced $249; free tier EOD with 2 years of history) — [apis.io](https://apis.io/plans/polygon/polygon-plans-pricing/). These conflict, so treat the lower tiers as unverified.

**Databento**
- New users get **$125 of free credit for historical data** (shared across a team, expires after 6 months). Historical data is
  billed per byte; live data per message, plus venue license fees passed through without markup — [Databento FAQ blog](https://databento.com/blog/why-payment-information-required).
- Subscription repricing effective **June 22 2026**: "Databento US Equities $4,000"/mo (the tier is not named on the page),
  CME $199 / $1,750 / $4,500, ICE datasets $2,500 — [Databento](https://databento.com/blog/updates-to-subscription-pricing). The /pricing page itself rendered empty, so which US-equities tiers exist below $4,000 could not be confirmed.
- Usage-based *live* data was discontinued (CME Apr 16 2025, OPRA Jun 3 2025); usage-based *historical* data stays — [CME plans](https://databento.com/blog/introducing-new-cme-pricing-plans); [OPRA plans](https://databento.com/blog/introducing-new-opra-pricing-plans).
- Databento offers raw PCAP files as a product — [Databento PCAPs](https://databento.com/pcaps). (Pricing not read.)

**Alpaca**
- Basic (free): IEX-only real-time feed, 30 WebSocket symbols, **historical equities "since 2016, latest 15 minutes only"
  restricted**, 200 historical calls/min. Algo Trader Plus **$99/mo**: all US exchanges (SIP), unlimited WebSocket symbols, no
  historical restriction, 10,000 calls/min. Options: indicative feed on Basic vs OPRA on Plus — [Alpaca docs](https://docs.alpaca.markets/docs/about-market-data-api).
- Historical crypto data needs no authentication — [Alpaca docs](https://docs.alpaca.markets/docs/about-market-data-api).

**IEX**
- IEX Cloud was retired: announced May 31 2024, shut down **Aug 31 2024**; the exchange continues. A former IEX Cloud head bought
  the assets days before shutdown (outcome not verified) — [Alpha Vantage analysis](https://www.alphavantage.co/iexcloud_shutdown_analysis_and_migration/); [WatersTechnology](https://www.waterstechnology.com/node/7951983).
- IEX's historical-data (HIST pcap) page returned 404 at both iexexchange.io and iex.io — could not verify current availability.

**Tiingo**
- Free Starter: 50 req/hour, 1,000/day, 500 unique symbols/month, 1 GB/month. Power **$30/mo or $300/yr**: 10,000/hour,
  100,000/day, 40 GB/month. **30+ years of EOD history** on both. Business (internal commercial use) $50/mo or $499/yr.
  Individual plans are personal use only; redistribution priced separately — [Tiingo pricing](https://www.tiingo.com/about/pricing).
  IEX intraday history length not stated.

**EODHD**
- Free 20 calls/day (1 year EOD). Historian **$19.99/mo** (EOD all-world, 30+ yrs, 100k calls/day, 1,000/min); Active Trader
  **$29.99/mo** (adds intraday); Fundamentals $59.99; All-in-one $99.99. US EOD back to the earliest date (Ford from June 1972);
  **US 1-minute intraday from 2004**, other intervals from Oct 2020; fundamentals from 1985 (US). Options are a $29.99/mo
  marketplace add-on (~6,000 US stocks). Prices shown are personal plans; commercial plans separate. The page does not mention
  delisted tickers — [EODHD pricing](https://eodhd.com/pricing).

**Norgate Data**
- US Stocks: Silver $148.50 / 6 mo, $270 / yr (last 10 years); Gold $198 / $360 (20 years); **Platinum $346.50 / $630 (back to
  1990, delisted securities, historical index constituents)**; **Diamond $433.13 / $787.50 (back to 1950, delisted back to
  1950)**. Delisted securities and constituents only at Platinum/Diamond — [Norgate packages](https://norgatedata.com/stockmarketpackages.php).
- Norgate's content tables reported 25,222 delisted securities from 1950 to Sep 2022 (dated figure) — [Norgate data content tables](https://norgatedata.com/data-content-tables.php) (via search summary).

**Sharadar (Nasdaq Data Link)**
- The SFA product page rendered empty. Secondhand: Sharadar Equity Prices for personal users **$39/mo (10 years), $299/yr (10
  years), $399/yr (full history)**, all tickers — [FitGap](https://us.fitgap.com/products/022549/nasdaq-data-link). QuantRocket describes the Sharadar feed as EOD
  US stock and fund prices since 1998, active and delisted tickers — [QuantRocket](https://quantrocket.com/pricing/data/sharadar). Exact prices appear only after login ("View Pricing") — [Nasdaq help](https://help.data.nasdaq.com/article/568-how-much-does-nasdaq-data-link-data-cost-how-do-i-find-pricing).

**Alpha Vantage**
- Free 25 requests/day. Premium $49.99/mo (75 req/min) up to $249.99/mo (1,200/min); annual = 10x monthly. Real-time and
  15-min-delayed US data and real-time US options are personal-use entitlements requested through its terminal — [Alpha Vantage premium](https://www.alphavantage.co/premium/).

**Yahoo Finance (unofficial)**
- yfinance's README says Yahoo's API is "intended for personal use only" and points to Yahoo's terms for data rights; the
  package is not affiliated with Yahoo — [yfinance README](https://raw.githubusercontent.com/ranaroussi/yfinance/main/README.md). Yahoo's own terms reportedly prohibit scrapers / automated
  extraction (quoted by a secondary source; not confirmed against the live terms) — [Apify blog](https://blog.apify.com/scrape-yahoo-finance-python/).

**CRSP / Compustat via WRDS**
- Access runs through institutional WRDS subscriptions; e.g. Vienna restricts WRDS to employees and degree-seeking students,
  excluding alumni and outside co-authors — [Univ. Vienna](https://vdc.univie.ac.at/data-access/wrds). CRSP subscriptions: subscriptions@crsp.org — [BusinessWire 2025](https://www.businesswire.com/news/home/20250109655180/en).
- Data-quality literature: a study comparing Yahoo/MSN closes to CRSP (30 Dow + 30 random firms) found Yahoo an "acceptable
  transitory substitute", especially for large firms — [ProQuest abstract](https://www.proquest.com/docview/227577510). Even CRSP needs care: it does not fill missing
  delisting returns (e.g. −30%), and returns differed between CRSP tape versions — [Cambridge (JFQA)](https://www.cambridge.org/core/product/FBA15C0054A0B4A27D983E307A64149F/core-reader). Review of CRSP-type data-quality issues: Liu (2020) — [core.ac.uk](https://core.ac.uk/download/386127028.pdf).

**Auction / imbalance data**
- Massive sells NYSE Order Imbalances (real-time, open/close/intraday auctions) at $49/mo, individual use — [Massive pricing](https://massive.com/pricing).

### Inferences
- Alpaca's "since 2016, latest 15 minutes only" for Basic reads as: free historical access except the most recent 15 minutes
  (the usual Alpaca convention). That would make free SIP-quality historical minute bars since 2016 available, which is the
  cheapest credible intraday-bar path. Confirm in the Alpaca docs before relying on it.
- Norgate is the cheapest *verified* survivorship-free path with delistings and point-in-time index membership. Sharadar is
  likely cheaper but its price is secondhand.
- Free sources (Yahoo, Stooq, Alpha Vantage free, Tiingo free) carry survivorship bias by construction (current tickers only)
  and personal-use terms; fine for prototyping, not for a backtest of record.

### Gaps
- Massive Basic/Starter/Developer stock and options tier details (history years, trades/quotes, flat files, rate limits): page did not render; secondhand figures conflict.
- Databento US equities tiers below $4,000/mo and what history the Standard plans include: /pricing rendered empty.
- FMP pricing page returned 403; not verified.
- Stooq: not researched (no source read).
- IEX HIST pcap: page 404; cannot confirm it is still free.
- Nasdaq NOII / Cboe auction feeds pricing: not researched.
- Norgate platform requirements (believed Windows-only) not verified.
- Point-in-time fundamentals handling (as-reported vs restated) for Sharadar/EODHD/FMP not verified from primary sources.

## 2. Fundamentals and corporate events (EDGAR, insiders, earnings, M&A)

### Takeaway
SEC EDGAR is a free, authoritative, point-in-time-capable source (filing dates are in the submissions data) for filings, XBRL
facts and Form 3/4/5 insider transactions, under a 10 requests/second limit with a declared User-Agent. Timestamped earnings
calendars and merger databases are the expensive/proprietary part and were not verified.

### Cited Findings
- data.sec.gov APIs: submissions (filing history, names, tickers), companyconcept, companyfacts, frames; **no authentication or
  API key**; JSON updated in real time (submissions < 1s, XBRL < 1 min); bulk `companyfacts.zip` and `submissions.zip` rebuilt
  nightly ~3:00 a.m. ET; XBRL APIs aggregate only standard taxonomies (us-gaap, ifrs-full, dei, srt) — [SEC EDGAR APIs](https://www.sec.gov/search-filings/edgar-application-programming-interfaces).
- Fair access: **max 10 requests/second per user regardless of machines**; SEC may block IPs that exceed it — [SEC developer resources](https://www.sec.gov/about/developer-resources).
  User-Agent must be declared in the form "Sample Company Name AdminContact@<sample company domain>.com"; EDGAR indexes cover 1994Q3 onward — [SEC accessing EDGAR data](https://www.sec.gov/os/accessing-edgar-data).
- **Insider Transactions Data Sets**: flattened, as-filed XML portion of Forms 3/4/5, quarterly ZIPs, from 2006 Q3 — [SEC](https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets); [data.gov](https://catalog.data.gov/dataset/insider-transactions-data-sets).
- Massive resells a TMX corporate-event calendar dataset at $99/mo — [Massive pricing](https://massive.com/pricing).
- EODHD fundamentals: US major companies from 1985, $59.99/mo plan — [EODHD pricing](https://eodhd.com/pricing).

### Inferences
- Using filing acceptance timestamps from EDGAR gives point-in-time fundamentals for free, at the cost of building the
  pipeline yourself; vendor fundamentals may be restated and need their own PIT check.

### Gaps
- EDGAR full-text search (efts) start year (commonly cited as 2001) not confirmed from an SEC page.
- Earnings-calendar vendors with confirmed timestamps (Nasdaq, Zacks, Wall Street Horizon) — prices not found/read.
- Free merger/deal databases as SDC alternatives — not researched.

## 3. Listed options (EOD chains, quotes, greeks/IV)

### Takeaway
EOD option chains with bid/ask over 5–15 years are inexpensive paid data: ThetaData ($80/mo Standard, history from 2016; $160 Pro
from 2012), ORATS ($199/mo, near-EOD with greeks since 2007), or Databento OPRA usage-based / $199 Standard. Cboe DataShop's EOD
Summary covers 2012+ with 15:45 bid/ask and OI but its price is not published. OptionMetrics IvyDB (1996+) is academic/WRDS only.

### Cited Findings
- **ThetaData**: options tiers Value $40, Standard $80, Pro $160 per month; options tiers include US index & stock symbols;
  individual plans "personal use only, no redistribution or business use"; 3-month (−5%) and annual (−20%) billing — [ThetaData pricing](https://thetadata.net/pricing).
  History first-access dates: Pro 2012-06-01 (tick level), Standard 2016-01-01, Value 2020 or 2021 (docs versions disagree) — via [ThetaData docs](https://docs.thetadata.us/Articles/Getting-Started/Subscriptions.html) (redirected; read via search summary).
- **ORATS**: near-EOD history back to **2007**, ~6,000 symbols, in every plan; data taken 14 minutes before the close.
  Delayed Data API **$199/mo** (20k requests), Live $299, Live Intraday $599 (1-minute history from Aug 2020), All-In $899;
  tick T&S from Sep 9 2022 is a $299 add-on. Fields: bid/ask and sizes, greeks, bid/mid/ask IV, smoothed vol. Institutions
  and professionals need a custom quote; no free trial — [ORATS data API](https://orats.com/data-api).
- **Cboe DataShop Option EOD Summary**: OPRA options on US stocks/ETFs/indices; 15:45 ET NBBO with sizes and underlying
  bid/ask; EOD bid/ask, OHLC, volume, VWAP, **open interest**; optional Calcs add-on (IV and greeks at 15:45); **history from Jan 2012**;
  price not shown on the page; index underlying values need a Cboe Global Indices license (from $1k/mo) — [Cboe DataShop](https://datashop.cboe.com/option-eod-summary).
  Academic discount 50% with $500 minimum — [Cboe academic discount](https://datashop.cboe.com/academic-discount).
- **Databento OPRA**: Standard **$199/mo** (launched Jun 3 2025); ten more years of OPRA history added for trades, CBBO-1m,
  OHLCV, statistics and definitions — [Databento](https://databento.com/blog/introducing-new-opra-pricing-plans). Secondhand: Standard includes 1 year of L1 history
  ([DeskTested](https://desktested.com/posts/options-data-api-comparison/)); OHLCV history in Standard quoted as 7 years or 13+ years by different reviews — conflicting.
- **IBKR**: historical data is unavailable for **expired options**, EOD data for options/FOPs, expired futures > 2 years after
  expiry, bars ≤ 30s older than 6 months, tick history older than 3 years, and delisted securities — [IBKR TWS API docs](https://www.interactivebrokers.com/docs/tws-api/doc/market-data-historical/historical-data-limitations/unavailable-historical-data); [IBKR Campus](https://www.interactivebrokers.com/campus/ibkr-quant-news/historical-options-futures-data-using-tws-api/).
- **OptionMetrics IvyDB US**: from Jan 1996 — [Princeton library](https://libguides.princeton.edu/econ-finance/options); accessed through institutional WRDS licenses — [UNC Charlotte](https://belkcollegeofbusiness.charlotte.edu/databases/wrds/optionmetrics-ivydb).
- **Alpaca** options: indicative feed free; OPRA on $99/mo plan; free historical restricted to "latest 15 minutes" — [Alpaca docs](https://docs.alpaca.markets/docs/about-market-data-api).
- **EODHD** options add-on $29.99/mo (~6,000 US stocks); history depth not stated — [EODHD pricing](https://eodhd.com/pricing).
- Crypto options history (Deribit, OKX, Binance, Bybit options chains) is in Tardis's Options plan — see section 5.

### Inferences
- IBKR cannot be the historical options source (no expired contracts). ThetaData Standard is the cheapest verified path to
  ~10 years of EOD chains with quotes; ORATS is pricier but goes to 2007 with clean greeks and a 14-minutes-before-close snapshot
  (not a true close).

### Gaps
- ThetaData: exact fields at the Standard tier (whether EOD quote snapshots, greeks and OI are included) not read from the primary docs.
- Cboe DataShop standard price not published.
- Massive options tiers not verified (secondhand conflicting).

## 4. Futures (continuous contracts, roll info, settlements)

### Takeaway
Continuous futures with documented roll rules are inexpensive: Norgate Futures is $270/yr for ~100 markets back to ~1980, with
back-adjusted and unadjusted continuous contracts, individual contracts and settlement closes. Tick/depth history comes from
Databento CME ($199/mo Standard, history since June 2010) or CME DataMine (price on request).

### Cited Findings
- **Norgate Futures**: $148.50 / 6 mo, **$270 / yr**; ~100 markets on 11 exchanges; history generally back to ~1980; individual
  contracts included; spot-month continuous unadjusted and arithmetically back-adjusted; rolls the business day before the last
  trading day (cash-settled) or before First Notice Day (deliverable); Close = official settlement — [Norgate futures](https://norgatedata.com/futurespackage.php).
- **Databento CME Globex MDP 3.0**: history extended back to **June 2010** (pre-2017 predates CME's current feed) — [Databento](https://databento.com/blog/CME-history-extended-to-2010).
  CME subscriptions $199 / $1,750 / $4,500 from June 22 2026; existing Standard plans grandfathered at $179 for 12 months — [Databento](https://databento.com/blog/updates-to-subscription-pricing). Event-contract history included with any CME subscription — [Databento](https://databento.com/blog/historical-cme-event-contract-data).
- **CME DataMine**: self-service; "pricing varies based upon data type and duration"; EOD CSV historically from 1982, market
  depth (RLC/FIX) from 2005 (older page, may be outdated); contact dataminesales@cmegroup.com — [CME DataMine FAQ](https://cmegroup.com/market-data/datamine-faq.html); [CME DataMine overview](https://www.cmegroup.com/content/dam/cmegroup/education/files/cme-datamine-overview.pdf).
- **Nasdaq Data Link CHRIS** (free Quandl continuous futures, ~600 contracts): historical description found, but no source
  confirmed its current status — [NexusFi](https://nexusfi.com/d/data-providers/nasdaq-data-link/); [Princeton](https://libguides.princeton.edu/datastream/futures).
- IBKR: expired futures unavailable more than 2 years after expiry — [IBKR](https://www.interactivebrokers.com/docs/tws-api/doc/market-data-historical/historical-data-limitations/unavailable-historical-data).
- **CFTC Commitments of Traders**: free yearly zip files (text/Excel): Legacy futures-only from 1986, futures+options from Mar 1995,
  Disaggregated from Sep 2009 (also a 2006-2016 file), TFF from 2009/2010, Commodity Index Trader supplement from 2006 — [CFTC](https://www.cftc.gov/MarketReports/CommitmentsofTraders/HistoricalCompressed/index.htm).

### Inferences
- With Databento raw contracts you build your own roll; Norgate supplies the roll calendar and adjusted series. Neither is
  needed for COT-style signals, which are free.

### Gaps
- CHRIS discontinuation: not confirmed either way.
- Barchart, CSI Data (Unfair Advantage), Pinnacle CLC and Stevens continuous futures pricing: searches returned nothing usable.
- Whether Databento's $199 CME plan includes historical OHLCV/MBP history and how many years: not confirmed.

## 5. Crypto (trades, OHLCV, order-book history)

### Takeaway
Trades and candles are free from exchanges (Binance public archive, Kraken OHLCVT dumps, Coinbase candles at 300 per request).
Full order-book history is the expensive part: Tardis.dev starts at $350/mo (academic) and $700/mo (solo) per data plan;
CoinAPI is pay-as-you-go with $25 of credit.

### Cited Findings
- **Binance public data** (data.binance.vision): spot, USD-M and COIN-M futures aggTrades, klines (1s to 1mo) and trades as
  daily and monthly zips with SHA-256 checksums; daily files next day, monthly on the first Monday; spot timestamps in
  microseconds from Jan 1 2025; repo MIT, dataset use under separate terms — [binance-public-data](https://github.com/binance/binance-public-data). The README does not list book-depth/bookTicker or options archives.
- **Kraken**: full OHLCVT history (1, 5, 15, 60, 240, 720, 1440-minute) for every pair since its first trade, in ~2 GB parts,
  then quarterly update zips; gaps mean no trades — [Kraken support](https://support.kraken.com/hc/en-us/articles/360047124832-Downloadable-historical-OHLCVT-Open-High-Low-Close-Volume-Trades-data). Coverage end date differs by language version (Sep 30 vs Jun 30 2026).
- **Coinbase Exchange** candles: max **300 candles per request**, granularity 60/300/900/3600/21600/86400 s only, no candles for
  intervals with no trades — [Coinbase docs](https://docs.cdp.coinbase.com/exchange/reference/exchangerestapi_getproductcandles).
- **Tardis.dev**: Academic / Solo / Professional / Business per month — Perpetuals $350/$700/$1,000/$3,000; Options
  (Deribit, OKX, Binance, Bybit) $350/$700/$1,000/$3,000; Spot $450/$900/$1,350/$3,500; Derivatives same as Spot; All Exchanges
  $650/$1,200/$2,200/$6,000. Data: incremental L2, snapshots, trades, options chains, quotes, funding/OI/mark, liquidations.
  Academic/Solo/Pro get 4 years of history (yearly billing) or 5 (invoice); Business all history. Sample CSVs downloadable — [Tardis pricing](https://tardis.dev/#pricing).
  Records the most granular WebSocket feed (Coinbase L3; Binance USD-M all L2 updates; Binance spot 100ms aggregates); daily
  00:00 UTC snapshot; 300-3000 ms gap every 24h at resubscription; data delayed 6 minutes vs real time; start dates vary by
  exchange (e.g. 2019-03-30) — [Tardis FAQ](https://docs.tardis.dev/faq/data); [Tardis details](https://docs.tardis.dev/historical-data-details).
- **CoinAPI**: pay-as-you-go with $25 free credits; Startup $79/mo, Streamer $249, Pro $599; tiered per-GiB pricing for
  trades/quotes/books; history depth not stated — [CoinAPI pricing](https://www.coinapi.io/products/market-data-api/pricing).
- **CoinGecko** Demo (free): 10k call credits/month, 1 year of history; rate limit 100/min in current docs (older page says ~30) — [CoinGecko pricing](https://www.coingecko.com/en/api/pricing); [CoinGecko rate limits](https://docs.coingecko.com/docs/errors-and-rate-limits).

### Inferences
- For a single exchange, recording your own WebSocket book going forward is free; history costs Tardis-level money.

### Gaps
- Kaiko, CCData/CryptoCompare, CoinMarketCap: pricing not read (Kaiko is believed enterprise-quote only — unverified).
- Tardis "free first day of each month" policy: not stated in the pages read.
- Coinbase trades pagination limits: not confirmed from official docs.
- US geographic restrictions for Binance.com / Bybit data downloads (vs trading): not researched.

## 6. Macro / rates, professional status, licensing, and the feasibility summary

### Takeaway
Macro and positioning data (FRED, CFTC COT) is free. Exchange fees depend on non-professional status: a natural person using
data only for personal, non-business investing who is not a securities professional qualifies under OPRA/CTA/UTP, and most
retail-priced plans (Massive, ThetaData, Tiingo, EODHD, Alpha Vantage) are personal-use licenses that forbid business use or
redistribution.

### Cited Findings
- **FRED**: free API key; terms require use per the API Terms; ~120 requests/min per key (aggregator; official page says only that
  limits return an error code) — [FRED terms](https://fred.stlouisfed.org/docs/api/terms_of_use.html); [apis.io](https://apis.io/rate-limits/fred/fred-rate-limits/).
- **Non-professional definitions**: OPRA nonprofessionals must meet its "Addendum for Nonprofessionals" (personal capacity,
  own/immediate-family investing, no redistribution, not a broker-dealer/adviser), and the vendor determines eligibility and
  sets the subscriber price — [OPRA FAQ](https://www.opraplan.com/faqs); CTA: "any natural person who receives market data solely
  for his/her personal, non-business use and who is not a 'Securities Professional'" — [CTA policy](https://www.ctaplan.com/publicdocs/ctaplan/Policy_Non-Professional_Subscribers_CTA.pdf).
  Secondhand: OPRA $31.50/mo per professional device vs $1.25/mo per nonprofessional — [SentiSense](https://sentisense.ai/blog/unusual-whales-api-alternatives-options-flow-apis-2026/) (not verified on opraplan.com).
  OPRA added a $1,000/mo Direct Access Fee for vendors/professionals with direct access (SEC approved Feb 2026) — [SEC](https://www.sec.gov/rule-release/34-104267).
- Personal-use only: Massive individual plans ([pricing](https://massive.com/pricing)), ThetaData individual ([pricing](https://thetadata.net/pricing)), Tiingo
  individual ([pricing](https://www.tiingo.com/about/pricing)), EODHD personal plans ([pricing](https://eodhd.com/pricing)); ORATS requires custom quotes for
  professionals, firm use or redistribution ([ORATS](https://orats.com/data-api)).

### Feasibility table (D = verified on provider page Dec 2026; S = secondhand; ? = not verified)

| Need | Free sufficient? | Cheapest credible path (price) | Fields / history | Status |
|---|---|---|---|---|
| (a) Survivorship-free daily US equities + delistings | No (free = current tickers) | Norgate Platinum $630/yr (1990+) or Diamond $787.50/yr (1950+); Sharadar ~$39/mo or $399/yr full history | OHLCV, delisted, index constituents (Norgate) | D (Norgate), S (Sharadar) |
| (b) Intraday US equity bars | Possibly (Alpaca free, since 2016, 15-min restriction) | Alpaca free / $99 SIP; EODHD $29.99/mo 1-min since 2004; Massive $199 (20+ yrs) | Bars; trades/quotes via Massive/Databento | D (Alpaca, EODHD), ? Massive tiers |
| Tick/quote/L2/L3 US equities | No | Databento usage-based ($125 credit) | MBO/MBP/trades | D credit; ? tiers |
| (c) EOD options chains w/ bid/ask, 5–15 yrs | No | ThetaData Standard $80/mo (2016+) / Pro $160 (2012+); ORATS $199/mo (2007+, greeks); Cboe EOD Summary (2012+, price unpublished) | Bid/ask, OI, greeks (ORATS, Cboe Calcs) | D prices; ? ThetaData fields |
| (d) Continuous futures + roll info | Partly (COT free) | Norgate Futures $270/yr (~100 mkts, ~1980+) | Settlements, back-adjusted + unadjusted, documented rolls | D |
| Futures tick/depth | No | Databento CME $199/mo (2010+); CME DataMine (quote) | MBO/MBP | D price; ? inclusions |
| (e) Crypto order-book history | No (trades/klines free) | Tardis Academic $350–650/mo, Solo $700–1,200; CoinAPI PAYG | Incremental L2, snapshots, options chains | D |
| Fundamentals / insider / filings | Yes | SEC EDGAR (10 req/s, User-Agent) | XBRL facts, filings, Forms 3/4/5 | D |
| Earnings timestamps / M&A deals | No | Not verified | — | ? |
| Macro, COT | Yes | FRED, CFTC | Series, weekly positions | D |
| Academic gold standard (CRSP, Compustat, IvyDB) | Unavailable to an individual | WRDS via an institution | — | D (institutional only) |

### Inferences
- Strategy families: daily cross-sectional equity factors → inexpensive paid (Norgate/Sharadar + free EDGAR); intraday equity
  → free-to-inexpensive bars, expensive for full-depth ticks; options vol/EOD → inexpensive paid (ThetaData/ORATS);
  futures trend/carry → inexpensive paid (Norgate) plus free COT; crypto microstructure → expensive (Tardis) unless self-recorded;
  event-driven (earnings timing, M&A) → expensive or proprietary beyond EDGAR.

### Gaps
- Official current OPRA/CTA/UTP non-professional fee amounts (opraplan.com fee schedule not retrieved).
- IBKR market-data bundle prices (page 403) and API pacing figures (60 requests / 10 minutes not confirmed).
- US Treasury yield curve download page not read (FRED series assumed available but not cited).
- Geographic restrictions per vendor not systematically checked.
