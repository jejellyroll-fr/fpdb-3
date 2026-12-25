"""Independent negative controls for the bounded HH certification mutations."""

from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_choice_origin import (
    ChoiceEvidence,
    ChoiceKind,
    DrawObservationScope,
    resolve_draw_choice,
    summarize_voluntary_pat,
)
from fpdb_3_legacy.draw_response_advantage import DrawBettingAction, classify_check_raise_draw_disadvantage
from fpdb_3_legacy.draw_room_evidence import PHENOM_A5_3DRAW_RING_FL
from fpdb_3_legacy.fixed_limit_profiles import _candidate_profile
from fpdb_3_legacy.player_situations import DrawObservation, decision_contexts


def test_missing_discard_amount_is_not_a_pat():
    hand = SimpleNamespace(
        handid=1619,
        sitename="synthetic",
        gametype={"category": "27_3draw", "limitType": "fl"},
        maxseats=2,
        hero="A",
        board={},
        actionStreets=["BLINDSANTES", "DRAWONE"],
    )
    rows = [
        {"actionNo": 1, "street": 0, "player": "A", "actionType": "discards", "numDiscarded": None},
        {"actionNo": 2, "street": 0, "player": "A", "actionType": "checks", "toCall": 0},
    ]
    (context,) = decision_contexts(hand, {"A": {}, "B": {}}, rows)
    assert context.cards_drawn is None
    assert context.draw_observations[0].explicit_pat is False


def test_check_through_cannot_be_a_check_raise_even_with_inconsistent_facing_label():
    context = SimpleNamespace(
        player_id="A",
        variant="27_3draw",
        draw_number=1,
        cards_drawn=3,
        facing_player="B",
        active_opponents=("B",),
        opponent_cards_drawn=(("B", 1),),
        opponent_draw_rounds=(("B", 1),),
        facing_action="bets",
        to_call=1,
        action_no=3,
        prior_actions=(DrawBettingAction(1, "A", "checks"), DrawBettingAction(2, "B", "checks")),
        can_raise=True,
        can_call=True,
        can_fold=True,
        rule_version="synthetic-v1",
    )
    result = classify_check_raise_draw_disadvantage(context, "raises")
    assert (result.eligible, result.numerator, result.reason) == (False, False, "unsupported_missing_initial_check")


def test_cash_profile_uses_cash_timing_even_when_tournament_timing_is_known():
    candidate = PHENOM_A5_3DRAW_RING_FL
    parser = replace(candidate.verification.parser_capability, status="verified", evidence="synthetic control")
    candidate = replace(
        candidate,
        provenance=replace(candidate.provenance, hand_jurisdiction="test", effective_date="2025-01-01"),
        verification=replace(
            candidate.verification,
            parser_capability=parser,
            sizing_verified=True,
            decision_verified=True,
            production_enabled=True,
        ),
    )
    hand = SimpleNamespace(rule_jurisdiction="test", startTime=date(2025, 2, 1))
    profile = _candidate_profile(candidate, hand, {"bb": "1"})
    assert profile is not None
    assert profile.rules_for_street(1).heads_up_timing == "round_start"
    assert candidate.policy.heads_up.tournament_heads_up_timing == "tournament_field"


def test_voluntary_choices_do_not_pool_different_variants():
    def choice(hand_id, variant):
        observation = DrawObservation("A", 1, 0, True, 2, None)
        evidence = ChoiceEvidence(hand_id, "A", 1, 2, ChoiceKind.MANUAL, "test-v1")
        return resolve_draw_choice(
            hand_id=hand_id,
            player_id="A",
            draw_number=1,
            variant=variant,
            observations=DrawObservationScope(hand_id, variant, (observation,)),
            evidence=(evidence,),
        )

    with pytest.raises(ValueError, match="one variant"):
        summarize_voluntary_pat((choice(1, "27_3draw"), choice(2, "a5_3draw")))
