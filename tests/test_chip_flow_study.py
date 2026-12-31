"""Study comparisons retain exact cohorts and distinguish zero from absence."""

import pytest

from fpdb_3_legacy.chip_flow_study import StudyCohort, compare_periods, study_filter
from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows


def test_comparison_keeps_two_lists_and_overlap():
    unit = FlowUnit("cash", "EUR")
    hands = [HandLedger(i, unit, (SeatLedger(1, 1, 100, award), SeatLedger(2, 2, 100, 200 - award)), 200, 0)
             for i, award in ((1, 200), (2, 100), (3, 0))]
    a = StudyCohort((1, 2), unit, 1, {"game": "holdem"}, 10)
    b = StudyCohort((2, 3), unit, 1, {"game": "holdem"}, 10)
    result = compare_periods(a, aggregate_flows(hands[:2]), b, aggregate_flows(hands[1:]))
    assert (result.a.amount, result.b.amount, result.delta) == (100, -100, -200)
    assert result.a.hand_ids == (1, 2) and result.b.hand_ids == (2, 3)
    assert result.overlap == (2,)
    assert result.b.zero_hands == (2,)
    with pytest.raises(ValueError):
        compare_periods(a, aggregate_flows(hands[:2]), StudyCohort((3,), FlowUnit("cash", "USD"), 1, {}, 10),
                        aggregate_flows(hands[2:]))


def test_study_filters_refuse_unknown_context():
    with pytest.raises(ValueError):
        study_filter({"game": "holdem", "max_seats": 6})
    assert study_filter({"game": "holdem", "date_from": "2026-01-01"}).variant == "holdem"
