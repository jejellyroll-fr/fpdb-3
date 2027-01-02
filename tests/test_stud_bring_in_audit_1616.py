"""Public-door bring-in audits require explicit room rules."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.research_stud_first_in import stud_first_in_for_hand
from fpdb_3_legacy.stud_cfi import StudBringInPolicy, audit_stud_bring_in, pokerstars_public_bring_in_policy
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


@pytest.mark.parametrize(
    ("variant", "expected"),
    [("studhi", "clubs"), ("studhilo", "clubs"), ("razz", "spades")],
)
def test_pokerstars_public_policy_and_ante_all_in(variant, expected):
    policy = pokerstars_public_bring_in_policy(variant)
    assert policy is not None and policy.provenance.startswith("https://www.pokerstars.com/poker/games/")
    doors = {"clubs": "7c", "spades": "7s", "other": "7h"}
    assert audit_stud_bring_in(doors, expected, policy).matches is True
    assert audit_stud_bring_in(doors, "other", policy, ante_all_in={expected}).matches is None
    order = (expected, "other", "spades" if expected == "clubs" else "clubs")
    next_player = "other"
    audit = audit_stud_bring_in(doors, next_player, policy, ante_all_in={expected}, clockwise=order)
    assert audit.expected == next_player and audit.matches and audit.reason == "ante_all_in_clockwise"
    assert audit_stud_bring_in(doors, expected, policy, ante_all_in={expected, "other"},
                               clockwise=order).matches is False
    assert audit_stud_bring_in(doors, expected, policy, ante_all_in=set(doors),
                               clockwise=order).matches is None
    assert pokerstars_public_bring_in_policy("unknown") is None


def test_ledger_forwards_known_ante_all_ins():
    source = hand([("A", "bringin", 0.25), ("B", "folds")])
    source.holecards["THIRD"] = {
        "P": (["2c"], []), "A": (["7d"], []), "B": (["Kh"], []), "C": (["9s"], []),
    }
    ledger = stud_first_in_for_hand(
        source, bring_in_policy=pokerstars_public_bring_in_policy("studhi"),
        ante_all_in={"P"}, clockwise=("P", "A", "B", "C"),
    )
    assert ledger.bring_in_audit.expected == "A"
    assert ledger.bring_in_audit.matches is True
