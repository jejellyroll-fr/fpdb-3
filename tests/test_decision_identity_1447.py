"""Check source identities and facing actions on independently labelled decisions."""

import re
from dataclasses import replace

import pytest

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_wave2_check_raise import _check_raise_hand
from tools.corpus.decision_invariants import (
    DecisionFinding,
    DecisionId,
    DecisionLabel,
    Eligibility,
    compare_decisions,
)


@pytest.mark.parametrize("street", [1, 2, 3])
@pytest.mark.parametrize(
    "branch,eligible,reason,done,facing_seat",
    [
        ("fold", False, "no_responsive_opponent", False, 1),
        ("call", True, "raise_open", False, 1),
        ("raise", True, "raise_open", True, 1),
        ("all-in-call", False, "no_responsive_opponent", False, 1),
        ("intervening-raise", True, "raise_open", False, 3),
    ],
)
def test_source_action_raise_right_and_facing_actor(street, branch, eligible, reason, done, facing_seat):
    # Legal raise rights include responses to an intervening raise.
    # Check-raise attribution has a separate definition.
    source = _check_raise_hand(street, branch)
    config = Configuration.Config(file="HUD_config.xml.example")
    hand = PokerStars(config=config, in_path="synthetic", autostart=False).processHand(source)
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None, timeline.unsupported_reason

    # Count source action lines, including forced posts, independently of
    # HandsActions and the timeline. Stop at Hero's first response to A.
    action_no = 0
    facing_action = None
    response_action = None
    street_name = ("FLOP", "TURN", "RIVER")[street - 1]
    in_street = False
    for line in source.splitlines():
        if line.startswith("***"):
            in_street = line.startswith(f"*** {street_name} ***")
        match = re.match(r"^(A|Hero|B): (posts|checks|folds|calls|raises|bets)\b", line)
        if not match:
            continue
        actor, verb = match.groups()
        action_no += 1
        if in_street and actor != "Hero" and verb in ("bets", "raises"):
            facing_action = action_no
        if facing_action is not None and actor == "Hero" and verb in ("calls", "folds", "raises"):
            response_action = action_no
            break
    assert response_action is not None and facing_action is not None

    matches = [
        (index, decision) for (name, index), decision in timeline.decisions.items()
        if name == street_name and decision.player == "Hero" and decision.to_call > 0
    ]
    assert len(matches) == 1
    index, decision = matches[0]
    key = DecisionId("PokerStars.COM", "99000000160", "NLHE", 2, street_name.lower(), response_action, "raise_right", "1")
    expected = DecisionLabel(
        key, Eligibility.ELIGIBLE if eligible else Eligibility.EXCLUDED, reason, done, facing_seat, facing_action
    )
    observed_key = decision.source_id.for_statistic("raise_right", decision.rule_version)
    observed = DecisionLabel(
        observed_key,
        Eligibility.ELIGIBLE if decision.can_raise else Eligibility.EXCLUDED,
        decision.reason,
        hand.actions[street_name][index][1] == "raises",
        decision.facing_seat,
        decision.facing_source_action,
    )
    assert compare_decisions([expected], [observed], done_requires_eligible=True) == []

    # Preserve the same wager and eligibility while corrupting attribution.
    wrong_actor = replace(observed, facing_actor=99)
    assert compare_decisions([expected], [wrong_actor], done_requires_eligible=True) == [
        DecisionFinding(key, "facing_actor_mismatch")
    ]
    assert set(compare_decisions([expected], [observed, observed], done_requires_eligible=True)) == {
        DecisionFinding(key, "duplicate_observed")
    }


def test_swapped_opportunities_fail_even_when_position_totals_match():
    expected, observed = [], []
    config = Configuration.Config(file="HUD_config.xml.example")
    for hand_number, branch, status, reason in (
        (99000000160, "call", Eligibility.ELIGIBLE, "raise_open"),
        (99000000161, "fold", Eligibility.EXCLUDED, "no_responsive_opponent"),
    ):
        source = _check_raise_hand(1, branch).replace("#99000000160:", f"#{hand_number}:", 1)
        hand = PokerStars(config=config, in_path="synthetic", autostart=False).processHand(source)
        timeline = hand_decision_timeline(hand)
        assert timeline.decisions is not None, timeline.unsupported_reason
        decisions = [d for (street, _), d in timeline.decisions.items()
                     if street == "FLOP" and d.player == "Hero" and d.to_call > 0]
        assert len(decisions) == 1
        decision = decisions[0]
        # Both histories have the same seat and response. Only the availability
        # of a responsive opponent differs in the source.
        action_number, on_flop = 0, False
        for line in source.splitlines():
            if line.startswith("***"):
                on_flop = line.startswith("*** FLOP ***")
            action = re.match(r"^(A|Hero|B): (posts|checks|folds|calls|raises|bets)\b", line)
            if action:
                action_number += 1
                if on_flop and action.groups() == ("Hero", "calls"):
                    break
        else:
            pytest.fail("Missing Hero's flop response in source")
        key = DecisionId("PokerStars.COM", str(hand_number), "NLHE", 2, "flop", action_number, "raise_right", "1")
        expected.append(DecisionLabel(key, status, reason, False))
        observed.append(DecisionLabel(decision.source_id.for_statistic("raise_right", decision.rule_version),
                                      Eligibility.ELIGIBLE if decision.can_raise else Eligibility.EXCLUDED,
                                      decision.reason, False))
    assert compare_decisions(expected, observed, done_requires_eligible=True) == []
    swapped = [replace(observed[0], eligibility=observed[1].eligibility, reason=observed[1].reason),
               replace(observed[1], eligibility=observed[0].eligibility, reason=observed[0].reason)]
    assert sum(x.eligibility == Eligibility.ELIGIBLE for x in swapped) == 1
    assert set(compare_decisions(expected, swapped, done_requires_eligible=True)) == {
        DecisionFinding(label.decision, mismatch)
        for label in expected for mismatch in ("eligibility_mismatch", "reason_mismatch")
    }
