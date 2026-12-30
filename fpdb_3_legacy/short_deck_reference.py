"""Bounded exact Short Deck reference evaluator for profile certification.

This Python implementation is not a production equity backend. It requires an
explicit rule and never infers one from a payout.
"""

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from math import comb

from fpdb_3_legacy.ranking_profiles import RULE_IDS

RANKS = "6789TJQKA"
SUITS = "cdhs"
DECK = tuple(rank + suit for rank in RANKS for suit in SUITS)
MAX_RUNOUTS = 1000


def _cards(cards):
    cards = tuple(cards)
    if any(not isinstance(card, str) or card not in DECK for card in cards) or len(set(cards)) != len(cards):
        raise ValueError("Invalid or duplicate Short Deck card")
    return cards


def _straight_high(values, distinct):
    if distinct != 5:
        return 0
    if values[0] - values[-1] == 4:
        return values[0]
    return 9 if values == [14, 9, 8, 7, 6] else 0


def _five(cards, rule_id):
    values = sorted((RANKS.index(card[0]) + 6 for card in cards), reverse=True)
    counts = Counter(values)
    groups = sorted(((count, rank) for rank, count in counts.items()), reverse=True)
    flush = len({card[1] for card in cards}) == 1
    straight = _straight_high(values, len(counts))
    trips_value = 4 if rule_id == "shortdeck_trips_over_straight_v1" else 3
    straight_value = 3 if trips_value == 4 else 4
    if flush and straight:
        return (8, straight)
    if groups[0][0] == 4:
        return (7, groups[0][1], groups[1][1])
    if flush:
        return (6, *values)
    if groups[0][0] == 3 and groups[1][0] == 2:
        return (5, groups[0][1], groups[1][1])
    if straight:
        return (straight_value, straight)
    if groups[0][0] == 3:
        return (trips_value, groups[0][1], *(rank for count, rank in groups[1:]))
    if groups[0][0] == 2:
        pairs = sorted((rank for count, rank in groups if count == 2), reverse=True)
        kickers = sorted((rank for count, rank in groups if count == 1), reverse=True)
        return (2 if len(pairs) == 2 else 1, *pairs, *kickers)
    return (0, *values)


def rank_hand(cards, rule_id):
    """Return a comparable rank for five to seven cards under an explicit rule."""
    if rule_id not in RULE_IDS:
        raise ValueError("Unknown Short Deck rule")
    cards = _cards(cards)
    if not 5 <= len(cards) <= 7:
        raise ValueError("Ranking requires five to seven cards")
    return max(_five(five, rule_id) for five in combinations(cards, 5))


@dataclass(frozen=True)
class ExactEquity:
    wins: tuple[int, ...]
    ties: tuple[int, ...]
    shares: tuple[Fraction, ...]
    runouts: int


def exact_equity(pockets, board, rule_id, *, dead=()):
    """Enumerate bounded runouts with exact split shares for certification."""
    pockets = tuple(_cards(pocket) for pocket in pockets)
    board, dead = _cards(board), _cards(dead)
    if rule_id not in RULE_IDS or len(pockets) < 2 or any(len(pocket) != 2 for pocket in pockets):
        raise ValueError("Invalid rule or pockets")
    if len(board) > 5:
        raise ValueError("Too many board cards")
    used = _cards((*board, *dead, *(card for pocket in pockets for card in pocket)))
    remaining = tuple(card for card in DECK if card not in used)
    missing = 5 - len(board)
    if missing > len(remaining) or comb(len(remaining), missing) > MAX_RUNOUTS:
        raise ValueError("Runout count exceeds reference evaluator limit")
    wins, ties = [0] * len(pockets), [0] * len(pockets)
    shares = [Fraction(0) for _ in pockets]
    count = 0
    for runout in combinations(remaining, missing):
        ranks = [rank_hand((*pocket, *board, *runout), rule_id) for pocket in pockets]
        best = max(ranks)
        winners = [index for index, value in enumerate(ranks) if value == best]
        for index in winners:
            if len(winners) == 1:
                wins[index] += 1
            else:
                ties[index] += 1
            shares[index] += Fraction(1, len(winners))
        count += 1
    return ExactEquity(tuple(wins), tuple(ties), tuple(share / count for share in shares), count)
