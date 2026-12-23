"""Synthetic, PT4-independent tests for anonymous differential comparisons."""

from decimal import Decimal

import pytest

from tools.pt4_differential_audit import (
    DEFAULT_METRICS,
    MetricSpec,
    compare_aggregate_counters,
    compare_player_hand_rows,
    main,
)


def test_rows_join_by_opaque_hand_and_player_keys_not_display_names() -> None:
    pt4 = [{"hand_anon": "h1", "player_anon": "p1", "pt4_vpip": 1}]
    fpdb = [{"hand_anon": "h1", "player_anon": "p1", "fpdb_vpip": 1}]
    spec = {"vpip": MetricSpec("pt4_vpip", "fpdb_vpip", semantic_compatibility="EXACT_EQUIVALENCE")}

    rows, findings = compare_player_hand_rows(pt4, fpdb, spec)

    assert findings == []
    assert len(rows) == 1
    assert rows[0].event_status == "VERIFIED_MATCH"
    assert rows[0].opportunity_status == "NOT_CONFIGURED"
    assert rows[0].verdict == "MISSING_NATIVE_COMPONENT_PROJECTION"
    assert rows[0].discrepancy_class == "MISSING_NATIVE_COMPONENT_PROJECTION"
    assert rows[0].statistical_discrepancy is None


def test_missing_and_duplicate_identity_joins_are_visible() -> None:
    pt4 = [
        {"hand_anon": "h1", "player_anon": "p1", "event": 1},
        {"hand_anon": "h1", "player_anon": "p1", "event": 0},
        {"hand_anon": "h2", "player_anon": "p2", "event": 1},
    ]
    fpdb = [
        {"hand_anon": "h1", "player_anon": "p1", "event": 1},
        {"hand_anon": "h3", "player_anon": "p3", "event": 1},
    ]
    spec = {"event": MetricSpec("event", "event", semantic_compatibility="EXACT_EQUIVALENCE")}

    rows, findings = compare_player_hand_rows(pt4, fpdb, spec)

    assert [(f.hand_anon, f.player_anon, f.verdict, f.source_side) for f in findings] == [
        ("h1", "p1", "CORPUS_MISMATCH", "pt4"),
        ("h2", "p2", "CORPUS_MISMATCH", "fpdb"),
        ("h3", "p3", "CORPUS_MISMATCH", "pt4"),
    ]
    assert rows == []


def test_null_identity_values_are_rejected_before_stringification() -> None:
    pt4 = [
        {"hand_anon": None, "player_anon": "p1", "event": 1},
        {"hand_anon": "h2", "player_anon": None, "event": 1},
        {"player_anon": "p3", "event": 1},  # DictReader shape for a truncated row.
    ]
    fpdb = [{"hand_anon": None, "player_anon": "p1", "event": 1}]
    spec = {"event": MetricSpec("event", "event", semantic_compatibility="EXACT_EQUIVALENCE")}

    rows, findings = compare_player_hand_rows(pt4, fpdb, spec)

    assert rows == []
    assert [(item.hand_anon, item.player_anon, item.verdict, item.source_side) for item in findings] == [
        ("", "p1", "MISSING_SOURCE_DATA", "pt4"),
        ("h2", "", "MISSING_SOURCE_DATA", "pt4"),
        ("", "p3", "MISSING_SOURCE_DATA", "pt4"),
        ("", "p1", "MISSING_SOURCE_DATA", "fpdb"),
    ]


def test_null_is_missing_source_data_and_never_coerced_to_zero() -> None:
    pt4 = [{"hand_anon": "h1", "player_anon": "p1", "event": None, "opp": None}]
    fpdb = [{"hand_anon": "h1", "player_anon": "p1", "event": 0, "opp": 0}]
    spec = {"m": MetricSpec("event", "event", "opp", "opp", "EXACT_EQUIVALENCE")}

    rows, _ = compare_player_hand_rows(pt4, fpdb, spec)

    assert rows[0].pt4_event is None
    assert rows[0].event_status == "MISSING_SOURCE_DATA"
    assert rows[0].opportunity_status == "MISSING_SOURCE_DATA"
    assert rows[0].verdict == "MISSING_SOURCE_DATA"


def test_one_sided_opportunity_remains_visible_and_cannot_pass() -> None:
    cases = (
        (
            MetricSpec("event", "event", pt4_opportunity="pt4_opp", semantic_compatibility="EXACT_EQUIVALENCE"),
            {"hand_anon": "h1", "player_anon": "p1", "event": 1, "pt4_opp": 5},
            {"hand_anon": "h1", "player_anon": "p1", "event": 1},
            5,
            None,
        ),
        (
            MetricSpec("event", "event", fpdb_opportunity="fpdb_opp", semantic_compatibility="EXACT_EQUIVALENCE"),
            {"hand_anon": "h1", "player_anon": "p1", "event": 1},
            {"hand_anon": "h1", "player_anon": "p1", "event": 1, "fpdb_opp": 7},
            None,
            7,
        ),
    )

    for spec, pt4_row, fpdb_row, expected_pt4_opp, expected_fpdb_opp in cases:
        rows, findings = compare_player_hand_rows([pt4_row], [fpdb_row], {"event": spec})

        assert findings == []
        assert len(rows) == 1
        assert rows[0].pt4_opportunity == expected_pt4_opp
        assert rows[0].fpdb_opportunity == expected_fpdb_opp
        assert rows[0].opportunity_status == "UNRESOLVED"
        assert rows[0].verdict == "MISSING_NATIVE_COMPONENT_PROJECTION"
        assert rows[0].discrepancy_class == "MISSING_NATIVE_COMPONENT_PROJECTION"
        assert rows[0].statistical_discrepancy is None


def test_present_unequal_3bet_opportunities_are_statistical_discrepancies() -> None:
    spec = MetricSpec("event", "event", "pt4_opp", "fpdb_opp", "EQUIVALENT_WITH_FILTERS")
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h", "player_anon": "p", "event": 0, "pt4_opp": 0}],
        [{"hand_anon": "h", "player_anon": "p", "event": 0, "fpdb_opp": 1}],
        {"3bet": spec},
    )
    assert rows[0].opportunity_status == "UNRESOLVED"
    assert rows[0].verdict == "COUNTER_MISMATCH"
    assert rows[0].discrepancy_class == "OPPORTUNITY_COUNTER_MISMATCH"
    assert rows[0].statistical_discrepancy is True


def test_missing_configured_row_value_is_not_a_definition_gap() -> None:
    spec = MetricSpec("event", "event", "pt4_opp", "fpdb_opp", "EXACT_EQUIVALENCE")
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h", "player_anon": "p", "event": 0, "pt4_opp": None}],
        [{"hand_anon": "h", "player_anon": "p", "event": 0, "fpdb_opp": 1}],
        {"m": spec},
    )
    assert rows[0].opportunity_status == "MISSING_SOURCE_DATA"
    assert rows[0].discrepancy_class == "MISSING_SOURCE_DATA"
    assert rows[0].statistical_discrepancy is None


def test_event_mismatch_takes_precedence_over_missing_opportunity_projection() -> None:
    spec = MetricSpec("event", "event", fpdb_opportunity="fpdb_opp", semantic_compatibility="EXACT_EQUIVALENCE")
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h", "player_anon": "p", "event": 0}],
        [{"hand_anon": "h", "player_anon": "p", "event": 1, "fpdb_opp": 2}],
        {"m": spec},
    )
    assert rows[0].verdict == "COUNTER_MISMATCH"
    assert rows[0].discrepancy_class == "EVENT_COUNTER_MISMATCH"
    assert rows[0].statistical_discrepancy is True


def test_integer_opportunities_are_compared_before_percentages() -> None:
    result = compare_aggregate_counters("3bet", 1, 10, 2, 20, "EXACT_EQUIVALENCE")

    assert result["pt4_numerator"] == 1
    assert result["pt4_denominator"] == 10
    assert result["fpdb_numerator"] == 2
    assert result["fpdb_denominator"] == 20
    assert result["pt4_percentage"] == result["fpdb_percentage"] == 0.1
    assert result["event_status"] == "UNRESOLVED"
    assert result["opportunity_status"] == "UNRESOLVED"
    assert result["verdict"] == "COUNTER_MISMATCH"
    assert result["discrepancy_class"] == "EVENT_COUNTER_MISMATCH"
    assert result["statistical_discrepancy"] is True
    assert result["discrepancy_class"] == "EVENT_COUNTER_MISMATCH"
    assert result["statistical_discrepancy"] is True


def test_fractional_counters_are_rejected_and_integral_floats_are_preserved() -> None:
    with pytest.raises(ValueError, match="counter values must be integral"):
        compare_aggregate_counters("m", 1.9, 10.9, 1.1, 10.1, "EXACT_EQUIVALENCE")

    integral = compare_aggregate_counters("m", 1.0, 10.0, 1, 10, "EXACT_EQUIVALENCE")
    assert integral["pt4_numerator"] == 1
    assert integral["pt4_denominator"] == 10
    assert integral["verdict"] == "VERIFIED_MATCH"


def test_decimal_counters_reject_fractions_and_preserve_integral_values() -> None:
    with pytest.raises(ValueError, match="counter values must be integral"):
        compare_aggregate_counters("m", Decimal("1.9"), 10, 1, 10, "EXACT_EQUIVALENCE")

    integral = compare_aggregate_counters("m", Decimal("1.0"), Decimal("10.0"), 1, 10, "EXACT_EQUIVALENCE")
    assert integral["pt4_numerator"] == 1
    assert integral["pt4_denominator"] == 10
    assert integral["verdict"] == "VERIFIED_MATCH"


def test_whitespace_only_counters_are_missing_source_data() -> None:
    result = compare_aggregate_counters("m", "  ", "\t", 0, 0, "EXACT_EQUIVALENCE")

    assert result["pt4_numerator"] is None
    assert result["pt4_denominator"] is None
    assert result["pt4_percentage"] is None
    assert result["event_status"] == "MISSING_SOURCE_DATA"
    assert result["verdict"] == "MISSING_SOURCE_DATA"


def test_impossible_event_opportunity_counters_are_invalid_source_data() -> None:
    aggregate = compare_aggregate_counters("m", 1, 0, 1, 0, "EXACT_EQUIVALENCE")
    assert aggregate["opportunity_status"] == "INVALID_SOURCE_DATA"
    assert aggregate["pt4_percentage"] is None
    assert aggregate["fpdb_percentage"] is None
    assert aggregate["verdict"] == "INVALID_SOURCE_DATA"

    spec = MetricSpec("event", "event", "opp", "opp", "EXACT_EQUIVALENCE")
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h1", "player_anon": "p1", "event": 2, "opp": 1}],
        [{"hand_anon": "h1", "player_anon": "p1", "event": 2, "opp": 1}],
        {"m": spec},
    )
    assert rows[0].opportunity_status == "INVALID_SOURCE_DATA"
    assert rows[0].verdict == "INVALID_SOURCE_DATA"


def test_negative_opportunity_remains_invalid_when_event_is_missing() -> None:
    aggregate = compare_aggregate_counters("m", None, -1, None, -1, "EXACT_EQUIVALENCE")
    assert aggregate["opportunity_status"] == "INVALID_SOURCE_DATA"
    assert aggregate["verdict"] == "INVALID_SOURCE_DATA"

    spec = MetricSpec("event", "event", "opportunity", "opportunity", "EXACT_EQUIVALENCE")
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h1", "player_anon": "p1", "opportunity": -1}],
        [{"hand_anon": "h1", "player_anon": "p1", "opportunity": -1}],
        {"m": spec},
    )
    assert rows[0].event_status == "MISSING_SOURCE_DATA"
    assert rows[0].opportunity_status == "INVALID_SOURCE_DATA"
    assert rows[0].verdict == "INVALID_SOURCE_DATA"


def test_negative_event_counters_are_invalid_without_opportunity_fields() -> None:
    aggregate = compare_aggregate_counters("m", -1, None, -1, None, "EXACT_EQUIVALENCE")
    assert aggregate["event_status"] == "INVALID_SOURCE_DATA"
    assert aggregate["verdict"] == "INVALID_SOURCE_DATA"

    spec = MetricSpec("event", "event", semantic_compatibility="EXACT_EQUIVALENCE")
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h1", "player_anon": "p1", "event": -1}],
        [{"hand_anon": "h1", "player_anon": "p1", "event": -1}],
        {"m": spec},
    )
    assert rows[0].event_status == "INVALID_SOURCE_DATA"
    assert rows[0].verdict == "INVALID_SOURCE_DATA"


def test_pfr_event_uses_pt4_raise_count_as_positive_event_flag() -> None:
    pt4 = [{"hand_anon": "h1", "player_anon": "p1", "cnt_p_raise": "2"}]
    fpdb = [{"hand_anon": "h1", "player_anon": "p1", "street0Aggr": "1"}]

    rows, _ = compare_player_hand_rows(pt4, fpdb, {"pfr": DEFAULT_METRICS["pfr"]})

    assert rows[0].pt4_event == rows[0].fpdb_event == 1
    assert rows[0].event_status == "VERIFIED_MATCH"


def test_pfr_negative_count_is_invalid_before_positive_normalization() -> None:
    pt4 = [{"hand_anon": "h1", "player_anon": "p1", "cnt_p_raise": "-1"}]
    fpdb = [{"hand_anon": "h1", "player_anon": "p1", "street0Aggr": "0"}]

    rows, _ = compare_player_hand_rows(pt4, fpdb, {"pfr": DEFAULT_METRICS["pfr"]})

    assert rows[0].pt4_event == -1
    assert rows[0].event_status == "INVALID_SOURCE_DATA"
    assert rows[0].verdict == "INVALID_SOURCE_DATA"


def test_default_metrics_use_available_fpdb_opportunity_evidence() -> None:
    assert DEFAULT_METRICS["vpip"].fpdb_opportunity == "street0VPIChance"
    assert DEFAULT_METRICS["pfr"].fpdb_opportunity == "street0AggrChance"
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h1", "player_anon": "p1", "flg_vpip": 1}],
        [{"hand_anon": "h1", "player_anon": "p1", "street0VPI": 1, "street0VPIChance": 4}],
        {"vpip": DEFAULT_METRICS["vpip"]},
    )
    assert rows[0].opportunity_status == "UNRESOLVED"
    assert rows[0].verdict == "MISSING_NATIVE_COMPONENT_PROJECTION"
    assert rows[0].discrepancy_class == "MISSING_NATIVE_COMPONENT_PROJECTION"


@pytest.mark.parametrize("opportunity", [-1, 0])
def test_default_metrics_report_invalid_available_opportunity_evidence(opportunity: int) -> None:
    rows, _ = compare_player_hand_rows(
        [{"hand_anon": "h1", "player_anon": "p1", "flg_vpip": 1}],
        [{"hand_anon": "h1", "player_anon": "p1", "street0VPI": 1, "street0VPIChance": opportunity}],
        {"vpip": DEFAULT_METRICS["vpip"]},
    )

    assert rows[0].opportunity_status == "INVALID_SOURCE_DATA"
    assert rows[0].verdict == "INVALID_SOURCE_DATA"


def test_default_semantics_do_not_overstate_rate_compatibility() -> None:
    assert DEFAULT_METRICS["vpip"].semantic_compatibility == "UNVERIFIED"
    assert DEFAULT_METRICS["pfr"].semantic_compatibility == "DIFFERENT_DEFINITION"


def test_semantic_compatibility_limits_a_matching_event_claim() -> None:
    partial = compare_aggregate_counters("pfr", 2, None, 2, 12, "PARTIALLY_COMPARABLE")
    different = compare_aggregate_counters("pfr", 2, 12, 2, 12, "DIFFERENT_DEFINITION")
    exact = compare_aggregate_counters("3bet", 2, 12, 2, 12, "EXACT_EQUIVALENCE")
    unverified = compare_aggregate_counters("rfi", 2, 12, 2, 12, "UNVERIFIED")
    unavailable = compare_aggregate_counters("f3b", None, None, 0, 0, "UNAVAILABLE")

    assert partial["verdict"] == "MISSING_SOURCE_DATA"
    assert partial["pt4_percentage"] is None
    assert different["verdict"] == "LEGITIMATE_DEFINITION_DIFFERENCE"
    assert exact["verdict"] == "VERIFIED_MATCH"
    assert unverified["verdict"] == "UNVERIFIED"
    assert unavailable["verdict"] == "UNAVAILABLE"


def test_unverified_semantics_do_not_hide_observed_counter_mismatches() -> None:
    result = compare_aggregate_counters("vpip", 1, 10, 0, 10, "UNVERIFIED")

    assert result["event_status"] == "UNRESOLVED"
    assert result["verdict"] == "COUNTER_MISMATCH"
    assert result["discrepancy_class"] == "EVENT_COUNTER_MISMATCH"
    assert result["statistical_discrepancy"] is True


def test_duplicate_aggregate_totals_with_different_player_events_do_not_pass() -> None:
    pt4 = [
        {"hand_anon": "h1", "player_anon": "p1", "event": 1},
        {"hand_anon": "h1", "player_anon": "p2", "event": 0},
    ]
    fpdb = [
        {"hand_anon": "h1", "player_anon": "p1", "event": 0},
        {"hand_anon": "h1", "player_anon": "p2", "event": 1},
    ]
    spec = {"event": MetricSpec("event", "event", semantic_compatibility="EXACT_EQUIVALENCE")}

    rows, _ = compare_player_hand_rows(pt4, fpdb, spec)

    assert sum(row["event"] for row in pt4) == sum(row["event"] for row in fpdb)
    assert [row.verdict for row in rows] == ["COUNTER_MISMATCH", "COUNTER_MISMATCH"]
    assert [row.discrepancy_class for row in rows] == ["EVENT_COUNTER_MISMATCH", "EVENT_COUNTER_MISMATCH"]


def test_cli_writes_anonymous_csv_and_markdown_outputs(tmp_path) -> None:
    pt4_path = tmp_path / "pt4.csv"
    fpdb_path = tmp_path / "fpdb.csv"
    out_csv = tmp_path / "out.csv"
    out_md = tmp_path / "summary.md"
    pt4_path.write_text("hand_anon,player_anon,flg_vpip\nh,p,1\n", encoding="utf-8")
    fpdb_path.write_text("hand_anon,player_anon,street0VPI\nh,p,1\n", encoding="utf-8")

    assert (
        main(
            [
                "--pt4-csv",
                str(pt4_path),
                "--fpdb-csv",
                str(fpdb_path),
                "--output",
                str(out_csv),
                "--format",
                "csv",
                "--metrics",
                "vpip",
            ]
        )
        == 0
    )
    csv_text = out_csv.read_text(encoding="utf-8")
    assert "hand_anon,player_anon,metric" in csv_text
    assert "discrepancy_class,statistical_discrepancy" in csv_text
    assert "MISSING_NATIVE_COMPONENT_PROJECTION,MISSING_NATIVE_COMPONENT_PROJECTION," in csv_text
    assert out_csv.with_suffix(".csv.joins.csv").exists()

    assert (
        main(
            [
                "--pt4-csv",
                str(pt4_path),
                "--fpdb-csv",
                str(fpdb_path),
                "--output",
                str(out_md),
                "--format",
                "markdown",
                "--metrics",
                "vpip",
            ]
        )
        == 0
    )
    summary = out_md.read_text(encoding="utf-8")
    assert "VPIP" not in summary
    assert "vpip" in summary
    assert "p," not in summary
    assert "Discrepancy classes" in summary
    assert "Statistical discrepancy" in summary
    assert "MISSING_NATIVE_COMPONENT_PROJECTION: 1" in summary


def test_cli_rejects_output_aliasing_an_input_snapshot(tmp_path) -> None:
    pt4_path = tmp_path / "pt4.csv"
    fpdb_path = tmp_path / "fpdb.csv"
    pt4_path.write_text("hand_anon,player_anon,flg_vpip\nh,p,1\n", encoding="utf-8")
    fpdb_path.write_text("hand_anon,player_anon,street0VPI\nh,p,1\n", encoding="utf-8")
    before = pt4_path.read_bytes()

    with pytest.raises(SystemExit) as error:
        main(
            [
                "--pt4-csv",
                str(pt4_path),
                "--fpdb-csv",
                str(fpdb_path),
                "--output",
                str(pt4_path),
                "--metrics",
                "vpip",
            ]
        )

    assert error.value.code == 2
    assert pt4_path.read_bytes() == before


def test_cli_rejects_csv_joins_sidecar_aliasing_an_input_snapshot(tmp_path) -> None:
    pt4_path = tmp_path / "out.csv.joins.csv"
    fpdb_path = tmp_path / "fpdb.csv"
    output = tmp_path / "out.csv"
    pt4_path.write_text("hand_anon,player_anon,flg_vpip\nh,p,1\n", encoding="utf-8")
    fpdb_path.write_text("hand_anon,player_anon,street0VPI\nh,p,1\n", encoding="utf-8")
    before = pt4_path.read_bytes()

    with pytest.raises(SystemExit) as error:
        main(
            [
                "--pt4-csv",
                str(pt4_path),
                "--fpdb-csv",
                str(fpdb_path),
                "--output",
                str(output),
                "--format",
                "csv",
                "--metrics",
                "vpip",
            ]
        )

    assert error.value.code == 2
    assert pt4_path.read_bytes() == before


def test_cli_rejects_unknown_metric_names_even_when_another_name_is_valid(tmp_path) -> None:
    with pytest.raises(SystemExit) as error:
        main(
            [
                "--pt4-csv",
                str(tmp_path / "pt4.csv"),
                "--fpdb-csv",
                str(tmp_path / "fpdb.csv"),
                "--output",
                str(tmp_path / "out.csv"),
                "--metrics",
                "vpip,three_bett",
            ]
        )
    assert error.value.code == 2


def test_cli_writes_missing_source_result_for_whitespace_counter_cell(tmp_path) -> None:
    pt4_path = tmp_path / "pt4.csv"
    fpdb_path = tmp_path / "fpdb.csv"
    output = tmp_path / "out.json"
    pt4_path.write_text("hand_anon,player_anon,flg_vpip\nh,p,   \n", encoding="utf-8")
    fpdb_path.write_text("hand_anon,player_anon,street0VPI\nh,p,0\n", encoding="utf-8")

    assert (
        main(
            [
                "--pt4-csv",
                str(pt4_path),
                "--fpdb-csv",
                str(fpdb_path),
                "--output",
                str(output),
                "--metrics",
                "vpip",
            ]
        )
        == 0
    )
    assert '"event_status": "MISSING_SOURCE_DATA"' in output.read_text(encoding="utf-8")
