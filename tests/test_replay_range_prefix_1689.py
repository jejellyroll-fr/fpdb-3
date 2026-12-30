"""Verify range EV is invariant to information revealed after the decision."""

from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

from fpdb_3_legacy.equity import WeightedPocket
from fpdb_3_legacy.replay_context import PHASE_PRE_ACTION
from fpdb_3_legacy.replay_weighted_equity import evaluate_replay_range, replay_range_request
from fpdb_3_legacy.replayer_decision import HeroDecision
from tests.test_raise_eligibility import _parsed_stats
from tests.test_replay_context import _future_changed, contexts_of
from tests.test_replay_weighted_equity import FixedShare
from tests.test_wave2_postflop_raises import _hand


def test_real_replay_range_ignores_response_future_board_and_revealed_opponent():
    line = """Small: checks
Big: checks
Btn: bets $0.40
Small: raises $0.80 to $1.20
Big: folds
Btn: calls $0.80
*** TURN *** [2s 7d 9c] [Jh]
Small: checks
Btn: checks
*** RIVER *** [2s 7d 9c Jh] [Qs]
Small: checks
Btn: checks
*** SHOW DOWN ***
Small: shows [As Ks]
Btn: shows [4c 8h]
Btn collected $3.70 from pot"""
    hand, _ = _parsed_stats(_hand(line=line, total="3.70", winner="Btn"))
    frames = contexts_of(hand).all()
    frame = next(c for c in frames if c.phase == PHASE_PRE_ACTION and c.street == "FLOP"
                 and c.actor == "Btn" and c.decision and c.decision.to_call > 0)
    prefix = [c for c in frames if c.actions_applied <= frame.actions_applied]
    changed = _future_changed(hand, frame.actions_applied, prefix)
    future_board = deepcopy(changed.board)
    assert hand.actions["FLOP"][-1][1] == "calls"
    assert changed.actions["FLOP"][-1][:2] == ("Btn", "folds")
    assert hand.board["TURN"] != changed.board["TURN"]
    changed.board = deepcopy(hand.board)
    board_only = deepcopy(hand)
    board_only.board = future_board
    cards_only = deepcopy(hand)
    cards_only.holecards["PREFLOP"]["Small"][1] = ["Td", "Tc"]
    assert hand.join_holecards("Small", asList=True) != cards_only.join_holecards("Small", asList=True)
    others = [contexts_of(variant, hand.stats.getHandsPlayers()).at(frame.frame_index)
              for variant in (changed, board_only, cards_only)]
    assert all(other == frame for other in others)

    def analyze(context):
        call = Decimal(context.decision.to_call) / 100
        pot = Decimal(context.pot) / 100
        decision = HeroDecision(mode="call", call_amount=call, pot_before_call=pot, final_pot=pot + call)
        req = replay_range_request(context, "Btn", ("4c", "8h"), decision,
                                   {"category": "holdem", "type": "ring", "limitType": "nl"}, Decimal("0.10"))
        assert req is not None
        req = replace(req, opponent_range=(WeightedPocket(("Ad", "Kd")),), rake_cents=0)
        return evaluate_replay_range(req, FixedShare("0.45"))

    assert all(analyze(frame) == analyze(other) for other in others)
