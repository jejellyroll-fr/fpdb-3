"""Hand-level controls for the Stud first-in research ledger."""

from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.research_stud_first_in import (
    stud_first_in_for_hand,
    summarize_stud_defence_splits,
    summarize_stud_door_splits,
    summarize_stud_first_in,
)


def hand(third, *, variant="studhi", stacks=None):
    stacks = stacks or {"P": 10, "A": 10, "B": 10, "C": 10}
    return SimpleNamespace(
        handid="synthetic-1",
        gametype={"category": variant, "limitType": "fl"},
        actionStreets=["BLINDSANTES", "THIRD", "FOURTH"],
        actions={"BLINDSANTES": [], "THIRD": third, "FOURTH": []},
        players=[[i, p, D(str(stack))] for i, (p, stack) in enumerate(stacks.items(), 1)],
        holecards={"THIRD": {p: ([card], []) for p, card in zip(stacks, ("8c", "Ah", "Kd", "7s"))}},
    )


RULE = FixedLimitRules(D("1"), 4, stud_bring_in=D(".25"), rule_provenance="synthetic Stud policy")
RULES = {0: RULE}
POST = ("P", "bringin", D(".25"))
COMPLETE = ("B", "completes", D("1"), D("1"))


def test_ledger_preserves_first_in_and_defence_identity_and_splits():
    source = hand([POST, ("A", "folds"), COMPLETE, ("C", "calls", D("1")), ("P", "calls", D(".75"))])
    ledger = stud_first_in_for_hand(source, rules_by_street=RULES)
    assert [(r.player, r.action_no, r.can_complete, r.completed) for r in ledger.first_in] == [
        ("A", 2, True, False), ("B", 3, True, True)
    ]
    assert ledger.first_in[1].doors.higher == ()
    assert ledger.first_in[1].doors.dead_doors == (("A", "A"),)
    assert ledger.first_in[1].immediate_success is False
    assert [(r.player, r.opener, r.action_no, r.to_call, r.intervening_callers) for r in ledger.defence] == [
        ("P", "B", 5, D(".75"), ("C",))
    ]
    rates = summarize_stud_first_in([source], rules_for_hand=lambda _: RULES)["studhi"]
    assert (rates["first_in_completion"].numerator, rates["first_in_completion"].denominator) == (1, 2)
    assert rates["door_steal_success"].value == 0
    assert rates["bring_in_defence"].value == 1
    assert summarize_stud_door_splits([ledger])
    split = summarize_stud_defence_splits([ledger])[("studhi", "8c", "Kd", True)]
    assert split["call"].value == 1 and split["fold"].value == 0


def test_unknown_policy_cannot_publish_legal_rates():
    source = hand([POST, COMPLETE, ("P", "folds")])
    ledger = stud_first_in_for_hand(source)
    assert ledger.first_in[0].completed
    assert ledger.first_in[0].can_complete is None
    assert [(r.player, r.opener, r.can_defend, r.can_reraise) for r in ledger.defence] == [("P", "B", None, None)]
    rates = summarize_stud_first_in([source])["studhi"]
    assert rates["first_in_completion"].unknown == 1
    assert rates["first_in_completion"].value is None
    assert rates["bring_in_defence"].unknown == 1
    unproven = FixedLimitRules(D("1"), 4, stud_bring_in=D(".25"))
    assert stud_first_in_for_hand(source, rules_by_street={0: unproven}).first_in[0].can_complete is None


@pytest.mark.parametrize("variant", ["studhi", "studhilo", "razz"])
def test_limp_closes_first_in_but_preserves_bring_in_response(variant):
    source = hand([POST, ("A", "calls", D(".25")), COMPLETE, ("P", "folds")], variant=variant)
    ledger = stud_first_in_for_hand(source, rules_by_street=RULES)
    assert [(r.player, r.completed) for r in ledger.first_in] == [("A", False)]
    assert [(r.player, r.opener, r.action) for r in ledger.defence] == [("P", "B", "folds")]


def test_no_profile_or_cards_cannot_change_public_action_counts():
    source = hand([POST, ("A", "folds"), COMPLETE, ("P", "folds"), ("C", "folds")])
    original = stud_first_in_for_hand(source, rules_by_street=RULES)
    source.holecards["FOURTH"] = {"P": (["As"], ["Ac", "Ad"])}
    assert stud_first_in_for_hand(source, rules_by_street=RULES) == original
    assert original.first_in[1].immediate_success is True
    source.holecards["THIRD"]["A"] = ([], ["Ah"])
    changed = stud_first_in_for_hand(source, rules_by_street=RULES)
    assert [(r.player, r.completed) for r in changed.first_in] == [(r.player, r.completed) for r in original.first_in]
    assert changed.first_in[0].doors.actor_door is None


def test_unexpected_wager_encoding_closes_first_in_window():
    source = hand([POST, ("A", "bets", D("1")), COMPLETE, ("P", "folds")])
    ledger = stud_first_in_for_hand(source, rules_by_street=RULES)
    assert ledger.first_in == ()
    assert ledger.defence == ()
