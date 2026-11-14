"""Esports copy trading: find copyable Polymarket traders, then paper-copy them on Kalshi.

Polymarket fills are public per wallet; Kalshi's aren't. So discovery runs on
Polymarket history and execution is simulated on Kalshi, linked by the matcher.

    python copytrader.py backfill --games cs2 dota2 lol valorant --days 30   # store resolved matches + every fill
    python copytrader.py rank --delay 60                                     # score wallets, print the table
    python copytrader.py follow --seconds 3600                               # paper-copy qualified wallets live
    python copytrader.py settle                                              # settle copy trades from Kalshi results

All Polymarket and Kalshi calls here are free market data. Nothing places orders.

Follow loop:
  * Every `--poll` seconds (15), fetch new fills on open in-window Polymarket
    esports matches, up to 20 markets per call. Keep leader BUYs in the price band.
  * Each leader buy becomes a copy signal for `--ttl` seconds (300). Fair value =
    (1 + leader copy_edge) x the cost of buying at the latest Polymarket price,
    so the Kalshi side trades only when Kalshi is at least `--min-edge` cheaper
    than that. Two leaders on opposite sides of one match cancel both signals.
  * The Polymarket match is linked to its Kalshi match-winner event by
    `matcher.EventResolver`. Only the copied side's Kalshi market is exposed to
    PaperTrader, so a cheap opposite side is never bought by mistake.
  * PaperTrader runs unchanged: Kelly sizing, fees, simulated latency, caps.
  * Every signal is logged to `copy_signals` with its real lag (seen time minus
    leader fill time). Compare that with the `--delay` used in `rank`.
"""

from __future__ import annotations

import argparse
import logging
import math
import sys
import time
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

import pandas as pd

import engine
from database import TradeDB
from engine import SizingConfig
from games import KALSHI_SERIES_GAMES
from kalshi_client import KalshiEvent, KalshiMarket, KalshiRestClient, OrderBook
from live import settle_live_trades
from matcher import EventMatch, EventResolver, SharpEvent
from odds_client import SharpMarket
from paper_trader import PaperTrader, RunSummary, TraderConfig
from polymarket_client import ESPORTS_SERIES, POLY_SERIES, PolyMatch, PolymarketClient, PolyTrade
from polymarket_us import POLY_US_TAKER_FEE_RATE, TICKER_PREFIX as PMUS_PREFIX, PolyUsClient
from trader_scoring import ScoreConfig, copy_entries, decay_curve, match_results, score_traders, walk_forward
from view_logs import fmt, md_table

log = logging.getLogger(__name__)
GAMES = sorted(POLY_SERIES)            # backfill / rank: esports + tennis
ESPORTS = sorted(ESPORTS_SERIES)        # follow links to Kalshi esports series only


# --------------------------------------------------------------------------
# Backfill + rank
# --------------------------------------------------------------------------

def backfill(db: TradeDB, client: PolymarketClient, games: Sequence[str], days: float, min_volume: float,
             now: datetime, progress: Callable[[str], None] = print) -> dict[str, int]:
    """Store resolved matches from the last `days` and every fill on each. Finished markets are skipped."""
    stats = Counter()
    since = now - timedelta(days=days)
    for game in games:
        ms = client.matches(game, closed=True, since=since, until=now, min_volume=min_volume)
        for m in ms:
            db.upsert_poly_match(m, now)
        done = set(db.poly_matches_df([game]).query("trades_complete == 1")["condition_id"])
        todo = [m for m in ms if m.winner is not None and m.condition_id not in done]
        progress(f"{game}: {len(ms)} matches since {since:%Y-%m-%d}, {len(todo)} to fetch")
        stats["matches"] += len(ms)
        for i, m in enumerate(todo, 1):
            batch, added = [], 0
            for t in client.iter_trades([m.condition_id]):
                batch.append(t)
                if len(batch) >= 5000:
                    added += db.insert_poly_trades(batch)
                    batch = []
            added += db.insert_poly_trades(batch)
            db.mark_trades_complete(m.condition_id)
            stats["fetched"] += 1
            stats["trades"] += added
            if i % 10 == 0 or i == len(todo):
                progress(f"  {game} {i}/{len(todo)}  +{stats['trades']:,} fills  ({client.requests_made} requests)")
    return dict(stats)


def load_history(db: TradeDB, games: Sequence[str] | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    matches = db.poly_matches_df(list(games) if games else None)
    matches = matches[(matches["closed"] == 1) & (matches["trades_complete"] == 1)]
    trades = db.poly_trades_df(matches["condition_id"].tolist())
    return matches, trades


def wallet_names(trades: pd.DataFrame) -> dict[str, str]:
    named = trades[trades["name"].fillna("") != ""]
    return named.groupby("wallet")["name"].agg(lambda s: s.mode().iat[0]).to_dict()


def rank(db: TradeDB, games: Sequence[str] | None, cfg: ScoreConfig, top: int, delays: Sequence[float],
         now: datetime) -> tuple[pd.DataFrame, str]:
    """Score every wallet, store the pass in trader_scores, return (scores, markdown report)."""
    matches, trades = load_history(db, games)
    if trades.empty:
        return pd.DataFrame(), "no stored fills: run `copytrader.py backfill` first"
    per_match = match_results(copy_entries(trades, matches, cfg))
    scores = score_traders(per_match, cfg)
    names = wallet_names(trades)
    score_id = uuid.uuid4().hex[:8]
    db.record_scores(score_id, now, scores, names, asdict(cfg) | {"games": list(games or [])})
    return scores, report(scores, names, matches, trades, per_match, cfg, top, delays, score_id)


def report(scores: pd.DataFrame, names: dict[str, str], matches: pd.DataFrame, trades: pd.DataFrame,
           per_match: pd.DataFrame, cfg: ScoreConfig, top: int, delays: Sequence[float], score_id: str) -> str:
    out = [f"## Copy-trader ranking `{score_id}`", "",
           f"{len(matches):,} resolved matches, {len(trades):,} fills, {per_match['wallet'].nunique():,} wallets "
           f"with a copyable buy. Delay {cfg.delay_s:.0f}s, slippage {cfg.slippage:.2f}, Kalshi taker fees, "
           f"buys priced {cfg.min_price:.2f}-{cfg.max_price:.2f}, hold to resolution.", ""]
    if scores.empty:
        return "\n".join(out + [f"no wallet has {cfg.min_matches}+ matches yet: backfill more days"])
    reasons = Counter(r for rs in scores["reasons"] for r in rs.split(",") if r)
    out.append(f"{len(scores):,} wallets have {cfg.min_matches}+ matches; "
               f"**{int(scores['qualified'].sum())} qualified**. Failures among them: "
               + (", ".join(f"{k} {v}" for k, v in reasons.most_common()) or "none"))
    chk = selection_check(scores, cfg)
    out += ["", f"**Selection check (out of sample):** {chk['selected']} wallets pass the train filters; on test matches "
                f"they average {fmt(chk['selected_test_mean'], 'pct')} ({fmt(chk['selected_test_pos'], 'rate')} positive) "
                f"vs {fmt(chk['field_test_mean'], 'pct')} ({fmt(chk['field_test_pos'], 'rate')}) for all {chk['field']:,}. "
                + ("Selected wallets beat the field, but check the size of the gap."
                   if chk["selected_test_mean"] > max(0.0, chk["field_test_mean"])
                   else "Selected wallets don't earn a positive test return: treat `qualified` as unproven.")]
    wf = walk_forward(per_match, cfg, folds=3)
    if len(wf):
        out += ["", "### Walk-forward (select on all earlier matches, copy the next period)", "",
                md_table(["fold", "test from", "selected", "active", "matches", "copy ret", "t", "hit", "field ret"],
                         [[str(r.fold), datetime.fromtimestamp(r.test_from, timezone.utc).strftime("%Y-%m-%d"),
                           str(r.selected), str(r.active_in_test), str(r.matches), fmt(r.selected_ret, "pct"),
                           fmt(r.t_stat, "num")[:-1], fmt(r.selected_hit, "rate"), fmt(r.field_ret, "pct")]
                          for r in wf.itertuples()])]
    out.append("")
    show = pd.concat([scores[scores["qualified"]], scores[~scores["qualified"]].sort_values(
        "train_t_stat", ascending=False)]).head(top)
    headers = ["trader", "wallet", "matches tr/te", "copy ret", "train t", "ex-top3", "top share", "test ret",
               "leader ret", "CLV", "in-play", "copy_edge", "status"]
    rows = [[(names.get(r.wallet) or "")[:18], r.wallet[:10], f"{r.train_matches}/{r.test_matches}",
             fmt(r.all_mean_ret, "pct"), fmt(r.train_t_stat, "num")[:-1], fmt(r.train_ret_ex_top, "pct"),
             fmt(r.train_top_share, "rate"), fmt(r.test_mean_ret, "pct"), fmt(r.all_leader_ret, "pct"),
             fmt(r.all_clv, "num"), fmt(r.in_play_share, "rate"), fmt(r.copy_edge, "pct"),
             "qualified" if r.qualified else r.reasons] for r in show.itertuples()]
    out.append(md_table(headers, rows, "ll" + "r" * 10 + "l"))
    qualified = scores.loc[scores["qualified"], "wallet"].head(10).tolist()
    if qualified and delays:
        curve = decay_curve(trades, matches, qualified, list(delays), cfg)
        out += ["", "### Copy return by delay (qualified wallets)", "",
                md_table(["trader", *[f"{int(d)}s" for d in curve.columns]],
                         [[(names.get(w) or w[:10])[:18], *[fmt(v, "pct") for v in curve.loc[w]]] for w in curve.index])]
    out += ["", "copy ret = mean per-match return copying at the delay; leader ret = the leader's own price, no fees. "
                "ex-top3 drops each wallet's 3 best train matches. Only `qualified` wallets get a copy_edge and are followed."]
    return "\n".join(out)


# --------------------------------------------------------------------------
# Live follow
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class FollowConfig:
    games: tuple[str, ...] = ("cs2", "dota2", "lol", "valorant")
    poll_s: float = 15.0                     # Polymarket fills poll
    kalshi_poll_s: float = 1.5
    window_ahead_s: float = 6 * 3600.0
    in_play_s: float = 4 * 3600.0
    matches_refresh_s: float = 600.0         # Polymarket match list and Kalshi events
    signal_ttl_s: float = 300.0
    max_leaders: int = 20
    score: ScoreConfig = ScoreConfig()       # price band, slippage and fee for the fair value
    trader: TraderConfig = TraderConfig(sports=("esports",))
    polyus_fee_rate: float = POLY_US_TAKER_FEE_RATE   # Polymarket US paper leg pays its own taker fee


@dataclass
class ActiveSignal:
    trade: PolyTrade
    match: PolyMatch
    market: SharpMarket
    expires: float


@dataclass
class FeedStats:
    polls: int = 0
    fills_seen: int = 0
    leader_buys: int = 0
    conflicts: int = 0
    errors: int = 0
    statuses: Counter = field(default_factory=Counter)


def copy_fair(poly_price: float, copy_edge: float, cfg: ScoreConfig) -> float:
    """Win probability implied by the leader's edge over a copy at the current Polymarket price."""
    price = min(0.99, math.ceil(round((poly_price + cfg.slippage) * 100, 6)) / 100)
    cost = price + cfg.fee_rate * price * (1 - price)
    return min(0.99, max(0.01, (1 + copy_edge) * cost))


class CopyFeed:
    """OddsClient that turns fresh leader buys into one-sided SharpMarkets."""

    def __init__(self, poly: PolymarketClient, leaders: dict[str, float], config: FollowConfig, *,
                 clock: Callable[[], float] = time.monotonic,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 on_signal: Callable[[PolyTrade, PolyMatch, float | None, float | None, str, datetime], None]
                 | None = None):
        self.poly, self.leaders, self.config = poly, leaders, config
        self.clock, self.now, self.on_signal = clock, now, on_signal
        self.matches: dict[str, PolyMatch] = {}
        self.active: dict[str, ActiveSignal] = {}     # condition_id -> signal
        self.last_p0: dict[str, float] = {}
        self.stats = FeedStats()
        self.since_ts = int(self.server_now().timestamp())  # only copy buys made after the session started
        self.watermark = self.since_ts                 # newest fill seen; polls page back only to here
        self._seen: set[str] = set()
        self._polled: float | None = None
        self._fetched_at: datetime = self.server_now()  # when this poll's fills came back: the honest "seen" time
        self._matches_at: float | None = None

    def server_now(self) -> datetime:
        """Polymarket's clock: fill timestamps and since_ts must not depend on the local clock being right."""
        offset = getattr(self.poly, "server_offset_s", None) or 0.0
        return self.now() + timedelta(seconds=offset)

    def refresh_matches(self) -> None:
        ms = self.poly.upcoming(self.config.games, self.server_now(), self.config.window_ahead_s, self.config.in_play_s)
        self.matches = {m.condition_id: m for m in ms}
        self._matches_at = self.clock()
        log.info("copy feed: %d open in-window Polymarket matches", len(self.matches))

    def poll(self) -> None:
        if self._polled is not None and self.clock() - self._polled < self.config.poll_s:
            return
        self._polled = self.clock()
        if self._matches_at is None or self.clock() - self._matches_at >= self.config.matches_refresh_s:
            self.refresh_matches()
        self.stats.polls += 1
        cids = list(self.matches)
        fresh: list[PolyTrade] = []
        for i in range(0, len(cids), 20):
            try:
                # Overlap 120s: fills can land a little out of order. Keys dedupe the overlap.
                fresh += [t for t in self.poly.trades_since(cids[i:i + 20], max(self.since_ts, self.watermark) - 120)
                          if t.trade_key not in self._seen]
            except Exception as exc:
                self.stats.errors += 1
                log.warning("polymarket trades poll failed: %s", exc)
        self._fetched_at = self.server_now()
        if fresh:
            self.watermark = max(self.watermark, max(t.ts for t in fresh))
        fresh.sort(key=lambda t: t.ts)
        self._seen.update(t.trade_key for t in fresh)
        self.stats.fills_seen += len(fresh)
        for t in fresh:  # prices first, so each signal sees the latest tape
            self.last_p0[t.condition_id] = t.price if t.outcome_index == 0 else 1 - t.price
        sc = self.config.score
        for t in fresh:
            if (t.wallet in self.leaders and t.side == "BUY" and t.ts >= self.since_ts
                    and sc.min_price <= t.price <= sc.max_price):
                self._signal(t)

    def _signal(self, t: PolyTrade) -> None:
        self.stats.leader_buys += 1
        m = self.matches[t.condition_id]
        p0 = self.last_p0.get(t.condition_id)
        poly_price = (p0 if t.outcome_index == 0 else 1 - p0) if p0 is not None else t.price
        existing = self.active.get(t.condition_id)
        if existing is not None and existing.trade.outcome_index != t.outcome_index and existing.expires > self.clock():
            del self.active[t.condition_id]           # leaders disagree: copy neither side
            self.stats.conflicts += 1
            self._emit(t, m, poly_price, None, "conflict")
            return
        q = copy_fair(poly_price, self.leaders[t.wallet], self.config.score)
        odds = (1 / q, 1 / (1 - q)) if t.outcome_index == 0 else (1 / (1 - q), 1 / q)
        market = SharpMarket(
            event_id=f"poly:{m.condition_id}", sport="esports", league=m.league, sport_key=f"polymarket:{m.game}",
            outcomes=m.outcomes, decimal_odds=odds, book=f"copy:{t.wallet[:10]}", timestamp=self.now(),
            start_time=m.start_time, sharp_source="copy")
        self.active[t.condition_id] = ActiveSignal(t, m, market, self.clock() + self.config.signal_ttl_s)
        self._emit(t, m, poly_price, q, "active")

    def _emit(self, t: PolyTrade, m: PolyMatch, poly_price: float | None, fair: float | None, status: str) -> None:
        self.stats.statuses[status] += 1
        if self.on_signal is not None:
            self.on_signal(t, m, poly_price, fair, status, self._fetched_at)

    def get_markets(self, sports: Sequence[str] | None = None) -> list[SharpMarket]:
        self.poll()
        now = self.clock()
        self.active = {k: s for k, s in self.active.items() if s.expires > now}
        return [s.market for s in self.active.values()]


class CopyKalshi:
    """KalshiClient view: only the Kalshi market for each active signal's copied side."""

    def __init__(self, rest: KalshiRestClient, feed: CopyFeed, resolver: EventResolver | None = None,
                 clock: Callable[[], float] = time.monotonic, events_refresh_s: float = 600.0):
        self.rest, self.feed = rest, feed
        self.resolver = resolver or EventResolver()
        self.clock, self.events_refresh_s = clock, events_refresh_s
        self.links: dict[str, EventMatch | None] = {}
        self._events: list[KalshiEvent] = []
        self._events_at: float | None = None

    def refresh_events(self) -> None:
        try:
            self._events = self.rest.esports_events()
            self._events_at = self.clock()
            self.links = {k: v for k, v in self.links.items() if v is not None}  # retry misses on new events
        except Exception as exc:
            log.warning("venue events refresh failed: %s", exc)

    def link(self, m: PolyMatch) -> EventMatch | None:
        if self._events_at is None or self.clock() - self._events_at >= self.events_refresh_s:
            self.refresh_events()
        if m.condition_id not in self.links:
            sharp = SharpEvent(f"poly:{m.condition_id}", m.outcomes, m.start_time, m.league, m.game)
            res = self.resolver.resolve([sharp], self._events)
            self.links[m.condition_id] = res.matches[0] if res.matches else None
            if res.rejections:
                log.info("no Kalshi link for %s: %s", m.title, res.rejections[0].reason)
        return self.links[m.condition_id]

    def list_markets(self) -> list[KalshiMarket]:
        out = []
        for s in self.feed.active.values():
            match = self.link(s.match)
            if match is not None:
                out.append(match.kalshi_markets()[s.trade.outcome_index])
        return out

    def get_orderbook(self, ticker: str) -> OrderBook:
        return self.rest.get_orderbook(ticker)


@dataclass
class Venue:
    """One paper execution venue: its client, the copied-side market view, and its own PaperTrader run."""
    name: str
    client: object               # KalshiRestClient or PolyUsClient: esports_events / get_orderbook / get_market
    view: CopyKalshi
    trader: PaperTrader


class CopySession:
    """One copy feed, paper-executed on Kalshi and optionally Polymarket US, each in its own run.

    Runs are `<run_id>` (Kalshi) and `<run_id>-pmus` (Polymarket US), so view_logs and
    the dashboard compare the venues on the same signals.
    """

    def __init__(self, db: TradeDB, leaders: dict[str, float], config: FollowConfig = FollowConfig(), *,
                 poly: PolymarketClient, kalshi: KalshiRestClient, polyus: PolyUsClient | None = None,
                 resolver: EventResolver | None = None,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), run_id: str | None = None):
        self.db, self.config, self.leaders = db, config, leaders
        self.clock, self.sleep, self.now = clock, sleep, now
        self.run_id = run_id or "copy-" + uuid.uuid4().hex[:6]
        self.feed = CopyFeed(poly, leaders, config, clock=clock, now=now, on_signal=self._log_signal)
        self.venues: dict[str, Venue] = {}
        self._add_venue("kalshi", kalshi, self.run_id, config.trader, resolver)
        if polyus is not None:
            pm_trader = replace(config.trader, sizing=replace(config.trader.sizing, fee_rate=config.polyus_fee_rate))
            self._add_venue("polyus", polyus, self.run_id + "-pmus", pm_trader, resolver)
        self.kalshi, self.linked, self.trader = kalshi, self.venues["kalshi"].view, self.venues["kalshi"].trader

    def _add_venue(self, name: str, client, run_id: str, trader_cfg: TraderConfig,
                   resolver: EventResolver | None) -> None:
        view = CopyKalshi(client, self.feed, resolver, self.clock, self.config.matches_refresh_s)
        trader = PaperTrader(self.feed, view, self.db, trader_cfg, clock=self.clock, sleep=self.sleep, run_id=run_id)
        self.venues[name] = Venue(name, client, view, trader)

    def warm_up(self) -> None:
        """Load matches and venue events before the clock starts, so the first poll isn't minutes late.

        Copying starts from the end of warm-up: buys made while it ran are not copied.
        """
        self.feed.refresh_matches()
        for v in self.venues.values():
            v.view.refresh_events()
        self.feed.since_ts = self.feed.watermark = int(self.feed.server_now().timestamp())

    def _log_signal(self, t: PolyTrade, m: PolyMatch, poly_price: float | None, fair: float | None,
                    status: str, seen: datetime) -> None:
        tickers = {}
        if status == "active":
            for name, v in self.venues.items():
                link = v.view.link(m)
                tickers[name] = link.kalshi_markets()[t.outcome_index].ticker if link else None
            if not any(tickers.values()):
                status = "unlinked"
        self.db.insert_copy_signal({
            "trade_key": t.trade_key, "run_id": self.run_id, "wallet": t.wallet, "condition_id": m.condition_id,
            "match_title": m.title, "outcome_index": t.outcome_index, "outcome_name": m.outcomes[t.outcome_index],
            "leader_price": t.price, "leader_dollars": round(t.price * t.size, 2),
            "leader_ts": datetime.fromtimestamp(t.ts, timezone.utc).isoformat(), "seen_ts": seen.isoformat(),
            "lag_s": round(seen.timestamp() - t.ts, 1), "poly_price": poly_price, "fair_prob": fair,
            "copy_edge": self.leaders[t.wallet], "status": status,
            "kalshi_ticker": tickers.get("kalshi"), "polyus_ticker": tickers.get("polyus"),
        })
        log.info("copy %s: %s bought %s @ %.3f (%s) %s", status, t.name or t.wallet[:10],
                 m.outcomes[t.outcome_index], t.price, m.title, {k: v for k, v in tickers.items() if v})

    def run(self, duration_s: float, settle: bool = True) -> dict[str, RunSummary]:
        """Tick every venue each loop. Returns {venue: summary}."""
        self.warm_up()
        end = self.clock() + duration_s
        while self.clock() < end:
            started = self.clock()
            for v in self.venues.values():
                v.trader.tick()
            self.sleep(max(0.0, self.config.kalshi_poll_s - (self.clock() - started)))
        fs = self.feed.stats
        out = {}
        for name, v in self.venues.items():
            s = v.trader.summary
            if settle:
                n, pnl = settle_live_trades(self.db, v.client, s.run_id, self.now)
                s.settled += n
                s.pnl = round(s.pnl + pnl, 2)
            self.db.record_run(
                s.run_id, seed=None, started_ts=v.trader._wall0, duration_s=duration_s, simulated=False,
                bankroll=v.trader.config.bankroll, signals=s.signals, fills=s.fills, skips=s.skips,
                config=asdict(self.config) | {"venue": name, "fee_rate": v.trader.config.sizing.fee_rate,
                                              "leaders": self.leaders,
                                              "feed": asdict(fs) | {"statuses": dict(fs.statuses)}},
            )
            out[name] = s
        return out


class SettlementRouter:
    """get_market() for settle_live_trades across venues, routed by ticker prefix."""

    def __init__(self, kalshi, polyus):
        self.kalshi, self.polyus = kalshi, polyus

    def get_market(self, ticker: str) -> dict:
        return (self.polyus if ticker.startswith(PMUS_PREFIX) else self.kalshi).get_market(ticker)


def load_leaders(db: TradeDB, max_leaders: int, max_edge: float = 0.10) -> dict[str, float]:
    """Qualified wallets -> copy edge, capped at max_edge for sizing.

    Nov 2026, 30 days: wallets passing the train filters averaged -6.4% on test matches,
    so ranked edges of 15-40% are mostly selection luck. The cap keeps the paper trader
    from sizing as if they were real.
    """
    scores = db.latest_scores_df()
    q = scores[(scores["qualified"] == 1) & (scores["copy_edge"] > 0)].head(max_leaders)
    return {w: min(float(e), max_edge) for w, e in zip(q["wallet"], q["copy_edge"])}


def selection_check(scores: pd.DataFrame, cfg: ScoreConfig) -> dict:
    """Do wallets that pass the train filters beat the rest on test matches?

    Uses every wallet with enough test matches, ignoring the test filter itself. If the
    selected group's test mean isn't clearly above the field's, the ranking is noise.
    """
    base = scores[scores["test_matches"] >= cfg.min_test_matches]
    reasons = base["reasons"].str.split(",")
    train_ok = reasons.apply(lambda rs: not set(rs) - {"", "failed_test"})
    sel = base[train_ok]
    return {"selected": len(sel), "selected_test_mean": float(sel["test_mean_ret"].mean()) if len(sel) else math.nan,
            "selected_test_pos": float((sel["test_mean_ret"] > 0).mean()) if len(sel) else math.nan,
            "field": len(base), "field_test_mean": float(base["test_mean_ret"].mean()) if len(base) else math.nan,
            "field_test_pos": float((base["test_mean_ret"] > 0).mean()) if len(base) else math.nan}


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def _score_args(p: argparse.ArgumentParser) -> None:
    d = ScoreConfig()
    p.add_argument("--delay", type=float, default=d.delay_s, help="seconds a follower sees each buy late")
    p.add_argument("--slippage", type=float, default=d.slippage)
    p.add_argument("--min-price", type=float, default=d.min_price)
    p.add_argument("--max-price", type=float, default=d.max_price)
    p.add_argument("--min-matches", type=int, default=d.min_matches, help="train matches needed to qualify")
    p.add_argument("--test-frac", type=float, default=d.test_frac)


def _score_config(args) -> ScoreConfig:
    return ScoreConfig(delay_s=args.delay, slippage=args.slippage, min_price=args.min_price,
                       max_price=args.max_price, min_matches=args.min_matches, test_frac=args.test_frac)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="copytrade.db")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("backfill", help="store resolved Polymarket esports matches and their fills")
    b.add_argument("--games", nargs="+", default=ESPORTS, choices=GAMES, help="atp / wta add tennis; keep it in its own --db")
    b.add_argument("--days", type=float, default=30.0)
    b.add_argument("--min-volume", type=float, default=5000.0, help="skip matches with less USDC volume")

    r = sub.add_parser("rank", help="score wallets on copied, delayed, fee-paying returns")
    r.add_argument("--games", nargs="+", choices=GAMES, help="default: every stored game")
    r.add_argument("--top", type=int, default=25)
    r.add_argument("--delays", type=float, nargs="*", default=[0, 30, 60, 120, 300])
    _score_args(r)

    f = sub.add_parser("follow", help="paper-copy qualified wallets on Kalshi")
    f.add_argument("--games", nargs="+", default=ESPORTS, choices=ESPORTS)
    f.add_argument("--seconds", type=float, default=3600.0)
    f.add_argument("--poll", type=float, default=15.0, help="seconds between Polymarket fills polls")
    f.add_argument("--kalshi-poll", type=float, default=1.5)
    f.add_argument("--ttl", type=float, default=300.0, help="seconds a copy signal stays tradable")
    f.add_argument("--max-leaders", type=int, default=20)
    f.add_argument("--max-edge", type=float, default=0.10, help="cap on a ranked wallet's copy edge used for sizing")
    f.add_argument("--wallet", action="append", default=[], metavar="ADDR=EDGE",
                   help="follow this wallet with this copy edge instead of the ranking (repeatable)")
    f.add_argument("--bankroll", type=float, default=1000.0)
    f.add_argument("--kelly", type=float, default=0.25)
    f.add_argument("--min-edge", type=float, default=0.04)
    f.add_argument("--max-stake", type=float, default=50.0)
    f.add_argument("--max-ticker-exposure", type=float, default=50.0)
    f.add_argument("--no-settle", action="store_true")
    f.add_argument("--no-polyus", action="store_true", help="Kalshi only: skip the Polymarket US paper leg")
    f.add_argument("--polyus-fee", type=float, default=POLY_US_TAKER_FEE_RATE,
                   help="Polymarket US taker theta (0.095 below $10k/30d; 0.0695 in an account's first week)")

    sub.add_parser("settle", help="settle open copy trades from Kalshi / Polymarket US results")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.cmd == "follow" else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    now = datetime.now(timezone.utc)

    with TradeDB(args.db) as db:
        if args.cmd == "backfill":
            client = PolymarketClient()
            stats = backfill(db, client, args.games, args.days, args.min_volume, now)
            print(f"done: {stats.get('fetched', 0)} markets fetched, {stats.get('trades', 0):,} new fills, "
                  f"{client.requests_made} requests -> {args.db}")
        elif args.cmd == "rank":
            _, text = rank(db, args.games, _score_config(args), args.top, args.delays, now)
            print(text)
        elif args.cmd == "follow":
            if args.wallet:
                leaders = {w.split("=")[0].lower(): float(w.split("=")[1]) for w in args.wallet}
            else:
                leaders = load_leaders(db, args.max_leaders, args.max_edge)
            if not leaders:
                print("no qualified leaders: run `copytrader.py rank` (or pass --wallet ADDR=EDGE)")
                return 1
            trader = TraderConfig(bankroll=args.bankroll, sizing=SizingConfig(
                kelly_multiplier=args.kelly, max_stake=args.max_stake, min_edge=args.min_edge),
                max_exposure_per_ticker=args.max_ticker_exposure, poll_interval=args.kalshi_poll,
                sports=("esports",))
            config = FollowConfig(games=tuple(args.games), poll_s=args.poll, kalshi_poll_s=args.kalshi_poll,
                                  signal_ttl_s=args.ttl, max_leaders=args.max_leaders, trader=trader,
                                  polyus_fee_rate=args.polyus_fee)
            series = [s for s, g in KALSHI_SERIES_GAMES.items() if g in args.games]
            polyus = None if args.no_polyus else PolyUsClient(args.games)
            session = CopySession(db, leaders, config, poly=PolymarketClient(),
                                  kalshi=KalshiRestClient(series_tickers=series, auth=None), polyus=polyus)
            runs = ", ".join(f"{n}={v.trader.run_id}" for n, v in session.venues.items())
            print(f"following {len(leaders)} wallet(s) for {args.seconds:.0f}s -> runs {runs}")
            for name, summary in session.run(args.seconds, settle=not args.no_settle).items():
                print(f"[{name}] {summary}")
            fs = session.feed.stats
            print(f"polls {fs.polls}, fills seen {fs.fills_seen:,}, leader buys {fs.leader_buys}, "
                  f"signals {dict(fs.statuses)}, errors {fs.errors}")
        elif args.cmd == "settle":
            n, pnl = settle_live_trades(db, SettlementRouter(KalshiRestClient(), PolyUsClient()))
            print(f"settled {n} copy trade(s), P&L ${pnl:+,.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
