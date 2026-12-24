"""Draw comparison uses the evidence for the sole active opponent."""

from itertools import permutations
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import classify_heads_up_draw_bet


def decision(own, observations, *, rounds=(("B", 1),), active=("B",)):
    return SimpleNamespace(
        variant="27_td",
        cards_drawn=own,
        draw_number=1,
        opponent_cards_drawn=observations,
        opponent_draw_rounds=rounds,
        active_opponents=active,
        opponents_able_to_respond=active,
        to_call=0,
        facing_action=None,
        can_check=True,
        can_bet=True,
    )


@pytest.mark.parametrize("observations", list(permutations((("B", 2), ("C", 0)))))
def test_inactive_observation_order_cannot_change_active_comparison(observations):
    result = classify_heads_up_draw_bet(decision(1, observations), "bets")
    assert result.eligible
    assert result.cell == "advantage"
    assert not result.pat_vs_draw


@pytest.mark.parametrize(
    ("own", "other", "cell", "pat"),
    [(0, 1, "advantage", True), (1, 2, "advantage", False), (2, 1, "disadvantage", False),
     (1, 1, "equal", False), (3, 4, "advantage", False), (4, 3, "disadvantage", False)],
)
def test_active_comparison_is_invariant_to_irrelevant_observations(own, other, cell, pat):
    for observations in permutations((("B", other), ("C", 0), ("D", 5))):
        result = classify_heads_up_draw_bet(decision(own, observations), "checks")
        assert result.eligible
        assert result.cell == cell
        assert result.pat_vs_draw is pat
        assert not result.bet


@pytest.mark.parametrize(
    ("observations", "rounds", "reason"),
    [
        ((("C", 0),), (("B", 1),), "opponent_draw_unknown"),
        ((("B", None),), (("B", 1),), "opponent_draw_unknown"),
        ((("B", 1), ("B", 2)), (("B", 1),), "opponent_draw_ambiguous"),
        ((("B", 2), ("B", 2)), (("B", 1),), "opponent_draw_ambiguous"),
        ((("B", 2),), (("B", 2),), "opponent_round_unknown_or_mismatched"),
        ((("B", 2),), (), "opponent_round_unknown_or_mismatched"),
        ((("B", 2),), (("B", 1), ("B", 2)), "opponent_round_unknown_or_mismatched"),
        ((("B", 2),), (("B", 1), ("B", 1)), "opponent_round_unknown_or_mismatched"),
        ((("B", -1),), (("B", 1),), "opponent_draw_unknown"),
        ((("B", True),), (("B", 1),), "opponent_draw_invalid"),
        ((("B", 6),), (("B", 1),), "opponent_draw_invalid"),
    ],
)
def test_missing_ambiguous_or_invalid_active_evidence_is_excluded(observations, rounds, reason):
    result = classify_heads_up_draw_bet(decision(1, observations, rounds=rounds), "bets")
    assert not result.eligible
    assert result.cell is None
    assert result.reason == reason


def test_responder_must_be_the_active_opponent():
    ctx = decision(1, (("B", 2),))
    ctx.opponents_able_to_respond = ("C",)
    result = classify_heads_up_draw_bet(ctx, "bets")
    assert not result.eligible
    assert result.reason == "response_eligibility_unknown"
