"""Independent, manually ranked river holdings for the replay range adapter."""

from dataclasses import replace
from decimal import Decimal as D

import pytest

from fpdb_3_legacy.equity import EquityEngine, WeightedPocket, load_poker_eval
from fpdb_3_legacy.replay_weighted_equity import evaluate_replay_range
from tests.test_replay_weighted_equity import request

pytestmark = pytest.mark.skipif(load_poker_eval() is None, reason="optional poker evaluator is unavailable")


@pytest.mark.parametrize("scale", [1, 7, 1000])
@pytest.mark.parametrize("reverse", [False, True])
def test_native_weighted_river_matches_hand_rankings(scale, reverse):
    # Hero Ac Qc on Ah Kd 7c 4s 2d has a pair of aces with Q kicker.
    # Ad Jc loses, As Qd ties, and both sets beat Hero. Js is public dead.
    # The last two pockets are blocked by Hero and the board respectively.
    holdings = [
        (("Ad", "Jc"), 3), (("As", "Qd"), 5), (("7d", "7s"), 2), (("Ks", "Kh"), 4),
        (("As", "Js"), 8), (("Ac", "Ks"), 9), (("Ah", "3c"), 11),
    ]
    if reverse:
        holdings.reverse()
    pockets = tuple(WeightedPocket(cards, D(weight * scale)) for cards, weight in holdings)
    req = replace(request(), opponent_range=pockets, public_dead=("Js",))
    result = evaluate_replay_range(req, EquityEngine())
    # Exact hand-labeled weighted share is (3 × 1 + 5 × 1/2) / 14.
    expected = (D(3) + D(5) / 2) / 14
    assert result.reason is None and result.exhaustive
    assert result.blocked_combinations == 3 and len(result.legal) == 4
    assert abs(result.equity - expected) < D("1e-25")
    assert abs(result.call_ev_bb - (expected * 50 - 15)) < D("1e-23")
