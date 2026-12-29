"""Independent decision controls for multiway opening rates (#1500)."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage_matrix import MultiwayOutcome
from fpdb_3_legacy.draw_multiway_opening import classify_multiway_opening
from fpdb_3_legacy.research_draw_advantage import _matrix_generation_row


def context(own=1, first=2, second=3, **overrides):
    values = dict(
        hand_id=10, database_hand_id=20, site_name="test", player_id="Hero", variant="27_td",
        street=1, street_action_index=0, action_no=20, draw_number=1, position=0,
        cards_drawn=own, active_opponents=("A", "B"), opponents_able_to_respond=("A", "B"),
        opponent_cards_drawn=(("A", first), ("B", second)), opponent_draw_rounds=(("A", 1), ("B", 1)),
        to_call=0, facing_action=None, facing_player=None, can_check=True, can_bet=True,
    )
    return SimpleNamespace(**(values | overrides))


@pytest.mark.parametrize(
    "own,a,b,outcome",
    [
        (1, 2, 3, MultiwayOutcome.STRICTLY_FEWER),
        (3, 1, 2, MultiwayOutcome.STRICTLY_MORE),
        (2, 2, 2, MultiwayOutcome.ALL_EQUAL),
        (2, 2, 3, MultiwayOutcome.PARTIAL_TIE_BETTER),
        (2, 1, 2, MultiwayOutcome.PARTIAL_TIE_WORSE),
        (2, 1, 3, MultiwayOutcome.MIXED),
        (3, 4, 5, MultiwayOutcome.STRICTLY_FEWER),
    ],
)
def test_exact_multiway_choices(own, a, b, outcome):
    for action, bet in (("bets", True), ("checks", False)):
        result = classify_multiway_opening(context(own, a, b), action)
        assert (result.state, result.outcome, result.bet) == ("eligible", outcome, bet)


@pytest.mark.parametrize(
    "changes,action,state,reason",
    [
        ({"can_bet": None}, "checks", "unknown", "opening_right_unknown"),
        ({"can_bet": False}, "bets", "unsupported", "opening_unavailable"),
        ({"to_call": 1, "facing_action": "bets"}, "bets", "unsupported", "facing_wager"),
        ({"opponents_able_to_respond": ()}, "checks", "unsupported", "no_responsive_opponent"),
        ({"opponents_able_to_respond": None}, "checks", "unknown", "opening_right_unknown"),
        ({"opponent_cards_drawn": (("A", 2), ("B", None))}, "bets", "unknown", "draw_evidence_unknown"),
        ({"opponent_draw_rounds": (("A", 1), ("B", 2))}, "bets", "unknown", "draw_evidence_unknown"),
        ({}, "raises", "unsupported", "not_open_bet_choice"),
    ],
)
def test_unknown_and_excluded_choices(changes, action, state, reason):
    result = classify_multiway_opening(context(**changes), action)
    assert (result.state, result.reason, result.bet) == (state, reason, None)


def test_matrix_counts_decisions_once_and_keeps_unknown_outside_denominator():
    decisions = [
        (context(), "bets"),
        (context(action_no=21), "checks"),
        (context(action_no=22, can_bet=None), "checks"),
        (context(action_no=23, to_call=1, facing_action="bets"), "calls"),
        (context(action_no=24, opponent_cards_drawn=(("A", 2), ("B", None))), "bets"),
    ]
    row = _matrix_generation_row(decisions, "27_td", "test-v1", 1, 0)
    rate = row["multiway_opening_rates"][MultiwayOutcome.STRICTLY_FEWER.value]
    assert (rate["numerator"], rate["denominator"], rate["unknown"], rate["rate"]) == (1, 2, 1, .5)
    assert row["multiway_opening_exclusions"] == {"unsupported": 1, "unknown": 1}
    assert len(row["multiway_opening_decisions"]) == 5
    assert len({tuple(item["decision_id"]) for item in row["multiway_opening_decisions"]}) == 5
    assert _matrix_generation_row(decisions, "27_td", "test-v1", 1, 0, 3)["multiway_opening_rates"][
        MultiwayOutcome.STRICTLY_FEWER.value
    ]["state"] == "below_sample"
