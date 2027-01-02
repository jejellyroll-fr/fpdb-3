"""Corrupt stored evidence cannot be treated as a legacy draw record."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_replacement_storage import ReplacementLoadState, decode_replacements
from fpdb_3_legacy.phh_export import _draw_evidence_restriction


@pytest.mark.parametrize("raw", [
    '{"version":true,"draws":[]}',
    '{"version":1,"version":1,"draws":[]}',
    '{"version":1,"draws":[],"unknown":1}',
    '[' * 1200 + '0' + ']' * 1200,
    '{"version":1,"draws":[["DRAWONE","A",["invalid"]]]}',
])
def test_invalid_evidence_is_distinct_from_absent_evidence(raw):
    state, draws = decode_replacements(raw)
    assert state == ReplacementLoadState.INVALID and draws == {}
    hand = SimpleNamespace(drawReplacementLoadState=state, drawReplacementEvidence=draws,
                           actions={"DRAWONE": [("A", "discards", 1)]},
                           holecards={"DEAL": {"A": ([], ["2c", "3d", "4h", "5s", "7c"])},
                                      "DRAWONE": {"A": (["Kh"], ["2c", "3d", "4h", "5s"])}})
    assert _draw_evidence_restriction(hand) == "stored draw replacement evidence is invalid"


def test_absent_evidence_keeps_legacy_behavior():
    state, draws = decode_replacements(None)
    assert state == ReplacementLoadState.NO_EVIDENCE
    hand = SimpleNamespace(drawReplacementLoadState=state, drawReplacementEvidence=draws, actions={}, holecards={})
    assert _draw_evidence_restriction(hand) is None
