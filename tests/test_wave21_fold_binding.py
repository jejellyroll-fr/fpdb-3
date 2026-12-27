"""Strict source binding for the opt-in Fold projection."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.statistical_decisions import fold_to_3bet_after_open_for_hand


def source():
    hand = SimpleNamespace(
        handid=77,
        sitename="fixture",
        gametype={"category": "holdem", "limitType": "nl", "sb": "0.01", "bb": "0.02"},
        maxseats=3,
        hero="A",
        board={},
        actionStreets=["BLINDSANTES", "PREFLOP"],
    )
    players = {name: {"position": pos} for pos, name in enumerate(("A", "B", "C"))}
    actions = [
        {"actionNo": 1, "street": -1, "streetActionNo": 1, "player": "C", "actionType": "small blind", "amount": 1},
        {"actionNo": 2, "street": -1, "streetActionNo": 2, "player": "B", "actionType": "big blind", "amount": 2},
        {
            "actionNo": 3,
            "street": 0,
            "streetActionNo": 1,
            "player": "A",
            "actionType": "raises",
            "raiserCount": 0,
            "toCall": 2,
            "amount": 6,
            "raiseTo": 6,
        },
        {
            "actionNo": 4,
            "street": 0,
            "streetActionNo": 2,
            "player": "C",
            "actionType": "folds",
            "raiserCount": 1,
            "toCall": 5,
        },
        {
            "actionNo": 5,
            "street": 0,
            "streetActionNo": 3,
            "player": "B",
            "actionType": "raises",
            "raiserCount": 1,
            "toCall": 4,
            "amount": 12,
            "raiseTo": 14,
            "facingActionType": "raises",
        },
        {
            "actionNo": 6,
            "street": 0,
            "streetActionNo": 4,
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
    assert actual_key == (77, "A", 0, 3, 6)
    assert (decision.event, decision.opportunity, decision.can_raise) == (True, True, False)


def test_missing_rights_remain_unknown():
    hand, players, actions = source()
    ((_, decision),) = fold_to_3bet_after_open_for_hand(hand, players, actions, {})
    assert (decision.event, decision.opportunity) == (None, None)


@pytest.mark.parametrize(("response", "event"), [("folds", True), ("calls", False)])
def test_facing_all_in_keeps_fold_opportunity_without_raise_right(response, event):
    hand, players, actions = source()
    actions[-2]["allIn"] = True
    actions[-1]["actionType"] = response
    key = decision_contexts(hand, players, actions)[-1].decision_key
    rights = SimpleNamespace(can_fold=True, can_call=True, can_raise=False, rule_provenance="synthetic NL")
    ((_, decision),) = fold_to_3bet_after_open_for_hand(hand, players, actions, {key: rights})
    assert decision.situation.facing_all_in is True
    assert (decision.event, decision.opportunity, decision.can_raise) == (event, True, False)


@pytest.mark.parametrize("key", [(0, 3), ("A", 3), (77, "A", 0, 1, 6), (78, "A", 0, 3, 6), (77, "A", False, 3, 6)])
def test_legacy_or_wrong_prefix_is_rejected(key):
    hand, players, actions = source()
    with pytest.raises(ValueError, match="decision key"):
        fold_to_3bet_after_open_for_hand(hand, players, actions, {key: SimpleNamespace(can_fold=True)})


def test_ambiguous_global_action_number_is_not_bound():
    hand, players, actions = source()
    actions.append({"actionNo": 6, "street": 0, "player": "C", "actionType": "folds", "raiserCount": 2, "toCall": 8})
    with pytest.raises(ValueError, match="decision identity"):
        fold_to_3bet_after_open_for_hand(hand, players, actions, {})
