"""The demo's tournaments, lottery sit-and-gos and Omaha / mixed-game cash.

``tools/make_demo_extras.py`` deals what the Hold'em cash corpus leaves out, so
a contributor can open the tournament reports, the lottery screens and the
Omaha views on invented hands. These tests check the claims that quietly rot:

* the Omaha evaluators obey "exactly two hole cards and three from the board";
* chips are neither created nor lost across a tournament;
* a hand history means what it says -- pots add up, places are unique;
* the corpora are deterministic, and independent of the Hold'em cash corpus;
* the files are what the parsers read: imported, they become tournaments, a
  lottery sit-and-go with its multiplier, and Omaha / Omaha Hi/Lo / mixed hands.
"""

from __future__ import annotations

import random
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import pytest

from tools import make_demo_db
from tools import make_demo_extras as extras
from tools import make_demo_mixed as mixed

SEED = 4242
SMALL = {
    "sng": 3,
    "mtt": 1,
    "expresso": 6,
    "omaha_sessions": 1,
    "mixed_sessions": 2,
    "omaha_hands": 20,
    "mixed_mtt": 2,
    "horse_sessions": 1,
    "horse_tournaments": 3,
}


# Dealing this corpus takes half a second; importing it takes about 45, most of
# it the all-in equity of the Omaha Hi/Lo hands. The tests below only read what
# was dealt or imported, so each is done once for the module, not once a test.
@pytest.fixture(scope="module")
def small_extras(tmp_path_factory) -> extras.ExtrasReport:
    """The SMALL corpus, dealt once and only read by the tests that take it."""
    return extras.generate_extras(tmp_path_factory.mktemp("small-extras"), SEED, **SMALL)


@pytest.fixture(scope="module")
def imported_extras(tmp_path_factory) -> tuple[extras.ExtrasReport, Path]:
    """The SMALL corpus imported into a fresh database: the report, and the database file."""
    pytest.importorskip("defusedxml")
    root = tmp_path_factory.mktemp("imported-extras")
    report = extras.generate_extras(root, SEED, **SMALL)
    config = make_demo_db.write_config(root)

    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    Database(Config(file=str(config))).recreate_tables()
    extras.import_extras(config, report)
    return report, root / "demo.db3"


# ---------------------------------------------------------------------------
# The evaluators.
# ---------------------------------------------------------------------------


def test_omaha_plays_exactly_two_hole_cards() -> None:
    """Four board hearts and one heart in hand is no flush in Omaha."""
    board = ["2h", "5h", "9h", "Jh", "Kc"]
    one_heart = extras.best_omaha(["Ah", "3c", "4d", "7s"], board)[0]
    two_hearts = extras.best_omaha(["Ah", "3h", "4d", "7s"], board)[0]
    assert one_heart[0] < 5, "a flush from one hole card"
    assert two_hearts[0] == 5


def test_omaha_low_needs_five_distinct_ranks_eight_or_better() -> None:
    board = ["2c", "4d", "7h", "Ks", "Kd"]
    assert extras.omaha_low(["Ac", "3d", "Qh", "Qs"], board) == (7, 4, 3, 2, 1)
    assert extras.low_text((7, 4, 3, 2, 1)) == "7,4,3,2,A"
    assert extras.omaha_low(["Qc", "Jd", "Th", "9s"], board) is None
    assert extras.omaha_low(["Ac", "Ad", "Qh", "Qs"], ["Ah", "2c", "3d", "Kh", "Ks"]) is None


# ---------------------------------------------------------------------------
# The engine.
# ---------------------------------------------------------------------------


def _play(rules: extras.Rules, stacks: list[int], seed: int) -> extras.Hand:
    rng = random.Random(seed)
    seats = [
        extras.Seat(style, index + 1, stack) for index, (style, stack) in enumerate(zip(make_demo_db.ROSTER, stacks))
    ]
    hand = extras.Hand(rng, rules, seats, 0)
    hand.play(make_demo_db.new_deck(rng))
    return hand


@pytest.mark.parametrize("seed", range(40))
def test_a_hand_conserves_chips(seed: int) -> None:
    """Whatever is committed comes back as winnings or an uncalled bet -- minus rake."""
    rules = extras.Rules("omaha8", "pl", 5, 10, rake_rate=0.05, rake_cap=50)
    stacks = [2000] * 6
    hand = _play(rules, stacks, seed)
    assert sum(seat.stack for seat in hand.seats) + hand.rake == sum(stacks)
    assert hand.pot == sum(seat.committed for seat in hand.seats)


@pytest.mark.parametrize("seed", range(60))
def test_short_stacked_tournament_hands_stay_heads_up_when_all_in(seed: int) -> None:
    """No side pots: when anyone is all-in at the end, two players share the pot."""
    rules = extras.Rules("holdem", "nl", 50, 100, 12, tourney=True)
    stacks = [400, 900, 3000, 150, 1200, 2500]
    hand = _play(rules, stacks, seed)
    if hand.aborted:
        return
    assert sum(seat.stack for seat in hand.seats) == sum(stacks)
    if any(seat.all_in for seat in hand.seats) and hand.shown:
        assert len(hand.shown) == 2


def test_a_tournament_ends_with_unique_places_and_conserved_chips() -> None:
    """``Tournament.play`` asserts conservation after every hand; the places are checked here."""
    rng = random.Random(SEED)
    opponents = list(make_demo_db.ROSTER)[:8]
    tournament = extras.Tournament(rng, extras.SNG, opponents)
    texts, summary, _hand_id, result = tournament.play(extras.STARS_TOURNEY_HAND_ID, 123, datetime(2026, 1, 1, 20))
    places = [place for _name, place in result.places]
    assert sorted(places) == list(range(1, extras.SNG.players + 1))
    assert texts and "You finished in" in summary
    hero_place = next(place for name, place in result.places if name == make_demo_db.HERO)
    assert f"{extras.ordinal(hero_place)} place" in summary
    # The hero's last hand is the one that says the hero left, unless the hero won it all.
    if hero_place > 1:
        assert f"Hero finished the tournament in {extras.ordinal(hero_place)} place" in texts[-1]


def test_the_expresso_prize_pool_is_a_multiple_of_the_buy_in() -> None:
    rng = random.Random(SEED)
    for number in range(1, 15):
        hands, summary = extras.play_expresso(rng, number, datetime(2026, 1, 1, 20), list(make_demo_db.ROSTER[:2]))
        buy_in = re.search(r"Buy-In : ([\d.]+)€ \+ ([\d.]+)€", summary)
        pool = re.search(r"Prizepool : ([\d.]+)€", summary)
        assert buy_in and pool
        total = float(buy_in.group(1)) + float(buy_in.group(2))
        assert float(pool.group(1)) / total in {2, 3, 5, 10, 25, 100}
        assert "Registered players : 3" in summary
        assert hands.count("*** SUMMARY ***") >= 1


# ---------------------------------------------------------------------------
# The corpora.
# ---------------------------------------------------------------------------


def test_the_extras_are_deterministic_and_leave_the_cash_corpus_alone(tmp_path) -> None:
    first = extras.generate_extras(tmp_path / "a", SEED, **SMALL)
    second = extras.generate_extras(tmp_path / "b", SEED, **SMALL)
    other = extras.generate_extras(tmp_path / "c", SEED + 1, **SMALL)

    names = sorted(path.name for path in [*first.hand_files, *first.summaries])
    assert names == sorted(path.name for path in [*second.hand_files, *second.summaries])
    for path in [*first.hand_files, *first.summaries]:
        mirror = next(p for p in [*second.hand_files, *second.summaries] if p.name == path.name)
        assert path.read_bytes() == mirror.read_bytes()
    assert {path.read_bytes() for path in first.hand_files} != {path.read_bytes() for path in other.hand_files}

    # The cash corpus does not depend on whether the extras were dealt first.
    cash_only = make_demo_db.generate(tmp_path / "cash-a", 60, SEED)
    extras.generate_extras(tmp_path / "cash-b", SEED, **SMALL)
    with_extras = make_demo_db.generate(tmp_path / "cash-b", 60, SEED)
    for path in cash_only.glob("*.txt"):
        assert path.read_bytes() == (with_extras / path.name).read_bytes()


def test_every_game_of_the_mixed_rotations_is_dealt(small_extras) -> None:
    text = "\n".join(path.read_text(encoding="utf-8") for path in small_extras.omaha_files)
    assert "Mixed NLH/PLO (Hold'em No Limit," in text
    assert "Mixed NLH/PLO (Omaha Pot Limit," in text
    assert "Mixed Omaha H/L (Omaha Pot Limit," in text
    assert "Mixed Omaha H/L (Omaha Hi/Lo Pot Limit," in text
    assert re.search(r"\(HI: [^;)]+; LO: [A2-8,]+\)", text), "no Omaha Hi/Lo hand reached a low showdown"


# ---------------------------------------------------------------------------
# What the parsers make of them.
# ---------------------------------------------------------------------------


def _scalar_rows(db_path, query: str) -> list[tuple]:
    connection = sqlite3.connect(db_path)
    try:
        return connection.execute(query).fetchall()
    finally:
        connection.close()


def test_the_extras_import_as_tournaments_a_lottery_and_omaha(imported_extras) -> None:
    report, database = imported_extras

    games = _scalar_rows(
        database,
        "SELECT g.category, g.type, COUNT(*) FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId GROUP BY 1, 2",
    )
    seen = {(category, kind) for category, kind, _count in games}
    assert {("holdem", "tour"), ("omahahi", "ring"), ("omahahilo", "ring"), ("holdem", "ring")} <= seen
    # The mixed-game tournaments: Omaha hands that belong to a tournament, not a cash table.
    assert {("omahahi", "tour"), ("omahahilo", "tour")} & seen

    lottery = _scalar_rows(database, "SELECT sng, lottery, multiplier FROM TourneyTypes WHERE lottery = 1")
    assert lottery, "the Expresso sit-and-gos were not recognised as lottery tournaments"
    assert all(sng == 1 and multiplier >= 2 for sng, _lottery, multiplier in lottery)

    hero = _scalar_rows(
        database,
        "SELECT t.siteTourneyNo, tp.rank FROM TourneysPlayers tp JOIN Players p ON p.id = tp.playerId "
        "JOIN Tourneys t ON t.id = tp.tourneyId WHERE p.name = 'Hero' AND tp.rank IS NOT NULL",
    )
    assert len(hero) == len(report.summaries), "a tournament summary was not matched to its hands"


def test_mixed_game_tournaments_rotate_their_games(small_extras) -> None:
    assert SMALL["mixed_mtt"] == 2
    mixed = [path for path in small_extras.stars_files if "Mixed" in path.name]
    assert len(mixed) == 2
    text = "\n".join(path.read_text(encoding="utf-8") for path in mixed)
    assert "Mixed NLH/PLO (Hold'em No Limit) - Level" in text
    assert "Mixed Omaha H/L (Omaha Pot Limit) - Level" in text
    summaries = [path for path in small_extras.summaries if "Mixed" in path.name]
    assert all(path.read_text(encoding="utf-8").startswith("PokerStars Tournament #") for path in summaries)


# ---------------------------------------------------------------------------
# HORSE, HOSE and 8-Game.
# ---------------------------------------------------------------------------


def test_razz_prefers_the_wheel_and_punishes_pairs() -> None:
    wheel = mixed.razz_key(["Ac", "2d", "3h", "4s", "5c", "Kd", "Kh"])
    seven_low = mixed.razz_key(["Ac", "2d", "3h", "4s", "7c", "Kd", "Kh"])
    paired = mixed.razz_key(["Ac", "Ad", "3h", "4s", "7c", "9d", "Kh"])
    assert wheel < seven_low < paired
    assert mixed.razz_text(["Ac", "2d", "3h", "4s", "5c", "Kd", "Kh"]) == "Lo: 5,4,3,2,A"


def test_two_seven_lowball_ranks_the_ace_high_and_straights_badly() -> None:
    best = mixed.lowball_key(["7c", "5d", "4h", "3s", "2c"])
    assert mixed.lowball_key(["8c", "5d", "4h", "3s", "2c"]) > best
    assert mixed.lowball_key(["6c", "5d", "4h", "3s", "2c"])[0] == 4, "6-high straight is not a low"
    assert mixed.lowball_key(["Ac", "5d", "4h", "3s", "2c"])[0] == 0, "A-5 is ace-high, not a wheel"
    assert mixed.lowball_key(["7c", "5c", "4c", "3c", "2c"])[0] >= 5


def test_stud_hi_lo_low_needs_five_distinct_ranks_eight_or_better() -> None:
    assert mixed.stud_low(["Ac", "2d", "3h", "6s", "8c", "Kd", "Kh"]) == (8, 6, 3, 2, 1)
    assert mixed.stud_low(["Ac", "Ad", "3h", "6s", "8c", "Kd", "Kh"]) is None


@pytest.mark.parametrize("game", ["stud", "studhl", "razz"])
@pytest.mark.parametrize("seed", range(25))
def test_a_stud_hand_conserves_chips(game: str, seed: int) -> None:
    rng = random.Random(seed)
    seats = [extras.Seat(style, index + 1, 3000) for index, style in enumerate(make_demo_db.ROSTER[:6])]
    hand = mixed.StudHand(rng, game, seats, 10)
    hand.play(make_demo_db.new_deck(rng))
    assert sum(seat.stack for seat in seats) + hand.rake == 3000 * 6
    assert hand.pot == sum(seat.committed for seat in seats)
    assert all(len(seat.cards) == 7 for seat in hand.shown), "a showdown hand has seven cards"


@pytest.mark.parametrize("seed", range(40))
def test_a_draw_hand_conserves_chips(seed: int) -> None:
    rng = random.Random(seed)
    seats = [extras.Seat(style, index + 1, 3000) for index, style in enumerate(make_demo_db.ROSTER[:6])]
    hand = mixed.DrawHand(rng, seats, 10, seed % 6)
    hand.play(make_demo_db.new_deck(rng))
    assert sum(seat.stack for seat in seats) + hand.rake == 3000 * 6
    assert all(len(seat.cards) == 5 for seat in seats)


@pytest.mark.parametrize("button", [0, 1])
def test_a_heads_up_draw_hand_has_the_button_post_the_small_blind_and_open(button: int) -> None:
    rng = random.Random(button)
    seats = [extras.Seat(style, index + 1, 3000) for index, style in enumerate(make_demo_db.ROSTER[:2])]
    hand = mixed.DrawHand(rng, seats, 10, button)
    hand.play(make_demo_db.new_deck(rng))
    assert hand.sb_seat is seats[button]
    assert hand.bb_seat is seats[1 - button]
    first_act = next(event for event in hand.events if event[0] == "act")
    assert first_act[1] is seats[button], "heads-up the button acts first before the draw"


def test_the_mixed_rotations_deal_the_games_their_name_promises(small_extras) -> None:
    games: dict[str, set[str]] = {"HORSE": set(), "HOSE": set(), "8-Game": set()}
    for path in small_extras.mixed_files:
        for mix, found in games.items():
            if path.stem.endswith(mix):
                found.update(re.findall(rf"{mix} \((.+?), ", path.read_text(encoding="utf-8")))
    assert games["HORSE"] == {
        "Hold'em Limit",
        "Omaha Hi/Lo Limit",
        "Razz Limit",
        "7 Card Stud Limit",
        "7 Card Stud Hi/Lo Limit",
    }
    assert games["HOSE"] == games["HORSE"] - {"Razz Limit"}
    assert games["8-Game"] == games["HORSE"] | {
        "Triple Draw 2-7 Lowball Limit",
        "Hold'em No Limit",
        "Omaha Pot Limit",
    }


def test_the_mixed_games_import_as_stud_razz_and_draw(imported_extras) -> None:
    _report, database = imported_extras
    games = {
        category
        for (category,) in _scalar_rows(
            database,
            "SELECT DISTINCT g.category FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId",
        )
    }
    assert {"studhi", "studhilo", "razz", "27_3draw", "omahahilo", "holdem"} <= games


def test_the_mixed_tournaments_are_dealt_with_a_summary_each(small_extras) -> None:
    horse = [path for path in small_extras.stars_files if path.parent.name == "hands_mixed"]
    assert len(horse) == 3
    for path in horse:
        text = path.read_text(encoding="utf-8")
        mix = path.stem.rsplit(" ", 1)[-1]
        assert re.search(rf"USD {re.escape(mix)} \(.+\) - Level ", text)
        assert "finished the tournament in" in text or "wins the tournament" in text
        summary = path.with_name(path.name.replace("HH", "TS", 1).replace(".txt", ".summary.txt"))
        assert summary.exists()


@pytest.mark.parametrize("seed", range(6))
def test_a_mixed_tournament_hand_never_needs_a_side_pot(seed: int) -> None:
    rng = random.Random(seed)
    spec = mixed.SNG_8GAME
    tournament = mixed.MixedTournament(rng, spec, extras._opponents(rng, spec.players - 1))
    texts, _summary, _next_id, result = tournament.play(1, 1, make_demo_db.DEMO_ANCHOR)
    assert texts, "the tournament dealt at least a hand"
    assert sorted(place for _name, place in result.places) == list(range(1, spec.players + 1))
    games = {line.split("(")[1].split(")")[0] for text in texts for line in text.splitlines()[:1] if "(" in line}
    assert games, "every hand names its game"
    for text in texts:
        total = sum(int(m) for m in re.findall(r"collected (\d+) from pot", text))
        pot = int(re.search(r"Total pot (\d+)", text).group(1))
        assert total == pot, "the pot is paid out in full"


def test_the_mixed_tournaments_import_with_their_rankings(imported_extras) -> None:
    _report, database = imported_extras
    tournament_games = {
        category
        for (category,) in _scalar_rows(
            database,
            "SELECT DISTINCT g.category FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId WHERE g.type = 'tour'",
        )
    }
    assert {"studhi", "razz", "27_3draw", "omahahilo", "holdem"} <= tournament_games


@pytest.mark.parametrize("seed", range(8))
def test_players_still_in_when_the_hero_is_out_are_placed_by_their_chips(seed: int) -> None:
    rng = random.Random(seed)
    tournament = extras.Tournament(rng, extras.SNG, extras._opponents(rng, extras.SNG.players - 1))
    _texts, _summary, _next_id, result = tournament.play(extras.STARS_TOURNEY_HAND_ID, 1, datetime(2026, 1, 1, 20))
    place_of = dict(result.places)
    survivors = sorted(tournament.alive, key=lambda name: place_of[name])
    chips = [tournament.stacks[name] for name in survivors]
    assert chips == sorted(chips, reverse=True), "a bigger stack must not finish below a smaller one"
