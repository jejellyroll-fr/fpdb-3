"""Hand-annotated Wave 9 decisions, including deliberately incomplete evidence.

The CSV contains the expected counts and categories. Production code is used
only to obtain the observed result. These are synthetic decision contexts,
not evidence of a room's betting rules. In particular R01/C01 use a test-only
legal-rights assertion and R04/C04 deliberately lack that assertion.
"""

import csv
from itertools import permutations
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import classify_heads_up_draw_bet, fold_vs_pat, summarize_heads_up_draw_decisions
from fpdb_3_legacy.draw_response_advantage import (
    DrawBettingAction,
    classify_check_raise_draw_disadvantage,
    classify_raise_pat_vs_draw,
    summarize_draw_raise_responses,
)
from fpdb_3_legacy.research_draw_advantage import _matrix_generation_row, _opponent_evidence

FIXTURE = Path(__file__).parent / "fixtures/draw_advantage_wave9_oracle.csv"
OPENING = {"bet_draw_advantage", "bet_draw_disadvantage", "bet_equal_draw", "bet_pat_vs_draw"}
EXPECTED_EXCLUSIONS = {
    "O09": "opponent_round_unknown_or_mismatched",
    "F04": "raise_not_legal",
    "F05": "bettor_round_unknown_or_mismatched",
    "R04": "unknown_raise_eligibility",
    "C04": "unknown_raise_eligibility",
    "M07": "draw_missing",
    "M10": "draw_round_unknown_or_mismatched",
}


def rows():
    with FIXTURE.open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


def _pairs(value):
    if not value:
        return ()
    return tuple(
        (name, None if count == "?" else int(count)) for name, count in (part.split(":") for part in value.split("|"))
    )


def context(row):
    opponents = _pairs(row["opponents"])
    prefix = [DrawBettingAction(7, "Hero", "checks"), DrawBettingAction(8, "B", "bets")]
    if row["prefix"] == "check_bet_call":
        prefix.append(DrawBettingAction(9, "C", "calls"))
    if row["prefix"] == "check_bet_fold":
        prefix.append(DrawBettingAction(9, "C", "folds"))
    if not row["prefix"]:
        prefix = []
    return SimpleNamespace(
        hand_id="synthetic",
        database_hand_id=81,
        player_id="Hero",
        street=3,
        street_action_index=2,
        action_no=12,
        variant=row["variant"],
        draw_number=2,
        cards_drawn=int(row["hero"]),
        opponent_cards_drawn=opponents,
        opponent_draw_rounds=_pairs(row["rounds"]),
        active_opponents=tuple(name for name, _ in opponents),
        opponents_able_to_respond=tuple(name for name, _ in opponents),
        facing_player=row["facing_player"] or None,
        facing_action="bets" if row["facing_player"] else None,
        to_call=1 if row["facing_player"] else 0,
        can_bet=True,
        can_check=True,
        can_raise={"true": True, "false": False, "?": None}[row["can_raise"]],
        can_call=True,
        can_fold=True,
        rule_version="synthetic-fixed-limit-v1",
        prior_actions=tuple(prefix),
    )


def observed(row):
    ctx, action, metric = context(row), row["action"], row["metric"]
    if metric == "matrix":
        result = _matrix_generation_row([(ctx, action)], row["variant"], "fixture", 2, None)
        evidence = _opponent_evidence(ctx)["opponent_evidence_status"]
        reason = next((item["reason"] for item in evidence if item["reason"]), None)
        return {
            "category": next(iter(result["multiway_counts"])),
            "pair_cells": result["pairwise_cell_count"],
            "decision_count": result["decision_count"],
            "reason": reason,
        }
    if metric in OPENING or metric == "fold_vs_pat":
        counts = summarize_heads_up_draw_decisions([(ctx, action)])[row["variant"]][metric]
        result = classify_heads_up_draw_bet(ctx, action) if metric in OPENING else fold_vs_pat(ctx, action)
    else:
        counts = summarize_draw_raise_responses([(ctx, action)])[row["variant"]]["synthetic-fixed-limit-v1"][metric]
        result = (
            classify_raise_pat_vs_draw if metric == "raise_pat_vs_draw" else classify_check_raise_draw_disadvantage
        )(ctx, action)
    return counts | {"reason": result.reason}


@pytest.mark.parametrize("row", rows(), ids=lambda row: row["case_id"])
def test_hand_annotated_decision(row):
    actual = observed(row)
    assert (actual["reason"] or "") == EXPECTED_EXCLUSIONS.get(row["case_id"], "")
    if row["metric"] == "matrix":
        assert actual["category"] == row["category"]
        assert actual["pair_cells"] == int(row["pair_cells"])
        assert actual["decision_count"] == 1
    else:
        for key in ("numerator", "denominator", "unknown", "unsupported"):
            assert actual[key] == int(row[key])


@pytest.mark.parametrize("row", [row for row in rows() if row["metric"] == "matrix"], ids=lambda row: row["case_id"])
def test_matrix_permutations_preserve_one_decision(row):
    original = context(row)
    for ordering in permutations(original.active_opponents):
        candidate = context(row)
        candidate.active_opponents = ordering
        candidate.opponent_cards_drawn = tuple(
            pair for name in ordering for pair in original.opponent_cards_drawn if pair[0] == name
        )
        candidate.opponent_draw_rounds = tuple(
            pair for name in ordering for pair in original.opponent_draw_rounds if pair[0] == name
        )
        result = _matrix_generation_row([(candidate, row["action"])], row["variant"], "fixture", 2, None)
        assert result["multiway_counts"] == {row["category"]: 1}
        assert result["pairwise_cell_count"] == int(row["pair_cells"])


@pytest.mark.parametrize(
    "metric", sorted(OPENING | {"fold_vs_pat", "raise_pat_vs_draw", "check_raise_draw_disadvantage"})
)
@pytest.mark.parametrize("variant", ["27_3draw", "a5_3draw"])
def test_disjoint_decisions_sum_to_annotated_population(metric, variant):
    selected = [row for row in rows() if row["metric"] == metric and row["variant"] == variant]
    if not selected:
        return
    decisions = [(context(row), row["action"]) for row in selected]
    if metric in OPENING or metric == "fold_vs_pat":
        actual = summarize_heads_up_draw_decisions(decisions)[variant][metric]
    else:
        actual = summarize_draw_raise_responses(decisions)[variant]["synthetic-fixed-limit-v1"][metric]
    for key in ("numerator", "denominator", "unknown", "unsupported"):
        assert actual[key] == sum(int(row[key]) for row in selected)


def test_oracle_covers_all_seven_metrics_and_all_multiway_categories():
    cases = rows()
    assert {row["metric"] for row in cases} == OPENING | {
        "fold_vs_pat",
        "raise_pat_vs_draw",
        "check_raise_draw_disadvantage",
        "matrix",
    }
    assert {row["category"] for row in cases if row["metric"] == "matrix"} == {
        "strictly_fewer_than_all",
        "strictly_more_than_all",
        "equal_to_all",
        "partial_tie_and_fewer_than_rest",
        "partial_tie_and_more_than_rest",
        "mixed_better_and_worse",
        "unknown",
        "no_opponents",
    }
    assert len({row["case_id"] for row in cases}) == len(cases)
