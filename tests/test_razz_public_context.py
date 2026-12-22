from types import SimpleNamespace

from fpdb_3_legacy.razz_public_context import (
    RULE_VERSION,
    fourth_street_catch,
    fourth_street_response_context,
    public_rank,
    razz_public_board,
    razz_public_board_at_decision,
)


def test_razz_a5_public_rank_table_and_unknown_cards():
    assert public_rank("As") == 1
    assert public_rank("8h") == 8
    assert public_rank("9d") == 9
    assert public_rank("Kc") == 13
    assert public_rank("0x") is None
    assert public_rank("Asx") is None
    assert public_rank("1s") is None
    assert public_rank("A?") is None
    assert RULE_VERSION == "razz-a5-public-ranks-v1"


def test_low_door_counts_only_players_to_act_and_excludes_folded_exposed_cards():
    board = razz_public_board(
        {"Hero": ["4s"], "ActiveLow": ["6h"], "ActiveHigh": ["Kd"], "FoldedLow": ["2c"]},
        ["Hero", "ActiveLow", "ActiveHigh"],
    )
    assert board.higher_count_behind("Hero") == 2
    assert board.low_count_behind("Hero") == 1


def test_low_count_behind_uses_opponents_door_cards_not_latest_upcards():
    board = razz_public_board(
        {"Hero": ["4s", "9c", "2d"], "Active": ["6h", "Kd", "2c"]},
        ["Hero", "Active"],
    )
    assert board.low_count_behind("Hero") == 1


def test_missing_fourth_card_is_unknown_and_future_cards_are_ignored():
    missing = razz_public_board(
        {"Hero": ["4s"], "Villain": ["6h"]},
        ["Hero", "Villain"],
        expected_exposed_count=2,
    )
    assert missing.low_count_behind("Hero") is None
    later = razz_public_board(
        {"Hero": ["4s", "9c", "2d"], "Villain": ["6h", "Kd", "2c"]},
        ["Hero", "Villain"],
        expected_exposed_count=2,
    )
    assert later.ranks("Hero") == (4, 9)
    assert later.low_count_behind("Hero") == 1


def test_decision_projection_orders_third_before_fourth_independent_of_row_order():
    """Synthetic DecisionContext permutations cover parser line-order variance."""
    canonical = SimpleNamespace(
        variant="razz",
        street=1,
        player_id="Hero",
        opponents_able_to_respond=("Villain",),
        exposed_upcards=(
            ("Hero", "THIRD", ("Qc",)),
            ("Hero", "FOURTH", ("2d",)),
            ("Villain", "THIRD", ("7s",)),
            ("Villain", "FOURTH", ("Kd",)),
        ),
    )
    reversed_rows = SimpleNamespace(
        **{
            **vars(canonical),
            "exposed_upcards": tuple(reversed(canonical.exposed_upcards)),
        }
    )

    canonical_board = razz_public_board_at_decision(canonical)
    reversed_board = razz_public_board_at_decision(reversed_rows)

    assert canonical_board is not None
    assert reversed_board is not None
    assert canonical_board.ranks("Villain") == (7, 13)
    assert reversed_board.ranks("Villain") == (7, 13)
    assert canonical_board.low_count_behind("Hero") == 1
    assert reversed_board.low_count_behind("Hero") == 1


def test_two_fourth_rows_cannot_replace_a_missing_third_card():
    """Synthetic incomplete prefix keeps future cards from filling the THIRD gap."""
    context = SimpleNamespace(
        variant="razz",
        street=1,
        player_id="Hero",
        opponents_able_to_respond=("Villain",),
        exposed_upcards=(
            ("Hero", "THIRD", ("Qc",)),
            ("Hero", "FOURTH", ("2d",)),
            ("Villain", "FOURTH", ("Kd",)),
            ("Villain", "FOURTH", ("5s",)),
            ("Villain", "FIFTH", ("3h",)),
            ("Villain", "SEVENTH", ("Qs",)),
        ),
    )

    board = razz_public_board_at_decision(context)

    assert board is not None
    assert board.low_count_behind("Hero") is None


def test_unknown_active_door_prevents_complete_relative_counts():
    board = razz_public_board({"Hero": ["4s"]}, ["Hero", "Unknown"])
    assert board.higher_count_behind("Hero") is None
    assert board.low_count_behind("Hero") is None


def test_decision_projection_uses_only_prefix_cards_and_responders():
    context = SimpleNamespace(
        variant="razz",
        street=0,
        player_id="Hero",
        opponents_able_to_respond=("Villain",),
        exposed_upcards=(
            ("Hero", "THIRD", ("7s",)),
            ("Hero", "FOURTH", ("4c",)),
            ("Hero", "SIXTH", ("9h",)),
            ("Hero", "SEVENTH", ("Qs",)),
            ("Villain", "THIRD", ("8d",)),
            ("Villain", "FOURTH", ("Kd",)),
            ("Folded", "THIRD", ("2h",)),
        ),
    )

    board = razz_public_board_at_decision(context)

    assert board is not None
    assert board.ranks("Hero") == (7,)
    assert board.ranks("Villain") == (8,)
    assert board.ranks("Folded") is None
    assert board.higher_count_behind("Hero") == 1
    assert board.low_count_behind("Hero") == 1


def test_decision_projection_excludes_seventh_private_card_and_unknown_responders():
    context = SimpleNamespace(
        variant="razz",
        street=4,
        player_id="Hero",
        opponents_able_to_respond=(),
        exposed_upcards=(
            ("Hero", "THIRD", ("7s",)),
            ("Hero", "FOURTH", ("4c",)),
            ("Hero", "FIFTH", ("6s",)),
            ("Hero", "SIXTH", ("9h",)),
            ("Hero", "SEVENTH", ("Qs",)),
        ),
    )
    board = razz_public_board_at_decision(context)
    assert board is not None
    assert board.ranks("Hero") == (7, 4, 6, 9)

    context.opponents_able_to_respond = None
    assert razz_public_board_at_decision(context) is None


def test_decision_projection_rejects_non_razz_context():
    context = SimpleNamespace(
        variant="studhi",
        street=0,
        player_id="Hero",
        opponents_able_to_respond=("Villain",),
        exposed_upcards=(("Hero", "THIRD", ("7s",)),),
    )
    assert razz_public_board_at_decision(context) is None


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
    for cutoff in (0, 14):
        try:
            fourth_street_catch(["4s"], "Kd", low_cutoff=cutoff)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid low cutoff was accepted")
    assert fourth_street_response_context("PAIRED", "LOW", facing_bet=True) == "PAIRED_SEPARATE"


def test_hidden_cards_cannot_change_public_classification():
    from fpdb_3_legacy.player_situations import _exposed_upcards_at_prefix

    def hand_with(private: tuple[str, str]):
        return SimpleNamespace(
            holecards={
                "THIRD": {
                    "Hero": (["7s"], list(private)),
                    "Villain": (["8d"], ["Ah", "5c"]),
                },
                "FOURTH": {
                    "Hero": (["4c"], []),
                    "Villain": (["Kd"], []),
                },
            },
            gametype={"category": "razz"},
            actionStreets=("BLINDSANTES", "THIRD", "FOURTH"),
        )

    players = {"Hero": {}, "Villain": {}}
    first = _exposed_upcards_at_prefix(hand_with(("2h", "3d")), "razz", 0, players, [])
    changed = _exposed_upcards_at_prefix(hand_with(("As", "Kh")), "razz", 0, players, [])
    assert first == changed
    assert first[0] == (("Hero", "THIRD", ("7s",)), ("Villain", "THIRD", ("8d",)))
