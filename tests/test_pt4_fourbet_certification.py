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


def test_candidate_layer_union_preserves_higher_bets_and_unknowns():
    from tools.pt4_fourbet_certification import RaiseLayer, candidate_layer_union

    no, yes = Flags(False, False), Flags(True, True)
    layers = {layer: no for layer in RaiseLayer}
    layers[RaiseLayer.FIVE] = yes
    layers[RaiseLayer.SIX] = yes
    assert candidate_layer_union(layers) == yes
    layers[RaiseLayer.FIVE] = no
    layers[RaiseLayer.SIX] = no
    assert candidate_layer_union(layers) == no
    del layers[RaiseLayer.SEVEN_PLUS]
    assert candidate_layer_union(layers) == Flags(None, None)
    with pytest.raises(ValueError):
        candidate_layer_union({"5BET": yes})


def test_separate_sources_preserve_orphans_and_do_not_infer_false():
    from tools.pt4_fourbet_certification import compare_sources

    yes, no = Flags(True, True), Flags(False, False)
    result = compare_sources({"A": yes}, {"B": yes}, {"B": no}, {"C": yes})
    assert result["definition_status"] == "UNVERIFIED"
    assert set(result["rows"]) == {"A", "B", "C"}
    assert result["rows"]["A"]["native_vs_fpdb_event"] == Relation.UNKNOWN
    assert result["rows"]["B"]["native_vs_fpdb_event"] == Relation.UNKNOWN
    assert result["rows"]["C"]["sources_present"] == ("independent",)


def test_native_flag_is_not_independent_evidence():
    from tools.pt4_fourbet_certification import compare_sources

    yes, no = Flags(True, True), Flags(False, False)
    result = compare_sources({"A": yes}, {"A": yes}, {"A": no}, {"A": no})
    assert result["rows"]["A"]["native_vs_fpdb_event"] == Relation.BOTH
    assert result["rows"]["A"]["native_vs_independent_event"] == Relation.LEFT_ONLY


def test_bidirectional_summary_exposes_compensation_and_missing_sources():
    from tools.pt4_fourbet_certification import summarize_bidirectional

    yes, no, unknown = Flags(True, True), Flags(False, False), Flags(None, None)
    native = {"both": yes, "native": yes, "fpdb": no, "neither": no, "unknown": unknown}
    direct = {"both": yes, "native": no, "fpdb": yes, "neither": no, "unknown": no}
    cold = {"both": yes, "native": no, "fpdb": no, "neither": no, "unknown": no, "orphan": yes}
    result = summarize_bidirectional(native, direct, cold)
    expected = {"BOTH": 1, "PT4_ONLY": 1, "FPDB_ONLY": 1, "NEITHER": 1, "UNKNOWN": 1, "UNMATCHED": 1}
    assert result["identity_count"] == 6
    assert result["native_vs_direct_cold_union"] == {"event": expected, "opportunity": expected}
    assert result["direct_cold_overlap"] == {"event": 1, "opportunity": 1}
    assert result["definition_status"] == "UNVERIFIED"


def test_bidirectional_summary_keeps_event_and_opportunity_separate():
    from tools.pt4_fourbet_certification import summarize_bidirectional

    native = {"a": Flags(True, True), "b": Flags(False, True)}
    direct = {"a": Flags(False, True), "b": Flags(False, False)}
    cold = {"a": Flags(False, False), "b": Flags(False, False)}
    result = summarize_bidirectional(native, direct, cold)
    counts = result["native_vs_direct_cold_union"]
    assert counts["event"]["PT4_ONLY"] == 1
    assert counts["opportunity"]["PT4_ONLY"] == 1
    assert counts["event"]["NEITHER"] == 1
    assert counts["opportunity"]["BOTH"] == 1
    assert summarize_bidirectional(dict(reversed(list(native.items()))), direct, cold) == result
    with pytest.raises(ValueError):
        summarize_bidirectional({"bad/key": Flags(True, True)}, {}, {})


def test_direct_cold_overlap_survives_missing_native():
    from tools.pt4_fourbet_certification import summarize_bidirectional

    positive = {"a": Flags(True, True)}
    result = summarize_bidirectional({}, positive, positive)
    assert result["direct_cold_overlap"] == {"event": 1, "opportunity": 1}
    assert result["native_vs_direct_cold_union"]["event"]["UNMATCHED"] == 1
