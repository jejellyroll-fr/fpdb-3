from __future__ import annotations

import pytest

from fpdb_3_legacy.draw_advantage_matrix import (
    MULTIWAY_LABELS,
    PAIR_LABELS,
    DecisionComparison,
    MultiwayOutcome,
    PairOutcome,
    classify_multiway,
    compare_pair,
    display_exchange_group,
    pairwise_matrix_cells,
    summarize_decisions,
)


def test_exact_d3_vs_d4_is_advantage_even_when_both_display_as_d3_plus() -> None:
    assert display_exchange_group(3) == display_exchange_group(4) == "D3+"
    assert compare_pair(3, 4) is PairOutcome.HERO_FEWER
    assert classify_multiway(3, {"Villain": 4}) is MultiwayOutcome.STRICTLY_FEWER


@pytest.mark.parametrize(
    ("hero", "opponents", "expected"),
    [
        (1, {"A": 2, "B": 4}, MultiwayOutcome.STRICTLY_FEWER),
        (4, {"A": 1, "B": 3}, MultiwayOutcome.STRICTLY_MORE),
        (2, {"A": 2, "B": 2}, MultiwayOutcome.ALL_EQUAL),
        (2, {"A": 2, "B": 4}, MultiwayOutcome.PARTIAL_TIE_BETTER),
        (3, {"A": 1, "B": 3}, MultiwayOutcome.PARTIAL_TIE_WORSE),
        (2, {"A": 1, "B": 4}, MultiwayOutcome.MIXED),
        (2, {"A": 1, "B": 2, "C": 4}, MultiwayOutcome.MIXED),
        (2, {"A": 2, "B": None}, MultiwayOutcome.UNKNOWN),
        (2, {"A": 6}, MultiwayOutcome.UNKNOWN),
        (2, {}, MultiwayOutcome.NO_OPPONENTS),
    ],
)
def test_multiway_categories_are_exclusive_and_require_complete_counts(hero, opponents, expected) -> None:
    assert classify_multiway(hero, opponents) is expected


def test_pairwise_cells_keep_each_opponent_and_unknown_observation() -> None:
    cells = pairwise_matrix_cells(2, {"B": None, "A": 4})

    assert [(cell.opponent_id, cell.outcome) for cell in cells] == [
        ("A", PairOutcome.HERO_FEWER),
        ("B", PairOutcome.UNKNOWN),
    ]


def test_global_summary_counts_one_category_per_decision_not_per_pair() -> None:
    decisions = [
        DecisionComparison((101, 1, "draw1", 4, 9), 2, {"A": 1, "B": 4, "C": 2}),
        DecisionComparison((102, 1, "draw2", 3, 8), 3, {"A": 4}),
    ]

    assert summarize_decisions(decisions) == {
        MultiwayOutcome.MIXED: 1,
        MultiwayOutcome.STRICTLY_FEWER: 1,
    }
    assert sum(summarize_decisions(decisions).values()) == len(decisions)
    assert len(pairwise_matrix_cells(2, decisions[0].opponent_counts)) == 3


def test_duplicate_decision_identity_is_rejected_to_prevent_join_fanout() -> None:
    first = DecisionComparison((101, 1, "draw1", 4, 9), 2, {"A": 4})
    duplicate = DecisionComparison((101, 1, "draw1", 4, 9), 2, {"B": 3})

    with pytest.raises(ValueError, match="duplicate decision_id"):
        summarize_decisions([first, duplicate])


def test_pair_and_multiway_labels_are_bilingual_and_complete() -> None:
    assert all(set(labels) == {"en", "fr"} for labels in PAIR_LABELS.values())
    assert set(MULTIWAY_LABELS) == set(MultiwayOutcome)
    assert all(set(labels) == {"en", "fr"} for labels in MULTIWAY_LABELS.values())
