"""Public-door bring-in audits require explicit room rules."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.research_stud_first_in import stud_first_in_for_hand
from fpdb_3_legacy.stud_cfi import StudBringInPolicy, audit_stud_bring_in
from tests.test_research_stud_first_in_1501 import COMPLETE, POST, RULES, hand


@pytest.mark.parametrize(
    ("variant", "ranks", "lowest", "expected"),
    [
        ("studhi", "23456789TJQKA", True, "C"),
        ("studhilo", "23456789TJQKA", True, "C"),
        ("razz", "A23456789TJQK", False, "B"),
    ],
)
def test_door_order_checks_recorded_poster_without_using_private_cards(variant, ranks, lowest, expected):
    source = hand([POST, COMPLETE, ("P", "folds")], variant=variant)
    policy = StudBringInPolicy(variant, ranks, lowest, None, "synthetic room rules")
    ledger = stud_first_in_for_hand(source, rules_by_street=RULES, bring_in_policy=policy)
    assert ledger.bring_in_audit.expected == expected
    assert ledger.bring_in_audit.matches is False
    source.holecards["THIRD"]["P"] = (["8c"], ["As", "Ac"])
    source.holecards["FOURTH"] = {"P": (["2c"], [])}
    assert stud_first_in_for_hand(source, rules_by_street=RULES, bring_in_policy=policy) == ledger
    mismatch = replace(policy, variant="razz" if variant != "razz" else "studhi")
    assert stud_first_in_for_hand(source, bring_in_policy=mismatch).bring_in_audit.matches is None


def test_ties_and_missing_evidence_are_not_guessed():
    policy = StudBringInPolicy("studhi", "23456789TJQKA", True, "CDHS", "synthetic room rules")
    doors = {"A": "7s", "B": "7c", "C": "Ah"}
    assert audit_stud_bring_in(doors, "B", policy).matches is True
    assert audit_stud_bring_in(doors, "A", policy).matches is False
    assert audit_stud_bring_in(doors, "B", replace(policy, suits=None)).reason == "suit_tiebreak_unknown"
    assert audit_stud_bring_in(doors | {"C": None}, "B", policy).matches is None
    assert audit_stud_bring_in(doors | {"C": "7c"}, "B", policy).reason == "duplicate_door"
    assert audit_stud_bring_in(doors, "B", replace(policy, provenance="")).matches is None
    assert audit_stud_bring_in(doors, "B", None).matches is None
