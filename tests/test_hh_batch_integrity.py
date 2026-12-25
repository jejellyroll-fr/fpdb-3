"""The anonymised copy is compared with its source, value by value (#1629).

Every hand here is invented. ``_mask`` stands for the privacy policy: a few
literal replacements written for these hands, sharing no code with the checker.
"""

# An assertion names the empty value it expects.
# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

import re
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_batch.contracts import IdentityPlan, IdRegistry, Severity, TransformContext, blocks
from fpdb_3_legacy.hh_batch.integrity import verify_batch, verify_file
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers.hh_synthetic import HOLDEM_HAND, OMAHA_HILO_HAND, STUD_HI_HAND

ALIASES = {"Alice": "villain1", "Bob": "villain2", "Charlie": "Hero", "David": "villain3", "Emma": "villain4"}
HAND_IDS = {
    "880000000001": "1000001",
    "880000000002": "1000002",
    "880000000003": "1000003",
    "880000000010": "1000010",
    "880000000011": "1000011",
    "880000000020": "1000020",
    "880000000021": "1000021",
    "880000000030": "1000030",
}
TABLES = {"Aludra II": "Table 1"}
TOURNAMENTS = {"9900000001": "500001", "9900000002": "500002"}
# Whole weeks on the written time, from EST into EDT.
SHIFT = timedelta(weeks=-30)


def _transcript(*hands: str) -> str:
    return "\n\n\n".join(hand.strip("\n") for hand in hands) + "\n\n\n"


def _seats(*players: tuple[str, int]) -> str:
    return "".join(f"Seat {seat}: {name} ({chips} in chips)\n" for seat, (name, chips) in enumerate(players, start=1))


THREE = (("Alice", 1500), ("Bob", 1500), ("Charlie", 1500))

RAZZ_HAND = (
    "PokerStars Hand #880000000010: Tournament #9900000001, $10+$1 USD HORSE (Razz Limit)"
    " - Level IV (50/100) - 2024/01/15 12:10:00 ET\n"
    "Table '9900000001 3' 8-max\n" + _seats(*THREE) + "Alice: posts the ante 10\n"
    "Bob: posts the ante 10\n"
    "Charlie: posts the ante 10\n"
    "*** 3rd STREET ***\n"
    "Dealt to Alice [Kd]\n"
    "Dealt to Bob [2h]\n"
    "Dealt to Charlie [As 3c 4d]\n"
    "Alice: brings in for 15\n"
    "Bob: calls 15\n"
    "Charlie: raises 35 to 50\n"
    "Alice: folds\n"
    "Bob: calls 35\n"
    "*** 4th STREET ***\n"
    "Dealt to Bob [2h] [9s]\n"
    "Dealt to Charlie [As 3c 4d] [5h]\n"
    "Charlie: bets 50\n"
    "Bob: folds\n"
    "Uncalled bet (50) returned to Charlie\n"
    "Charlie collected 145 from pot\n"
    "Charlie: doesn't show hand\n"
    "*** SUMMARY ***\n"
    "Total pot 145 | Rake 0\n"
    "Seat 1: Alice folded on the 3rd Street\n"
    "Seat 2: Bob folded on the 4th Street\n"
    "Seat 3: Charlie collected (145)\n"
)

# Alice is all in for 100: main pot 300, side pot 40, each split high and low.
SIDE_POT_HAND = (
    "PokerStars Hand #880000000011: Tournament #9900000001, $10+$1 USD HORSE (Omaha Hi/Lo Limit)"
    " - Level III (40/80) - 2024/01/15 12:14:00 ET\n"
    "Table '9900000001 3' 8-max Seat #1 is the button\n"
    + _seats(("Alice", 100), ("Bob", 1500), ("Charlie", 1500))
    + "Bob: posts small blind 20\n"
    "Charlie: posts big blind 40\n"
    "*** HOLE CARDS ***\n"
    "Dealt to Charlie [Ah 2h Kc Qs]\n"
    "Alice: raises 40 to 80\n"
    "Bob: calls 60\n"
    "Charlie: calls 40\n"
    "*** FLOP *** [3c 4d 9s]\n"
    "Bob: checks\n"
    "Charlie: bets 40\n"
    "Alice: calls 20 and is all-in\n"
    "Bob: calls 40\n"
    "*** TURN *** [3c 4d 9s] [Jd]\n"
    "Bob: checks\n"
    "Charlie: checks\n"
    "*** RIVER *** [3c 4d 9s Jd] [Qc]\n"
    "Bob: checks\n"
    "Charlie: checks\n"
    "*** SHOW DOWN ***\n"
    "Bob: shows [Ad Ks Kh 8c] (HI: a pair of Kings)\n"
    "Charlie: shows [Ah 2h Kc Qs] (LO: 9,4,3,2,A)\n"
    "Bob collected 20 from side pot\n"
    "Charlie collected 20 from side pot\n"
    "Alice: shows [9d 9h Th Tc] (HI: three of a kind, Nines)\n"
    "Bob collected 150 from main pot\n"
    "Charlie collected 150 from main pot\n"
    "*** SUMMARY ***\n"
    "Total pot 340 Main pot 300. Side pot 40. | Rake 0\n"
    "Board [3c 4d 9s Jd Qc]\n"
    "Seat 1: Alice (button) showed [9d 9h Th Tc] and lost with HI: three of a kind, Nines\n"
    "Seat 2: Bob (small blind) showed [Ad Ks Kh 8c] and won (170) with HI: a pair of Kings\n"
    "Seat 3: Charlie (big blind) showed [Ah 2h Kc Qs] and won (170) with LO: 9,4,3,2,A\n"
)

OMAHA_PL_HAND = (
    "PokerStars Hand #880000000020: Tournament #9900000002, $10+$1 USD 8-Game (Omaha Pot Limit)"
    " - Level V (50/100) - 2024/01/15 13:00:00 ET\n"
    "Table '9900000002 1' 6-max Seat #1 is the button\n" + _seats(*THREE) + "Bob: posts small blind 50\n"
    "Charlie: posts big blind 100\n"
    "*** HOLE CARDS ***\n"
    "Dealt to Charlie [Ah 2h Kc Qs]\n"
    "Alice: folds\n"
    "Bob: folds\n"
    "Uncalled bet (50) returned to Charlie\n"
    "Charlie collected 100 from pot\n"
    "Charlie: doesn't show hand\n"
    "*** SUMMARY ***\n"
    "Total pot 100 | Rake 0\n"
    "Seat 1: Alice (button) folded before Flop (didn't bet)\n"
    "Seat 2: Bob (small blind) folded before Flop\n"
    "Seat 3: Charlie (big blind) collected (100)\n"
)

TRIPLE_DRAW_HAND = (
    "PokerStars Hand #880000000021: Tournament #9900000002, $10+$1 USD 8-Game (Triple Draw 2-7 Lowball Limit)"
    " - Level VI (100/200) - 2024/01/15 13:02:00 ET\n"
    "Table '9900000002 1' 6-max Seat #2 is the button\n" + _seats(*THREE) + "Charlie: posts small blind 50\n"
    "Alice: posts big blind 100\n"
    "*** DEALING HANDS ***\n"
    "Dealt to Charlie [2c 3d 9h Ks Kd]\n"
    "Bob: folds\n"
    "Charlie: calls 50\n"
    "Alice: checks\n"
    "*** FIRST DRAW ***\n"
    "Charlie: discards 2 cards [Ks Kd]\n"
    "Dealt to Charlie [2c 3d 9h] [4s 7h]\n"
    "Alice: stands pat\n"
    "Charlie: checks\n"
    "Alice: bets 100\n"
    "Charlie: calls 100\n"
    "*** SECOND DRAW ***\n"
    "Charlie: discards 1 card [9h]\n"
    "Dealt to Charlie [2c 3d 4s 7h] [5c]\n"
    "Alice: discards 1 card\n"
    "Charlie: checks\n"
    "Alice: checks\n"
    "*** THIRD DRAW ***\n"
    "Charlie: stands pat\n"
    "Alice: stands pat\n"
    "Charlie: checks\n"
    "Alice: checks\n"
    "*** SHOW DOWN ***\n"
    "Charlie: shows [7h 5c 4s 3d 2c] (Lo: 7,5,4,3,2)\n"
    "Alice: mucks hand\n"
    "Charlie collected 400 from pot\n"
    "*** SUMMARY ***\n"
    "Total pot 400 | Rake 0\n"
    "Seat 1: Alice (big blind) mucked [8s 6d 4h 3c 2d]\n"
    "Seat 2: Bob (button) folded before the Draw (didn't bet)\n"
    "Seat 3: Charlie (small blind) showed [7h 5c 4s 3d 2c] and won (400) with Lo: 7,5,4,3,2\n"
)

# A cash hand: dollars, rake, and a player sitting out.
CASH_HAND = (
    "PokerStars Hand #880000000030:  Hold'em No Limit ($0.50/$1.00 USD) - 2024/01/15 14:00:00 ET\n"
    "Table 'Aludra II' 6-max Seat #1 is the button\n"
    "Seat 1: Alice ($100 in chips)\n"
    "Seat 2: Bob ($100 in chips)\n"
    "Seat 3: Charlie ($100 in chips)\n"
    "Seat 4: David ($100 in chips) is sitting out\n"
    "Bob: posts small blind $0.50\n"
    "Charlie: posts big blind $1\n"
    "*** HOLE CARDS ***\n"
    "Dealt to Charlie [As Kd]\n"
    "Alice: raises $2 to $3\n"
    "Bob: folds\n"
    "Charlie: calls $2\n"
    "*** FLOP *** [2c 7d Th]\n"
    "Charlie: checks\n"
    "Alice: bets $4\n"
    "Charlie: folds\n"
    "Uncalled bet ($4) returned to Alice\n"
    "Alice collected $6.20 from pot\n"
    "Alice: doesn't show hand\n"
    "*** SUMMARY ***\n"
    "Total pot $6.50 | Rake $0.30\n"
    "Board [2c 7d Th]\n"
    "Seat 1: Alice (button) collected ($6.20)\n"
    "Seat 2: Bob (small blind) folded before Flop\n"
    "Seat 3: Charlie (big blind) folded on the Flop\n"
)
CASH = _transcript(CASH_HAND)

HORSE = _transcript(STUD_HI_HAND, HOLDEM_HAND, OMAHA_HILO_HAND)
RAZZ_TO_STUD = _transcript(RAZZ_HAND, STUD_HI_HAND)
EIGHT_GAME = _transcript(OMAHA_PL_HAND, TRIPLE_DRAW_HAND)
SIDE_POT = _transcript(SIDE_POT_HAND)

SUMMARY = (
    "PokerStars Tournament #9900000001, HORSE\n"
    "Buy-In: $10.00/$1.00 USD\n"
    "5 players\n"
    "Total Prize Pool: $50.00 USD\n"
    "Tournament started 2024/01/15 11:55:00 ET\n"
    "  1: Charlie (Canada), $35.00 (70%)\n"
    "  2: Alice (France), $15.00 (30%)\n"
)


def _mask(text: str) -> str:
    text = re.sub(r"\b(" + "|".join(ALIASES) + r")\b", lambda m: ALIASES[m[1]], text)
    for old, new in {**HAND_IDS, **TOURNAMENTS, **TABLES}.items():
        text = text.replace(old, new)
    return re.sub(
        r"\d{4}/\d\d/\d\d \d\d:\d\d:\d\d",
        lambda m: (datetime.strptime(m[0], "%Y/%m/%d %H:%M:%S") + SHIFT).strftime("%Y/%m/%d %H:%M:%S"),  # noqa: DTZ007
        text,
    )


def _context(aliases: dict[str, str] | None = None, hands: dict[str, str] | None = None) -> TransformContext:
    return TransformContext(
        IdentityPlan(dict(ALIASES if aliases is None else aliases), "Charlie"),
        IdRegistry(
            {
                "hand": dict(HAND_IDS if hands is None else hands),
                "tournament": dict(TOURNAMENTS),
                "table": dict(TABLES),
            }
        ),
        SHIFT,
    )


@pytest.fixture(scope="module")
def parse(tmp_path_factory):
    directory = tmp_path_factory.mktemp("integrity")
    config = _temp_config(directory)
    converter = get_parser_class("PokerStars")
    count = [0]

    def run(text: str, name: str = "history") -> list:
        count[0] += 1
        path = directory / f"{name}-{count[0]}.txt"
        path.write_text(text, encoding="utf-8")
        parsed = _parse(converter, config, path)
        assert parsed.failed == 0, "the converter must accept the text, or the mutation proves nothing"
        return parsed.hands

    return run


@pytest.fixture
def check(parse):
    def run(source: str, output: str | None = None, context: TransformContext | None = None) -> list:
        output = _mask(source) if output is None else output
        return verify_file(
            parse(source),
            parse(output),
            context or _context(),
            before_text=source,
            after_text=output,
            file_ordinal=4,
        )

    return run


def _reasons(findings: list) -> set[tuple[str, int | None, str]]:
    return {
        (f.code.removeprefix("integrity."), f.hand_ordinal, str(f.params.get("field", f.params.get("street", ""))))
        for f in findings
    }


def _mutated(source: str, old: str, new: str) -> str:
    masked = _mask(source)
    assert old in masked, old
    return masked.replace(old, new, 1)


# A faithful copy passes


@pytest.mark.parametrize(
    "source", [HORSE, RAZZ_TO_STUD, EIGHT_GAME, SIDE_POT, CASH], ids=["horse", "razz", "draw", "side", "cash"]
)
def test_valid_remap_and_time_shift_pass(check, source):
    assert check(source) == []


def test_source_values_are_the_ones_written_above(parse):
    """Independent expectations: what the converter must have read."""
    razz, stud = parse(RAZZ_TO_STUD)
    assert [razz.gametype["category"], stud.gametype["category"]] == ["razz", "studhi"]
    assert razz.collected == [["Charlie", "145"]]
    assert razz.pot.returned == {"Charlie": Decimal("50")}
    assert razz.holecards["THIRD"]["Charlie"] == [["4d"], ["As", "3c"]]

    omaha, draw = parse(EIGHT_GAME)
    assert [omaha.gametype["category"], draw.gametype["category"]] == ["omahahi", "27_3draw"]
    assert [(p[0], p[1], p[2]) for p in draw.players] == [
        (1, "Alice", "1500"),
        (2, "Bob", "1500"),
        (3, "Charlie", "1500"),
    ]
    assert draw.actions["DRAWONE"][:2] == [("Charlie", "discards", Decimal(2), "Ks Kd"), ("Alice", "stands pat")]
    assert draw.actions["DRAWTWO"][1] == ("Alice", "discards", Decimal(1))
    assert draw.collectees == {"Charlie": Decimal("400")}

    (cash,) = parse(CASH)
    assert (cash.gametype["type"], cash.gametype["currency"], cash.tablename) == ("ring", "USD", "Aludra II")
    assert (cash.totalpot, cash.rake) == (Decimal("6.50"), Decimal("0.30"))
    assert [p[1] for p in cash.players] == ["Alice", "Bob", "Charlie"]

    (side,) = parse(SIDE_POT)
    assert side.collectees == {"Bob": Decimal("170"), "Charlie": Decimal("170")}
    assert side.pot.committed == {"Alice": Decimal("100"), "Bob": Decimal("120"), "Charlie": Decimal("120")}
    assert side.actions["FLOP"][2] == ("Alice", "calls", Decimal("20"), True)
    assert side.board["RIVER"] == ["Qc"]


def test_dropped_chat_and_table_talk_are_not_differences(check):
    talk = 'Alice said, "Bob collected 1 from pot?"\nDavid joins the table at seat #6\nEmma is disconnected\n'
    source = HORSE.replace("*** HOLE CARDS ***\n", "*** HOLE CARDS ***\n" + talk.split("\n", 1)[1], 1)
    output = _mask(HORSE)
    assert source != HORSE

    assert check(source, output) == []


def test_a_zoom_source_path_does_not_block_a_neutrally_named_copy(parse):
    before = parse(HORSE, "HH Zoom")

    assert before[0].isFast is True
    assert (
        verify_file(before, parse(_mask(HORSE)), _context(), before_text=HORSE, after_text=_mask(HORSE), file_ordinal=0)
        == []
    )


# One element at a time


@pytest.mark.parametrize(
    ("source", "old", "new", "expected"),
    [
        pytest.param(
            HORSE,
            "Hero: bets 30",
            "Hero: bets 31",
            {("actions", 1, "actions.FLOP"), ("structure", 1, "action")},
            id="amount",
        ),
        pytest.param(
            HORSE,
            "Board [2c 7d Th]\nSeat 1",
            "Board [2c 7d Tc]\nSeat 1",
            {("structure", 1, "board")},
            id="summary-board-card",
        ),
        pytest.param(
            HORSE, "*** FLOP *** [2c 7d Th]", "*** FLOP *** [2c 7d Tc]", {("board", 1, "board.FLOP")}, id="card"
        ),
        pytest.param(
            HORSE,
            "Dealt to Hero [As Kd]",
            "Dealt to Hero [As Kc]",
            {("cards", 1, "holecards.PREFLOP"), ("structure", 1, "dealt")},
            id="hole-card",
        ),
        pytest.param(
            HORSE,
            "[5c 9s Kh]",
            "[5c Kh 9s]",
            {("cards", 0, "holecards.THIRD")},
            id="private-card-exposed",
        ),
        pytest.param(
            HORSE,
            "Uncalled bet (10) returned to Hero\n",
            "",
            {("returns", 0, "returned"), ("structure", 0, "uncalled")},
            id="lost-return",
        ),
        pytest.param(
            HORSE,
            "Seat 3: Hero (1500 in chips)",
            "Seat 3: Hero (1501 in chips)",
            {("seating", 0, "seats")},
            id="stack",
        ),
        pytest.param(
            HORSE,
            "Seat #1 is the button",
            "Seat #2 is the button",
            {("seating", 1, "button"), ("structure", 1, "table")},
            id="button",
        ),
        pytest.param(HORSE, "posts the ante 5", "posts the ante 6", {("blinds", 0, "antes")}, id="ante"),
        pytest.param(HORSE, "brings in for 10", "brings in for 11", {("actions", 0, "actions.THIRD")}, id="bring-in"),
        pytest.param(HORSE, "Level II (30/60)", "Level III (30/60)", {("game", 1, "level")}, id="level"),
        pytest.param(HORSE, "8-max", "9-max", {("seating", 0, "max_seats")}, id="max-seats"),
        pytest.param(HORSE, "'500001 3'", "'500001 4'", {("identifier", 0, "table")}, id="table-number"),
        pytest.param(SIDE_POT, " and is all-in", "", {("structure", 0, "action")}, id="all-in-marker"),
        pytest.param(
            SIDE_POT,
            "Main pot 300. Side pot 40.",
            "Main pot 299. Side pot 41.",
            {("structure", 0, "pot_total")},
            id="main-and-side-pot",
        ),
        pytest.param(
            SIDE_POT,
            "villain2 collected 150 from main pot\nHero collected 150",
            "villain2 collected 151 from main pot\nHero collected 149",
            {("structure", 0, "collection")},
            id="one-chip-body",
        ),
        pytest.param(
            EIGHT_GAME,
            "villain1: stands pat\nHero: checks\nvillain1: bets",
            "Hero: checks\nvillain1: bets",
            {("exchange_missing", 1, "DRAWONE"), ("draw", 1, "exchanges.DRAWONE"), ("structure", 1, "draw")},
            id="missing-exchange",
        ),
        pytest.param(
            EIGHT_GAME,
            "villain1: discards 1 card",
            "villain1: stands pat",
            {("draw", 1, "exchanges.DRAWTWO")},
            id="discard-to-stand-pat",
        ),
        pytest.param(
            EIGHT_GAME,
            "villain1: discards 1 card",
            "villain1: discards 2 cards",
            {("draw", 1, "exchanges.DRAWTWO")},
            id="draw-count",
        ),
        pytest.param(
            EIGHT_GAME,
            "Hero: discards 1 card [9h]",
            "Hero: discards 1 card [4s]",
            {("draw", 1, "discards.DRAWTWO")},
            id="discarded-card",
        ),
        pytest.param(
            EIGHT_GAME,
            "[2c 3d 4s 7h] [5c]",
            "[2c 3d 4s 7h] [6c]",
            {("cards", 1, "holecards.DRAWTWO")},
            id="replacement-card",
        ),
        pytest.param(
            HORSE,
            "villain3: folds\nvillain4: folds\nvillain1: folds",
            "villain4: folds\nvillain3: folds\nvillain1: folds",
            {("actions", 1, "actions.PREFLOP"), ("structure", 1, "action")},
            id="action-order",
        ),
        pytest.param(
            EIGHT_GAME,
            "Triple Draw 2-7 Lowball Limit",
            "Triple Draw 2-7 Lowball Pot Limit",
            {("game", 1, "limitType"), ("structure", 1, "header")},
            id="limit",
        ),
        pytest.param(
            HORSE,
            "HORSE (Omaha Hi/Lo Limit)",
            "HORSE (Omaha Limit)",
            {("game", 2, "category"), ("structure", 2, "header")},
            id="variant",
        ),
        pytest.param(CASH, "Rake $0.30", "Rake $0.20", {("payouts", 0, "rake")}, id="rake"),
        pytest.param(CASH, " is sitting out", "", {("structure", 0, "seat")}, id="sitting-out"),
        pytest.param(CASH, "'Table 1'", "'Table 2'", {("identifier", 0, "table")}, id="cash-table"),
    ],
)
def test_each_mutation_fails_its_check(check, source, old, new, expected):
    output = _mutated(source, old, new)

    findings = check(source, output)

    assert expected <= _reasons(findings)
    assert blocks(findings)


@pytest.mark.parametrize("where", ["summary", "body-and-summary"])
def test_one_chip_moved_between_winners_keeps_the_total_and_fails(check, where):
    output = _mutated(SIDE_POT, "won (170) with HI", "won (171) with HI").replace(
        "won (170) with LO", "won (169) with LO"
    )
    if where == "body-and-summary":
        output = output.replace("villain2 collected 150", "villain2 collected 151").replace(
            "Hero collected 150", "Hero collected 149"
        )

    reasons = _reasons(check(SIDE_POT, output))

    assert {("payouts", 0, "collectees"), ("payouts", 0, "collected"), ("structure", 0, "summary_seat")} <= reasons
    assert (("structure", 0, "collection") in reasons) is (where == "body-and-summary")


def test_a_changed_currency_is_caught(check):
    output = _mask(CASH).replace("$", "\u20ac").replace("USD", "EUR")

    reasons = _reasons(check(CASH, output))

    assert {("game", 0, "currency"), ("structure", 0, "header")} <= reasons


def test_swapped_high_and_low_labels_are_caught(check):
    output = _mask(SIDE_POT)
    high, low = "with HI: a pair of Kings", "with LO: 9,4,3,2,A"
    assert high in output
    assert low in output
    output = output.replace(high, "\0").replace(low, high).replace("\0", low)

    assert ("structure", 0, "summary_seat") in _reasons(check(SIDE_POT, output))


# The declared hero, checked against both sides


@pytest.mark.parametrize(
    ("old", "new"),
    [("Dealt to Charlie [As Kd]\n", ""), ("Dealt to Charlie", "Dealt to Bob")],
    ids=["lost", "someone-else"],
)
def test_a_hero_wrong_on_both_sides_is_not_verified(check, old, new):
    source = HORSE.replace(old, new)
    assert source != HORSE

    assert ("hero", 1, "declared_hero") in _reasons(check(source))


def test_a_hand_the_hero_does_not_play_passes(check):
    others = (
        CASH.replace("Seat 3: Charlie ($100", "Seat 3: Emma ($100")
        .replace("Charlie", "Emma")
        .replace("Dealt to Emma [As Kd]\n", "")
    )

    assert check(others) == []


def test_a_section_name_read_from_the_file_is_never_reported(check):
    source = HORSE.replace("Charlie: doesn't show hand\n", "*** Alice ***\nCharlie: doesn't show hand\n", 1)
    output = _mask(source).replace("Hero: doesn't show hand", "Hero: shows [5c 9s Kh]", 1)

    findings = check(source, output)

    assert [f.params["section"] for f in findings if f.code == "integrity.structure"] == ["other"]
    assert "Alice" not in repr(findings)


def test_swapped_players_with_an_unchanged_name_set(check):
    output = _mask(HORSE).replace("villain1", "\0").replace("villain2", "villain1").replace("\0", "villain2")

    reasons = _reasons(check(HORSE, output))

    assert {("seating", hand, "seats") for hand in range(3)} <= reasons
    assert ("structure", 0, "seat") in reasons


def test_a_missing_exchange_in_the_source_is_never_verified(check):
    source = EIGHT_GAME.replace("Alice: stands pat\nCharlie: checks\nAlice: bets", "Charlie: checks\nAlice: bets")
    assert source != EIGHT_GAME

    findings = check(source)

    assert {(f.code, f.params["side"], f.params["seat"]) for f in findings} == {
        ("integrity.exchange_missing", "source", 1),
        ("integrity.exchange_missing", "output", 1),
    }


@pytest.mark.parametrize(
    ("hands", "expected"),
    [
        pytest.param((STUD_HI_HAND, OMAHA_HILO_HAND), {("hand_missing", 1), ("hand_count", None)}, id="lost"),
        pytest.param(
            (STUD_HI_HAND, HOLDEM_HAND, HOLDEM_HAND, OMAHA_HILO_HAND),
            {("hand_duplicated", 2), ("hand_count", None)},
            id="duplicated",
        ),
        pytest.param((STUD_HI_HAND, OMAHA_HILO_HAND, HOLDEM_HAND), {("hand_order", None)}, id="reordered"),
    ],
)
def test_lost_duplicated_and_reordered_hands(check, hands, expected):
    findings = check(HORSE, _mask(_transcript(*hands)))

    assert {(code, hand) for code, hand, _field in _reasons(findings)} == expected


@pytest.mark.parametrize("written", ["2024/01/15 12:00:00", "2023/06/19 12:00:01"], ids=["unshifted", "one-second"])
def test_a_wrong_written_time_is_reported(check, written):
    output = _mutated(HORSE, "2023/06/19 12:00:00", written)

    assert _reasons(check(HORSE, output)) == {("structure", 0, "header"), ("time", 0, "startTime")}


def test_a_hand_the_converter_did_not_return_is_partial(parse):
    output = _mask(HORSE)

    findings = verify_file(
        parse(HORSE)[:2], parse(output)[:2], _context(), before_text=HORSE, after_text=output, file_ordinal=0
    )

    assert [(f.code, f.params["side"]) for f in findings] == [
        ("integrity.partial_parse", "source"),
        ("integrity.partial_parse", "output"),
    ]


# The two layers each stand alone


def test_changed_objects_with_clean_text_are_caught(parse):
    output = _mask(HORSE)
    after = parse(output)
    after[1].collectees["Hero"] += 1
    after[1].rake = None

    reasons = _reasons(
        verify_file(parse(HORSE), after, _context(), before_text=HORSE, after_text=output, file_ordinal=0)
    )

    assert reasons == {("payouts", 1, "collectees"), ("payouts", 1, "rake"), ("missing_field", 1, "rake")}


def test_changed_text_with_clean_objects_is_caught(parse):
    output = _mask(HORSE)
    after_text = output.replace("Hero: doesn't show hand", "Hero: shows [5c 9s Kh]", 1)

    findings = verify_file(
        parse(HORSE), parse(output), _context(), before_text=HORSE, after_text=after_text, file_ordinal=0
    )

    assert [(f.code, f.hand_ordinal, f.params["field"], f.params["section"]) for f in findings] == [
        ("integrity.structure", 0, "showdown", "3rd_street")
    ]


# Nothing unverifiable passes


@pytest.mark.parametrize(
    ("before_text", "code"),
    [
        (HORSE, "partial_parse"),
        ("", "no_hands"),
        ("Winamax Poker - something\n", "unsupported_format"),
        # A transcript whose headers are not recognised is not a summary.
        (SUMMARY + STUD_HI_HAND.replace("PokerStars Hand #", "Hand "), "unsupported_format"),
    ],
    ids=["transcript", "empty", "other-room", "unread-headers"],
)
def test_no_hands_is_never_verified(before_text, code):
    findings = verify_file([], [], _context(), before_text=before_text, after_text=before_text, file_ordinal=0)

    assert f"integrity.{code}" in {f.code for f in findings}
    assert blocks(findings)


def test_undeclared_players_and_identifiers_block(check):
    aliases = {name: alias for name, alias in ALIASES.items() if name != "David"}
    output = _mask(HORSE).replace("villain3", "David")

    assert ("unmapped_player", 0, "") in _reasons(check(HORSE, output, _context(aliases=aliases)))
    assert ("unmapped_id", 0, "hand") in _reasons(check(HORSE, context=_context(hands={})))


def test_links_must_stay_one_to_one(check):
    colliding = dict(HAND_IDS, **{"880000000002": "1000001"})
    swapped = dict(ALIASES, Alice="Bob", Bob="Alice")

    assert ("id_collision", None, "hand") in _reasons(check(HORSE, context=_context(hands=colliding)))
    assert ("alias_collision", None, "") in _reasons(check(HORSE, context=_context(aliases=swapped)))


def test_a_check_that_cannot_finish_blocks_without_quoting(caplog):
    class Broken:
        @property
        def handid(self):
            raise RuntimeError("Alice 880000000001")

    findings = verify_file(
        [Broken()], [Broken()], _context(), before_text=HORSE, after_text=_mask(HORSE), file_ordinal=2
    )

    assert [(f.code, f.severity, f.file_ordinal) for f in findings] == [("integrity.check_failed", Severity.BLOCKER, 2)]
    assert "Alice" not in caplog.text + repr(findings)


def test_findings_quote_nothing_from_the_files(check):
    findings = check(SIDE_POT, _mask(SIDE_POT).replace("villain1", "Alice").replace("Ah 2h", "Ah 3h"))

    assert findings
    text = repr(findings)
    for secret in ("Alice", "Bob", "Charlie", "villain", "880000000011", "9900000001", "Ah", "2h", str(Path.home())):
        assert secret not in text


# Tournament summaries


def _summary_check(output: str) -> list:
    return verify_file([], [], _context(), before_text=SUMMARY, after_text=output, file_ordinal=1)


def test_a_summary_keeps_ranks_and_prizes_and_may_lose_countries():
    masked = _mask(SUMMARY)

    assert _summary_check(masked) == []
    assert _summary_check(masked.replace(" (Canada)", " ()").replace(" (France)", " ()")) == []
    assert blocks(_summary_check(masked.replace("$35.00", "$36.00")))
    assert blocks(_summary_check(masked.replace("500001", "500002")))


def _batch(summary_after: str, *, played: bool = True, **options) -> list:
    hands = [([], [], HORSE, _mask(HORSE), 0)] if played else []
    return verify_batch([*hands, ([], [], SUMMARY, summary_after, 1)], _context(), **options)


def test_a_summary_must_belong_to_hands_of_the_batch():
    assert _batch(_mask(SUMMARY)) == []
    for findings in (_batch(_mask(SUMMARY), played=False), _batch(_mask(SUMMARY).replace("500001", "500002"))):
        assert [(f.code, f.severity, f.file_ordinal) for f in findings] == [
            ("integrity.summary_unmatched", Severity.BLOCKER, 1)
        ]
    orphan = _batch(_mask(SUMMARY), played=False, require_summary_match=False)
    assert [f.severity for f in orphan] == [Severity.WARNING]


def test_the_same_hand_in_two_files_is_reported():
    findings = verify_batch([([], [], HORSE, _mask(HORSE), 0), ([], [], HORSE, _mask(HORSE), 1)], _context())

    assert [(f.code, f.severity, f.file_ordinal) for f in findings] == [
        ("integrity.duplicate_hand", Severity.WARNING, 1)
    ]
