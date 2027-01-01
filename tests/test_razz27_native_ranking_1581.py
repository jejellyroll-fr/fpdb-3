"""Verify the explicit 2-7 Razz ranking route against independent best-five values."""

import random

import pytest

from fpdb_3_legacy.derived_stats_allin import pokereval
from fpdb_3_legacy.lowball_value import evaluate_lowball


@pytest.mark.parametrize("size", [5, 6, 7])
def test_razz27_explicit_native_rank_matches_best_five(size):
    if pokereval is None or not hasattr(pokereval, "ranking_capabilities"):
        pytest.skip("explicit ranking API unavailable")
    capability = pokereval.ranking_capabilities()["rules"].get("razz_27", {})
    if not capability.get("operations", {}).get("rank"):
        pytest.skip("2-7 Razz ranking unavailable")
    rng = random.Random(1581)
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs"]
    holdings = ["As 2d 3c 4h 5s 7c Kd".split()[:size], "As 2s 3s 4s 5s 8h Kd".split()[:size]]
    holdings.extend(rng.sample(deck, size) for _ in range(250))
    values = []
    for cards in holdings:
        local = evaluate_lowball(cards, "27")
        native = pokereval.rank("razz_27", cards)
        best_five = pokereval.rank("razz_27", local.cards)
        assert native["status"] == best_five["status"] == "evaluated"
        assert native["direction"] == "lower"
        assert native["value"] == best_five["value"]
        values.append((local.key, native["value"]))
    assert sorted(range(len(values)), key=lambda i: (values[i][0], i)) == sorted(
        range(len(values)), key=lambda i: (values[i][1], i)
    )
