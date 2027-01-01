"""Verify explicit lowball ranking routes against independent best-five values."""

import random

import pytest

from fpdb_3_legacy.derived_stats_allin import pokereval
from fpdb_3_legacy.lowball_value import evaluate_lowball


def native_value(local):
    """Translate the independent key into the binding's documented rank packing."""
    category, *ranks = local.key
    if local.rule == "a5" and category >= 4:
        category += 2  # The binding reserves straight and flush categories.
    ordered = list(dict.fromkeys(ranks))
    if local.rule == "27" and category in (4, 8):
        ordered = ordered[:1]
    offset = 1 if local.rule == "a5" else 2
    packed = 0
    for rank in ordered + [offset] * (5 - len(ordered)):
        packed = packed * 16 + rank - offset
    return (category << 24) | packed


@pytest.mark.parametrize(("route", "rule"), [("razz_27", "27"), ("low_27", "27"), ("a5", "a5")])
@pytest.mark.parametrize("size", [5, 6, 7])
def test_native_rank_matches_independent_best_five(size, route, rule):
    assert pokereval is not None and hasattr(pokereval, "ranking_capabilities")
    capability = pokereval.ranking_capabilities()["rules"].get(route, {})
    assert capability.get("operations", {}).get("rank")
    rng = random.Random(1581)
    deck = [rank + suit for rank in "23456789TJQKA" for suit in "cdhs"]
    holdings = ["As 2d 3c 4h 5s 7c Kd".split()[:size], "As 2s 3s 4s 5s 8h Kd".split()[:size]]
    holdings.extend(rng.sample(deck, size) for _ in range(250))
    values = []
    for cards in holdings:
        local = evaluate_lowball(cards, rule)
        native = pokereval.rank(route, cards)
        best_five = pokereval.rank(route, local.cards)
        assert native["status"] == best_five["status"] == "evaluated"
        assert native["direction"] == "lower"
        assert native["value"] == native_value(local)
        assert native["value"] == best_five["value"]
        values.append((local.key, native["value"]))
    assert sorted(range(len(values)), key=lambda i: (values[i][0], i)) == sorted(
        range(len(values)), key=lambda i: (values[i][1], i)
    )


def test_other_explicit_ranking_controls():
    assert pokereval is not None
    wheel = "As 2d 3c 4h 5s".split()
    nine = "9s 8d 6c 3h 2s".split()
    assert pokereval.rank("low_8", wheel)["status"] == "evaluated"
    assert pokereval.rank("low_8", nine)["status"] == "unqualified"
    assert pokereval.rank("low_8", "As 2d Kh Qc".split(), "3c 4h 5s".split())["status"] == "evaluated"
    assert pokereval.rank("high", "As Ks Qs Js Ts".split())["direction"] == "higher"
    assert pokereval.rank("razz", wheel)["value"] == pokereval.rank("a5", wheel)["value"]
    assert pokereval.rank("badugi", "As 2d 3c 4h".split())["status"] == "evaluated"
