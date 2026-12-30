"""Stud8 low-potential segments use public facts and preserve unknown rights."""

from dataclasses import replace

from fpdb_3_legacy.research_stud8_public import (
    Stud8LowSegment,
    Stud8PublicDecision,
    summarize_stud8_low_segments,
)
from fpdb_3_legacy.research_stud_first_in import StudRate


def decision():
    return Stud8PublicDecision(
        hand_id="synthetic", player="A", street=1, action_no=4,
        metric="stud8_low_continue", action="calls", eligible=True, occurred=True,
        reason=None, catch="HIGH_BRICK", previous_low_count=1, opposing_low_count=2,
        low_still_possible=True, own_ranks=(6, 9), opposing_ranks=(1, 8), rule_provenance="test",
    )


def test_segments_keep_catches_public_potential_and_unknown_rights_separate():
    row = decision()
    rows = [
        row, replace(row, occurred=False), replace(row, eligible=None), replace(row, eligible=False),
        replace(row, catch="PAIRED_LOW", own_ranks=(6, 6), occurred=False),
        replace(row, opposing_low_count=None, opposing_ranks=None),
        replace(row, opposing_low_count=0, opposing_ranks=(9, 10, 11, 12)),
        replace(row, metric="stud8_low_complete"),
    ]
    rates = summarize_stud8_low_segments(rows)
    key = Stud8LowSegment("stud8_low_continue", 1, "HIGH_BRICK", 1, 2, True, True)
    assert rates[key] == StudRate(1, 2, 1)
    assert rates[key].value is None
    assert rates[replace(key, catch="PAIRED_LOW")] == StudRate(0, 1, 0)
    assert rates[replace(key, opposing_low_count=None, opposing_low_still_possible=None)] == StudRate(1, 1, 0)
    assert rates[replace(key, opposing_low_count=0, opposing_low_still_possible=False)] == StudRate(1, 1, 0)
    assert len(rates) == 4
    assert summarize_stud8_low_segments([]) == {}
