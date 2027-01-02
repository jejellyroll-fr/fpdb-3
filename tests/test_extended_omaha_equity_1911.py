"""Synthetic controls for five- and six-card Omaha replay equity."""

from dataclasses import replace
from decimal import Decimal
from itertools import combinations
from random import Random
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.equity import EquityEngine, EquityUnavailableError, WeightedPocket, load_poker_eval
from fpdb_3_legacy.replay_weighted_equity import _engine_game, _game_size, evaluate_replay_range

BACKEND = load_poker_eval()
native = pytest.mark.skipif(BACKEND is None, reason="optional poker evaluator is unavailable")
DECK = tuple(r + s for r in "23456789TJQKA" for s in "hdcs")


@native
@pytest.mark.parametrize("size", [5, 6])
def test_best_hand_matches_explicit_two_hole_three_board(size):
    rng = Random(1911)
    for _ in range(12):
        cards = rng.sample(DECK, size + 5)
        pocket, board = cards[:size], cards[size:]
        for side in ("hi", "low"):
            ranks = [BACKEND.best(side, [*hole, *community])[0]
                     for hole in combinations(pocket, 2) for community in combinations(board, 3)]
            expected = max(ranks) if side == "hi" else min(ranks)
            assert BACKEND.best(side, pocket, board)[0] == expected


@native
@pytest.mark.parametrize(("game", "extra"), [("omaha5_8", 1), ("omaha6_8", 2)])
def test_quartered_low_and_high_split(game, extra):
    hero = ["4s", "5s", "Qd", "Jh", "Td", "9d"][:4 + extra]
    villain = ["4h", "5h", "Kh", "Kd", "Qc", "Jc"][:4 + extra]
    board = ["Ah", "2d", "3c", "Ks", "Kc"]
    result = EquityEngine().evaluate_exact(game, [hero, villain], board)
    assert result.exhaustive and result.samples == 1
    assert [p.equity for p in result.players] == [Decimal("0.25"), Decimal("0.75")]


@native
@pytest.mark.parametrize(("game", "size"), [("omaha5", 5), ("omaha6", 6), ("omaha6_8", 6)])
def test_seeded_runouts_match_exhaustive_and_respect_dead_cards(game, size):
    hero, villain = list(DECK[:size]), list(DECK[size:2 * size])
    board = list(DECK[20:23])
    remaining = [card for card in DECK if card not in (*hero, *villain, *board)]
    dead = remaining[11:]
    engine = EquityEngine()
    exact = engine.evaluate_exact(game, [hero, villain], board, dead=dead)
    a = engine.evaluate_weighted_range(game, hero, [(WeightedPocket(tuple(villain)),)], board,
                                       dead=dead, iterations=10, seed=37)
    b = engine.evaluate_weighted_range(game, hero, [(WeightedPocket(tuple(villain)),)], board,
                                       dead=dead, iterations=10, seed=37)
    assert a == b
    assert sum(p.equity for p in exact.players) == pytest.approx(Decimal(1))
    assert exact.samples == 55 and exact.exhaustive


@native
def test_multiway_no_low_and_card_validation():
    pockets = [["As", "Ks", "Qs", "Js", "Ts"], ["Ah", "Kh", "Qh", "Jh", "Th"],
               ["Ad", "Kd", "Qd", "Jd", "Td"]]
    board = ["2c", "3c", "9c", "Kc", "Ac"]
    result = EquityEngine().evaluate_exact("omaha5_8", pockets, board)
    assert sum(p.equity for p in result.players) == pytest.approx(Decimal(1))
    with pytest.raises(ValueError, match="more than once"):
        EquityEngine().evaluate_exact("omaha5", pockets, [*board[:-1], "As"])
    with pytest.raises(EquityUnavailableError, match="runout limit"):
        EquityEngine().evaluate_exact("omaha5", pockets)
    with pytest.raises(EquityUnavailableError, match="concrete"):
        EquityEngine().evaluate_uniform_unknown("omaha5", pockets[0], board)


@native
def test_preflop_sampling_is_seeded_and_not_exhaustive():
    hero = ["As", "2s", "Kh", "Qh", "Jd", "Td"]
    villain = ["Ac", "3c", "Kd", "Qd", "Jh", "Th"]
    engine = EquityEngine(cache_size=0)
    args = ("omaha6_8", hero, [(WeightedPocket(tuple(villain)),)])
    a = engine.evaluate_weighted_range(*args, iterations=200, seed=19)
    b = engine.evaluate_weighted_range(*args, iterations=200, seed=19)
    assert a == b and a.samples == 200 and not a.exhaustive
    assert sum(p.equity for p in a.players) == pytest.approx(Decimal(1))


@native
@pytest.mark.parametrize(("category", "game", "size"), [
    ("5_omahahi", "omaha5", 5), ("5_omaha8", "omaha5_8", 5),
    ("6_omahahi", "omaha6", 6), ("6_omaha8", "omaha6_8", 6),
])
def test_replay_maps_and_evaluates_only_frame_cards(category, game, size):
    from tests.test_replay_weighted_equity import request  # noqa: PLC0415

    req = request()
    hero = ("Ac", "Qc", "Js", "Ts", "9s", "8s")[:size]
    villain = ("Ad", "Jc", "Kh", "Qh", "6d", "5d")[:size]
    context = replace(req.context, decision=SimpleNamespace(
        game=category, limit_type="pl", is_tournament=False, to_call=1500,
    ))
    req = replace(req, context=context, game=category, hero_cards=hero, no_limit=False,
                  opponent_range=(WeightedPocket(villain),))
    assert _game_size(category) == size and _engine_game(category) == game
    result = evaluate_replay_range(req, EquityEngine())
    assert result.reason is None and result.exhaustive and result.equity is not None
