"""Showdown equity for five- and six-card Omaha with concrete pockets."""

from __future__ import annotations

from decimal import Decimal
from itertools import combinations
from math import comb, lcm
from random import Random

from fpdb_3_legacy.equity import (
    EquityResult,
    EquityUnavailableError,
    PlayerEquity,
    PokerEvalBackend,
    _normalize_cards,
    _validate_cards,
    _validate_pocket_shapes,
)

_DECK = tuple(rank + suit for rank in "23456789TJQKA" for suit in "hdcs")
_NO_LOW = 0xFFFFFFF
_MAX_EXACT_RUNOUTS = 100_000


def _runouts(available, missing, iterations, seed):
    total = comb(len(available), missing)
    exhaustive = iterations is None or iterations >= total
    if exhaustive:
        if total > _MAX_EXACT_RUNOUTS:
            raise EquityUnavailableError("Extended Omaha enumeration exceeds the runout limit; request a sample")
        return combinations(available, missing), total, True
    rng = Random(seed)  # nosec B311
    return (rng.sample(available, missing) for _ in range(iterations)), iterations, False


def _winners(best, pockets, board, hi_lo):
    high = [int(best("hi", pocket, board)[0]) for pocket in pockets]
    high_winners = {i for i, rank in enumerate(high) if rank == max(high)}
    low_winners: set[int] = set()
    if hi_lo:
        low = [int(best("low", pocket, board)[0]) for pocket in pockets]
        if min(low) < _NO_LOW:
            low_winners = {i for i, rank in enumerate(low) if rank == min(low)}
    return high_winners, low_winners


def _score_runout(high, low, units, shares, wins, ties, losses):
    for i in high:
        shares[i] += (units // (2 if low else 1)) // len(high)
    for i in low:
        shares[i] += (units // 2) // len(low)
    for winners in (high, low) if low else (high,):
        for i in range(len(shares)):
            if i not in winners:
                losses[i] += 1
            elif len(winners) == 1:
                wins[i] += 1
            else:
                ties[i] += 1


def evaluate_extended_omaha(
    game: str, pockets: list[list[str]], board: list[str], dead: list[str],
    iterations: int | None, seed: int | None, backend: PokerEvalBackend,
) -> EquityResult:
    """Use best() with exactly two hole cards and three board cards.

    The native poker_eval Omaha entry point assumes four hole cards. best()
    supports larger pockets and applies the Omaha selection rule to each side.
    """
    pockets = [list(_normalize_cards(pocket)) for pocket in pockets]
    board = [card for card in _normalize_cards(board) if card != "__"]
    dead = list(_normalize_cards(dead))
    _validate_pocket_shapes(game, pockets)
    if any("__" in pocket for pocket in pockets) or "__" in dead:
        raise EquityUnavailableError("Extended Omaha requires concrete pockets and dead cards")
    _validate_cards(pockets, board, dead)
    if iterations is not None and iterations <= 0:
        raise ValueError("iterations must be positive")
    known = set(card for pocket in pockets for card in pocket) | set(board) | set(dead)
    available = tuple(card for card in _DECK if card not in known)
    missing = 5 - len(board)
    if not 0 <= missing <= len(available):
        raise ValueError("Not enough cards for an Omaha board")
    runouts, samples, exhaustive = _runouts(available, missing, iterations, seed)

    # Integer units preserve split and tied shares without rounding each board.
    units = 2 * lcm(*range(1, len(pockets) + 1))
    shares = [0] * len(pockets)
    wins, ties, losses = ([0] * len(pockets) for _ in range(3))
    hi_lo = game.endswith("_8")
    best = getattr(backend, "best", None)
    if not callable(best):
        raise EquityUnavailableError("The poker evaluator does not support Omaha best-hand evaluation")
    for runout in runouts:
        full_board = [*board, *runout]
        high, low = _winners(best, pockets, full_board, hi_lo)
        _score_runout(high, low, units, shares, wins, ties, losses)
    return EquityResult(
        tuple(PlayerEquity(Decimal(share) / Decimal(units * samples), wins[i], ties[i], losses[i])
              for i, share in enumerate(shares)),
        samples, exhaustive,
    )
