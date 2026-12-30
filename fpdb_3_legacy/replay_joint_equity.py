"""Bounded joint-range equity for frame-visible NLHE and PLO4 assumptions."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from itertools import product
from math import prod

from fpdb_3_legacy.equity import EquityEngine, WeightedPocket, _normalize_cards, _validate_cards
from fpdb_3_legacy.replay_weighted_equity import _check_cancelled, _describe_range, _engine_game, _game_size

MAX_JOINT_CANDIDATES = 10_000
MAX_JOINT_EVALUATIONS = 64


@dataclass(frozen=True)
class SeatRange:
    """An explicitly entered range associated with one live seat."""

    seat: str
    pockets: tuple[WeightedPocket, ...]


@dataclass(frozen=True)
class JointHolding:
    """Pockets follow the input seat order. Weight is normalized over legal assignments."""

    pockets: tuple[tuple[str, ...], ...]
    weight: Decimal


@dataclass(frozen=True)
class JointEquityResult:
    seats: tuple[str, ...]
    holdings: tuple[JointHolding, ...]
    blocked_by_known: tuple[int, ...]
    conflicting_assignments: int
    equity: Decimal
    samples: int
    exhaustive: bool


def _joint_holdings(game, hero, ranges, board, dead, cancelled):
    seats = tuple(r.seat for r in ranges)
    if any(not seat for seat in seats) or len(set(seats)) != len(seats):
        raise ValueError("Each opponent range must have a distinct seat")
    prepared, blocked_counts = [], []
    for seat in ranges:
        _check_cancelled(cancelled)
        legal, _, blocked, _ = _describe_range(seat.pockets, hero, board, dead, game)
        if not legal:
            raise ValueError("No legal range pocket remains after removing known cards")
        prepared.append(legal)
        blocked_counts.append(len(blocked))
    candidate_count = prod(len(pockets) for pockets in prepared)
    if candidate_count > MAX_JOINT_CANDIDATES:
        raise ValueError("The joint range exceeds the candidate limit")
    assignments = []
    for entries in product(*prepared):
        _check_cancelled(cancelled)
        pockets = tuple(entry.cards for entry in entries)
        cards = tuple(card for pocket in pockets for card in pocket)
        if len(set(cards)) != len(cards):
            continue
        _validate_cards([list(hero), *map(list, pockets)], list(board), list(dead))
        assignments.append((pockets, prod((entry.weight for entry in entries), start=Decimal(1))))
        if len(assignments) > MAX_JOINT_EVALUATIONS:
            raise ValueError("The joint range exceeds the evaluation limit")
    if not assignments:
        raise ValueError("The opponent ranges have no collision-free combination")
    total = sum((weight for _, weight in assignments), Decimal(0))
    holdings = tuple(JointHolding(pockets, weight / total) for pockets, weight in assignments)
    return seats, holdings, tuple(blocked_counts), candidate_count - len(holdings)


def _sample_counts(holdings, iterations):
    if iterations < len(holdings):
        raise ValueError("The sample budget is smaller than the legal joint range")
    remaining = iterations - len(holdings)
    quotas = [holding.weight * remaining for holding in holdings]
    counts = [1 + int(quota) for quota in quotas]
    remainder = remaining - sum(count - 1 for count in counts)
    order = sorted(range(len(counts)), key=lambda i: (quotas[i] % 1, -i), reverse=True)
    for i in order[:remainder]:
        counts[i] += 1
    return counts


def evaluate_joint_ranges(
    game: str, hero: Sequence[str], ranges: Sequence[SeatRange], board: Sequence[str],
    engine: EquityEngine, *, dead: Sequence[str] = (), iterations: int = 20_000, seed: int = 0,
    cancelled: Callable[[], bool] | None = None,
) -> JointEquityResult:
    """Evaluate the product of seat weights conditional on all cards being distinct.

    Bound the Cartesian product and native calls. This computes a share of one
    showdown pot, without estimating the value of an open betting decision.
    """
    if not _game_size(game) or not 1 <= len(ranges) <= 8 or iterations < 1:
        raise ValueError("Unsupported game, seat count or sample budget")
    hero, board, dead = _normalize_cards(hero), _normalize_cards(board), _normalize_cards(dead)
    if len(board) not in (0, 3, 4, 5):
        raise ValueError("The visible board is incomplete")
    seats, holdings, blocked_counts, conflicts = _joint_holdings(game, hero, ranges, board, dead, cancelled)
    counts = _sample_counts(holdings, iterations) if len(board) < 5 else [1] * len(holdings)
    equity, samples, exhaustive = Decimal(0), 0, True
    for i, holding in enumerate(holdings):
        _check_cancelled(cancelled)
        if len(board) == 5:
            result = engine.evaluate_exact(_engine_game(game), (hero, *holding.pockets), board, dead=dead)
        else:
            singles = tuple((WeightedPocket(pocket),) for pocket in holding.pockets)
            result = engine.evaluate_weighted_range(
                _engine_game(game), hero, singles, board, dead=dead, iterations=counts[i], seed=seed + i,
            )
        equity += result.players[0].equity * holding.weight
        samples += result.samples
        exhaustive = exhaustive and result.exhaustive
    _check_cancelled(cancelled)
    return JointEquityResult(seats, holdings, blocked_counts, conflicts, equity, samples, exhaustive)
