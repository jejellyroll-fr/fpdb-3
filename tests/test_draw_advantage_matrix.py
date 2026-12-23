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
    assert display_exchange_group(3, "27_td") == display_exchange_group(4, "27_td") == "D3+"
    assert compare_pair(3, 4, "27_td") is PairOutcome.HERO_FEWER
    assert classify_multiway(3, {"Villain": 4}, "27_td") is MultiwayOutcome.STRICTLY_FEWER


def test_matrix_count_bounds_follow_the_variant_hand_size() -> None:
    assert compare_pair(5, 2, "badugi") is PairOutcome.UNKNOWN
    assert compare_pair(4, 3, "badugi") is PairOutcome.HERO_MORE
    assert display_exchange_group(5, "badugi") is None
    assert compare_pair(5, 4, "badacey") is PairOutcome.HERO_MORE
    assert compare_pair(5, 4, "badeucey") is PairOutcome.HERO_MORE
    assert compare_pair(5, 4, "unsupported") is PairOutcome.UNKNOWN

    assert classify_multiway(5, {"Villain": 3}, "badugi") is MultiwayOutcome.UNKNOWN
    badugi = DecisionComparison((103, 1, "draw1", 4, 9), 5, {"Villain": 3}, "badugi")
    assert summarize_decisions([badugi]) == {MultiwayOutcome.UNKNOWN: 1}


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
    assert classify_multiway(hero, opponents, "27_td") is expected


def test_pairwise_cells_keep_each_opponent_and_unknown_observation() -> None:
    cells = pairwise_matrix_cells(2, {"B": None, "A": 4}, "27_td")

    assert [(cell.opponent_id, cell.outcome) for cell in cells] == [
        ("A", PairOutcome.HERO_FEWER),
        ("B", PairOutcome.UNKNOWN),
    ]


def test_global_summary_counts_one_category_per_decision_not_per_pair() -> None:
    decisions = [
        DecisionComparison((101, 1, "draw1", 4, 9), 2, {"A": 1, "B": 4, "C": 2}, "27_td"),
        DecisionComparison((102, 1, "draw2", 3, 8), 3, {"A": 4}, "27_td"),
    ]

    assert summarize_decisions(decisions) == {
        MultiwayOutcome.MIXED: 1,
        MultiwayOutcome.STRICTLY_FEWER: 1,
    }
    assert sum(summarize_decisions(decisions).values()) == len(decisions)
    assert len(pairwise_matrix_cells(2, decisions[0].opponent_counts, decisions[0].variant)) == 3


def test_duplicate_decision_identity_is_rejected_to_prevent_join_fanout() -> None:
    first = DecisionComparison((101, 1, "draw1", 4, 9), 2, {"A": 4}, "27_td")
    duplicate = DecisionComparison((101, 1, "draw1", 4, 9), 2, {"B": 3}, "27_td")

    with pytest.raises(ValueError, match="duplicate decision_id"):
        summarize_decisions([first, duplicate])


def test_pair_and_multiway_labels_are_bilingual_and_complete() -> None:
    assert all(set(labels) == {"en", "fr"} for labels in PAIR_LABELS.values())
    assert set(MULTIWAY_LABELS) == set(MultiwayOutcome)
    assert all(set(labels) == {"en", "fr"} for labels in MULTIWAY_LABELS.values())
