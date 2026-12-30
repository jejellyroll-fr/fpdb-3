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
