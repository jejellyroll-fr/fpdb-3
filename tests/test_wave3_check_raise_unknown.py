"""Check-Raise V2 source rights and direct response classification."""
from dataclasses import replace

import pytest

from fpdb_3_legacy import derived_stats_postflop
from tests.test_raise_eligibility import _parsed_stats
from tests.test_wave2_check_raise import _check_raise_hand


@pytest.mark.parametrize("street", [1, 2, 3])
@pytest.mark.parametrize("response", ["call", "raise"])
def test_unknown_direct_response_stays_unknown(monkeypatch, street, response):
    """Unknown policy is independent of the action that was ultimately chosen."""
    original = derived_stats_postflop.hand_decision_timeline

    def unknown_rights(hand):
        timeline = original(hand)
        assert timeline.decisions is not None
        street_name = hand.actionStreets[street + 1]
        indices = [
            i
            for i, action in enumerate(hand.actions[street_name])
            if action[0] == "Hero" and action[1] in ("calls", "raises")
        ]
        assert len(indices) == 1
        key = (street_name, indices[0])
        decision = timeline.decisions[key]
        decisions = dict(timeline.decisions)
        decisions[key] = replace(decision, actions=replace(decision.actions, can_raise=None))
        return replace(timeline, decisions=decisions)

    monkeypatch.setattr(derived_stats_postflop, "hand_decision_timeline", unknown_rights)
    _, stats = _parsed_stats(_check_raise_hand(street, response))
    hero = stats.handsplayers["Hero"]
    assert hero[f"street{street}CheckRaiseChanceV2"] is None
    assert hero[f"street{street}CheckRaiseDoneV2"] is None
    # The historical fields keep the observed response.
    assert hero[f"street{street}CheckCallRaiseChance"] is True
    assert hero[f"street{street}CheckRaiseDone"] is (response == "raise")


@pytest.mark.parametrize("street", [1, 2, 3])
@pytest.mark.parametrize("response", ["call", "raise"])
def test_native_plo4_direct_rights_are_not_inferred(street, response):
    _, stats = _parsed_stats(_check_raise_hand(street, response, "Omaha Pot Limit"))
    hero = stats.handsplayers["Hero"]
    assert hero[f"street{street}CheckRaiseChanceV2"] is None
    assert hero[f"street{street}CheckRaiseDoneV2"] is None
    assert hero[f"street{street}CheckCallRaiseChance"] is True


def test_short_all_in_check_raise_with_live_side_pot_responder():
    # A has exactly the opening wager left. Hero can put in 0.30 more than
    # the 0.80 call, and B has enough chips to respond to that short raise.
    history = _check_raise_hand(1, "call")
    history = history.replace("Seat 2: Hero ($10 in chips)", "Seat 2: Hero ($1.75 in chips)")
    history = history.replace("Hero: calls $0.80", "Hero: raises $0.30 to $1.10 and is all-in\nB: calls $0.30")
    history = history.replace("Hero collected $4.35", "Hero collected $4.95")
    history = history.replace("Total pot $4.35", "Total pot $4.95")
    _, stats = _parsed_stats(history)
    hero = stats.handsplayers["Hero"]
    assert (hero["street1CheckRaiseChanceV2"], hero["street1CheckRaiseDoneV2"]) == (True, True)


