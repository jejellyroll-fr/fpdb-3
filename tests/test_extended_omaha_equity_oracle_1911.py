"""Independent river oracle for concrete five- and six-card Omaha pockets."""

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
from itertools import combinations
from random import Random

import pytest

from fpdb_3_legacy.equity import EquityEngine, WeightedPocket, load_poker_eval
from fpdb_3_legacy.replay_joint_equity import SeatRange, evaluate_joint_ranges
from fpdb_3_legacy.replay_weighted_equity import _engine_game, evaluate_replay_range
from tests.test_plo4_joint_oracle_1911 import DECK, RANK, omaha_score
from tests.test_replay_weighted_equity import request


def low_score(pocket, board):
    candidates = []
    for hole in combinations(pocket, 2):
        for community in combinations(board, 3):
            ranks = {1 if card[0] == "A" else RANK[card[0]] for card in (*hole, *community)}
            if len(ranks) == 5 and max(ranks) <= 8:
                candidates.append(tuple(sorted(ranks, reverse=True)))
    return min(candidates) if candidates else None


def river_shares(pockets, board, hilo):
    highs = [omaha_score(pocket, board) for pocket in pockets]
    lows = [low_score(pocket, board) for pocket in pockets] if hilo else []
    high_winners = [i for i, score in enumerate(highs) if score == max(highs)]
    qualified = [score for score in lows if score is not None]
    low_winners = [i for i, score in enumerate(lows) if score is not None and score == min(qualified)] if qualified else []
    shares = [Fraction(0) for _ in pockets]
    for i in high_winners:
        shares[i] += Fraction(1, (2 if low_winners else 1) * len(high_winners))
    for i in low_winners:
        shares[i] += Fraction(1, 2 * len(low_winners))
    return tuple(shares)


@pytest.mark.skipif(load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize("game,size,hilo", [
    ("5_omahahi", 5, False), ("6_omahahi", 6, False),
    ("5_omaha8", 5, True), ("6_omaha8", 6, True),
])
@pytest.mark.parametrize("players", [2, 3])
def test_generic_omaha_river_matches_exact_two_hole_oracle(game, size, hilo, players):
    rng = Random(1911)
    decisive_extra_cards = 0
    for _ in range(24):
        cards = rng.sample(DECK, 5 + size * players)
        board = cards[:5]
        pockets = [cards[5 + i * size:5 + (i + 1) * size] for i in range(players)]
        expected = river_shares(pockets, board, hilo)
        if expected != river_shares([pocket[:size - 1] for pocket in pockets], board, hilo):
            decisive_extra_cards += 1
        result = EquityEngine().evaluate_exact(_engine_game(game), pockets, board)
        assert all(abs(float(actual.equity) - float(target)) <= 0.001
                   for actual, target in zip(result.players, expected, strict=True))
    assert decisive_extra_cards > 0


@pytest.mark.skipif(load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize("game,size,hilo", [
    ("5_omahahi", 5, False), ("6_omahahi", 6, False),
    ("5_omaha8", 5, True), ("6_omaha8", 6, True),
])
def test_replay_and_joint_ranges_use_full_pockets(game, size, hilo):
    cards = Random(1977).sample(DECK, 5 + size * 3)
    board = tuple(cards[:5])
    hero, first, second = (tuple(cards[5 + i * size:5 + (i + 1) * size]) for i in range(3))
    expected = river_shares((hero, first), board, hilo)[0]
    req = request()
    context = replace(req.context, board=(("FLOP", board[:3]), ("TURN", board[3:4]), ("RIVER", board[4:])),
                      decision=replace_decision(req.context.decision, game))
    req = replace(req, context=context, hero_cards=hero, game=game, no_limit=False,
                  opponent_range=(WeightedPocket(first, Decimal(2)),))
    result = evaluate_replay_range(req, EquityEngine())
    assert result.reason is None
    assert abs(float(result.equity) - float(expected)) <= 0.001
    joint = evaluate_joint_ranges(game, hero, (SeatRange("A", (WeightedPocket(first),)),
                                              SeatRange("B", (WeightedPocket(second),))), board, EquityEngine())
    expected = river_shares((hero, first, second), board, hilo)[0]
    assert abs(float(joint.equity) - float(expected)) <= 0.001
    with pytest.raises(ValueError, match="exactly"):
        EquityEngine().evaluate_exact(_engine_game(game), (hero[:4], first), board)


def replace_decision(decision, game):
    from types import SimpleNamespace

    return SimpleNamespace(game=game, limit_type="pl", is_tournament=False, to_call=decision.to_call)


@pytest.mark.skipif(load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize("size", [5, 6])
def test_extended_hilo_quartering_and_no_low(size):
    pockets = [tuple("Ac 4c Ah Ad 5s Jd".split())[:size], tuple("As 4d Kc Kh 9c Td".split())[:size]]
    for board, expected in ((tuple("2c 3d 8h Ks Qs".split()), (Fraction(1, 4), Fraction(3, 4))),
                            (tuple("Tc Js Qh Kd 9h".split()), None)):
        assert not set(board) & {card for pocket in pockets for card in pocket}
        if expected is None:
            assert all(low_score(pocket, board) is None for pocket in pockets)
        oracle = river_shares(pockets, board, True)
        if expected is not None:
            assert oracle == expected
        result = EquityEngine().evaluate_exact("omaha5_8" if size == 5 else "omaha6_8", pockets, board)
        assert all(abs(float(p.equity) - float(s)) <= 0.001 for p, s in zip(result.players, oracle, strict=True))


@pytest.mark.skipif(load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize("game,size,hilo", [
    ("5_omahahi", 5, False), ("6_omahahi", 6, False), ("5_omaha8", 5, True), ("6_omaha8", 6, True),
])
def test_extended_turn_sampling_matches_enumerated_rivers(game, size, hilo):
    cards = Random(621).sample(DECK, 4 + 3 * size)
    board = tuple(cards[:4])
    pockets = [tuple(cards[4 + i * size:4 + (i + 1) * size]) for i in range(3)]
    remaining = [card for card in DECK if card not in cards]
    target = sum((river_shares(pockets, (*board, card), hilo)[0] for card in remaining), Fraction(0)) / len(remaining)
    ranges = tuple(SeatRange(str(i), (WeightedPocket(pocket),)) for i, pocket in enumerate(pockets[1:]))
    engine = EquityEngine()
    result = evaluate_joint_ranges(game, pockets[0], ranges, board, engine, iterations=20_000, seed=89)
    repeated = evaluate_joint_ranges(game, pockets[0], ranges, board, engine, iterations=20_000, seed=89)
    assert result == repeated
    assert abs(float(result.equity) - float(target)) < 0.02
