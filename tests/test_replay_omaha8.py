"""PLO4 Hi/Lo controls for low qualification and quartering."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import equity
from fpdb_3_legacy.equity import EquityEngine, WeightedPocket
from fpdb_3_legacy.replay_joint_equity import SeatRange, evaluate_joint_ranges
from fpdb_3_legacy.replay_weighted_equity import evaluate_replay_range, replay_range_request
from fpdb_3_legacy.replayer_decision import HeroDecision
from tests.test_replay_weighted_equity import request


def hilo_request():
    base = request()
    decision = SimpleNamespace(game="omahahilo", limit_type="pl", is_tournament=False, to_call=1500)
    context = replace(base.context, decision=decision, board=(
        ("FLOP", ("3c", "4d", "8h")), ("TURN", ("Ks",)), ("RIVER", ("Qs",)),
    ))
    return replace(base, context=context, game="omahahilo", no_limit=False,
                   hero_cards=("As", "2s", "9d", "Td"),
                   opponent_range=(WeightedPocket(("Ah", "2h", "Kd", "Kc")),))


def test_hilo_adapter_uses_four_card_pockets():
    req = hilo_request()
    decision = HeroDecision(mode="call", call_amount=Decimal(15), pot_before_call=Decimal(35), final_pot=Decimal(50))
    adapted = replay_range_request(req.context, "Hero", req.hero_cards, decision,
                                   {"category": "omahahilo", "type": "ring", "limitType": "pl"}, Decimal(1))
    assert adapted and adapted.game == "omahahilo" and not adapted.no_limit


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_native_low_tie_and_high_loss_quarters_hero():
    result = evaluate_replay_range(hilo_request(), EquityEngine())
    assert result.equity == Decimal("0.25")
    assert result.call_ev_bb == Decimal("-2.5")


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_native_no_qualifying_low_awards_the_whole_pot_to_high():
    req = hilo_request()
    context = replace(req.context, board=(("FLOP", ("9c", "4d", "8h")), ("TURN", ("Ks",)), ("RIVER", ("Qs",))))
    assert evaluate_replay_range(replace(req, context=context), EquityEngine()).equity == 0


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_native_three_way_hilo_uses_low_qualification():
    req = hilo_request()
    result = evaluate_joint_ranges(
        req.game, req.hero_cards, (
            SeatRange("High and low", req.opponent_range),
            SeatRange("Other", (WeightedPocket(("5c", "6c", "7c", "Jc")),)),
        ), ("3c", "4d", "8h", "Ks", "Qs"), EquityEngine(),
    )
    assert result.equity == Decimal("0.25")
