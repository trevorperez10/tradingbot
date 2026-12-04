"""Esports game detection from league names, sport keys, and Kalshi tickers."""

from __future__ import annotations

import re
import unicodedata


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.findall(r"[a-z0-9]+", text)


# Game detection keywords, matched as whole words in folded text.
GAME_KEYWORDS: dict[str, tuple[str, ...]] = {
    "valorant": ("valorant", "vct", "champions tour"),
    "lol": ("league of legends", "lol", "lck", "lec", "lpl", "lcs", "lta", "ljl", "pcs", "vcs",
            "cblol", "msi"),
    "cs2": ("cs2", "csgo", "cs go", "counter strike", "iem", "blast", "esl pro league", "pgl", "cct"),
    "dota2": ("dota", "dota 2", "the international"),
}
# Kalshi match-winner series (confirmed against live /series, Nov 2026). Event and
# market tickers start with the series ticker, e.g. "KXCS2GAME-26NOV011300FIREOLD-FIRE".
# Exact prefixes only: substring guessing matched unrelated series ("KXUNDOTARIFFVOTE").
KALSHI_SERIES_GAMES = {
    "KXLOLGAME": "lol",
    "KXCS2GAME": "cs2",
    "KXCSGOGAME": "cs2",
    "KXDOTA2GAME": "dota2",
    "KXVALORANTGAME": "valorant",
}


def detect_game(*texts: str | None) -> str | None:
    """Best-effort game id ("lol", "cs2", "valorant", "dota2") or None if unknown/conflicting."""
    found = set()
    for text in texts:
        if not text:
            continue
        folded = " " + " ".join(_tokens(text)) + " "
        for game, words in GAME_KEYWORDS.items():
            if any(f" {w} " in folded for w in words):
                found.add(game)
        head = text.strip().upper().split("-")[0]
        if head in KALSHI_SERIES_GAMES:
            found.add(KALSHI_SERIES_GAMES[head])
    return found.pop() if len(found) == 1 else None
