"""Row-level statistical invariants used by corpus QA."""

from tools.corpus.invariants import INVARIANTS, validate_rows


def test_registry_covers_subset_metrics_with_declared_denominators():
    pairs = {rule.name: (rule.done, rule.eligible) for rule in INVARIANTS}
    assert pairs["open_limp"] == ("street0OpenLimp", "street0OpenLimpChance")
    assert pairs["gp_limp"] == ("cnt_gp_limp", "cnt_gp_open_opp")
    assert set(pairs) == {"vpip", "pfr", "rfi", "steal", "open_limp", "gp_limp", "three_bet", "four_bet", "squeeze"}


def test_numerator_only_and_impossible_opportunity_fail_with_row_and_reason():
    findings = validate_rows([
        {"id": "fixture:1/1", "raisedFirstIn": 1, "raiseFirstInChance": 0},
        {"id": "fixture:1/2", "cnt_gp_limp": 2, "cnt_gp_open_opp": 1},
    ])

    assert [finding.as_dict() for finding in findings] == [
        {"id": "fixture:1/1", "invariant": "rfi", "reason": "done_exceeds_eligible"},
        {"id": "fixture:1/2", "invariant": "gp_limp", "reason": "done_exceeds_eligible"},
    ]


def test_zero_opportunities_is_valid_and_missing_values_are_not_zero():
    assert validate_rows([{"id": "control", "vpip": 0, "vpipChance": 0}]) == []
    assert validate_rows([{"id": "unknown", "vpip": 1}]) == []


def test_negative_and_non_integer_counters_are_reported():
    findings = validate_rows([
        {"id": "negative", "vpip": -1, "vpipChance": 1},
        {"id": "bad", "pfr": "many", "pfrChance": 1},
    ])
    assert [finding.reason for finding in findings] == ["negative_counter", "non_integer_counter"]

