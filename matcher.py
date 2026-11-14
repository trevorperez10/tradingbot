"""Esports entity resolution: link sharp-book events to Kalshi markets.

A bad link means trading the wrong side of a market, so this module is built
to refuse when it isn't sure:

* Names are normalized (accents, case, punctuation, "Team"/"Esports"/"Gaming"
  filler) and resolved through an alias table ("C9" -> Cloud9, "NAVI" ->
  Natus Vincere). Known-different teams never fuzzy-match each other.
* Roster qualifiers must agree exactly: "T1" never matches "T1 Academy", and
  "MOUZ" never matches "MOUZ NXT".
* Short names (<= 3 chars, e.g. "T1", "TL", "KT") match only exactly or via
  alias, never fuzzily.
* An event matches only if *both* teams clear the threshold, the swapped
  orientation does not also clear it, the game agrees when both sides know it,
  and start times agree when both sides have them. Exactly one candidate must
  survive, and no Kalshi event may be claimed by two sharp events.

Scores run 0-100. The default threshold is 85.
"""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from rapidfuzz import fuzz

from games import detect_game  # noqa: F401  (re-exported)
from kalshi_client import KalshiEvent, KalshiMarket, KalshiOutcome  # noqa: F401
from odds_client import SharpMarket

DEFAULT_THRESHOLD = 85.0
SHORT_NAME_LEN = 3

# Filler words dropped before comparing ("Team Liquid" == "Liquid").
STRIP_TOKENS = frozenset({"team", "esports", "esport", "gaming", "club", "the", "org"})

# Roster qualifiers: names must carry exactly the same set to match.
QUALIFIERS = frozenset({
    "academy", "challengers", "talent", "nxt", "next", "bee", "ares", "rising", "youth",
    "junior", "jr", "female", "fem", "fe", "blue", "red", "white", "b", "ii", "2",
})

# canonical id -> aliases. The canonical id also counts as an alias.
# Short aliases are fine here because alias hits are exact, never fuzzy.
DEFAULT_ALIASES: dict[str, list[str]] = {
    "cloud9": ["Cloud9", "Cloud 9", "C9"],
    "liquid": ["Team Liquid", "TL"],
    "t1": ["T1", "SK Telecom T1", "SKT T1", "SKT"],
    "geng": ["Gen.G", "GenG", "Gen G", "GEN"],
    "g2": ["G2", "G2 Esports"],
    "fnatic": ["Fnatic", "FNC"],
    "navi": ["Natus Vincere", "NAVI", "Na'Vi"],
    "faze": ["FaZe Clan", "FaZe"],
    "vitality": ["Team Vitality", "Vitality", "VIT"],
    "mouz": ["MOUZ", "mousesports"],
    "spirit": ["Team Spirit", "Spirit"],
    "virtuspro": ["Virtus.pro", "Virtus Pro", "VP"],
    "100thieves": ["100 Thieves", "100T"],
    "eg": ["Evil Geniuses", "EG"],
    "nrg": ["NRG", "NRG Esports"],
    "sentinels": ["Sentinels", "SEN"],
    "furia": ["FURIA", "FURIA Esports"],
    "heroic": ["Heroic"],
    "astralis": ["Astralis"],
    "ence": ["ENCE"],
    "nip": ["Ninjas in Pyjamas", "NIP"],
    "complexity": ["Complexity", "Complexity Gaming", "COL"],
    "mongolz": ["The MongolZ", "MongolZ", "TheMongolz"],
    "eternalfire": ["Eternal Fire", "EF"],
    "big": ["BIG"],
    "loud": ["LOUD"],
    "leviatan": ["Leviatán", "Leviatan", "LEV"],
    "paperrex": ["Paper Rex", "PRX"],
    "drx": ["DRX"],
    "kt": ["KT Rolster", "KT"],
    "innercircle": ["Inner Circle", "Inner Circle x Insanity"],  # Polymarket global vs US (Nov 2026)
    "hle": ["Hanwha Life Esports", "Hanwha Life", "HLE"],
    "dplus": ["Dplus KIA", "Dplus", "DK", "DWG KIA"],
    "jdg": ["JD Gaming", "JDG"],
    "blg": ["Bilibili Gaming", "BLG"],
    "tes": ["Top Esports", "TES"],
    "wbg": ["Weibo Gaming", "WBG"],
    "lng": ["LNG Esports", "LNG"],
    "madlions": ["MAD Lions", "MAD Lions KOI", "MAD"],
    "karmine": ["Karmine Corp", "KCorp", "KC"],
    "heretics": ["Team Heretics", "TH"],
    "bds": ["Team BDS", "BDS"],
    "tsm": ["TSM"],
    "flyquest": ["FlyQuest", "FLY"],
}

# --------------------------------------------------------------------------
# Normalization
# --------------------------------------------------------------------------

def fold(text: str) -> str:
    """Lowercase, strip accents, and unify a few esports spellings."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = text.replace("&", " and ")
    return re.sub(r"e-sports?", "esports", text)


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", fold(text))


def _raw_variants(text: str) -> list[str]:
    """Alternative spellings hidden in one label: tags, sponsors, parentheticals."""
    text = text.strip()
    out = [text]
    no_brackets = re.sub(r"[\(\[].*?[\)\]]", " ", text).strip()
    if no_brackets and no_brackets != text:
        out.append(no_brackets)
    out += [m.strip() for m in re.findall(r"[\(\[](.*?)[\)\]]", text) if m.strip()]
    if "|" in text:
        out.append(text.split("|")[-1].strip())
    sponsor = re.match(r"^([A-Z0-9]{2,})\.([A-Za-z]\w{2,}.*)$", text)  # "BASILISK.Serral"
    if sponsor:
        out.append(sponsor.group(2))
    glued = re.match(r"^the([A-Z]\w{3,})$", text, flags=re.IGNORECASE)  # "TheMongolz" (seen on Kalshi)
    if glued:
        out.append(glued.group(1))
    return [v for v in out if v]


def _compact(toks: Sequence[str]) -> tuple[str, str]:
    """(compact key, space-joined core tokens) with filler and qualifiers removed."""
    core = [t for t in toks if t not in STRIP_TOKENS and t not in QUALIFIERS]
    if not core:
        core = [t for t in toks if t not in QUALIFIERS] or list(toks)
    return "".join(core), " ".join(core)


@dataclass(frozen=True)
class NameKey:
    text: str
    variants: tuple[tuple[str, str], ...]   # (compact, tokens) per spelling
    qualifiers: frozenset[str]              # from the full label, shared by all variants
    canonical: frozenset[str]               # alias ids hit by any variant


class NameMatcher:
    """Scores how likely two team/player labels refer to the same entity."""

    def __init__(self, aliases: Mapping[str, Iterable[str]] = DEFAULT_ALIASES):
        self._alias_index: dict[str, str] = {}
        for canonical, names in aliases.items():
            for name in [canonical, *names]:
                key = _compact(tokens(name))[0]
                if not key:
                    continue
                owner = self._alias_index.setdefault(key, canonical)
                if owner != canonical:
                    raise ValueError(f"alias {name!r} maps to both {owner!r} and {canonical!r}")
        self._cache: dict[str, NameKey] = {}

    @classmethod
    def with_alias_file(cls, path: str | Path) -> NameMatcher:
        """Defaults plus a JSON file of {canonical: [aliases...]} (extends existing ids)."""
        merged = {k: list(v) for k, v in DEFAULT_ALIASES.items()}
        for canonical, names in json.loads(Path(path).read_text()).items():
            merged.setdefault(canonical, []).extend(names)
        return cls(merged)

    def key(self, text: str) -> NameKey:
        if text not in self._cache:
            variants = []
            for raw in _raw_variants(text):
                v = _compact(tokens(raw))
                if v[0] and v not in variants:
                    variants.append(v)
            self._cache[text] = NameKey(
                text=text,
                variants=tuple(variants),
                qualifiers=frozenset(t for t in tokens(text) if t in QUALIFIERS),
                canonical=frozenset(self._alias_index[c] for c, _ in variants if c in self._alias_index),
            )
        return self._cache[text]

    def score(self, a: str, b: str) -> float:
        ka, kb = self.key(a), self.key(b)
        if not ka.variants or not kb.variants or ka.qualifiers != kb.qualifiers:
            return 0.0
        if ka.canonical & kb.canonical:
            return 100.0
        if ka.canonical and kb.canonical:
            return 0.0  # two different known teams
        best = 0.0
        for ca, ta in ka.variants:
            for cb, tb in kb.variants:
                if ca == cb:
                    return 100.0
                if min(len(ca), len(cb)) <= SHORT_NAME_LEN:
                    continue
                best = max(best, fuzz.ratio(ca, cb), fuzz.token_sort_ratio(ta, tb))
        return float(best)


# --------------------------------------------------------------------------
# Event resolution
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class SharpEvent:
    event_id: str
    outcomes: tuple[str, ...]
    start_time: datetime | None = None
    league: str = ""
    game: str | None = None

    @classmethod
    def from_market(cls, market: SharpMarket, start_time: datetime | None = None) -> SharpEvent:
        return cls(market.event_id, market.outcomes, start_time or market.start_time, market.league,
                   detect_game(market.league, market.sport_key))


@dataclass(frozen=True)
class EventMatch:
    sharp_event_id: str
    event_ticker: str
    score: float                    # min over the two team scores
    team_scores: tuple[float, ...]
    tickers: tuple[str, ...]        # tickers[i] is the Kalshi YES market for sharp outcome i
    labels: tuple[str, ...]

    def kalshi_markets(self) -> list[KalshiMarket]:
        return [KalshiMarket(ticker=t, title=label, event_ticker=self.event_ticker,
                             event_id=self.sharp_event_id, outcome_index=i)
                for i, (t, label) in enumerate(zip(self.tickers, self.labels))]


@dataclass(frozen=True)
class Rejection:
    sharp_event_id: str
    reason: str          # below_threshold | ambiguous | ambiguous_orientation | game_mismatch | ...
    best_score: float
    candidate: str | None = None


@dataclass
class Resolution:
    matches: list[EventMatch] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)

    def kalshi_markets(self) -> list[KalshiMarket]:
        """Linked markets, ready for PaperTrader (event_id/outcome_index filled)."""
        return [m for match in self.matches for m in match.kalshi_markets()]


class EventResolver:
    def __init__(
        self,
        names: NameMatcher | None = None,
        threshold: float = DEFAULT_THRESHOLD,
        max_time_diff: timedelta = timedelta(hours=12),
        require_game: bool = False,
    ):
        self.names = names or NameMatcher()
        self.threshold = threshold
        self.max_time_diff = max_time_diff
        self.require_game = require_game

    def resolve(self, sharp_events: Iterable[SharpEvent], kalshi_events: Iterable[KalshiEvent]) -> Resolution:
        kalshi_events = [k for k in kalshi_events if len(k.outcomes) == 2]
        result = Resolution()
        proposed: list[EventMatch] = []
        for sharp in sharp_events:
            outcome = self._resolve_one(sharp, kalshi_events)
            (proposed if isinstance(outcome, EventMatch) else result.rejections).append(outcome)

        claims: dict[str, list[EventMatch]] = {}
        for m in proposed:
            claims.setdefault(m.event_ticker, []).append(m)
        for ticker, group in claims.items():
            if len(group) == 1:
                result.matches.append(group[0])
            else:
                result.rejections += [Rejection(m.sharp_event_id, "kalshi_event_contested", m.score, ticker)
                                      for m in group]
        return result

    def _resolve_one(self, sharp: SharpEvent, kalshi_events: list[KalshiEvent]) -> EventMatch | Rejection:
        if len(sharp.outcomes) != 2:
            return Rejection(sharp.event_id, "not_two_way", 0.0)
        a, b = sharp.outcomes
        candidates: list[EventMatch] = []
        best_score, best_ticker, best_filter = 0.0, None, None
        for k in kalshi_events:
            k0, k1 = k.outcomes
            straight = (self.names.score(a, k0.label), self.names.score(b, k1.label))
            swapped = (self.names.score(a, k1.label), self.names.score(b, k0.label))
            if min(swapped) > min(straight):
                scores, other, order = swapped, min(straight), (k1, k0)
            else:
                scores, other, order = straight, min(swapped), (k0, k1)
            score = min(scores)
            if score < self.threshold:
                if score > best_score:
                    best_score, best_ticker = score, k.event_ticker
                continue

            reason = self._filter(sharp, k, other)
            if reason:
                if best_filter is None or score > best_filter[1]:
                    best_filter = (reason, score, k.event_ticker)
                continue
            candidates.append(EventMatch(sharp.event_id, k.event_ticker, score, scores,
                                         tuple(o.ticker for o in order), tuple(o.label for o in order)))

        if len(candidates) == 1:
            return candidates[0]
        if len(candidates) > 1:
            top = max(c.score for c in candidates)
            return Rejection(sharp.event_id, "ambiguous", top, ",".join(c.event_ticker for c in candidates))
        if best_filter:
            return Rejection(sharp.event_id, *best_filter)
        return Rejection(sharp.event_id, "below_threshold", best_score, best_ticker)

    def _filter(self, sharp: SharpEvent, k: KalshiEvent, other_orientation: float) -> str | None:
        if other_orientation >= self.threshold:
            return "ambiguous_orientation"
        g_sharp, g_kalshi = sharp.game, k.resolved_game
        if g_sharp and g_kalshi and g_sharp != g_kalshi:
            return "game_mismatch"
        if self.require_game and not (g_sharp and g_kalshi):
            return "game_unknown"
        if sharp.start_time and k.start_time and abs(sharp.start_time - k.start_time) > self.max_time_diff:
            return "time_mismatch"
        return None
