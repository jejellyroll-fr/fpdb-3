"""Independent five-card enumeration for the synthetic #1911 flop."""

from collections import Counter
from decimal import Decimal
from fractions import Fraction
from itertools import combinations

import pytest

from fpdb_3_legacy import equity
from fpdb_3_legacy.equity import EquityEngine, WeightedPocket
from fpdb_3_legacy.replay_joint_equity import SeatRange, evaluate_joint_ranges

HERO = tuple("Qs Qc 6s 6h".split())
FLOP = tuple("3h 6d 8c".split())
SEATS = ((tuple("As Ah 7h 5h".split()), tuple("8d 8s 2c 2s".split())),
         (tuple("As Ks Jd Td".split()), tuple("Ad Kc 9h 7s".split())))
DECK = tuple(rank + suit for rank in "23456789TJQKA" for suit in "cdhs")
RANK = {rank: value for value, rank in enumerate("23456789TJQKA", 2)}


def five_card_score(cards):
    ranks = sorted((RANK[card[0]] for card in cards), reverse=True)
    counts = Counter(ranks)
    groups = sorted(((count, rank) for rank, count in counts.items()), reverse=True)
    flush = len({card[1] for card in cards}) == 1
    straight = len(counts) == 5 and ranks[0] - ranks[-1] == 4
    wheel = ranks == [14, 5, 4, 3, 2]
    high = 5 if wheel else ranks[0]
    if flush and (straight or wheel):
        score = (8, high)
    elif groups[0][0] == 4:
        score = (7, groups[0][1], groups[1][1])
    elif [g[0] for g in groups] == [3, 2]:
        score = (6, groups[0][1], groups[1][1])
    elif flush:
        score = (5, *ranks)
    elif straight or wheel:
        score = (4, high)
    elif groups[0][0] == 3:
        score = (3, *(rank for _, rank in groups))
    elif [g[0] for g in groups[:2]] == [2, 2]:
        score = (2, *(rank for _, rank in groups))
    elif groups[0][0] == 2:
        score = (1, *(rank for _, rank in groups))
    else:
        score = (0, *ranks)
    return score


def omaha_score(pocket, board):
    return max(five_card_score((*hole, *community))
               for hole in combinations(pocket, 2) for community in combinations(board, 3))


def assignment_shares(pockets):
    remaining = tuple(card for card in DECK if card not in (*FLOP, *(c for p in pockets for c in p)))
    shares = [Fraction(0) for _ in pockets]
    count = 0
    for runout in combinations(remaining, 2):
        scores = [omaha_score(pocket, (*FLOP, *runout)) for pocket in pockets]
        winners = [i for i, score in enumerate(scores) if score == max(scores)]
        for winner in winners:
            shares[winner] += Fraction(1, len(winners))
        count += 1
    return count, tuple(share / count for share in shares)


def test_plo4_joint_reference_exact_shares():
    totals = [Fraction(0)] * 3
    expected = ((2034, 981, 981), (528, 3168, 300), (516, 2232, 1248))
    for (a, b, weight), numerators in zip(((0, 1, 2), (1, 0, 2), (1, 1, 4)), expected, strict=True):
        count, shares = assignment_shares((HERO, SEATS[0][a], SEATS[1][b]))
        assert count == 666 and shares == tuple(Fraction(n, 3996) for n in numerators)
        totals = [total + share * Fraction(weight, 8) for total, share in zip(totals, shares, strict=True)]
    assert tuple(totals) == (Fraction(599, 2664), Fraction(319, 592), Fraction(1259, 5328))
    assert sum(totals) == 1


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize("seed", [89, 90, 91])
def test_plo4_joint_sample_matches_exact_reference(seed):
    ranges = tuple(SeatRange(str(i), tuple(WeightedPocket(p, Decimal(w)) for p, w in zip(pockets, (1, 2))))
                   for i, pockets in enumerate(SEATS))
    result = evaluate_joint_ranges("omahahi", HERO, ranges, FLOP, EquityEngine(), iterations=40_000, seed=seed)
    assert result.conflicting_assignments == 1
    assert sorted(h.weight for h in result.holdings) == [Decimal("0.25"), Decimal("0.25"), Decimal("0.5")]
    assert abs(result.equity - Decimal(599) / Decimal(2664)) < Decimal("0.015")

    # Rotate each fixed assignment through the replay adapter, which exposes
    # only the selected hero's share. Use the same allocation for every seat.
    shares = [Decimal(0)] * 3
    engine = EquityEngine()
    for i, (a, b, weight, samples) in enumerate(((0, 1, 2, 10_000), (1, 0, 2, 10_000), (1, 1, 4, 20_000))):
        pockets = (HERO, SEATS[0][a], SEATS[1][b])
        for seat, pocket in enumerate(pockets):
            opponents = tuple(SeatRange(str(j), (WeightedPocket(other),))
                              for j, other in enumerate(pockets) if j != seat)
            rotated = evaluate_joint_ranges(
                "omahahi", pocket, opponents, FLOP, engine, iterations=samples, seed=seed + i,
            )
            shares[seat] += rotated.equity * Decimal(weight) / 8
    expected = (Decimal(599) / 2664, Decimal(319) / 592, Decimal(1259) / 5328)
    assert all(abs(actual - target) < Decimal("0.015") for actual, target in zip(shares, expected, strict=True))
