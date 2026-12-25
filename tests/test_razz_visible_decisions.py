"""Synthetic decision-prefix controls for Razz visibility and public dead cards."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.player_situations import (
    _exposed_upcards_at_prefix,
    decision_contexts,
    enumerate_situations,
)
from fpdb_3_legacy.razz_public_context import (
    fourth_street_catch,
    fourth_street_response_context,
    razz_public_board_at_decision,
)

WINAMAX_CONTROL = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/Razz-6max-EUR-25-50-201611._8games_.txt"
)


def _context(street, rows, opponents=("Villain",), actor="Hero"):
    return SimpleNamespace(
        variant="razz",
        street=street,
        player_id=actor,
        opponents_able_to_respond=opponents,
        exposed_upcards=tuple(rows),
    )


@pytest.mark.parametrize(
    ("villain_door", "higher", "low", "tie"),
    [
        ("8h", 1, 1, False),
        ("Ah", 0, 1, True),
        (None, None, None, None),
        ("Kd", 1, 0, False),
    ],
)
def test_s07_razz_ace_door_against_live_tied_or_unknown_door(villain_door, higher, low, tie):
    rows = [("Hero", "THIRD", ("As",))]
    if villain_door:
        rows.append(("Villain", "THIRD", (villain_door,)))
    board = razz_public_board_at_decision(_context(0, rows))
    assert board is not None
    assert board.higher_count_behind("Hero") == higher
    assert board.low_count_behind("Hero") == low
    villain = board.ranks("Villain")
    assert (villain[0] == board.ranks("Hero")[0] if villain else None) is tie


def _stud_hand():
    return SimpleNamespace(
        gametype={"category": "razz", "ante": 5},
        actionStreets=("BLINDSANTES", "THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"),
        holecards={
            "THIRD": {
                "Hero": (["Kh"], ["2c", "3d"]),
                "Villain": (["Ah"], ["5c", "6d"]),
                "Folded": (["Ks"], ["7c", "8d"]),
                "Other": (["4s"], ["9c", "Td"]),
            },
            "FOURTH": {"Hero": (["Qh"], []), "Villain": (["2d"], []), "Other": (["4d"], [])},
            "FIFTH": {"Hero": (["3h"], []), "Villain": (["8h"], []), "Other": (["Js"], [])},
            "SEVENTH": {"Hero": (["As"], []), "Villain": (["6s"], [])},
        },
    )


def _project(hand, street, opponents, prefix):
    players = dict.fromkeys(("Hero", "Villain", "Folded", "Other"), {})
    exposed, _complete = _exposed_upcards_at_prefix(hand, "razz", street, players, prefix)
    return _context(street, exposed, opponents)


def test_s18_folded_king_remains_exposed_but_leaves_live_comparison():
    hand = _stud_hand()
    before = [{"player": "Folded", "street": 0, "actionType": "folds"}]
    after = before + [{"player": "Other", "street": 0, "actionType": "folds"}]
    at_decision = _project(hand, 0, ("Villain", "Other"), before)
    later_fold = _project(hand, 0, ("Villain",), after)
    assert ("Folded", "THIRD", ("Ks",)) in at_decision.exposed_upcards
    assert ("Other", "THIRD", ("4s",)) in at_decision.exposed_upcards
    assert ("Other", "THIRD", ("4s",)) in later_fold.exposed_upcards
    first = razz_public_board_at_decision(at_decision)
    second = razz_public_board_at_decision(later_fold)
    assert first.ranks("Folded") is None
    assert first.higher_count_behind("Hero") == 0
    assert first.low_count_behind("Hero") == 2
    assert second.ranks("Other") is None
    assert second.low_count_behind("Hero") == 1
    # Moving the king fold after the decision makes it a live tied door.
    live_king = razz_public_board_at_decision(_project(hand, 0, ("Villain", "Folded", "Other"), []))
    assert live_king.ranks("Folded") == first.ranks("Hero") == (13,)


@pytest.mark.parametrize("folded", (("Ace", "King"), ("Ace",), ("King",), ()))
def test_s18_stud_high_folded_ace_and_king_have_separate_live_and_dead_evidence(folded):
    hand = _stud_hand()
    hand.gametype["category"] = "studhi"
    hand.holecards["THIRD"] = {
        "Hero": (["Kh"], []),
        "Ace": (["As"], []),
        "King": (["Ks"], []),
        "Other": (["4s"], []),
    }
    prefix = [{"player": player, "street": 0, "actionType": "folds"} for player in folded]
    players = dict.fromkeys(hand.holecards["THIRD"], {})
    exposed, _complete = _exposed_upcards_at_prefix(hand, "studhi", 0, players, prefix)
    doors = {player: cards[0] for player, street, cards in exposed if street == "THIRD"}
    assert doors == {"Hero": "Kh", "Ace": "As", "King": "Ks", "Other": "4s"}
    # Stud High orders ace above king. Keep folded exposure as dead evidence.
    high_rank = {"As": 14, "Kh": 13, "Ks": 13, "4s": 4}
    live = [high_rank[card] for player, card in doors.items() if player != "Hero" and player not in folded]
    dead = [high_rank[doors[player]] for player in folded]
    assert sum(rank > 13 for rank in live) == int("Ace" not in folded)
    assert sum(rank == 13 for rank in live) == int("King" not in folded)
    assert sorted(dead) == sorted({"Ace": 14, "King": 13}[player] for player in folded)


@pytest.mark.parametrize(
    ("catch", "expected_catch", "expected_cell"),
    [
        ("2d", "LOW", "FACING_BET_HIGH_VS_LOW"),
        ("Ah", "PAIRED", "PAIRED_SEPARATE"),
        ("Qs", "HIGH_BRICK", "SAME_CATCH_CLASS"),
        (None, "UNKNOWN", "UNKNOWN"),
    ],
)
def test_s07_s09_fourth_street_distinct_low_pair_and_two_bricks(catch, expected_catch, expected_cell):
    hero = fourth_street_catch(["4s"], "Kc")
    villain = fourth_street_catch(["Ah"], catch)
    assert villain == expected_catch
    assert fourth_street_response_context(hero, villain, facing_bet=True) == expected_cell


def test_fourth_street_reverse_uses_bettor_and_responder_roles():
    bettor = fourth_street_catch(["6h"], "2c")
    responder = fourth_street_catch(["4s"], "Kd")
    assert fourth_street_response_context(bettor, responder, facing_bet=False) == "BET_CHECK_LOW_VS_HIGH"
    assert fourth_street_response_context(responder, bettor, facing_bet=True) == "FACING_BET_HIGH_VS_LOW"


def test_fourth_street_prefix_ignores_later_upcards_private_cards_and_payouts():
    hand = _stud_hand()
    mutated = deepcopy(hand)
    mutated.holecards["THIRD"]["Hero"] = (["Kh"], ["Js", "Td"])
    mutated.holecards["FIFTH"]["Hero"] = (["Ac"], [])
    mutated.holecards["SEVENTH"]["Hero"] = (["8c"], [])
    mutated.pot = "different result"
    prefix = [{"player": "Folded", "street": 0, "actionType": "folds"}]
    original = _project(hand, 1, ("Villain",), prefix)
    changed = _project(mutated, 1, ("Villain",), prefix)
    assert original.exposed_upcards == changed.exposed_upcards
    assert razz_public_board_at_decision(original) == razz_public_board_at_decision(changed)
    assert razz_public_board_at_decision(original).ranks("Hero") == (13, 12)


@pytest.mark.parametrize("pair_street", ("FOURTH", "FIFTH"))
def test_s18_pair_is_at_the_street_where_the_upcard_appears(pair_street):
    hand = _stud_hand()
    hand.holecards[pair_street]["Hero"] = (["Kd"], [])
    fourth = razz_public_board_at_decision(_project(hand, 1, ("Villain",), []))
    fifth = razz_public_board_at_decision(_project(hand, 2, ("Villain",), []))
    assert fourth.paired("Hero") is (pair_street == "FOURTH")
    assert fifth.paired("Hero") is True
    assert fourth.paired("Villain") is False
    assert fifth.paired("Villain") is False


def test_ante_changes_do_not_change_public_rank_classification():
    hand = _stud_hand()
    changed = deepcopy(hand)
    changed.gametype["ante"] = 20
    assert razz_public_board_at_decision(_project(hand, 0, ("Villain",), [])) == (
        razz_public_board_at_decision(_project(changed, 0, ("Villain",), []))
    )


def test_public_winamax_control_fourth_call_and_sixth_fold(legacy_config):
    from fpdb_3_legacy.WinamaxToFpdb import Winamax

    hands = Winamax(config=legacy_config, in_path=str(WINAMAX_CONTROL), autostart=True).getProcessedHands()
    assert len(hands) == 1
    hand = hands[0]
    hand.stats.getStats(hand)
    decisions = decision_contexts(hand)
    fourth = [d for d in decisions if d.street == 1 and d.player_id == "Hero"]
    assert len(fourth) == 1
    assert fourth[0].facing_action == "bets"
    assert hand.actions["FOURTH"][-1][:2] == ("Hero", "calls")
    assert hand.actions["SIXTH"][-1][:2] == ("Hero", "folds")
    # This fixture is heads-up and neither player is all-in at fourth street.
    ctx = _context(1, fourth[0].exposed_upcards, ("Player0",))
    board = razz_public_board_at_decision(ctx)
    assert board.ranks("Hero") == (10, 12)
    assert board.ranks("Player0") == (8, 4)
    hero = fourth_street_catch(["Td"], "Qh")
    villain = fourth_street_catch(["8h"], "4h")
    assert fourth_street_response_context(hero, villain, facing_bet=True) == "FACING_BET_HIGH_VS_LOW"


@pytest.mark.parametrize("response", ("folds", "raises"))
def test_synthetic_fourth_street_response_and_reraised_pot(legacy_config, tmp_path, response):
    """Modify the public control into synthetic fold/raise cases."""
    from fpdb_3_legacy.WinamaxToFpdb import Winamax

    source = WINAMAX_CONTROL.read_text(encoding="utf-8")
    source = source.replace(
        "Hero calls 15€",
        "Hero raises 25€ to 50€\nPlayer0 calls 25€",
    )
    if response == "folds":
        source = source.split("Hero calls 25€")[0] + (
            "Hero folds\nPlayer0 collected 128€ from pot\n"
            "*** SUMMARY ***\nTotal pot 130€ | Rake 2€\nSeat 4: Player0 won 128€\n"
        )
    else:
        source = source.replace("Hero calls 25€", "Hero raises 25€ to 50€\nPlayer0 calls 25€")
        source = source.replace("258€", "328€").replace("Total pot 328€", "Total pot 330€")
    path = tmp_path / "synthetic-razz.txt"
    path.write_text(source, encoding="utf-8")
    hands = Winamax(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert len(hands) == 1
    hand = hands[0]
    hand.stats.getStats(hand)
    rows = [s for s in enumerate_situations(hand) if s.street == 1 and s.player == "Hero"]
    assert len(rows) == 1
    assert rows[0].facing_player == "Player0"
    assert rows[0].response == {"folds": "fold", "raises": "raise"}[response]
    assert rows[0].pot_type == "three_bet"
    decision = next(d for d in decision_contexts(hand) if d.action_no == rows[0].action_no)
    board = razz_public_board_at_decision(_context(1, decision.exposed_upcards, ("Player0",)))
    assert board.ranks("Hero") == (10, 12)
    assert board.ranks("Player0") == (8, 4)
