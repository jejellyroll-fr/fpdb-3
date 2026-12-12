"""Absolute stud and razz hands from mixed games (8 Game Mix +, HORSE).

Five hands transcribed from public posts, player names replaced by aliases.
The parsed pot is checked against the "Total Pot" the room printed.
"""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.AbsoluteToFpdb import Absolute

CORPUS = Path(__file__).resolve().parents[1] / "regression-test-files"
HORSE = CORPUS / "cash/Absolute/Stud/7-StudHL-USD-3-6-200804.HORSE.no.table.line.txt"
STUD8 = CORPUS / "tour/Absolute/Stud/7-StudHL-8Game-MTT-201001.txt"
RAZZ_A = CORPUS / "tour/Absolute/Stud/Razz-8Game-MTT-201001.a.txt"
RAZZ_B = CORPUS / "tour/Absolute/Stud/Razz-8Game-MTT-201001.b.txt"
RAZZ_C = CORPUS / "tour/Absolute/Stud/Razz-8Game-MTT-201001.c.txt"


def parse(config, path):
    hands = Absolute(config=config, in_path=str(path), autostart=True).getProcessedHands()
    assert len(hands) == 1
    return hands[0]


@pytest.mark.parametrize(
    ("path", "category", "kind", "pot"),
    [
        (HORSE, "studhilo", "ring", "60.50"),
        (STUD8, "studhilo", "tour", "18772"),
        (RAZZ_A, "razz", "tour", "5419"),
        (RAZZ_B, "razz", "tour", "4320"),
        (RAZZ_C, "razz", "tour", "26762"),
    ],
)
def test_the_game_and_the_pot_match_the_header_and_the_summary(legacy_config, path, category, kind, pot) -> None:
    hand = parse(legacy_config, path)
    assert hand.gametype["base"] == "stud"
    assert hand.gametype["category"] == category
    assert hand.gametype["limitType"] == "fl"
    assert hand.gametype["type"] == kind
    assert hand.totalpot == Decimal(pot)


def test_a_stud_tournament_level_is_read_as_small_bet_and_big_bet(legacy_config) -> None:
    hand = parse(legacy_config, STUD8)  # "Normal 800/1,600"
    assert hand.tourNo == "4960102"
    assert (hand.gametype["sb"], hand.gametype["bb"]) == ("400", "800")


def test_the_cards_of_each_street_are_stored_once(legacy_config) -> None:
    hand = parse(legacy_config, RAZZ_C)
    assert hand.join_holecards("P02", asList=True) == ["As", "6h", "5s", "7c", "Ts", "Kc", "Ks"]
    assert hand.join_holecards("P07", asList=True) == ["Ah", "2s", "4s", "5d", "Qh", "3d", "2c"]
    # A folded opponent: two unknown down cards and the up card he showed.
    assert hand.join_holecards("P03", asList=True) == ["0x", "0x", "3c"]


def test_a_hero_stud_hand_keeps_seven_cards(legacy_config) -> None:
    hand = parse(legacy_config, STUD8)
    assert hand.join_holecards("P04", asList=True) == ["2d", "4d", "4h", "5s", "Ad", "9s", "3s"]


def test_a_horse_cash_hand_with_no_table_line_and_a_bring_in_without_a_period(legacy_config) -> None:
    hand = parse(legacy_config, HORSE)
    assert hand.gametype["bb"] == "3.00"
    assert hand.rake == Decimal("0.50")
    assert hand.join_holecards("P01", asList=True) == ["3c", "2c", "7s", "4s", "8h", "4c", "8c"]
    assert hand.join_holecards("P02", asList=True) == ["5h", "6d", "3d", "Qd", "2d", "Qs", "8s"]
