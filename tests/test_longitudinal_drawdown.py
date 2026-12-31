"""Drawdown is ordered by hand, before any display reduction."""

from datetime import datetime, timedelta

import pytest

from fpdb_3_legacy.longitudinal_drawdown import drawdown_trace, reduce_drawdown
from fpdb_3_legacy.research_longitudinal import HandRow, _drawdown


def rows(profits, *, blind=100):
    start = datetime(2026, 1, 1)
    return [HandRow(i + 1, 1, start + timedelta(seconds=i), profit * blind, 0, False, 0, blind,
                    "EUR", "holdem", False) for i, profit in enumerate(profits)]


def test_full_resolution_endpoints_survive_fifty_hand_buckets():
    a = rows([0] * 4079 + [214, -214])
    b = rows([0] * 4079 + [233] + [0] * 2210 + [-209])
    trace = drawdown_trace(b, bucket_size=50)
    assert (trace.peak.ordinal, trace.peak.cumulative_bb) == (4080, 233)
    assert (trace.trough.ordinal, trace.trough.cumulative_bb) == (6291, 24)
    assert trace.magnitude_bb == 209 == _drawdown(b)[1]
    assert {4080, 6291} <= {point.ordinal for point in trace.points}
    assert len(trace.points) < len(b) / 5
    assert drawdown_trace(a).magnitude_bb == 214


@pytest.mark.parametrize(("profits", "magnitude", "peak", "trough", "recovery"), [
    ([-5, 5], 5, 0, 1, 2), ([1, 2, 3], 0, None, None, None),
    ([5, 0, -3, 0, 3, -3], 3, 1, 3, 5), ([0, -2, 4, -1], 2, 0, 2, 3),
    ([10, -5, 100, -1], 5, 1, 2, 3),
])
def test_chronological_ties_and_recovery(profits, magnitude, peak, trough, recovery):
    hands = rows(profits)
    trace = drawdown_trace(hands, bucket_size=2)
    assert trace.magnitude_bb == _drawdown(hands)[1] == magnitude
    assert tuple(p.ordinal if p else None for p in (trace.peak, trace.trough, trace.recovery)) == (
        peak, trough, recovery,
    )


def test_tied_times_use_hand_id_and_missing_blinds_leave_gaps():
    from dataclasses import replace

    hands = rows([10, -4, 0, -2, 8])
    hands[1] = replace(hands[1], start_time=hands[0].start_time)
    hands[2] = replace(hands[2], big_blind_minor=0)
    trace = drawdown_trace(list(reversed(hands)), bucket_size=50)
    assert trace.magnitude_bb == _drawdown(hands)[1] == 6
    assert trace.missing_hands == 1
    assert any(point.ordinal == 3 and point.drawdown_bb is None for point in trace.points)
    assert trace.recovery.ordinal == 5
    assert drawdown_trace([]).magnitude_bb is None
    assert drawdown_trace(rows([1], blind=0)).magnitude_bb is None
    with pytest.raises(ValueError, match="positive"):
        reduce_drawdown(trace.points, 0, set())
