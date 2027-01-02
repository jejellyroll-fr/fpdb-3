"""Independent weighted multiway Omaha river controls."""

from decimal import Decimal
from fractions import Fraction
from itertools import combinations, product

import pytest

from fpdb_3_legacy.equity import EquityEngine, WeightedPocket, load_poker_eval
from fpdb_3_legacy.replay_joint_equity import SeatRange, evaluate_joint_ranges
from tests.test_plo4_joint_oracle_1911 import five_card_score


def _low_score(cards):
    ranks = {1 if c[0] == "A" else "23456789TJQK".index(c[0]) + 2 for c in cards}
    return tuple(sorted(ranks, reverse=True)) if len(ranks) == 5 and max(ranks) <= 8 else None


def _shares(pockets, board, hi_lo):
    highs, lows = [], []
    for pocket in pockets:
        hands = [(*hole, *community) for hole in combinations(pocket, 2) for community in combinations(board, 3)]
        highs.append(max(map(five_card_score, hands)))
        qualified = [score for hand in hands if (score := _low_score(hand)) is not None] if hi_lo else []
        lows.append(min(qualified) if qualified else None)
    high_winners = [i for i, score in enumerate(highs) if score == max(highs)]
    qualified = [score for score in lows if score is not None]
    low_winners = [i for i, score in enumerate(lows) if score == min(qualified)] if qualified else []
    return tuple(Fraction(int(i in high_winners), len(high_winners) * (2 if low_winners else 1))
                 + (Fraction(int(i in low_winners), 2 * len(low_winners)) if low_winners else 0)
                 for i in range(len(pockets)))


@pytest.mark.skipif(load_poker_eval() is None, reason="optional poker evaluator is unavailable")
@pytest.mark.parametrize(("size", "hi_lo"), [(5, False), (5, True), (6, False), (6, True)])
@pytest.mark.parametrize("board", [
    ("Ah", "2d", "3c", "Ks", "Kc"),
    ("9h", "Ts", "Jd", "Ks", "Kc"),
])
def test_joint_river_matches_independent_split_oracle(size, hi_lo, board):
    hero = tuple("4s 5s Qd Jh Td 9d".split())[:size]
    a = [tuple(s.split())[:size] for s in ("4h 5h Kh Kd Qc Jc", "8h 7h 8d 7d 6c 9c")]
    b = [tuple(s.split())[:size] for s in ("4h 6h Ac Ad 8s 9s", "Qh Qs Js Tc 8c 7c")]
    ranges = (SeatRange("A", tuple(WeightedPocket(p, Decimal(w)) for p, w in zip(a, (1, 2), strict=True))),
              SeatRange("B", tuple(WeightedPocket(p, Decimal(w)) for p, w in zip(b, (3, 5), strict=True))))
    expected = [Fraction(0)] * 3
    total = 0
    for (ia, pa), (ib, pb) in product(enumerate(a), enumerate(b)):
        pockets = (hero, pa, pb)
        cards = (*board, *(c for pocket in pockets for c in pocket))
        if len(set(cards)) != len(cards):
            continue
        weight = (1, 2)[ia] * (3, 5)[ib]
        total += weight
        shares = _shares(pockets, board, hi_lo)
        expected = [old + weight * share for old, share in zip(expected, shares, strict=True)]
        game = f"omaha{size}" + ("_8" if hi_lo else "")
        actual = EquityEngine().evaluate_exact(game, pockets, board)
        for player, share in zip(actual.players, shares, strict=True):
            assert player.equity == pytest.approx(Decimal(share.numerator) / Decimal(share.denominator))
    expected = [share / total for share in expected]
    result = evaluate_joint_ranges(f"{size}_omaha8" if hi_lo else f"{size}_omahahi",
                                   hero, ranges, board, EquityEngine())
    assert result.conflicting_assignments > 0 and result.exhaustive
    assert result.equity == pytest.approx(Decimal(expected[0].numerator) / Decimal(expected[0].denominator))
