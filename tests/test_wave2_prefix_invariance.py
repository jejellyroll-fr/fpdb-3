"""A decision must depend only on the prefix preceding its source action."""

from copy import deepcopy
from decimal import Decimal

from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _parsed_stats


def _hand(response):
    tail = (
        "Uncalled bet ($0.70) returned to Big\nBig collected $0.65 from pot"
        if response == "folds"
        else "Big: folds\nUncalled bet ($0.70) returned to Btn\nBtn collected $2.05 from pot"
    )
    big_summary = "collected ($0.65)" if response == "folds" else "folded before Flop"
    btn_summary = "folded before Flop" if response == "folds" else "collected ($2.05)"
    pot = "$0.65" if response == "folds" else "$2.05"
    text = f"""PokerStars Game #99000000005: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Prefix' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: folds
Big: raises $0.70 to $1
Btn: {response}
{tail}
*** SUMMARY ***
Total pot {pot} | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn {btn_summary}
Seat 3: Small folded before Flop
Seat 4: Big {big_summary}
"""
    return _parsed_stats(text)[0]


def _response_decision(hand):
    street = hand.actionStreets[1]
    actions = hand.actions[street]
    index = max(i for i, action in enumerate(actions) if action[0] == "Btn")
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    return timeline.decisions[(street, index)]


def test_chosen_response_cannot_change_its_own_rights():
    folded = _response_decision(_hand("folds"))
    raised = _response_decision(_hand("raises $0.70 to $1.70"))
    assert folded == raised
    assert folded.can_raise


def test_future_board_and_actions_do_not_change_pre_action_rights():
    hand = _hand("raises $0.70 to $1.70")
    expected = _response_decision(hand)
    changed = deepcopy(hand)
    changed.board["TURN"] = ["As"]
    changed.board["RIVER"] = ["Kh"]
    street = changed.actionStreets[1]
    changed.actions[street][-1] = ("Big", "calls", Decimal("0.70"), False)
    assert _response_decision(changed) == expected


def test_structure_policies_do_not_leak_between_hands():
    hand = _hand("folds")
    for limit in ("fl", "pl", "nl", "pl", "fl", "nl"):
        changed = deepcopy(hand)
        changed.gametype["limitType"] = limit
        timeline = hand_decision_timeline(changed)
        if limit == "nl":
            assert _response_decision(changed).rule_provenance == "PreActionBettingState:no-limit-action-tuples"
        else:
            assert timeline.decisions is None
            assert timeline.unsupported_reason == "unsupported_betting_structure"
