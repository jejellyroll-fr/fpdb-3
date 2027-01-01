"""Incomplete betting sequences cannot establish a Draw pressure transition."""

import pytest

from fpdb_3_legacy.draw_transitions import (
    DrawTransitionEvent,
    classify_draw_transitions,
    summarize_draw_transitions,
)


def _event(number, street, player, action, price=None):
    return DrawTransitionEvent(number, street, player, action, to_call=price)


@pytest.mark.parametrize("invalid", ["orphan_call", "self_call", "folded_aggressor", "prior_street_fold"])
def test_invalid_betting_cannot_create_break_pat_pressure(invalid):
    events = [_event(1, 0, "B", "folds")] if invalid == "prior_street_fold" else []
    offset = len(events)
    events += [
        _event(1 + offset, 1, "A", "stands pat"),
        _event(2 + offset, 1, "B", "stands pat"),
        DrawTransitionEvent(3 + offset, 1, "C", "discards", num_discarded=1),
    ]
    if invalid == "orphan_call":
        events += [_event(4, 1, "C", "calls", 2), _event(5, 1, "B", "bets", 0)]
    elif invalid == "self_call":
        events += [_event(4, 1, "B", "bets", 0), _event(5, 1, "B", "calls", 2)]
    elif invalid == "folded_aggressor":
        events += [_event(4, 1, "B", "folds"), _event(5, 1, "B", "bets", 0)]
    else:
        events += [_event(5, 1, "B", "bets", 0)]
    street = 1
    events += [
        _event(6, street, "C", "raises", 2),
        _event(7, street, "A", "calls", 4),
        DrawTransitionEvent(8, street + 1, "A", "discards", num_discarded=2),
    ]
    rows = classify_draw_transitions("27_3draw", events, {})
    source = next(row for row in rows if row.kind == "break_pat" and row.source_action_no == 1 + offset)
    assert not source.pressure_exposures
    summary = next(row for row in summarize_draw_transitions(rows)
                   if row["metric"] == "break_pat_vs_raise" and row["draw_number"] == 1)
    assert (summary["numerator"], summary["denominator"], summary["exposures"]) == (0, 0, 0)


def test_valid_intervening_call_keeps_observed_raise():
    events = [
        _event(1, 1, "A", "stands pat"),
        _event(2, 1, "B", "stands pat"),
        _event(3, 1, "C", "stands pat"),
        _event(4, 1, "A", "bets", 0),
        _event(5, 1, "B", "raises", 2),
        _event(6, 1, "C", "calls", 4),
        _event(7, 1, "A", "calls", 4),
        DrawTransitionEvent(8, 2, "A", "discards", num_discarded=2),
    ]
    rows = classify_draw_transitions("27_3draw", events, {})
    source = next(row for row in rows if row.source_action_no == 1)
    assert source.outcome == "break"
    assert [(p.kind, p.aggressor, p.intervening) for p in source.pressure_exposures] == [("raise", "B", True)]
