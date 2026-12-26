"""Synthetic Full Tilt ante refund is effective before the first decision."""

from decimal import Decimal as D

from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _Config


def test_full_tilt_returned_ante_is_not_in_preflop_pot_or_stack():
    history = """Full Tilt Poker Game #99000000001: $1 + $0.10 Sit & Go (99000000002), Table 1 - 5/10 Ante 7 - No Limit Hold'em - 12:00:00 ET - 2025/01/01
The button is in seat #1
Seat 1: Alpha (100)
Seat 2: Beta (6)
Seat 3: Gamma (100)
Alpha antes 7
Beta antes 6, and is all in
Gamma antes 7
Uncalled bet of 1 returned to Alpha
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
    parser.readFile = lambda: True
    hand = parser.processHand(parser.allHandsAsList()[0])
    assert hand.pot.antes == {"Alpha": D(6), "Beta": D(6), "Gamma": D(7)}
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    first = timeline.decisions[("PREFLOP", 0)]
    # 6 + 6 + 7 in antes, plus 5 + 10 in blinds.
    assert first.pot_before == D(34)
    assert first.dead_contribution == D(6)
    assert first.remaining_stack == D(89)
    assert timeline.decisions[("PREFLOP", 1)].pot_before == D(54)
