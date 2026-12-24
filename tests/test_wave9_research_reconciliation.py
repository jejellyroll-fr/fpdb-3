"""Wave 9 regression cases for the decision and pairwise populations."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import summarize_heads_up_draw_decisions
from fpdb_3_legacy.player_situations import DrawObservation
from fpdb_3_legacy.research_draw_advantage import (
    _decision_ledger_rows,
    _matrix_generation_row,
    _opponent_evidence,
)


def _decision(*, counts, rounds, active=("B",), hero=1, draw=2):
    return SimpleNamespace(
        hand_id=90001,
        database_hand_id=81,
        player_id="Hero",
        street=3,
        street_action_index=2,
        action_no=8,
        draw_number=draw,
        cards_drawn=hero,
        active_opponents=active,
        opponent_cards_drawn=counts,
        opponent_draw_rounds=rounds,
        variant="27_td",
    )


def _matrix(context):
    return _matrix_generation_row([(context, "bets")], "27_td", "fixture-v1", 2, 0)


@pytest.mark.parametrize("rounds", [(("B", 1),), (("B", 3),), (), (("B", None),),
                                     (("B", 1), ("B", 2)), (("B", 2), ("B", 1)),
                                     (("B", 2), ("B", 2))])
def test_matrix_and_ledger_reject_unproven_round(rounds):
    context = _decision(counts=(("B", 2),), rounds=rounds)
    matrix = _matrix(context)
    assert matrix["multiway_counts"] == {"unknown": 1}
    assert matrix["pairwise_cell_counts"]["unknown"] == 1
    assert matrix["pairwise_cells"][0]["opponent_count"] is None
    assert _opponent_evidence(context)["opponent_count"] is None


def test_matrix_keeps_unknown_opponent_and_counts_one_decision():
    context = _decision(
        counts=(("B", 2), ("C", 3)), rounds=(("B", 2), ("C", 1)), active=("C", "B")
    )
    matrix = _matrix(context)
    assert matrix["decision_count"] == 1
    assert matrix["pairwise_cell_count"] == 2
    assert matrix["pairwise_cell_counts"]["hero_fewer"] == 1
    assert matrix["pairwise_cell_counts"]["unknown"] == 1
    assert matrix["multiway_counts"] == {"unknown": 1}


def test_exact_counts_not_display_buckets_and_database_identity():
    context = _decision(counts=(("B", 4),), rounds=(("B", 2),), hero=3)
    matrix = _matrix(context)
    assert matrix["multiway_counts"] == {"strictly_fewer_than_all": 1}
    assert matrix["pairwise_cells"][0]["decision_id"][0] == 81
    assert matrix["pairwise_cells"][0]["site_hand_id"] == 90001


@pytest.mark.parametrize("count", [True, False, -1, 6, 1.0, None])
def test_invalid_or_missing_count_does_not_create_advantage(count):
    context = _decision(counts=(("B", count),), rounds=(("B", 2),))
    assert _matrix(context)["multiway_counts"] == {"unknown": 1}


def test_source_round_and_explicit_pat_are_authoritative():
    context = _decision(counts=(("B", 2),), rounds=(("B", 2),))
    context.draw_observations = (
        DrawObservation("Hero", 2, 1, False, 4, 1),
        DrawObservation("B", 1, 2, False, 5, 2),
    )
    assert _matrix(context)["multiway_counts"] == {"unknown": 1}
    context.opponent_cards_drawn = (("B", 0),)
    context.draw_observations = (
        DrawObservation("Hero", 2, 1, False, 4, 1),
        DrawObservation("B", 2, 0, False, 5, 0),
    )
    assert _matrix(context)["multiway_counts"] == {"unknown": 1}
    context.draw_observations = (
        DrawObservation("Hero", 2, 1, False, 4, 1),
        DrawObservation("B", 2, 0, True, 5, 0),
    )
    assert _matrix(context)["multiway_counts"] == {"strictly_more_than_all": 1}
    status = _opponent_evidence(context)["opponent_evidence_status"][0]
    assert status["state"] == "known"
    assert status["source_action_no"] == 5
    assert status["source_observations"][0]["explicit_pat"] is True


def test_duplicate_source_events_are_auditable_and_never_counted():
    context = _decision(counts=(("B", 2),), rounds=(("B", 2),))
    context.draw_observations = (
        DrawObservation("Hero", 2, 1, False, 4, 1),
        DrawObservation("B", 2, 2, False, 5, 2),
        DrawObservation("B", 2, 2, False, 6, 2),
    )
    status = _opponent_evidence(context)["opponent_evidence_status"][0]
    assert status["state"] == "ambiguous"
    assert [row["source_action_no"] for row in status["source_observations"]] == [5, 6]
    assert _matrix(context)["multiway_counts"] == {"unknown": 1}


@pytest.mark.parametrize("active", [("B", "C"), ("C", "B")])
def test_multiway_evidence_order_does_not_change_counts(active):
    context = _decision(
        counts=(("B", 2), ("C", 0)), rounds=(("B", 2), ("C", 2)), active=active
    )
    matrix = _matrix(context)
    assert matrix["multiway_counts"] == {"mixed_better_and_worse": 1}
    assert matrix["pairwise_cell_count"] == 2


@pytest.mark.parametrize("opponent_round", [1, 3, None])
def test_rate_ledger_and_matrix_agree_on_wrong_round(opponent_round):
    context = _decision(counts=(("B", 2),), rounds=(("B", opponent_round),))
    context.can_bet = True
    context.can_check = True
    context.to_call = 0
    context.facing_action = None
    context.facing_player = None
    context.opponents_able_to_respond = ("B",)
    rate = summarize_heads_up_draw_decisions([(context, "bets")])["27_td"]["bet_draw_advantage"]
    ledger = _decision_ledger_rows([(context, "bets")], "27_td", "fixture-v1", 2)
    row = next(item for item in ledger if item["metric"] == "bet_draw_advantage")
    assert rate["denominator"] == rate["numerator"] == 0
    assert rate["unknown"] == 1
    assert row["state"] == "unknown" and row["opponent_count"] is None
    assert _matrix(context)["multiway_counts"] == {"unknown": 1}
