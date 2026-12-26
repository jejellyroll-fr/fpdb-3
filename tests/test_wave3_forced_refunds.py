"""Full Tilt ante refunds must retain the unreturned contribution."""
from decimal import Decimal as D
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest

from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _Config


def test_partial_explicit_ante_return_preserves_net_contribution():
    history = """Full Tilt Poker Game #99000000001: $1 + $0.10 Sit & Go (99000000002), Table 1 - 5/10 Ante 7 - No Limit Hold'em - 12:00:00 ET - 2025/01/01
The button is in seat #1
Seat 1: Alpha (100)
Seat 2: Beta (6)
Seat 3: Gamma (100)
Alpha antes 7
Beta antes 6, and is all in
Gamma antes 7
Ante of 1 returned to Alpha
Alpha posts the small blind of 5
Gamma posts the big blind of 10
*** HOLE CARDS ***
Dealt to Alpha [As Kd]
Alpha raises to 25
Gamma folds
Uncalled bet of 15 returned to Alpha
Alpha collected (39) from pot
*** SUMMARY ***
Total pot 39 | Rake 0
Seat 1: Alpha collected (39)
Seat 2: Beta showed [2c 3c] and lost
Seat 3: Gamma folded before the Flop
"""
    parser = Fulltilt(config=_Config())
    parser.obs = history
    parser.index = 0
    setattr(parser, "readFile", lambda: True)
    hand = parser.processHand(parser.allHandsAsList()[0])
    assert hand.pot.antes == {"Alpha": D(6), "Beta": D(6), "Gamma": D(7)}
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    first = timeline.decisions[("PREFLOP", 0)]
    assert first.pot_before == D(34)
    assert first.dead_contribution == D(6)
    assert first.remaining_stack == D(89)


@pytest.mark.parametrize("refund", ["7", "8"])
def test_full_or_excess_explicit_ante_return(refund):
    parser = Fulltilt(config=_Config())
    hand = SimpleNamespace(
        players=[[1, "Alpha"], [2, "Beta"]],
        handText=f"Alpha antes 7\nBeta antes 6\nAnte of {refund} returned to Alpha\n",
        addAnte=Mock(),
        addUncalledAnte=Mock(),
    )
    parser.compilePlayerRegexs(hand)
    if refund == "8":
        with pytest.raises(FpdbParseError, match="exceeds"):
            parser.readAntes(hand)
        hand.addAnte.assert_not_called()
    else:
        parser.readAntes(hand)
        assert hand.addAnte.call_args_list == [call("Beta", "6")]
        hand.addUncalledAnte.assert_not_called()


@pytest.mark.parametrize("amount", ["0.10", "0.15", "0.20"])
def test_combined_blind_does_not_infer_live_split_from_total(amount):
    hand = SimpleNamespace(
        gametype={"base": "hold", "limitType": "nl", "bb": "0.10"},
        players=[[1, "A", "10.00", "BTN", None]],
        actionStreets=["BLINDSANTES", "PREFLOP"],
        actions={"BLINDSANTES": [("A", "both", D(amount), False)], "PREFLOP": []},
    )
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is None
    assert timeline.unsupported_reason == "unsupported_forced_post"
