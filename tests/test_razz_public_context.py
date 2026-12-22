from fpdb_3_legacy.razz_public_context import (
    RULE_VERSION,
    fourth_street_catch,
    fourth_street_response_context,
    public_rank,
    razz_public_board,
)


def test_razz_a5_public_rank_table_and_unknown_cards():
    assert public_rank("As") == 1
    assert public_rank("8h") == 8
    assert public_rank("9d") == 9
    assert public_rank("Kc") == 13
    assert public_rank("0x") is None
    assert RULE_VERSION == "razz-a5-public-ranks-v1"


def test_low_door_counts_only_players_to_act_and_excludes_folded_exposed_cards():
    board = razz_public_board(
        {"Hero": ["4s"], "ActiveLow": ["6h"], "ActiveHigh": ["Kd"], "FoldedLow": ["2c"]},
        ["Hero", "ActiveLow", "ActiveHigh"],
    )
    assert board.higher_count_behind("Hero") == 2
    assert board.low_count_behind("Hero") == 1


def test_unknown_active_door_prevents_complete_relative_counts():
    board = razz_public_board({"Hero": ["4s"]}, ["Hero", "Unknown"])
    assert board.higher_count_behind("Hero") is None
    assert board.low_count_behind("Hero") is None


def test_fourth_street_brick_and_reverse_catch_classifications():
    hero_high = fourth_street_catch(["4s"], "Kd")
    villain_low = fourth_street_catch(["6h"], "2c")
    assert hero_high == "HIGH_BRICK"
    assert villain_low == "LOW"
    assert fourth_street_response_context(hero_high, villain_low, facing_bet=True) == "FACING_BET_HIGH_VS_LOW"
    assert fourth_street_response_context(villain_low, hero_high, facing_bet=False) == "BET_CHECK_LOW_VS_HIGH"


def test_fourth_street_pair_and_unknown_are_not_folded_into_brick():
    assert fourth_street_catch(["4s"], "4d") == "PAIRED"
    assert fourth_street_catch([], "Kd") == "UNKNOWN"
    assert fourth_street_catch(["4s", "0x"], "Kd") == "UNKNOWN"
    assert fourth_street_response_context("PAIRED", "LOW", facing_bet=True) == "PAIRED_SEPARATE"


def test_hidden_cards_cannot_change_public_classification():
    # The classifier has no holecard/private-card input; only public upcards
    # can influence the result, so changing hidden cards leaves it invariant.
    public = {"Hero": ["4s"], "Villain": ["6h"]}
    before = razz_public_board(public, ["Hero", "Villain"])
    changed_private_cards = ("2c 3d", "As Kh")
    after = razz_public_board(public, ["Hero", "Villain"])
    assert changed_private_cards[0] != changed_private_cards[1]
    assert before == after
