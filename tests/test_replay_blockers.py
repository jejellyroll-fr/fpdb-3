"""Independent controls for public-card and Hero-card removal."""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.equity import WeightedPocket
from fpdb_3_legacy.replay_blockers import blocker_effects, range_features


def _range():
    return tuple(
        WeightedPocket(tuple(cards.split()), Decimal(weight))
        for cards, weight in (
            ("As Kd", "2"), ("As Qc", "3"), ("2c As", "11"), ("3s 9h", "7"),
            ("Qh Qd", "5"), ("Qd Qh", "1"), ("8c 9c", "4"), ("Tc Td", "0"),
        )
    )


def test_removal_counts_each_combination_once_and_keeps_denominators():
    result = blocker_effects(_range(), ("As", "Kd"), ("2c", "2h", "7d"), ("3s",))
    assert len(result.baseline) == 4
    assert len(result.removed) == len(result.remaining) == 2
    assert sorted(len(row.hero_cards) for row in result.removed) == [1, 2]
    assert (result.baseline_weight, result.removed_weight, result.remaining_weight) == (15, 5, 10)
    assert sorted(result.normalized_weights) == [Decimal(".4"), Decimal(".6")]
    assert result.baseline_weight == result.removed_weight + result.remaining_weight
    assert _range()[0].weight == 2


def test_suit_permutation_and_weight_scaling():
    hero, board, dead = ("As", "Kd"), ("2c", "2h", "7d"), ("3s",)
    expected = blocker_effects(_range(), hero, board, dead)
    suits = str.maketrans("hdcs", "dsch")

    def permute(cards):
        return tuple(card.translate(suits) for card in cards)

    scaled = tuple(replace(p, cards=permute(p.cards), weight=p.weight * 10) for p in _range())
    actual = blocker_effects(scaled, permute(hero), permute(board), permute(dead))
    assert (actual.baseline_weight, actual.removed_weight, actual.remaining_weight) == (150, 50, 100)
    assert sorted(actual.normalized_weights) == sorted(expected.normalized_weights)


def test_empty_support_and_invalid_cards():
    all_blocked = blocker_effects((WeightedPocket(("As", "Kd")),), ("As", "Kd"), ())
    assert all_blocked.remaining == all_blocked.normalized_weights == ()
    public_only = blocker_effects((WeightedPocket(("2c", "Qd")),), ("As", "Kd"), ("2c", "3c", "4c"))
    assert public_only.baseline_weight == public_only.removed_weight == 0
    with pytest.raises(ValueError):
        blocker_effects(_range(), ("As", "Kd"), ("As", "2c", "3c"))
    with pytest.raises(ValueError):
        blocker_effects(_range(), ("__", "Kd"), ())


def test_visible_made_hands_partition_and_draws_overlap():
    legal = (WeightedPocket(("Kh", "Qh"), Decimal(3)), WeightedPocket(("As", "Ad"), Decimal(1)))
    result = range_features(legal, ("Ah", "7h", "2c"))
    assert result.made_counts == {"high_card": 1, "three_of_a_kind": 1}
    assert result.made_weights == {"high_card": 3, "three_of_a_kind": 1}
    assert result.pockets[("Kh", "Qh")][1] == {"nut_flush_draw", "backdoor_straight_draw"}
    assert result.draw_weights["nut_flush_draw"] == 3
    river = range_features(legal, ("Ah", "7h", "2c", "4d", "9s"))
    assert not river.draw_counts
    with pytest.raises(ValueError):
        range_features(legal, ("Ah", "7h"))
    with pytest.raises(ValueError):
        range_features(legal, ("Kh", "7h", "2c"))
