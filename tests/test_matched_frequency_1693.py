"""Matched strategies are compared only on identical decision populations."""

from dataclasses import replace
from decimal import Decimal as D

import pytest

from fpdb_3_legacy.research_matched_frequency import (
    ActionDescriptor,
    DecisionContext,
    DecisionRules,
    FieldDecision,
    ObservedDecision,
    ReferenceDecision,
    compare_matched_frequency,
    field_frequency,
    observed_from_export,
)

FOLD = ActionDescriptor("Fold")
RAISE = ActionDescriptor("Raise", D("3"))


def context(index):
    return DecisionContext(
        row_ref=f"row-{index}", manifest_digest="manifest", hand_id=1,
        action_index=index, actor="BU", prefix_digest=f"prefix-{index}", variant="PLO4",
        effective_stack=D("100"), rake_profile="cash-test", position="BU", legal_actions=(FOLD, RAISE),
    )


def reference(index, probability):
    p = D(probability)
    return ReferenceDecision(context(index), "generation", "exact", ((FOLD, 1 - p), (RAISE, p)))


def compare(observed, references):
    return compare_matched_frequency(observed, references, manifest_digest="manifest", generation="generation", target="Raise")


def test_three_decisions_two_exact_and_one_unmatched():
    observed = [ObservedDecision(context(i), action) for i, action in enumerate((RAISE, RAISE, FOLD))]
    result = compare(observed, [reference(1, "0.8"), reference(0, "0.2")])
    assert result.observed_rate == D(2) / 3
    assert result.matched_count == 2 and result.matched_rate == 1
    assert result.expected_count == 1 and result.expected_rate == D("0.5")
    assert result.delta == D("0.5")
    assert result.coverage == D(2) / 3 and result.exclusions == {"missing_reference": 1}
    assert result.has_sample(2) and not result.has_sample(3)
    assert result.rows[2].reason == "missing_reference"
    empty = compare(observed, [])
    assert empty.observed_rate == D(2) / 3
    assert empty.matched_rate is empty.expected_rate is empty.delta is None
    assert empty.coverage == 0 and not empty.has_sample(0)
    assert compare([], []).coverage is None


@pytest.mark.parametrize("field,value", [
    ("actor", "BB"), ("action_index", 7), ("prefix_digest", "other"),
    ("variant", "PLO5"), ("effective_stack", D("50")), ("rake_profile", "other"),
    ("position", "BB"), ("legal_actions", (FOLD, ActionDescriptor("Raise", D("4")))),
    ("manifest_digest", "other"),
])
def test_context_mismatch_never_contributes_to_delta(field, value):
    reply = reference(0, "0.2")
    reply = replace(reply, context=replace(reply.context, **{field: value}))
    result = compare([ObservedDecision(context(0), RAISE)], [reply])
    assert result.delta is None and result.rows[0].reason == "incompatible_context"


def test_stale_partial_approximate_and_duplicate_responses():
    observed = [ObservedDecision(context(i), RAISE) for i in range(3)]
    stale = replace(reference(0, "0.2"), generation="old")
    partial = replace(reference(1, "0.2"), probabilities=((RAISE, D("0.2")),))
    approximate = replace(reference(2, "0.2"), compatibility="approximate")
    result = compare(observed, [stale, partial, approximate])
    assert [r.reason for r in result.rows] == ["stale_generation", "incomplete_strategy", "approximate"]
    assert result.delta is None
    with pytest.raises(ValueError, match="duplicate"):
        compare(observed, [stale, stale])
    with pytest.raises(ValueError, match="duplicate"):
        compare([observed[0], observed[0]], [])
    with pytest.raises(ValueError, match="foreign"):
        compare(observed, [reference(9, "0.2")])


@pytest.mark.parametrize("probabilities", [
    ((FOLD, D("0.4")), (RAISE, D("0.5"))),
    ((FOLD, D("NaN")), (RAISE, D("0.5"))),
    ((FOLD, D("-1")), (RAISE, D("2"))),
    ((FOLD, D("0.5")), (FOLD, D("0.5"))),
])
def test_invalid_vectors_are_unmatched(probabilities):
    reply = replace(reference(0, "0.2"), probabilities=probabilities)
    result = compare([ObservedDecision(context(0), RAISE)], [reply])
    assert result.rows[0].reason == "incomplete_strategy" and result.delta is None


def test_field_excludes_hero_and_uses_same_public_scope_without_cards():
    rows = [FieldDecision(1, 0, "scope", True, RAISE), FieldDecision(1, 1, "scope", False, RAISE),
            FieldDecision(2, 0, "scope", False, FOLD), FieldDecision(3, 0, "other", False, RAISE)]
    result = field_frequency(rows, public_scope="scope", target="Raise")
    assert (result.count, result.opportunities, result.excluded_hero, result.excluded_scope) == (1, 2, 1, 1)
    assert result.rate == D("0.5")
    assert field_frequency([], public_scope="scope", target="Raise").rate is None
    with pytest.raises(ValueError, match="duplicate"):
        field_frequency(rows + rows[:1], public_scope="scope", target="Raise")


def test_pinned_export_is_verified_and_only_pre_action_facts_reach_rules():
    from copy import deepcopy

    from fpdb_3_legacy.research_export_manifest import content_hash
    from tests.test_research_preflop_opportunities import built_export

    export = built_export()
    seen = []

    def rules(facts):
        seen.append(facts)
        assert all("hero_cards" not in action for action in facts["prefix"])
        return DecisionRules((FOLD, ActionDescriptor("Call"), RAISE, ActionDescriptor("Raise", D("4"))), "test")

    observed = observed_from_export(export.document, export.manifest, rules_for=rules)
    assert [row.action.kind for row in observed] == ["Raise", "Raise", "Call"]
    assert len({row.context.row_ref for row in observed}) == 3
    assert len(seen) == 3
    changed = deepcopy(export.document)
    changed["decisions"][0]["review"]["hero_cards"] = "changed future information"
    with pytest.raises(ValueError, match="manifest"):
        observed_from_export(changed, export.manifest, rules_for=rules)
    manifest = dict(export.manifest, content_hash=content_hash(changed))
    rebuilt = observed_from_export(changed, manifest, rules_for=rules)
    assert rebuilt[0].context.prefix_digest == observed[0].context.prefix_digest

    changed["decisions"][0]["review"]["fpdb_hand_id"] = 999
    manifest["content_hash"] = content_hash(changed)
    with pytest.raises(ValueError, match="inconsistent"):
        observed_from_export(changed, manifest, rules_for=rules)


def test_zero_effective_stack_allows_call_or_fold_against_all_in():
    call = ActionDescriptor("Call")
    ctx = replace(context(0), effective_stack=D(0), legal_actions=(FOLD, call))
    observed = [ObservedDecision(ctx, call)]
    missing = compare(observed, [])
    assert missing.exclusions == {"missing_reference": 1}
    reply = ReferenceDecision(ctx, "generation", "exact", ((FOLD, D("0.25")), (call, D("0.75"))))
    assert compare(observed, [reply]).matched_count == 1
    for invalid_stack in (D("-1"), D("NaN")):
        with pytest.raises(ValueError, match="invalid observed"):
            compare([ObservedDecision(replace(ctx, effective_stack=invalid_stack), call)], [])
