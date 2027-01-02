"""Expose the pre-action Stud completion bounds to the research ledger."""

from decimal import Decimal as D

import pytest

from fpdb_3_legacy.research_stud_first_in import stud_first_in_for_hand
from tests.test_research_stud_first_in_1501 import POST, RULES, hand


@pytest.mark.parametrize("variant", ["studhi", "studhilo", "razz"])
@pytest.mark.parametrize(("stack", "allowed", "short"), [("0.99", False, True), ("1", True, False)])
def test_completion_bounds_use_the_prefix(variant, stack, allowed, short):
    source = hand([POST, ("A", "folds")], variant=variant, stacks={"P": 10, "A": D(stack), "B": 10})
    row = stud_first_in_for_hand(source, rules_by_street=RULES).first_in[0]
    assert row.can_complete is allowed
    assert row.completion_target == row.completion_required == D("1")
    assert row.short_completion_all_in is short
    assert row.rule_provenance == "synthetic Stud policy"
    source.actions["THIRD"][1] = ("A", "calls", D(".25"))
    changed = stud_first_in_for_hand(source, rules_by_street=RULES).first_in[0]
    assert (changed.can_complete, changed.completion_target, changed.completion_required, changed.reason) == (
        row.can_complete,
        row.completion_target,
        row.completion_required,
        row.reason,
    )


def test_missing_policy_does_not_publish_bounds():
    source = hand([POST, ("A", "completes", D("1"), D("1"))])
    row = stud_first_in_for_hand(source).first_in[0]
    assert row.completed
    assert row.can_complete is row.completion_target is row.completion_required is None
    assert row.short_completion_all_in is row.rule_provenance is None
