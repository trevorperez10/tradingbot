"""Kalshi + Polymarket US cross-venue arbitrage: read-only depth log, esports and other sports, pre-match and in-play.

research/kalshi_pmus_arb.py found ~400 in-play esports episodes a day where buying an outcome on one venue and its
complement on the other costs under $1 after both taker fees. This logs every such episode across sports, from 6h before
the start through the end, with the depth both books actually offered at that moment.

    python arb_logger.py --seconds 86400 --db arb.db --pmus-db pmus.db
    python arb_logger.py --report --db arb.db

Read-only: public market data, no account, key or orders (tests/test_arb_logger.py::test_the_arb_logger_cannot_trade).
It writes only its own database; pmus.db is opened read-only to see the price logger's book reads and 429 count.

Sports (`GROUPS`): esports (CS2, Dota 2, LoL, Valorant: the control), tennis (ATP / WTA / Challengers / ITF singles),
NBA, men's and women's college basketball, NHL, NFL, college football, soccer (three-way full-time markets).
  * Polymarket US: `/v2/sports/{sport}/events` (uncached; best bid / ask per market; live events listed first). Two-way
    sports have one market whose long is one team; soccer has a yes/no market per outcome (team A, draw, team B).
    `soccer_game_to_advance` and other market types are ignored.
  * Kalshi: the game / match series in `GROUPS`, `/markets?series_ticker=&status=open` every 10 min (one call per series,
    3s apart), grouped by event; one YES market per outcome (soccer: team A, team B, Tie).
  * Linking (per group, so men's and women's college teams can't cross): Kalshi events within a day of the US event's
    date with the same number of outcomes. A team matches when the Kalshi ticker suffix equals the US team abbreviation
    (exact, the alias route) or matcher.NameMatcher scores >= 85 against any US name for it. matcher.py's safety rules
    apply: both teams must match, the swapped orientation must not, exactly one candidate, and a Kalshi event claimed by
    two US events links neither. Soccer's Tie pairs with the US draw market. Each link's first prices are kept
    (`arb_links.k_mid0` / `us_mid0`) so a flipped side shows as a large disagreement.

Pairs: for each outcome X, buy X on one venue and not-X on the other:
  * Kalshi YES X (best ask) + Polymarket US not-X;  * Kalshi NO X (1 - best YES bid) + Polymarket US X.
On the US, X is the long (ask) or the short (1 - long bid) of its market. Fees: Kalshi 0.07 x C x P x (1-P) rounded up to
$0.0001 per price level (every series here has fee_multiplier 1); US 0.0695 x C x p x (1-p), 30% of it while the 70%
rebate lasts (Dec 31 2026; the trigger) and in full (reported beside it).

Cadence: an in-play round every `INPLAY_EVERY_S` (3s: the first US page of each sport with a linked match in play, then
one batched Kalshi book read for all of them); a pre-match round for matches within `WINDOW_S` (6h) every `PRE_EVERY_S` (20s). US prices and Kalshi books in an
evaluation come from the same round; `us_age_s` records how much older the US price was than the Kalshi book (in play
usually ~1-2s; pre-match pages take longer).
Episode: a pair profitable at two evaluations in a row (no gap over 2.5 x the cadence). On the 2nd it is logged in
`arb_eps` and the US book is read once (`/book` with a random query param: otherwise the CDN serves it up to 30s old);
then both books are walked while each pair still pays. `last_ts` / `ticks` are updated until it ends.
Rate limits (the live traders come first): US calls at least `US_MIN_GAP_S` apart (~3/s, documented limit 25/s per IP);
book reads at most every 6s, a market every 30s, none within 3s of the price logger's own read. A US 429, or the price
logger's 429 count (pmus_status.limited) rising, pauses our US calls and doubles the gap. Kalshi meters tokens per IP
(600 a window; a batched book read costs 10) and the lag bot reads books from the same IP: our Kalshi calls are >= 0.5s
apart, pause whenever the headers show under half the budget left, and pause 60s after a 429.
Paused Kalshi markets (since Dec 3 2026): Kalshi pauses some markets mid-match (ITF especially) and the book then sits
frozen. In play, each episode records `k_book_age_s` (how long our reads saw Kalshi's top 3 levels a side unchanged) and,
when that is >= STALE_S (60s), `k_trade_age_s` from `/markets/trades` (50 tokens); `k_stale` = 1 when both are >= 60s
(or the tape can't be read). `--report` leaves stale episodes out. `--backfill-stale` flagged older rows from the trade
tape alone (book age NULL).
"""
from __future__ import annotations

import argparse
import logging
import math
import random
import re
import signal
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Sequence

import requests

from engine import kalshi_taker_fee
from kalshi_client import KALSHI_API_BASE, OrderBook, parse_orderbook
from matcher import NameMatcher
from polymarket_us import POLY_US_BASE

log = logging.getLogger("arb_logger")

K_RATE, US_RATE, REBATE_KEEP = 0.07, 0.0695, 0.30
CAP = 1000                 # contracts walked at most per episode (descriptive, not a trade size)
WINDOW_S = 6 * 3600.0      # pre-match: from 6h before the listed start
INPLAY_EVERY_S, PRE_EVERY_S, RELINK_S = 3.0, 20.0, 600.0
GAP_MULT = 2.5
US_MIN_GAP_S, K_MIN_GAP_S, MARKETS_GAP_S, K_RESERVE = 0.35, 0.5, 3.0, 0.5
BOOK_MIN_S, BOOK_PER_MARKET_S = 6.0, 30.0
THRESHOLD = 85.0
STALE_S = 60.0              # in play: Kalshi book unchanged and no Kalshi trade this long -> k_stale (paused market)

# group -> US sport slug, US seriesSlug prefixes (None = any), Kalshi series, three-way
GROUPS: dict[str, dict[str, Any]] = {
    "esports": dict(sport="esports", prefixes=("cs2", "dota", "lol", "league-of-legends", "valorant"),
                    series=["KXCS2GAME", "KXCSGOGAME", "KXDOTA2GAME", "KXLOLGAME", "KXVALORANTGAME"]),
    "tennis": dict(sport="tennis", prefixes=("atp-20", "wta-20", "itf-mens", "itf-womens", "atp-challenger", "wta-challenger"),
                   series=["KXATPMATCH", "KXWTAMATCH", "KXATPCHALLENGERMATCH", "KXCHALLENGERMATCH", "KXWTACHALLENGERMATCH",
                           "KXITFMATCH", "KXITFWMATCH"]),
    "nba": dict(sport="basketball", prefixes=("nba-",), series=["KXNBAGAME"]),
    "ncaamb": dict(sport="basketball", prefixes=("cbb-",), series=["KXNCAAMBGAME"]),
    "ncaawb": dict(sport="basketball", prefixes=("wcbb-",), series=["KXNCAAWBGAME"]),
    "nhl": dict(sport="ice-hockey", prefixes=("nhl-",), series=["KXNHLGAME"]),
    "nfl": dict(sport="football", prefixes=("nfl-",), series=["KXNFLGAME"]),
    "ncaaf": dict(sport="football", prefixes=("cfb-",), series=["KXNCAAFGAME"]),
    "soccer": dict(sport="soccer", prefixes=None, three_way=True,
                   series=["KXEPLGAME", "KXUCLGAME", "KXUELGAME", "KXUECLGAME", "KXLALIGAGAME", "KXBUNDESLIGAGAME",
                           "KXSERIEAGAME", "KXLIGUE1GAME", "KXMLSGAME", "KXLIGAMXGAME", "KXEFLCHAMPIONSHIPGAME", "KXEFLL1GAME",
                           "KXEFLL2GAME", "KXEFLCUPGAME", "KXFACUPGAME", "KXLIGAPORTUGALGAME", "KXEREDIVISIEGAME",
                           "KXSUPERLIGGAME", "KXBRASILEIROGAME", "KXSAUDIPLGAME", "KXSCOTTISHPREMGAME", "KXCOPADELREYGAME",
                           "KXCOPPAITALIAGAME", "KXDFBPOKALGAME", "KXCOUPEDEFRANCEGAME", "KXBELGIANPLGAME", "KXARGPREMDIVGAME",
                           "KXCZEFNLGAME", "KXCZEFLGAME", "KXBUNDESLIGA2GAME", "KXLALIGA2GAME", "KXSERIEBGAME", "KXLIGUE2GAME",
                           "KXSLGREECEGAME", "KXEKSTRAKLASAGAME", "KXDENSUPERLIGAGAME", "KXSWISSLEAGUEGAME", "KXAUTBUNDESGAME",
                           "KXCONMEBOLLIBGAME", "KXCONMEBOLSUDGAME", "KXAFCCLGAME", "KXKLEAGUEGAME", "KXJLEAGUEGAME",
                           "KXALEAGUEGAME", "KXCHNSLGAME", "KXHNLGAME", "KXSRBSLGAME", "KXROML1GAME", "KXUKRPLGAME"]),
}
US_TWO_WAY_TYPES = {"esports_match_winner", "tennis_match_winner", "basketball_team_full_game_winner",
                    "hockey_team_full_game_winner", "football_team_full_game_winner"}
US_SOCCER_TYPE = "soccer_team_full_time_winner"
MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}

SCHEMA = """
CREATE TABLE IF NOT EXISTS arb_eps (
    id INTEGER PRIMARY KEY, grp TEXT NOT NULL, league TEXT, us_event TEXT NOT NULL, k_event TEXT, title TEXT,
    outcome TEXT, k_ticker TEXT NOT NULL, k_side TEXT,         -- outcome X bought on Kalshi ('yes') or its complement ('no')
    us_market TEXT, us_leg TEXT,                               -- US leg: 'long_ask' or 'short_bid'
    phase TEXT, start_ts REAL, cadence_s REAL,
    first_ts REAL, ts REAL NOT NULL, last_ts REAL, ticks INTEGER,
    k_px REAL, k_size REAL, us_px REAL, us_age_s REAL, margin_reb REAL, margin_full REAL,
    read_status TEXT, read_ts REAL, read_ms REAL, cdn TEXT, book_ts TEXT,
    us_best_px REAL, us_best_size REAL, n_best REAL, profit_best_reb REAL, profit_best_full REAL,
    n_walk REAL, profit_walk_reb REAL, profit_walk_full REAL, still_there INTEGER,
    k_book_age_s REAL, k_trade_age_s REAL, k_stale INTEGER
);
CREATE INDEX IF NOT EXISTS idx_arb_eps_ts ON arb_eps (ts);
CREATE TABLE IF NOT EXISTS arb_links (
    us_event TEXT PRIMARY KEY, grp TEXT, league TEXT, k_event TEXT, title TEXT, start_ts REAL, method TEXT, score REAL,
    linked_ts REAL, k_mid0 TEXT, us_mid0 TEXT, us_rules TEXT, k_rules TEXT
);
CREATE TABLE IF NOT EXISTS arb_rejects (us_event TEXT PRIMARY KEY, grp TEXT, reason TEXT, best TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS arb_status (k TEXT PRIMARY KEY, v);
"""


# -- pricing --------------------------------------------------------------------------------------------------------

def us_fee_pc(p: float, keep: float) -> float:
    return keep * US_RATE * p * (1 - p)


def pair_margin(k_px: float, us_px: float, keep: float = REBATE_KEEP) -> float:
    """Profit per pair before Kalshi's $0.0001 rounding: $1 - both prices - both fees."""
    return 1 - k_px - us_px - K_RATE * k_px * (1 - k_px) - us_fee_pc(us_px, keep)


def k_fee(price: float, contracts: float) -> float:
    """Kalshi taker fee on one price level, rounded up to $0.0001 (engine.kalshi_taker_fee, allowing fractional counts)."""
    return kalshi_taker_fee(price, math.ceil(contracts - 1e-9)) if contracts >= 1 else K_RATE * contracts * price * (1 - price)


def walk(k_levels: Sequence[tuple[float, float]], us_levels: Sequence[tuple[float, float]], keep: float,
         best_only: bool = False, cap: float = CAP) -> tuple[float, float]:
    """Contracts and profit buying both books level by level while each pair still makes money.
    Levels are (price in our leg's terms, size), cheapest first. Kalshi's fee is charged per Kalshi level, rounded up."""
    if best_only:
        k_levels, us_levels = k_levels[:1], us_levels[:1]
    ki = ui = 0
    kleft = k_levels[0][1] if k_levels else 0.0
    uleft = us_levels[0][1] if us_levels else 0.0
    n = profit = 0.0
    fills: dict[float, float] = {}
    while ki < len(k_levels) and ui < len(us_levels) and n < cap:
        kp, up = k_levels[ki][0], us_levels[ui][0]
        if pair_margin(kp, up, keep) <= 0:
            break
        q = min(kleft, uleft, cap - n)
        n += q
        profit += q * (1 - kp - up - us_fee_pc(up, keep))
        fills[kp] = fills.get(kp, 0.0) + q
        kleft, uleft = kleft - q, uleft - q
        if kleft <= 1e-9:
            ki += 1
            kleft = k_levels[ki][1] if ki < len(k_levels) else 0.0
        if uleft <= 1e-9:
            ui += 1
            uleft = us_levels[ui][1] if ui < len(us_levels) else 0.0
    profit -= sum(k_fee(p, c) for p, c in fills.items())
    return round(n, 4), round(profit, 4)


def us_book_levels(book: dict[str, Any], leg: str) -> list[tuple[float, float]]:
    """Our leg's levels from a US /book payload, cheapest first, in our side's price terms."""
    d = book.get("marketData") or book
    lv = lambda rows: [(float(r["px"]["value"]), float(r["qty"])) for r in rows or []]
    if leg == "long_ask":
        return sorted(lv(d.get("offers")))
    return sorted((round(1 - p, 4), q) for p, q in lv(d.get("bids")))


def k_levels(ob: OrderBook, side: str) -> list[tuple[float, float]]:
    """Kalshi levels to buy YES (asks) or NO (1 - YES bids), cheapest first."""
    if side == "yes":
        return [(lv.price, float(lv.size)) for lv in ob.yes_asks]
    return sorted((round(1 - lv.price, 4), float(lv.size)) for lv in ob.yes_bids)


def other_leg(leg: str) -> str:
    return "short_bid" if leg == "long_ask" else "long_ask"


def leg_price(leg: str, bid: float | None, ask: float | None) -> float | None:
    if leg == "long_ask":
        return ask
    return None if bid is None else round(1 - bid, 4)


# -- Polymarket US events -------------------------------------------------------------------------------------------

@dataclass
class USOutcome:
    key: str                 # team abbreviation (lower case) or 'draw'
    names: list[str]
    market: str              # US market slug holding X
    x_leg: str               # how to buy X on that market: 'long_ask' or 'short_bid'


@dataclass
class USEvent:
    slug: str
    grp: str
    series: str
    title: str
    start_ts: float | None
    live: bool
    ended: bool
    day: date | None
    outcomes: list[USOutcome]
    quotes: dict[str, tuple[float | None, float | None]]     # market slug -> (long bid, long ask)
    rules: str = ""
    fetched_ts: float = 0.0


def _f(q: Any) -> float | None:
    try:
        v = float((q or {}).get("value"))
    except (TypeError, ValueError, AttributeError):
        return None
    return v if 0 < v < 1 else None


def _ts(s: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp() if s else None
    except ValueError:
        return None


def _names(side: dict[str, Any]) -> tuple[str, list[str]]:
    team = side.get("team") if isinstance(side.get("team"), dict) else (side.get("participant") if isinstance(side.get("participant"), dict) else {})
    names = [side.get("description"), team.get("name"), team.get("alias"), team.get("safeName")]
    out = []
    for n in names:
        if n and isinstance(n, str):
            out.append(n)
            if "," in n:                                  # tennis: "Last, First" -> "First Last"
                last, first = [x.strip() for x in n.split(",", 1)]
                out.append(f"{first} {last}")
            words = n.split()
            if len(words) >= 2 and team.get("league") in ("nba", "nhl", "nfl", "wnba"):
                out.append(" ".join(words[:-1]))          # "San Antonio Spurs" -> "San Antonio" (Kalshi labels cities)
    return str(team.get("abbreviation") or "").lower(), list(dict.fromkeys(out))


def group_of(sport: str, series: str) -> str | None:
    for g, cfg in GROUPS.items():
        if cfg["sport"] == sport and (cfg["prefixes"] is None or series.startswith(cfg["prefixes"])):
            return g
    return None


def parse_us_event(e: dict[str, Any], sport: str) -> USEvent | None:
    grp = group_of(sport, str(e.get("seriesSlug") or ""))
    if grp is None:
        return None
    m_day = re.search(r"(\d{4}-\d{2}-\d{2})$", str(e.get("slug") or ""))
    day = date.fromisoformat(m_day.group(1)) if m_day else None
    outcomes, quotes, rules = [], {}, ""
    markets = e.get("markets") or []
    if GROUPS[grp].get("three_way"):
        for m in markets:
            if m.get("sportsMarketType") != US_SOCCER_TYPE:
                continue
            slug = m.get("slug") or ""
            long = next((s for s in m.get("marketSides") or [] if s.get("long")), {})
            if slug.endswith("-draw"):
                key, names = "draw", ["Draw", "Tie"]
            else:
                key, names = _names(long)
                key = key or slug.rsplit("-", 1)[-1]
            outcomes.append(USOutcome(key, names, slug, "long_ask"))
            quotes[slug] = (_f(m.get("bestBidQuote")), _f(m.get("bestAskQuote")))
            rules = rules or m.get("description") or ""
        if len(outcomes) != 3 or sum(o.key == "draw" for o in outcomes) != 1:
            return None
    else:
        mw = [m for m in markets if m.get("sportsMarketType") in US_TWO_WAY_TYPES]
        if len(mw) != 1:
            return None
        m = mw[0]
        sides = m.get("marketSides") or []
        long = next((s for s in sides if s.get("long")), None)
        short = next((s for s in sides if not s.get("long")), None)
        if long is None or short is None:
            return None
        for side, leg in ((long, "long_ask"), (short, "short_bid")):
            key, names = _names(side)
            outcomes.append(USOutcome(key, names, m["slug"], leg))
        quotes[m["slug"]] = (_f(m.get("bestBidQuote")), _f(m.get("bestAskQuote")))
        rules = m.get("description") or ""
    return USEvent(str(e.get("slug")), grp, str(e.get("seriesSlug") or ""), str(e.get("title") or ""),
                   _ts(e.get("startTime") or e.get("startDate")), bool(e.get("live")), bool(e.get("ended")) or bool(e.get("closed")),
                   day, outcomes, quotes, rules)


# -- Kalshi events --------------------------------------------------------------------------------------------------

@dataclass
class KMarket:
    ticker: str
    label: str
    abbr: str


@dataclass
class KEvent:
    event_ticker: str
    series: str
    title: str
    day: date | None
    start_ts: float | None
    markets: list[KMarket]
    rules: str = ""


def kalshi_day(event_ticker: str) -> date | None:
    m = re.match(r"^[A-Z0-9]+-(\d{2})([A-Z]{3})(\d{2})", event_ticker)
    if not m or m.group(2) not in MONTHS:
        return None
    try:
        return date(2000 + int(m.group(1)), MONTHS[m.group(2)], int(m.group(3)))
    except ValueError:
        return None


def parse_k_event(e: dict[str, Any], series: str) -> KEvent | None:
    ms = [m for m in e.get("markets") or [] if (m.get("status") or "active") in ("active", "open", "initialized")]
    if len(ms) < 2:
        return None
    markets = [KMarket(m["ticker"], str(m.get("yes_sub_title") or m.get("subtitle") or ""), m["ticker"].rsplit("-", 1)[-1].lower())
               for m in ms]
    m0 = ms[0]
    rules = " ".join(x for x in (m0.get("rules_primary"), m0.get("rules_secondary")) if x)
    return KEvent(e["event_ticker"], series, str(e.get("title") or ""), kalshi_day(e["event_ticker"]),
                  _ts(m0.get("occurrence_datetime") or m0.get("expected_expiration_time")), markets, rules)


# -- linking --------------------------------------------------------------------------------------------------------

@dataclass
class Pair:
    outcome: USOutcome
    k_ticker: str
    k_label: str


@dataclass
class Link:
    us: USEvent
    k: KEvent
    pairs: list[Pair]
    method: str
    score: float


def team_score(o: USOutcome, km: KMarket, names: NameMatcher) -> tuple[float, str]:
    if o.key and km.abbr and o.key == km.abbr:
        return 100.0, "abbr"
    return max((names.score(n, km.label) for n in o.names), default=0.0), "name"


def link_group(us_events: Iterable[USEvent], k_events: Iterable[KEvent], names: NameMatcher | None = None,
               threshold: float = THRESHOLD) -> tuple[list[Link], dict[str, tuple[str, str]]]:
    """Link one group's US events to Kalshi events. Returns links and {us slug: (reason, best candidate)}."""
    names = names or NameMatcher()
    k_events = list(k_events)
    proposed: list[Link] = []
    rejects: dict[str, tuple[str, str]] = {}
    for u in us_events:
        teams = [o for o in u.outcomes if o.key != "draw"]
        draw = next((o for o in u.outcomes if o.key == "draw"), None)
        cands: list[Link] = []
        best = (0.0, "")
        for k in k_events:
            if u.day and k.day and abs((u.day - k.day).days) > 1:
                continue
            ties = [m for m in k.markets if m.abbr == "tie" or m.label.lower() in ("tie", "draw")]
            km = [m for m in k.markets if m not in ties]
            if len(km) != 2 or len(teams) != 2 or (draw is None) != (not ties) or len(ties) > 1:
                continue
            s00, m00 = team_score(teams[0], km[0], names)
            s11, m11 = team_score(teams[1], km[1], names)
            s01, m01 = team_score(teams[0], km[1], names)
            s10, m10 = team_score(teams[1], km[0], names)
            straight, swapped = min(s00, s11), min(s01, s10)
            if swapped > straight:
                score, other, order, meth = swapped, straight, (km[1], km[0]), {m01, m10}
            else:
                score, other, order, meth = straight, swapped, (km[0], km[1]), {m00, m11}
            if score > best[0]:
                best = (score, k.event_ticker)
            if score < threshold or other >= threshold:
                continue
            pairs = [Pair(teams[0], order[0].ticker, order[0].label), Pair(teams[1], order[1].ticker, order[1].label)]
            if draw is not None:
                pairs.append(Pair(draw, ties[0].ticker, ties[0].label))
            cands.append(Link(u, k, pairs, "+".join(sorted(meth)), score))
        if len(cands) == 1:
            proposed.append(cands[0])
        else:
            rejects[u.slug] = ("ambiguous" if cands else "no_match", ",".join(c.k.event_ticker for c in cands) or best[1])
    claims: dict[str, list[Link]] = {}
    for l in proposed:
        claims.setdefault(l.k.event_ticker, []).append(l)
    links = []
    for kt, group in claims.items():
        if len(group) == 1:
            links.append(group[0])
        else:
            for l in group:
                rejects[l.us.slug] = ("kalshi_event_contested", kt)
    return links, rejects


# -- database -------------------------------------------------------------------------------------------------------

class ArbDB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(arb_eps)")}
        with self.conn:
            for col, typ in (("k_book_age_s", "REAL"), ("k_trade_age_s", "REAL"), ("k_stale", "INTEGER")):
                if col not in have:
                    self.conn.execute(f"ALTER TABLE arb_eps ADD COLUMN {col} {typ}")

    def insert(self, table: str, row: dict, replace: bool = False) -> int:
        verb = "INSERT OR REPLACE" if replace else "INSERT"
        with self.conn:
            cur = self.conn.execute(f"{verb} INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
        return int(cur.lastrowid)

    def has_link(self, us_event: str) -> bool:
        return self.conn.execute("SELECT 1 FROM arb_links WHERE us_event=?", (us_event,)).fetchone() is not None

    def update(self, table: str, where: str, args: Sequence, **kv: Any) -> None:
        with self.conn:
            self.conn.execute(f"UPDATE {table} SET {','.join(k + '=?' for k in kv)} WHERE {where}", [*kv.values(), *args])

    def status(self, **kv: Any) -> None:
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO arb_status VALUES (?, ?)", list(kv.items()))

    def close(self) -> None:
        self.conn.close()


def ro(path: str) -> sqlite3.Connection:
    """Read-only connection to another process's database (WAL: never blocks its writer). The caller must close it:
    `with sqlite3.connect(...)` only commits, it doesn't close (the first version leaked ~1,000 fds in an hour)."""
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)


# -- the logger -----------------------------------------------------------------------------------------------------

class Throttle:
    def __init__(self, gap_s: float, wall: Callable[[], float], sleep: Callable[[float], None]):
        self.gap, self.wall, self.sleep, self.last, self.pause_until = gap_s, wall, sleep, -1e18, -1e18

    def ready(self) -> bool:
        return self.wall() >= self.pause_until

    def wait(self) -> None:
        d = self.gap - (self.wall() - self.last)
        if d > 0:
            self.sleep(d)
        self.last = self.wall()


class ArbLogger:
    def __init__(self, db: ArbDB, pmus_db: str | None = None, k_session: requests.Session | None = None,
                 session: requests.Session | None = None, groups: Sequence[str] = tuple(GROUPS),
                 wall: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep):
        self.db, self.pmus_path = db, pmus_db
        self.k_session = k_session or requests.Session()
        self.session = session or requests.Session()
        self.groups = list(groups)
        self.sports = sorted({GROUPS[g]["sport"] for g in self.groups})
        self.wall, self.sleep = wall, sleep
        self.us_gate = Throttle(US_MIN_GAP_S, wall, sleep)
        self.k_gate = Throttle(K_MIN_GAP_S, wall, sleep)
        self.names = NameMatcher()
        self.k_events: dict[str, dict[str, KEvent]] = {}      # series -> event ticker -> event
        self.us_events: dict[str, USEvent] = {}               # slug -> latest
        self.links: dict[str, Link] = {}                      # US slug -> link
        self._relinked = -1e18
        self._last: dict[str, float] = {}                     # phase -> last round
        self._book_last, self._book_market = -1e18, {}
        self._book_cache: dict[str, tuple] = {}
        self._pmus_limited0: int | None = None
        self._pmus_conn: sqlite3.Connection | None = None
        self._pmus_checked = -1e18
        self.streak: dict[tuple, dict] = {}
        self._k_seen: dict[str, tuple] = {}                   # Kalshi ticker -> (top of book, unchanged since)
        self.calls = {"us": 0, "kalshi": 0, "book": 0}
        self.episodes = self.limited = self.errors = self.rounds = 0

    # -- inputs ---------------------------------------------------------------------------------------------------
    def us_get(self, path: str, **params: Any) -> Any:
        if not self.us_gate.ready():
            raise RuntimeError("US calls paused")
        self.us_gate.wait()
        self.calls["us"] += 1
        r = self.session.get(POLY_US_BASE + path, params=params, timeout=10)
        if r.status_code == 429:
            self.us_backoff(r.headers.get("Retry-After"))
        r.raise_for_status()
        return r.json()

    def us_backoff(self, retry_after: Any = None, minimum: float = 60.0) -> None:
        self.limited += 1
        try:
            wait = float(retry_after or 10)
        except (TypeError, ValueError):
            wait = 10.0
        self.us_gate.pause_until = self.wall() + max(minimum, 2 * wait)
        self.us_gate.gap = min(self.us_gate.gap * 2, 3.0)
        log.warning("Polymarket US rate limit: pausing US calls %.0fs, gap now %.2fs",
                    self.us_gate.pause_until - self.wall(), self.us_gate.gap)

    def pmus_conn(self) -> sqlite3.Connection:
        """One read-only connection to pmus.db for the life of the process."""
        if self._pmus_conn is None:
            self._pmus_conn = ro(self.pmus_path)
        return self._pmus_conn

    def close_ro(self) -> None:
        if self._pmus_conn is not None:
            self._pmus_conn.close()
            self._pmus_conn = None

    def check_pmus_logger(self) -> None:
        """Back off if the price logger (and live trader) started seeing 429s after we started."""
        now = self.wall()
        if not self.pmus_path or now - self._pmus_checked < 60:
            return
        self._pmus_checked = now
        try:
            row = self.pmus_conn().execute("SELECT limited FROM pmus_status").fetchone()
        except sqlite3.Error:
            return
        if not row or row[0] is None:
            return
        lim = int(row[0])
        if self._pmus_limited0 is None or lim < self._pmus_limited0:     # first look, or the logger restarted
            self._pmus_limited0 = lim
        elif lim > self._pmus_limited0:
            self._pmus_limited0 = lim
            log.warning("price logger saw a 429: backing off")
            self.us_backoff(minimum=300.0)

    def us_logger_read_recently(self, within_s: float = 3.0) -> bool:
        if not self.pmus_path:
            return False
        try:
            r = self.pmus_conn().execute("SELECT MAX(ts) FROM pmus_sizes WHERE ts > ?", (self.wall() - within_s,)).fetchone()
        except sqlite3.Error:
            return False
        return bool(r and r[0])

    def us_page(self, sport: str, offset: int) -> list[USEvent]:
        evs = self.us_get(f"/v2/sports/{sport}/events", limit=100, offset=offset).get("events") or []
        out = []
        for e in evs:
            u = parse_us_event(e, sport)
            if u is not None and u.grp in self.groups:
                u.fetched_ts = self.wall()
                self.us_events[u.slug] = u
                out.append(u)
        self._page_len = len(evs)
        return out

    def us_fetch(self, sport: str, until_ts: float | None, live_only: bool = False) -> list[USEvent]:
        """Live events come first, then by start time: page until past `until_ts` (or the last live one)."""
        out, offset = [], 0
        while True:
            page = self.us_page(sport, offset)
            out += page
            if self._page_len < 100 or offset >= 3000:
                break
            if live_only and not all(u.live for u in page):
                break
            if not live_only and until_ts is not None and page and all((u.start_ts or 0) > until_ts for u in page[-5:]):
                break
            offset += 100
        return out

    def k_get(self, path: str, **params: Any) -> Any:
        """Public Kalshi GET. Kalshi meters tokens per IP (600; /markets/orderbooks costs 10, /events 50) and the lag bot
        shares this IP, so pause whenever the headers say under half the budget is left, and 60s after a 429."""
        if not self.k_gate.ready():
            raise RuntimeError("Kalshi calls paused")
        self.k_gate.wait()
        self.calls["kalshi"] += 1
        r = self.k_session.get(KALSHI_API_BASE + path, params={k: v for k, v in params.items() if v is not None}, timeout=10)
        h = {k.lower(): v for k, v in (r.headers or {}).items()}
        try:
            left, limit = float(h["x-ratelimit-remaining"]), float(h["x-ratelimit-limit"])
            if left < K_RESERVE * limit:
                self.k_gate.pause_until = self.wall() + float(h.get("x-ratelimit-reset") or 5) + 1
        except (KeyError, ValueError):
            pass
        if r.status_code == 429:
            self.limited += 1
            self.k_gate.pause_until = self.wall() + 60
            log.warning("Kalshi rate limit: pausing Kalshi calls 60s")
        r.raise_for_status()
        return r.json()

    def k_fetch_events(self) -> bool:
        """Open match-winner markets per series via /markets (cheaper than /events with nested markets), grouped by event.
        Returns False if a pause cut it short (what was fetched is kept)."""
        for g in self.groups:
            for s in GROUPS[g]["series"]:
                if not self.k_gate.ready():
                    return False
                try:
                    self.sleep(max(0.0, MARKETS_GAP_S - (self.wall() - self.k_gate.last)))
                    ms, cursor = [], None
                    for _ in range(5):
                        d = self.k_get("/markets", series_ticker=s, status="open", limit=1000, cursor=cursor)
                        ms += d.get("markets") or []
                        cursor = d.get("cursor")
                        if not cursor:
                            break
                except Exception as exc:  # noqa: BLE001 - keep what we had
                    self.errors += 1
                    log.warning("Kalshi markets %s failed: %s", s, str(exc)[:120])
                    continue
                by: dict[str, list] = {}
                for m in ms:
                    by.setdefault(m.get("event_ticker") or m["ticker"].rsplit("-", 1)[0], []).append(m)
                parsed = {e.event_ticker: e for e in (parse_k_event({"event_ticker": et, "markets": x}, s) for et, x in by.items())
                          if e is not None}
                if parsed or s not in self.k_events:
                    self.k_events[s] = parsed
        return True

    def k_books(self, tickers: Sequence[str]) -> dict[str, OrderBook]:
        out: dict[str, OrderBook] = {}
        for i in range(0, len(tickers), 100):
            try:
                d = self.k_get("/markets/orderbooks", tickers=list(tickers[i:i + 100]))   # repeated param, not joined
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                log.debug("Kalshi books failed: %s", str(exc)[:120])
                break
            for row in d.get("orderbooks") or []:
                out[row["ticker"]] = parse_orderbook(row["ticker"], row)
        return out

    # -- linking --------------------------------------------------------------------------------------------------
    def relink(self) -> None:
        now = self.wall()
        self._relinked = now
        if not self.k_fetch_events():                 # paused by a Kalshi 429: link what we have, retry in ~90s
            self._relinked = now - RELINK_S + 90
        for sport in self.sports:
            try:
                self.us_fetch(sport, now + WINDOW_S + 3600)
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                log.warning("US %s list failed: %s", sport, str(exc)[:120])
        links: dict[str, Link] = {}
        for g in self.groups:
            us = [u for u in self.us_events.values() if u.grp == g and not u.ended
                  and (u.start_ts is None or u.start_ts > now - 12 * 3600)]
            ks = [k for s in GROUPS[g]["series"] for k in self.k_events.get(s, {}).values()]
            got, rej = link_group(us, ks, self.names)
            for l in got:
                links[l.us.slug] = l
                if not self.db.has_link(l.us.slug):
                    self.db.insert("arb_links", dict(us_event=l.us.slug, grp=g, league=l.us.series, k_event=l.k.event_ticker,
                                                     title=l.us.title, start_ts=l.us.start_ts, method=l.method, score=l.score,
                                                     linked_ts=now, us_rules=l.us.rules, k_rules=l.k.rules), replace=True)
            for slug, (reason, best) in rej.items():
                u = self.us_events[slug]
                if u.start_ts and now - WINDOW_S < u.start_ts < now + WINDOW_S:   # only rejections that matter now
                    self.db.insert("arb_rejects", dict(us_event=slug, grp=g, reason=reason, best=best, ts=now), replace=True)
        self.links = links
        self.us_events = {s: u for s, u in self.us_events.items() if not u.ended and (u.start_ts or now) > now - 12 * 3600}
        log.info("linked %d events: %s", len(links),
                 {g: sum(l.us.grp == g for l in links.values()) for g in self.groups})

    # -- one cycle ------------------------------------------------------------------------------------------------
    def phase_of(self, u: USEvent, now: float) -> str:
        return "in_play" if u.live or (u.start_ts is not None and u.start_ts <= now) else "pre_match"

    def sports_with(self, phase: str, now: float) -> list[str]:
        return sorted({GROUPS[l.us.grp]["sport"] for l in self.links.values() if self.phase_of(l.us, now) == phase
                       and (phase == "in_play" or (l.us.start_ts or 0) <= now + WINDOW_S)})

    def cycle(self, phase: str) -> int:
        """One round: each sport's US list (in play: the first page(s); pre-match: up to the window), then one batched
        Kalshi book read for every linked market in that phase, then evaluate."""
        now = self.wall()
        self._last[phase] = now
        self.rounds += 1
        evs: list[USEvent] = []
        for sport in self.sports_with(phase, now):
            fetched = self.us_fetch(sport, None, live_only=True) if phase == "in_play" else self.us_fetch(sport, now + WINDOW_S)
            t = self.wall()
            evs += [u for u in fetched if u.slug in self.links and not u.ended and self.phase_of(u, t) == phase
                    and (phase == "in_play" or (u.start_ts or 0) <= t + WINDOW_S)]
        if not evs:
            return 0
        books = self.k_books([p.k_ticker for u in evs for p in self.links[u.slug].pairs])
        self.note_books(books, self.wall())
        cadence = INPLAY_EVERY_S if phase == "in_play" else PRE_EVERY_S
        return sum(self.evaluate(u, books, phase, cadence) for u in evs)

    def note_books(self, books: dict[str, OrderBook], now: float) -> None:
        """Remember since when each Kalshi book's top 3 levels a side have been unchanged (as our reads saw them)."""
        for t, ob in books.items():
            sig = (tuple((lv.price, float(lv.size)) for lv in ob.yes_bids[:3]), tuple((lv.price, float(lv.size)) for lv in ob.yes_asks[:3]))
            seen = self._k_seen.get(t)
            if seen is None or seen[0] != sig:
                self._k_seen[t] = (sig, now)

    def k_last_trade_age(self, ticker: str, now: float) -> float | None:
        """Seconds since the market's last Kalshi trade (public /markets/trades, 50 tokens), None if unknown."""
        try:
            tr = (self.k_get("/markets/trades", ticker=ticker, limit=1).get("trades") or [])
        except Exception as exc:  # noqa: BLE001
            self.errors += 1
            log.debug("Kalshi trades failed: %s", str(exc)[:120])
            return None
        if not tr:
            return 1e9
        t = _ts(tr[0].get("created_time"))
        return None if t is None else round(now - t, 1)

    def staleness(self, ticker: str, phase: str, now: float) -> dict:
        """In play only: a Kalshi book unchanged for STALE_S with no trade for STALE_S is a paused market showing a frozen
        book (Dec 3 2026: two ITF matches were 76% of the tennis 'profit' that way). Trades are read only when the book
        is old enough to matter. An unreadable trade tape counts as stale."""
        seen = self._k_seen.get(ticker)
        age = None if seen is None else round(now - seen[1], 1)
        if phase != "in_play" or age is None:
            return {"k_book_age_s": age}
        if age < STALE_S:
            return {"k_book_age_s": age, "k_stale": 0}
        tage = self.k_last_trade_age(ticker, now)
        return {"k_book_age_s": age, "k_trade_age_s": tage, "k_stale": int(tage is None or tage >= STALE_S)}

    def evaluate(self, u: USEvent, books: dict[str, OrderBook], phase: str, cadence: float) -> int:
        l = self.links[u.slug]
        l.us = u
        now = self.wall()
        new = 0
        first_look = not self.db.conn.execute("SELECT k_mid0 FROM arb_links WHERE us_event=? AND k_mid0 IS NOT NULL",
                                              (u.slug,)).fetchone()
        mids_k, mids_u = [], []
        for p in l.pairs:
            ob = books.get(p.k_ticker)
            bid, ask = u.quotes.get(p.outcome.market, (None, None))
            x_px = leg_price(p.outcome.x_leg, bid, ask)
            notx_px = leg_price(other_leg(p.outcome.x_leg), bid, ask)
            if first_look:
                km = (ob.best_ask + ob.best_bid) / 2 if ob is not None and ob.best_ask and ob.best_bid else None
                um = (x_px + (1 - notx_px)) / 2 if x_px is not None and notx_px is not None else None
                mids_k.append(f"{p.outcome.key}:{km:.3f}" if km is not None else f"{p.outcome.key}:-")
                mids_u.append(f"{p.outcome.key}:{um:.3f}" if um is not None else f"{p.outcome.key}:-")
            for k_side, us_leg_, us_px in (("yes", other_leg(p.outcome.x_leg), notx_px), ("no", p.outcome.x_leg, x_px)):
                lv = k_levels(ob, k_side) if ob is not None else []
                ok = bool(lv) and us_px is not None and 0 < us_px < 1 and lv[0][1] >= 1 and pair_margin(lv[0][0], us_px) > 0
                key = (u.slug, p.outcome.key, k_side)
                st = self.streak.get(key)
                if st and now - st["last"] > GAP_MULT * cadence:
                    self.close(key)
                    st = None
                if not ok:
                    self.close(key)
                    continue
                if st is None:
                    self.streak[key] = {"first": now, "last": now, "n": 1, "cadence": cadence}
                    continue
                st["last"], st["n"] = now, st["n"] + 1
                if st["n"] == 2:
                    st["id"] = self.open_episode(l, p, k_side, us_leg_, us_px, lv, phase, st)
                    new += 1
                elif st["n"] % 20 == 0 and st.get("id"):
                    self.db.update("arb_eps", "id=?", [st["id"]], last_ts=st["last"], ticks=st["n"])
        if first_look and any(not m.endswith(":-") for m in mids_k):     # only once Kalshi prices came back
            self.db.update("arb_links", "us_event=?", [u.slug], k_mid0=" ".join(mids_k), us_mid0=" ".join(mids_u))
        return new

    def close(self, key: tuple) -> None:
        st = self.streak.pop(key, None)
        if st and st.get("id"):
            self.db.update("arb_eps", "id=?", [st["id"]], last_ts=st["last"], ticks=st["n"])

    def sweep(self) -> None:
        now = self.wall()
        for key in [k for k, st in self.streak.items() if now - st["last"] > GAP_MULT * st["cadence"]]:
            self.close(key)

    def open_episode(self, l: Link, p: Pair, k_side: str, leg: str, us_px: float, lv: list[tuple[float, float]],
                     phase: str, st: dict) -> int:
        self.episodes += 1
        row = dict(grp=l.us.grp, league=l.us.series, us_event=l.us.slug, k_event=l.k.event_ticker, title=l.us.title,
                   outcome=p.outcome.key, k_ticker=p.k_ticker, k_side=k_side, us_market=p.outcome.market, us_leg=leg,
                   phase=phase, start_ts=l.us.start_ts, cadence_s=st["cadence"], first_ts=st["first"], ts=st["last"],
                   last_ts=st["last"], ticks=st["n"], k_px=lv[0][0], k_size=lv[0][1], us_px=us_px,
                   us_age_s=round(st["last"] - l.us.fetched_ts, 2),
                   margin_reb=round(pair_margin(lv[0][0], us_px), 5), margin_full=round(pair_margin(lv[0][0], us_px, 1.0), 5))
        row.update(self.staleness(p.k_ticker, phase, self.wall()))
        row.update(self.read_depth(p.outcome.market, leg, us_px, lv))
        return self.db.insert("arb_eps", row)

    def read_depth(self, market: str, leg: str, px: float, lv: list[tuple[float, float]]) -> dict:
        now = self.wall()
        cached = self._book_cache.get(market)
        if cached and now - cached[0] < 2.0:          # the other orientation on the same US leg/market, same round
            return self.depth(cached[1], cached[2], cached[0], cached[3], leg, px, lv, reused=True)
        if not self.us_gate.ready():
            return {"read_status": "limited"}
        if now - self._book_last < BOOK_MIN_S or now - self._book_market.get(market, -1e18) < BOOK_PER_MARKET_S:
            return {"read_status": "rate"}
        if self.us_logger_read_recently():
            return {"read_status": "recent"}
        self._book_last = self._book_market[market] = now
        t0 = time.monotonic()
        try:
            self.us_gate.wait()
            self.calls["book"] += 1
            r = self.session.get(f"{POLY_US_BASE}/v1/markets/{market}/book", params={"_": f"{random.random():.12f}"}, timeout=5)
            if r.status_code == 429:
                self.us_backoff(r.headers.get("Retry-After"))
                return {"read_status": "error:429", "read_ts": now}
            r.raise_for_status()
            book = r.json()
        except Exception as exc:  # noqa: BLE001 - a bad read must not stop the log
            self.errors += 1
            return {"read_status": f"error:{str(exc)[:80]}", "read_ts": now}
        ms = round(1000 * (time.monotonic() - t0), 1)
        self._book_cache[market] = (now, book, r.headers.get("cf-cache-status"), ms)
        return self.depth(book, r.headers.get("cf-cache-status"), now, ms, leg, px, lv)

    @staticmethod
    def depth(book: dict, cdn: str | None, read_ts: float, ms: float, leg: str, px: float, lv: list[tuple[float, float]],
              reused: bool = False) -> dict:
        levels = us_book_levels(book, leg)
        n_best, p_best = walk(lv, levels, REBATE_KEEP, best_only=True)
        _, p_best_full = walk(lv, levels, 1.0, best_only=True)
        n_walk, p_walk = walk(lv, levels, REBATE_KEEP)
        _, p_walk_full = walk(lv, levels, 1.0)
        d = book.get("marketData") or book
        return dict(read_status="reused" if reused else "ok", read_ts=read_ts, read_ms=ms, cdn=cdn, book_ts=d.get("transactTime"),
                    us_best_px=levels[0][0] if levels else None, us_best_size=levels[0][1] if levels else None,
                    n_best=n_best, profit_best_reb=p_best, profit_best_full=p_best_full, n_walk=n_walk,
                    profit_walk_reb=p_walk, profit_walk_full=p_walk_full,
                    still_there=int(bool(levels) and levels[0][0] <= px + 1e-9))

    # -- loop -----------------------------------------------------------------------------------------------------
    def due(self) -> str | None:
        now = self.wall()
        jobs = [(ph, every) for ph, every in (("in_play", INPLAY_EVERY_S), ("pre_match", PRE_EVERY_S)) if self.sports_with(ph, now)]
        late = [(now - self._last.get(ph, -1e18) - every, ph) for ph, every in jobs if now - self._last.get(ph, -1e18) >= every]
        return max(late)[1] if late else None

    def heartbeat(self, note: str = "") -> None:
        self.db.status(updated_ts=self.wall(), linked=len(self.links), episodes=self.episodes, ticks=self.rounds,
                       reads=self.calls["book"], us_calls=self.calls["us"],
                       kalshi_calls=self.calls["kalshi"], book_reads=self.calls["book"], limited=self.limited,
                       errors=self.errors, us_gap=self.us_gate.gap, note=note)

    def step(self) -> None:
        if self.wall() - self._relinked >= RELINK_S:
            self.relink()
        self.check_pmus_logger()
        job = self.due()
        if job and self.us_gate.ready():
            self.cycle(job)
        self.sweep()

    def run(self, seconds: float) -> None:
        end = self.wall() + seconds
        beat = -1e18
        self.heartbeat("starting")
        while self.wall() < end:
            t = self.wall()
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001
                self.errors += 1
                if self.errors <= 10 or self.errors % 100 == 0:
                    log.warning("step failed (%d so far): %s", self.errors, str(exc)[:200])
            if t - beat >= 30:
                beat = t
                self.heartbeat()
            self.sleep(max(0.05, 0.3 - (self.wall() - t)))
        for key in list(self.streak):
            self.close(key)


def last_print_before(prints: list[float], t: float) -> float | None:
    import bisect
    i = bisect.bisect_right(prints, t) - 1
    return None if i < 0 else prints[i]


def backfill_stale(db_path: str, session: requests.Session | None = None, sleep: Callable[[float], None] = time.sleep) -> int:
    """One-off for in-play episodes logged before the flag: k_trade_age_s from Kalshi's public trade tape (the book's age
    can't be recovered, so k_book_age_s stays NULL) and k_stale = no Kalshi trade for STALE_S before the episode.
    Returns episodes updated. Run once; safe to rerun (only NULL k_stale rows)."""
    session = session or requests.Session()
    db = ArbDB(db_path)
    try:
        rows = db.conn.execute("SELECT id, k_ticker, ts FROM arb_eps WHERE phase='in_play' AND k_stale IS NULL").fetchall()
        by: dict[str, list[tuple[int, float]]] = {}
        for i, t, ts in rows:
            by.setdefault(t, []).append((i, ts))
        n = 0
        for ticker, eps in by.items():
            lo, hi = int(min(ts for _, ts in eps) - 6 * 3600), int(max(ts for _, ts in eps) + 1)
            prints, cursor = [], None
            for _ in range(50):
                for attempt in range(6):
                    r = session.get(KALSHI_API_BASE + "/markets/trades", params={k: v for k, v in dict(
                        ticker=ticker, min_ts=lo, max_ts=hi, limit=1000, cursor=cursor).items() if v is not None}, timeout=15)
                    if r.status_code != 429:
                        break
                    sleep(5 + 5 * attempt)
                r.raise_for_status()
                j = r.json()
                prints += [x for x in (_ts(t.get("created_time")) for t in j.get("trades") or []) if x is not None]
                cursor = j.get("cursor")
                sleep(1.0)
                if not cursor:
                    break
            prints.sort()
            upd = []
            for i, ts in eps:
                last = last_print_before(prints, ts)
                age = None if last is None else round(ts - last, 1)
                upd.append((age, int(age is None or age >= STALE_S), i))
            with db.conn:
                db.conn.executemany("UPDATE arb_eps SET k_trade_age_s=?, k_stale=? WHERE id=?", upd)
            n += len(upd)
        return n
    finally:
        db.close()


def report(db_path: str, since_ts: float = 0.0) -> str:
    """Per group and phase. Two-way Kalshi YES A and Kalshi NO B against the same US leg in the same round are one
    opportunity (they compete for the same US contracts): counted once, keeping the better one."""
    import pandas as pd
    from contextlib import closing
    with closing(ro(db_path)) as c:
        e = pd.read_sql_query("SELECT * FROM arb_eps WHERE ts >= ?", c, params=[since_ts])
        links = pd.read_sql_query("SELECT grp, COUNT(*) n FROM arb_links GROUP BY grp", c)
    out = [f"links so far: {dict(zip(links.grp, links.n))}"]
    if e.empty:
        return "\n".join(out + ["no episodes yet"])
    e["best"] = e.profit_best_reb.fillna(-1)
    e = e.sort_values("best", ascending=False).drop_duplicates(["us_event", "us_market", "us_leg", "ts"])
    days = max((e.ts.max() - e.ts.min()) / 86400, 1 / 24)
    out.append(f"{days:.2f} days, {len(e)} episodes (equivalent orientations merged) on {e.us_event.nunique()} events")
    stale = e["k_stale"].fillna(0).astype(int) == 1 if "k_stale" in e else pd.Series(False, index=e.index)
    if stale.any():
        out.append(f"left out: {int(stale.sum())} in-play episodes on a paused Kalshi market (book unchanged and no trade for "
                   f"{STALE_S:.0f}s+), ${e.loc[stale, 'profit_walk_reb'].fillna(0).sum():.2f} of walked profit")
    e = e[~stale]
    out.append("group    phase      eps/day events  margin  dur(s)  read  US size  $best/ep  $walk/ep  =>$/day best / walk / walk full fee")
    for (g, ph), x in e.groupby(["grp", "phase"]):
        ok = x[x.read_status.isin(["ok", "reused"])]
        per = len(x) / days
        line = (f"{g:8s} {ph:9s} {per:8.1f} {x.us_event.nunique():6d} {100*x.margin_reb.median():5.2f}c"
                f" {(x.last_ts - x.first_ts).median():7.0f} {len(ok):5d}")
        if len(ok):
            line += (f" {ok.us_best_size.median():8.0f} {ok.profit_best_reb.mean():9.3f} {ok.profit_walk_reb.mean():9.3f}"
                     f"   {ok.profit_best_reb.mean()*per:6.0f} / {ok.profit_walk_reb.mean()*per:6.0f} / {ok.profit_walk_full.mean()*per:6.0f}")
        out.append(line)
    out.append("$/day = mean per read episode x episodes a day: an upper bound (both legs at once, no competition).")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", default="arb.db")
    p.add_argument("--pmus-db", default="pmus.db")
    p.add_argument("--seconds", type=float, default=3600)
    p.add_argument("--groups", nargs="*", default=list(GROUPS))
    p.add_argument("--lag-db", help="unused (kept so the old service line still starts)")
    p.add_argument("--report", action="store_true")
    p.add_argument("--backfill-stale", action="store_true", help="flag paused-Kalshi episodes logged before Dec 3 2026")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.backfill_stale:
        print(f"back-filled {backfill_stale(args.db)} episodes")
        print(report(args.db))
        return 0
    if args.report:
        print(report(args.db))
        return 0
    db = ArbDB(args.db)
    lg = ArbLogger(db, args.pmus_db, groups=args.groups)

    def stop(*_: Any) -> None:
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        lg.run(args.seconds)
    except KeyboardInterrupt:
        pass
    lg.heartbeat("stopped")
    lg.close_ro()
    db.close()
    print(report(args.db))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
