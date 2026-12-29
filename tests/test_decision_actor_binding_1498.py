"""A legal timeline must never lend another seat's rights to a decision."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRound, FixedLimitRules
from fpdb_3_legacy.player_situations import decision_contexts


@pytest.mark.parametrize("key_shape", ["canonical", "street_action", "player_action"])
def test_wrong_actor_rights_are_unknown_even_for_a_matching_key(key_shape):
    hand = SimpleNamespace(
        handid=77, sitename="synthetic", gametype={"category": "27_3draw", "limitType": "fl"},
        maxseats=2, hero="A", board={}, actionStreets=["BLINDSANTES", "DRAWONE"],
    )
    players = {"A": {"position": 0}, "B": {"position": 1}}
    rows = [{"actionNo": 1, "street": 0, "player": "A", "actionType": "checks", "toCall": 0}]
    (context,) = decision_contexts(hand, players, rows)
    keys = {
        "canonical": context.decision_key,
        "street_action": (context.street, context.action_no),
        "player_action": (context.player_id, context.action_no),
    }
    state = FixedLimitRound({"A": Decimal(10), "B": Decimal(10)}, {})
    rules = FixedLimitRules(Decimal(1), 4, rule_provenance="synthetic")
    (wrong,) = decision_contexts(hand, players, rows, {keys[key_shape]: state.decision("B", rules)})
    assert wrong.can_raise is None
    assert wrong.fixed_limit_facts is None
    assert wrong.opponents_able_to_respond is None
    (right,) = decision_contexts(hand, players, rows, {keys[key_shape]: state.decision("A", rules)})
    assert right.can_raise is True
    assert right.rule_provenance == "synthetic"
