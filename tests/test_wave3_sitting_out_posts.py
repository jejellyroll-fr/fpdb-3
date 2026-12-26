"""Forced tournament posts remain in the pot for sitting-out seats."""

from decimal import Decimal as D
from pathlib import Path

from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.test_raise_eligibility import _Config
from tests.test_wave3_preaction_identity import _hand


def test_sitting_out_ante_is_in_pot_without_a_responder():
    hand = _hand()
    hand.actions["BLINDSANTES"].insert(0, ("Ghost", "ante", D("0.2")))
    hand.actions["PREFLOP"].insert(0, ("Ghost", "folds"))
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    decision = timeline.decisions["PREFLOP", 1]
    assert decision.pot_before == D("1.7")
    assert "Ghost" not in decision.responders
    assert ("PREFLOP", 0) not in timeline.decisions


def test_public_tournament_sitting_out_post():
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    path = (
        Path(__file__).resolve().parents[1] / "regression-test-files/tour/Stars/Flop/"
        "NLHE-9max-MTT-Freeroll-201909.progressive.bounty.txt"
    )
    parser = PokerStars(config=_Config())
    parser.obs, parser.index = path.read_text(encoding="utf-8"), 0
    parser.readFile = lambda: True
    hand = parser.processHand(parser.allHandsAsList()[0])
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    assert all("Player3" not in d.responders for d in timeline.decisions.values())
    assert ("PREFLOP", 0) not in timeline.decisions
