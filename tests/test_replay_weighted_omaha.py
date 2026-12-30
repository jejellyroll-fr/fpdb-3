"""PLO4 replay controls, using only frame-visible synthetic cards."""

from dataclasses import replace
from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import equity
from fpdb_3_legacy.equity import EquityEngine, WeightedPocket
from fpdb_3_legacy.replay_blockers import blocker_effects
from fpdb_3_legacy.replay_weighted_equity import evaluate_replay_range, replay_range_request
from fpdb_3_legacy.replayer_decision import HeroDecision
from tests.test_replay_weighted_equity import request


def omaha_request():
    base = request()
    decision = SimpleNamespace(game="omahahi", limit_type="pl", is_tournament=False, to_call=1500)
    context = replace(base.context, decision=decision, board=(
        ("FLOP", ("Qs", "Js", "Ts")), ("TURN", ("9d",)), ("RIVER", ("8h",)),
    ))
    return replace(
        base, context=context, game="omahahi", no_limit=False,
        hero_cards=("As", "Ks", "2c", "3c"),
        opponent_range=(
            WeightedPocket(("9s", "8s", "2d", "3d"), Decimal(2)),
            WeightedPocket(("Ah", "Kh", "2h", "3h")),
            WeightedPocket(("As", "Ad", "4c", "5c")),
        ),
    )


class OmahaBackend:
    def __init__(self):
        self.games = []

    def poker_eval(self, **kwargs):
        self.games.append(kwargs["game"])
        assert len(kwargs["pockets"][0]) == len(kwargs["pockets"][1]) == 4
        return {"info": [1], "eval": [{"ev": 1000}, {"ev": 0}]}


def test_plo4_adapter_and_blockers():
    req = omaha_request()
    decision = HeroDecision(mode="call", call_amount=Decimal(15), pot_before_call=Decimal(35), final_pot=Decimal(50))
    adapted = replay_range_request(req.context, "Hero", req.hero_cards, decision,
                                   {"category": "omahahi", "type": "ring", "limitType": "pl"}, Decimal(1))
    assert adapted and adapted.game == "omahahi" and not adapted.no_limit
    effects = blocker_effects(req.opponent_range, req.hero_cards, ("Qs", "Js", "Ts", "9d", "8h"), game=req.game)
    assert len(effects.remaining) == 2 and len(effects.removed) == 1
    assert effects.removed[0].hero_cards == ("As",)


def test_plo4_routes_exact_and_sampled_calls_without_truncating_cards():
    req = omaha_request()
    backend = OmahaBackend()
    engine = EquityEngine(backend=backend)
    result = evaluate_replay_range(req, engine)
    assert result.equity == 1 and result.blocked_combinations == 1 and result.exhaustive
    assert backend.games == ["omaha", "omaha"]
    flop = replace(req, context=replace(req.context, street="FLOP", next_action=replace(req.context.next_action, street="FLOP", street_index=1), board=(("FLOP", ("Qs", "Js", "Ts")),)))
    sampled = evaluate_replay_range(flop, engine)
    assert sampled.equity == 1 and backend.games[-1] == "omaha"


@pytest.mark.skipif(equity.load_poker_eval() is None, reason="optional poker evaluator is unavailable")
def test_native_plo4_uses_exactly_two_hole_cards():
    req = omaha_request()
    # Hero has a royal flush using As Ks and the three spades on the board.
    # Neither opponent can beat it, even with four cards and a straight flush.
    result = evaluate_replay_range(req, EquityEngine())
    assert result.equity == 1 and result.blocked_combinations == 1
    assert result.call_ev_bb == Decimal(35)


@pytest.mark.parametrize("change", ["wrong_limit", "wrong_game", "three_cards", "multiway", "tournament"])
def test_unsupported_plo_inputs_are_refused(change):
    req = omaha_request()
    if change == "wrong_limit":
        req = replace(req, no_limit=True)
    elif change == "wrong_game":
        req = replace(req, game="5_omahahi")
    elif change == "three_cards":
        req = replace(req, opponent_range=(WeightedPocket(("Ac", "Kd", "Jh")),))
    elif change == "multiway":
        req = replace(req, eligible_pots=2)
    else:
        req = replace(req, context=replace(req.context, decision=SimpleNamespace(
            game="omahahi", limit_type="pl", is_tournament=True, to_call=1500,
        )))
    assert evaluate_replay_range(req, OmahaBackend()).reason
