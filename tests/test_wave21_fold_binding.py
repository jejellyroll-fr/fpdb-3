"""Strict source binding for the opt-in Fold projection."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.statistical_decisions import fold_to_3bet_after_open_for_hand


def source():
    hand = SimpleNamespace(
        handid=77,
        sitename="fixture",
        gametype={"category": "holdem", "limitType": "nl", "bb": 2},
        maxseats=3,
        hero="A",
        board={},
        actionStreets=["BLINDSANTES", "PREFLOP"],
    )
    players = {name: {"position": pos} for pos, name in enumerate(("A", "B", "C"))}
    actions = [
        {"actionNo": 1, "street": 0, "player": "A", "actionType": "raises", "raiserCount": 0, "toCall": 2},
        {
            "actionNo": 2,
            "street": 0,
            "player": "B",
            "actionType": "raises",
            "raiserCount": 1,
            "toCall": 6,
            "facingActionType": "raises",
        },
        {
            "actionNo": 3,
            "street": 0,
            "player": "A",
            "actionType": "folds",
            "raiserCount": 2,
            "toCall": 8,
            "facingActionType": "raises",
        },
    ]
    return hand, players, actions


def test_strict_binding_uses_full_prefix_key():
    hand, players, actions = source()
    contexts = decision_contexts(hand, players, actions)
    key = contexts[-1].decision_key
    rights = SimpleNamespace(can_fold=True, can_call=True, can_raise=False, rule_provenance="synthetic NL")
    ((actual_key, decision),) = fold_to_3bet_after_open_for_hand(hand, players, actions, {key: rights})
    assert actual_key == (77, "A", 0, 2, 3)
    assert (decision.event, decision.opportunity, decision.can_raise) == (True, True, False)


def test_missing_rights_remain_unknown():
    hand, players, actions = source()
    ((_, decision),) = fold_to_3bet_after_open_for_hand(hand, players, actions, {})
    assert (decision.event, decision.opportunity) == (None, None)


@pytest.mark.parametrize(("response", "event"), [("folds", True), ("calls", False)])
def test_facing_all_in_keeps_fold_opportunity_without_raise_right(response, event):
    hand, players, actions = source()
    actions[1]["allIn"] = True
    actions[2]["actionType"] = response
    key = decision_contexts(hand, players, actions)[-1].decision_key
    rights = SimpleNamespace(can_fold=True, can_call=True, can_raise=False, rule_provenance="synthetic NL")
    ((_, decision),) = fold_to_3bet_after_open_for_hand(hand, players, actions, {key: rights})
    assert decision.situation.facing_all_in is True
    assert (decision.event, decision.opportunity, decision.can_raise) == (event, True, False)


@pytest.mark.parametrize("key", [(0, 3), ("A", 3), (77, "A", 0, 1, 3), (78, "A", 0, 2, 3), (77, "A", False, 2, 3)])
def test_legacy_or_wrong_prefix_is_rejected(key):
    hand, players, actions = source()
    with pytest.raises(ValueError, match="decision key"):
        fold_to_3bet_after_open_for_hand(hand, players, actions, {key: SimpleNamespace(can_fold=True)})


def test_ambiguous_global_action_number_is_not_bound():
    hand, players, actions = source()
    actions.append({"actionNo": 3, "street": 0, "player": "C", "actionType": "folds", "raiserCount": 2, "toCall": 8})
    with pytest.raises(ValueError, match="decision identity"):
        fold_to_3bet_after_open_for_hand(hand, players, actions, {})
