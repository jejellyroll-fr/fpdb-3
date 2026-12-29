"""Row-level statistical invariants used by corpus QA."""

from tools.corpus.invariants import (
    ATTRIBUTION_INVARIANTS,
    HANDSPLAYER_INVARIANTS,
    INVARIANTS,
    Invariant,
    compare_attribution,
    validate_rows,
)


def test_registry_covers_subset_metrics_with_declared_denominators():
    pairs = {rule.name: (rule.done, rule.eligible) for rule in INVARIANTS}
    assert pairs["open_limp"] == ("street0OpenLimp", "street0OpenLimpChance")
    assert pairs["gp_limp"] == ("cnt_gp_limp", "street0OpenLimpChance")
    assert set(pairs) == {"vpip", "pfr", "rfi", "steal", "open_limp", "gp_limp", "three_bet", "four_bet", "squeeze"}


def test_handsplayers_keeps_open_limp_and_rfi_denominators_distinct():
    pairs = {name: (done, eligible) for name, done, eligible in HANDSPLAYER_INVARIANTS}
    assert pairs["rfi"] == ("raisedFirstIn", "raiseFirstInChance")
    assert pairs["open_limp"] == ("street0OpenLimp", "street0OpenLimpChance")
    assert pairs["gp_limp"] == ("cnt_gp_limp", "street0OpenLimpChance")


def test_open_limp_uses_persisted_positive_call_opportunity_counters():
    cache = {rule.name: (rule.done, rule.eligible) for rule in INVARIANTS}
    attribution = {
        name: (detail_done, detail_eligible, cache_done, cache_eligible)
        for name, detail_done, detail_eligible, cache_done, cache_eligible in ATTRIBUTION_INVARIANTS
    }

    assert cache["open_limp"] == ("street0OpenLimp", "street0OpenLimpChance")
    assert attribution["open_limp"] == (
        "street0OpenLimp",
        "street0OpenLimpChance",
        "street0OpenLimp",
        "street0OpenLimpChance",
    )


def test_call_only_open_limp_does_not_require_rfi_opportunity():
    open_limp = next(rule for rule in HANDSPLAYER_INVARIANTS if rule[0] == "open_limp")

    assert (
        validate_rows(
            [{"id": "call-only", "street0OpenLimp": 1, "street0OpenLimpChance": 1, "raiseFirstInChance": 0}],
            (Invariant(*open_limp),),
        )
        == []
    )


def test_numerator_only_and_impossible_opportunity_fail_with_row_and_reason():
    findings = validate_rows(
        [
            {"id": "fixture:1/1", "raisedFirstIn": 1, "raiseFirstInChance": 0},
            {"id": "fixture:1/2", "cnt_gp_limp": 2, "street0OpenLimpChance": 1},
        ]
    )

    assert [finding.as_dict() for finding in findings] == [
        {"id": "fixture:1/1", "invariant": "rfi", "reason": "done_exceeds_eligible"},
        {"id": "fixture:1/2", "invariant": "gp_limp", "reason": "done_exceeds_eligible"},
    ]


def test_done_exceeding_eligible_is_reported_for_every_registered_metric():
    rows = [{"id": f"fixture:{rule.name}", rule.done: 1, rule.eligible: 0} for rule in INVARIANTS]

    findings = validate_rows(rows)

    assert [finding.as_dict() for finding in findings] == [
        {"id": f"fixture:{rule.name}", "invariant": rule.name, "reason": "done_exceeds_eligible"} for rule in INVARIANTS
    ]


def test_zero_opportunities_is_valid_and_missing_values_are_not_zero():
    assert validate_rows([{"id": "control", "street0VPI": 0, "street0VPIChance": 0}]) == []
    assert [finding.as_dict() for finding in validate_rows([{"id": "unknown", "street0VPI": 1}])] == [
        {"id": "unknown", "invariant": "vpip", "reason": "missing_eligible"}
    ]
    assert validate_rows([{"id": "no-data", "street0VPI": 0}]) == []


def test_zero_opportunity_is_valid_for_every_registered_metric():
    rows = [{"id": f"zero:{rule.name}", rule.done: 0, rule.eligible: 0} for rule in INVARIANTS]

    assert validate_rows(rows) == []


def test_positive_event_requires_eligible_counter_for_every_metric():
    rows = [{"id": f"missing:{rule.name}", rule.done: 1} for rule in INVARIANTS]

    findings = validate_rows(rows)

    assert [finding.as_dict() for finding in findings] == [
        {"id": f"missing:{rule.name}", "invariant": rule.name, "reason": "missing_eligible"} for rule in INVARIANTS
    ]


def test_opportunity_is_validated_when_numerator_is_missing():
    findings = validate_rows(
        [
            {"id": "negative-opp", "street0VPI": None, "street0VPIChance": -1},
            {"id": "bad-opp", "street0VPI": None, "street0VPIChance": "many"},
        ]
    )
    assert [finding.as_dict() for finding in findings] == [
        {"id": "negative-opp", "invariant": "vpip", "reason": "negative_counter"},
        {"id": "bad-opp", "invariant": "vpip", "reason": "non_integer_counter"},
    ]


def test_negative_and_non_integer_counters_are_reported():
    findings = validate_rows(
        [
            {"id": "negative", "street0VPI": -1, "street0VPIChance": 1},
            {"id": "bad", "street0Aggr": "many", "street0AggrChance": 1},
        ]
    )
    assert [finding.reason for finding in findings] == ["negative_counter", "non_integer_counter"]


def test_fractional_and_string_counters_are_not_coerced():
    findings = validate_rows(
        [
            {"id": "fractional-done", "street0VPI": 1.5, "street0VPIChance": 1},
            {"id": "fractional-eligible", "street0VPI": 1, "street0VPIChance": 1.5},
            {"id": "fractional-negative", "street0VPI": -0.5, "street0VPIChance": 1},
            {"id": "numeric-string", "street0VPI": "2", "street0VPIChance": 2},
        ]
    )
    assert [finding.as_dict() for finding in findings] == [
        {"id": "fractional-done", "invariant": "vpip", "reason": "non_integer_counter"},
        {"id": "fractional-eligible", "invariant": "vpip", "reason": "non_integer_counter"},
        {"id": "fractional-negative", "invariant": "vpip", "reason": "non_integer_counter"},
        {"id": "numeric-string", "invariant": "vpip", "reason": "non_integer_counter"},
    ]


def test_missing_and_duplicate_attribution_are_distinguished_without_private_ids():
    detail = [
        {"id": "hand-private-a", "group": 41, "street0VPI": 1, "street0VPIChance": 2},
        {"id": "hand-private-c", "group": 52, "street0VPI": 1, "street0VPIChance": 1},
    ]
    cache = [
        {"id": "cache-private-a", "group": 41, "street0VPI": 1, "street0VPIChance": 1},
        {"id": "cache-private-b", "group": 41, "street0VPI": 1, "street0VPIChance": 1},
        {"id": "cache-private-c", "group": 52, "street0VPI": 0, "street0VPIChance": 1},
    ]

    findings = compare_attribution(detail, cache, (("vpip", "street0VPI", "street0VPIChance"),))

    assert [finding.as_dict() for finding in findings] == [
        {"id": "1", "invariant": "vpip", "reason": "duplicate_attribution"},
        {"id": "2", "invariant": "vpip", "reason": "missing_attribution"},
    ]
    assert all("private" not in str(finding.as_dict()) for finding in findings)


def test_malformed_attribution_counter_is_reported_without_raising():
    findings = compare_attribution(
        [{"id": "private-hand", "group": 41, "street0VPI": "many", "street0VPIChance": 0}],
        [],
        (("vpip", "street0VPI", "street0VPIChance"),),
    )
    assert [finding.as_dict() for finding in findings] == [
        {"id": "private-hand", "invariant": "vpip", "reason": "non_integer_counter"}
    ]


def test_opportunity_attribution_mismatch_is_reported():
    detail = [{"id": "private-hand", "group": 41, "done": 1, "eligible": 2}]
    cache = [{"id": "private-cache", "group": 41, "done": 1, "eligible": 20}]
    findings = compare_attribution(
        detail,
        cache,
        (("sample", "done", "eligible", "done", "eligible"),),
    )
    assert [finding.as_dict() for finding in findings] == [
        {"id": "1", "invariant": "sample_opportunity", "reason": "duplicate_attribution"}
    ]


def test_open_limp_eligibility_attribution_is_checked_across_stores():
    detail = [{"id": "private-hand", "group": 41, "street0OpenLimp": 1, "street0OpenLimpChance": 2}]
    cache = [{"id": "private-cache", "group": 41, "street0OpenLimp": 1, "street0OpenLimpChance": 3}]
    open_limp = next(mapping for mapping in ATTRIBUTION_INVARIANTS if mapping[0] == "open_limp")

    assert [finding.as_dict() for finding in compare_attribution(detail, cache, (open_limp,))] == [
        {"id": "1", "invariant": "open_limp_opportunity", "reason": "duplicate_attribution"}
    ]


def test_gp_limp_opportunity_attribution_uses_its_persisted_counter():
    detail = [{"id": "private-hand", "group": 41, "cnt_gp_limp": 32, "street0OpenLimpChance": 230}]
    cache = [{"id": "private-cache", "group": 41, "cnt_gp_limp": 32, "street0OpenLimpChance": 235}]
    gp_limp = next(mapping for mapping in ATTRIBUTION_INVARIANTS if mapping[0] == "gp_limp")
    findings = compare_attribution(detail, cache, (gp_limp,))
    assert [finding.as_dict() for finding in findings] == [
        {"id": "1", "invariant": "gp_limp_opportunity", "reason": "duplicate_attribution"}
    ]


def test_legitimate_multi_action_metric_is_not_in_subset_registry():
    names = {rule.name for rule in INVARIANTS}
    assert "street0CalledRaiseDone" not in names
    assert "street0CalledRaiseChance" not in names
