"""Retrospective Stud8 outcomes never alter public decision denominators."""

from dataclasses import replace
from decimal import Decimal

import pytest

from fpdb_3_legacy.Hand import Hand, Pot
from fpdb_3_legacy.research_stud8_outcomes import Stud8OutcomeEvidence, join_stud8_outcomes, stud8_outcome_evidence
from fpdb_3_legacy.research_stud8_public import summarize_stud8_low_segments
from fpdb_3_legacy.research_stud8_report import Stud8ResearchReport
from tests.test_stud8_low_segments_1506 import decision
from tests.test_stud8_showdown_outcomes_1505 import pot, report


def test_outcome_join_preserves_frozen_decisions_and_handles_missing_evidence():
    row = replace(decision(), database_hand_id=11, player="A")
    ledger = (row, replace(row, action_no=5, eligible=None), replace(row, database_hand_id=12))
    rates = summarize_stud8_low_segments(ledger)
    research = Stud8ResearchReport({}, 2, 0, 3, ledger, {}, low_segments=rates)
    main = pot(0, 0, 100, [1, 2], [1], [1], [(1, 50, "hi"), (1, 50, "low")])
    scoop = report((main,), [(1, 50), (2, 50)], [(1, 100)])
    split = pot(0, 0, 100, [1, 2], [2], [1], [(2, 50, "hi"), (1, 50, "low")])
    low = report((split,), [(1, 50), (2, 50)], [(1, 50), (2, 50)])
    evidence = Stud8OutcomeEvidence(11, {"A": 1, "B": 2}, scoop)
    joined = research.decision_outcomes({11: evidence})
    assert tuple(item.decision for item in joined) == ledger
    assert [item.status for item in joined] == ["resolved", "resolved", "unknown"]
    assert joined[0].outcome.scoop and joined[1].decision.eligible is None
    changed = research.decision_outcomes({11: replace(evidence, showdown=low)})
    assert changed[0].outcome.low_only and not changed[0].outcome.scoop
    assert tuple(item.decision for item in changed) == ledger
    assert research.low_segments == rates == summarize_stud8_low_segments(ledger)


def test_outcome_join_refuses_conflicting_or_unreconciled_seats():
    row = replace(decision(), database_hand_id=11, player="A")
    main = pot(0, 0, 100, [1, 2], [1], [], [(1, 100, "hi")])
    missing = report((main,), [(1, 50), (2, 50)], [(1, 100)], charges=None)
    evidence = Stud8OutcomeEvidence(11, {"A": 1, "B": 2}, missing)
    assert join_stud8_outcomes((row,), {11: evidence})[0].reason == "undocumented_charges"
    for bad in (replace(evidence, database_hand_id=12), replace(evidence, seats_by_player={"A": 1, "B": 1})):
        joined, = join_stud8_outcomes((row,), {11: bad})
        assert joined.status == "unknown" and joined.reason == "seat_identity_conflict"
    assert join_stud8_outcomes((replace(row, database_hand_id=None),), {})[0].reason == "hand_evidence_missing"


def test_evidence_factory_checks_database_hand_and_seats():
    hand = Hand.__new__(Hand)
    hand.handid_selected = 11
    hand.gametype = {"category": "studhilo"}
    hand.players = [(1, "A", 50), (2, "B", 50)]
    hand.pot = Pot()
    for player in ("A", "B"):
        hand.pot.addPlayer(player)
        hand.pot.addMoney(player, Decimal(50))
    hand.pot.pots = [(Decimal(100), {"A", "B"})]
    hand.collected = [("A", 100)]
    main = pot(0, 0, 100, [1, 2], [1], [1], [(1, 50, "hi"), (1, 50, "low")])
    evidence = stud8_outcome_evidence(hand, 11, scale=1, charges=0, pots=(main,))
    assert evidence.seats_by_player == {"A": 1, "B": 2}
    assert evidence.showdown.seats[1].scoop
    with pytest.raises(ValueError, match="hand identity"):
        stud8_outcome_evidence(hand, 12, scale=1, charges=0, pots=(main,))
    hand.players = [(1, "A", 50), (1, "B", 50)]
    with pytest.raises(ValueError, match="seat identity"):
        stud8_outcome_evidence(hand, 11, scale=1, charges=0, pots=(main,))
