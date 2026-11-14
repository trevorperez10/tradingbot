import itertools
import json
from datetime import datetime, timedelta, timezone

import pytest

from matcher import (
    DEFAULT_ALIASES, EventResolver, KalshiEvent, KalshiOutcome, NameMatcher, SharpEvent, detect_game,
)
from odds_client import SharpMarket

T0 = datetime(2026, 11, 5, 9, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def names():
    return NameMatcher()


# --------------------------------------------------------------------------
# Name scoring: same entity
# --------------------------------------------------------------------------

@pytest.mark.parametrize("a, b", [
    # spacing / filler words / suffixes
    ("Cloud9", "Cloud 9"), ("Cloud9 Esports", "cloud9"), ("Team Liquid", "Liquid"),
    ("G2 Esports", "G2"), ("NRG Esports", "NRG"), ("Complexity Gaming", "Complexity"),
    ("The MongolZ", "MongolZ"), ("Team Spirit", "Spirit"), ("FURIA E-Sports", "FURIA"),
    ("The Mongolz", "TheMongolz"), ("Heroic", "Heroic"),  # live Pinnacle vs Kalshi labels
    # punctuation and case
    ("Gen.G", "GenG"), ("Gen.G", "gen g"), ("Virtus.pro", "Virtus Pro"), ("Na'Vi", "NAVI"),
    ("FaZe Clan", "faze clan"), ("T1", "t1"),
    # accents
    ("Leviatán", "Leviatan"), ("Leviatán Esports", "LEVIATAN"),
    # abbreviations via alias table
    ("Cloud9", "C9"), ("Team Liquid", "TL"), ("Natus Vincere", "NAVI"), ("FaZe Clan", "FaZe"),
    ("100 Thieves", "100T"), ("Fnatic", "FNC"), ("Hanwha Life Esports", "HLE"), ("Dplus KIA", "DK"),
    ("JD Gaming", "JDG"), ("Bilibili Gaming", "BLG"), ("Top Esports", "TES"), ("Karmine Corp", "KCorp"),
    ("MOUZ", "mousesports"), ("Ninjas in Pyjamas", "NIP"), ("KT Rolster", "KT"), ("Paper Rex", "PRX"),
    ("T1", "SK Telecom T1"), ("Gen.G Esports", "GEN"),
    # alias hits inside tags / parentheticals
    ("Cloud9", "Cloud9 (C9)"), ("Team Liquid [TL]", "Liquid"),
])
def test_same_team_scores_100(names, a, b):
    assert names.score(a, b) == 100.0


@pytest.mark.parametrize("a, b", [
    # player handles with sponsor tags
    ("Serral", "BASILISK.Serral"), ("Clem", "[ONSYDE] Clem"), ("Faker", "T1 | Faker"),
    ("Maru", "Maru (KR)"),
])
def test_player_tags_are_stripped(names, a, b):
    assert names.score(a, b) == 100.0


@pytest.mark.parametrize("a, b", [
    ("Natus Vincere", "Natus Vinsere"),   # typo vs. known team
    ("Eternal Fire", "Eternal Fyre"),
    ("Rare Atom", "RareAtom Esports"),   # unknown team, spacing + suffix
    ("Bleed Esports", "Bleed eSports"),
    ("Fluxo W7M", "Fluxo W7M Gaming"),
    ("The Huns", "TheHuns"),             # glued "The" prefix, unknown team
])
def test_fuzzy_variants_clear_default_threshold(names, a, b):
    assert names.score(a, b) >= 85


# --------------------------------------------------------------------------
# Name scoring: different entities must not match
# --------------------------------------------------------------------------

@pytest.mark.parametrize("a, b", [
    ("T1", "TL"), ("T1", "KT"), ("KT", "DK"), ("G2", "C9"),          # short names never fuzzy
    ("T1", "T1 Academy"), ("Fnatic", "Fnatic Rising"), ("MOUZ", "MOUZ NXT"),
    ("Vitality", "Vitality.Bee"), ("G2", "G2 Ares"), ("Astralis", "Astralis Talent"),
    ("BIG", "BIG Academy"), ("Cloud9", "Cloud9 Blue"), ("FURIA", "FURIA fe"),
    ("Team Liquid", "Team Liquid Academy"),
    ("Fnatic", "FaZe"), ("Heroic", "Team Heretics"), ("Gen.G", "GenG Academy"),
    ("Team Liquid", "Liquid Brazil"), ("Sentinels", "Team Secret"),
    ("", "Cloud9"), ("   ", "   "),
])
def test_different_entities_score_low(names, a, b):
    assert names.score(a, b) < 85


def test_known_teams_never_fuzzy_match_each_other(names):
    # Two different alias-table teams score 0 even if spelled similarly.
    assert names.score("Fnatic", "FaZe") == 0.0
    assert names.score("NRG", "ENCE") == 0.0


def test_score_is_symmetric(names):
    labels = ["Cloud9", "C9", "T1", "T1 Academy", "TL", "Team Liquid", "Natus Vinsere", "NAVI",
              "Gen.G", "BASILISK.Serral", "Serral", "Rare Atom", "Fnatic Rising", "Leviatán"]
    for a, b in itertools.combinations(labels, 2):
        assert names.score(a, b) == names.score(b, a), (a, b)


def test_default_aliases_have_no_conflicts():
    NameMatcher(DEFAULT_ALIASES)  # raises on a duplicate alias key


def test_conflicting_aliases_raise():
    with pytest.raises(ValueError, match="maps to both"):
        NameMatcher({"teama": ["Alpha"], "teamb": ["ALPHA"]})


def test_alias_file_extends_defaults(tmp_path):
    path = tmp_path / "aliases.json"
    path.write_text(json.dumps({"rareatom": ["Rare Atom", "RA"], "cloud9": ["Cloud Nine"]}))
    m = NameMatcher.with_alias_file(path)
    assert m.score("Rare Atom", "RA") == 100.0
    assert m.score("Cloud Nine", "C9") == 100.0
    assert NameMatcher().score("Rare Atom", "RA") == 0.0


# --------------------------------------------------------------------------
# Game detection
# --------------------------------------------------------------------------

@pytest.mark.parametrize("text, game", [
    ("LCK 2026 Spring", "lol"), ("League of Legends - LEC", "lol"), ("esports_lol", "lol"),
    ("IEM Katowice 2026", "cs2"), ("Counter-Strike 2: BLAST Premier", "cs2"), ("CS:GO Major", "cs2"),
    ("VCT Masters Toronto", "valorant"), ("Valorant Champions", "valorant"),
    ("The International 2026", "dota2"), ("Dota 2 Riyadh Masters", "dota2"),
    ("KXLOLGAME-26NOV05T1GEN", "lol"), ("KXCS2GAME-26NOV05NAVIFAZE", "cs2"),
    ("KXVALORANTGAME-26NOV05", "valorant"),
    ("KXCSGOGAME-26NOV05X", "cs2"), ("KXDOTA2GAME-26NOV020400SYNXE", "dota2"),
    ("Some Cup", None), ("", None), ("LCK vs VCT showmatch", None),  # unknown or conflicting
    ("KXUNDOTARIFFVOTE", None), ("KXENGCS2HBTTS", None),            # ticker substrings don't count
])
def test_detect_game(text, game):
    assert detect_game(text) == game


def test_detect_game_combines_sources():
    assert detect_game(None, "Will T1 win?", "KXLOLGAME-X") == "lol"


# --------------------------------------------------------------------------
# Event resolution
# --------------------------------------------------------------------------

def kevent(ticker, a, b, start=T0, game=None, title=""):
    return KalshiEvent(ticker, title or f"{a} vs {b}",
                       (KalshiOutcome(f"{ticker}-A", a), KalshiOutcome(f"{ticker}-B", b)), start, game)


def sevent(eid, a, b, start=T0, game=None):
    return SharpEvent(eid, (a, b), start, game=game)


def test_resolves_straight_orientation():
    r = EventResolver().resolve([sevent("s1", "Cloud9", "Team Liquid")], [kevent("K1", "C9", "TL")])
    [m] = r.matches
    assert (m.event_ticker, m.tickers, m.score) == ("K1", ("K1-A", "K1-B"), 100.0)
    assert r.rejections == []


def test_resolves_swapped_orientation():
    r = EventResolver().resolve([sevent("s1", "Natus Vincere", "FaZe Clan")], [kevent("K1", "FaZe", "NAVI")])
    [m] = r.matches
    assert m.tickers == ("K1-B", "K1-A")       # sharp outcome 0 (NAVI) -> Kalshi side B
    assert m.labels == ("NAVI", "FaZe")


def test_kalshi_markets_are_linked_for_paper_trader():
    r = EventResolver().resolve([sevent("s1", "T1", "Gen.G")], [kevent("K1", "Gen.G Esports", "T1")])
    markets = r.kalshi_markets()
    assert [(m.ticker, m.event_id, m.outcome_index) for m in markets] == [("K1-B", "s1", 0), ("K1-A", "s1", 1)]
    assert all(m.event_ticker == "K1" for m in markets)


def test_both_teams_must_match():
    r = EventResolver().resolve([sevent("s1", "Cloud9", "Sentinels")], [kevent("K1", "Cloud9", "Team Secret")])
    assert r.matches == []
    [rej] = r.rejections
    assert rej.reason == "below_threshold" and rej.candidate == "K1" and rej.best_score < 85


def test_academy_roster_is_not_matched_to_main_roster():
    r = EventResolver().resolve([sevent("s1", "T1", "Gen.G")], [kevent("K1", "T1 Academy", "Gen.G Academy")])
    assert r.matches == [] and r.rejections[0].reason == "below_threshold"


def test_threshold_is_configurable(names):
    a, b = "Natus Vincere", "Natus Vinsere"
    s = names.score(a, b)
    assert 85 <= s < 100
    sharp, kal = [sevent("s1", a, "FaZe")], [kevent("K1", b, "FaZe")]
    assert EventResolver(threshold=85).resolve(sharp, kal).matches
    strict = EventResolver(threshold=s + 1).resolve(sharp, kal)
    assert strict.matches == [] and strict.rejections[0].best_score == pytest.approx(s)


def test_rematch_resolved_by_start_time():
    group = kevent("K-GROUP", "G2", "Fnatic", start=T0)
    final = kevent("K-FINAL", "Fnatic", "G2", start=T0 + timedelta(days=3))
    r = EventResolver().resolve([sevent("s-final", "G2", "Fnatic", start=T0 + timedelta(days=3, hours=1))],
                                [group, final])
    [m] = r.matches
    assert m.event_ticker == "K-FINAL" and m.tickers == ("K-FINAL-B", "K-FINAL-A")


def test_time_mismatch_rejected():
    r = EventResolver().resolve([sevent("s1", "G2", "Fnatic", start=T0)],
                                [kevent("K1", "G2", "Fnatic", start=T0 + timedelta(days=2))])
    assert r.rejections[0].reason == "time_mismatch"


def test_same_org_different_game_resolved_by_game():
    lol = kevent("KXLOLGAME-T1GEN", "T1", "Gen.G")
    val = kevent("KXVALORANTGAME-T1GEN", "T1", "Gen.G")
    r = EventResolver().resolve([sevent("s1", "T1", "Gen.G", game="valorant")], [lol, val])
    assert [m.event_ticker for m in r.matches] == ["KXVALORANTGAME-T1GEN"]


def test_game_mismatch_rejected():
    r = EventResolver().resolve([sevent("s1", "T1", "Gen.G", game="lol")],
                                [kevent("KXVALORANTGAME-X", "T1", "Gen.G")])
    assert r.rejections[0].reason == "game_mismatch"


def test_require_game_rejects_unknown_game():
    sharp, kal = [sevent("s1", "T1", "Gen.G")], [kevent("K1", "T1", "Gen.G")]
    assert EventResolver().resolve(sharp, kal).matches
    assert EventResolver(require_game=True).resolve(sharp, kal).rejections[0].reason == "game_unknown"


def test_two_candidates_without_disambiguation_is_ambiguous():
    r = EventResolver().resolve([sevent("s1", "Cloud9", "NRG", start=None)],
                                [kevent("K1", "C9", "NRG"), kevent("K2", "Cloud9", "NRG Esports")])
    assert r.matches == []
    [rej] = r.rejections
    assert rej.reason == "ambiguous" and set(rej.candidate.split(",")) == {"K1", "K2"}


def test_identical_labels_are_ambiguous_orientation():
    r = EventResolver().resolve([sevent("s1", "Liquid", "Team Liquid")], [kevent("K1", "TL", "Liquid")])
    assert r.rejections[0].reason == "ambiguous_orientation"


def test_contested_kalshi_event_rejects_both_claims():
    r = EventResolver().resolve(
        [sevent("s1", "Cloud9", "NRG"), sevent("s2", "C9", "NRG Esports")], [kevent("K1", "Cloud9", "NRG")])
    assert r.matches == []
    assert sorted((j.sharp_event_id, j.reason) for j in r.rejections) == [
        ("s1", "kalshi_event_contested"), ("s2", "kalshi_event_contested")]


def test_non_two_way_events_skipped():
    three_way = SharpEvent("s1", ("Cloud9", "Draw", "NRG"))
    k3 = KalshiEvent("K3", "x", tuple(KalshiOutcome(f"K3-{i}", n) for i, n in enumerate(["C9", "Draw", "NRG"])))
    r = EventResolver().resolve([three_way], [k3, kevent("K1", "C9", "NRG")])
    assert r.rejections[0].reason == "not_two_way"


def test_many_events_resolve_one_to_one():
    pairs = [("T1", "Gen.G"), ("Cloud9", "Team Liquid"), ("Natus Vincere", "FaZe Clan"),
             ("G2 Esports", "Fnatic"), ("Sentinels", "100 Thieves"), ("Paper Rex", "DRX")]
    kalshi_labels = [("T1", "GEN"), ("TL", "C9"), ("NAVI", "FaZe"), ("FNC", "G2"), ("SEN", "100T"), ("PRX", "DRX")]
    sharp = [sevent(f"s{i}", a, b) for i, (a, b) in enumerate(pairs)]
    kal = [kevent(f"K{i}", a, b) for i, (a, b) in enumerate(reversed(kalshi_labels))]
    r = EventResolver().resolve(sharp, kal)
    assert r.rejections == []
    got = {m.sharp_event_id: m.event_ticker for m in r.matches}
    assert got == {f"s{i}": f"K{len(pairs) - 1 - i}" for i in range(len(pairs))}
    for m in r.matches:
        for i, label in enumerate(m.labels):
            sharp_name = dict((s.event_id, s.outcomes) for s in sharp)[m.sharp_event_id][i]
            assert NameMatcher().score(sharp_name, label) == 100.0


def test_sharp_event_from_market_detects_game():
    m = SharpMarket(event_id="e1", sport="esports", league="LCK Spring", outcomes=("T1", "Gen.G"),
                    decimal_odds=(1.8, 2.05), book="pinnacle", timestamp=T0)
    ev = SharpEvent.from_market(m, start_time=T0)
    assert (ev.event_id, ev.outcomes, ev.game, ev.start_time) == ("e1", ("T1", "Gen.G"), "lol", T0)


def test_live_mongolz_event_links():
    r = EventResolver().resolve([sevent("s1", "Heroic", "The Mongolz")], [kevent("K1", "TheMongolz", "Heroic")])
    [m] = r.matches
    assert m.tickers == ("K1-B", "K1-A") and m.score == 100.0


def test_glued_the_does_not_swallow_short_words(names):
    assert names.score("Theory", "Ory") < 85
