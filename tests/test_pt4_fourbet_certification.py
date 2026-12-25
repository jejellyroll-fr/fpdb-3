import pytest

from tools.pt4_fourbet_certification import DecisionObservation, Flags, Relation, compare, relation


def row(decision, native, direct, cold, independent):
    return DecisionObservation("opaque", decision, native, direct, cold, independent)


def test_grains_preserve_multiple_decisions_without_double_counting():
    yes, no = Flags(True, True), Flags(False, False)
    rows = [row("1", yes, yes, no, yes), row("2", yes, no, yes, yes)]
    hand = compare(rows)
    assert hand["definition_status"] == "UNVERIFIED"
    assert len(hand["rows"]) == 1
    assert hand["rows"]["opaque"]["native_vs_fpdb_event"] == Relation.BOTH
    assert len(compare(rows, grain="decision")["rows"]) == 2


def test_unknown_is_not_false_and_false_negatives_are_visible():
    yes, no, unknown = Flags(True, True), Flags(False, False), Flags(None, None)
    result = compare([row("1", no, unknown, no, yes)])["rows"]["opaque"]
    assert result["native_vs_fpdb_opportunity"] == Relation.UNKNOWN
    assert result["native_vs_independent_opportunity"] == Relation.RIGHT_ONLY
    assert relation(None, False) == Relation.UNKNOWN


def test_duplicates_and_non_boolean_flags_rejected():
    no = Flags(False, False)
    observation = row("1", no, no, no, no)
    with pytest.raises(ValueError):
        compare([observation, observation])
    with pytest.raises(ValueError):
        Flags(1, False)
    with pytest.raises(ValueError):
        compare([], grain="other")


def test_overlapping_direct_and_cold_are_union_not_sum():
    yes, no = Flags(True, True), Flags(False, False)
    result = compare([row("1", yes, yes, yes, no)])["rows"]["opaque"]
    assert result["fpdb_direct_cold_union"] == yes
    assert result["native_vs_independent_event"] == Relation.LEFT_ONLY
