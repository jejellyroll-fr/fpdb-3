"""Synthetic work accounting for historical statistical previews."""

import pytest

from fpdb_3_legacy.statistical_repair import WorkEvidence, summarize_work


def test_work_states_are_exclusive_and_version_scoped():
    scope = [("squeeze", hand) for hand in range(1, 13)]
    evidence = [WorkEvidence("squeeze", hand, 2, "ready", "verified") for hand in range(1, 7)]
    evidence += [
        WorkEvidence("squeeze", 7, 2, "failed", "computation_failed"),
        WorkEvidence("squeeze", 8, 1, "ready", "previous_version"),
        WorkEvidence("squeeze", 9, 1, "excluded", "previous_version"),
        WorkEvidence("squeeze", 10, 2, "excluded", "evaluated_no_opportunity"),
    ]
    report = summarize_work(scope, {"squeeze": 2}, evidence)
    assert report["grain"] == "rule_hand"
    assert report["total"] == 12
    assert report["counts"] == {"ready": 6, "pending": 2, "failed": 1, "stale": 2, "excluded": 1}
    assert report["by_rule"]["squeeze"] == report["counts"]
    assert summarize_work(scope, {"squeeze": 2}, evidence) == report


def test_retries_and_foreign_items_cannot_inflate_counts():
    scope = [("squeeze", 1), ("direct_cbet", 1)]
    ready = WorkEvidence("squeeze", 1, 1, "ready", "verified")
    report = summarize_work(scope, {"squeeze": 1, "direct_cbet": 1}, [ready])
    assert report["total"] == 2
    assert report["by_rule"]["direct_cbet"]["pending"] == 1
    for evidence in ([ready, ready], [WorkEvidence("squeeze", 2, 1, "ready", "verified")],
                     [WorkEvidence("squeeze", 1, 1, "excluded", "")],
                     [WorkEvidence("squeeze", True, 1, "ready", "verified")]):
        with pytest.raises(ValueError):
            summarize_work(scope, {"squeeze": 1, "direct_cbet": 1}, evidence)
    with pytest.raises(ValueError):
        summarize_work([("squeeze", 1), ("squeeze", 1)], {"squeeze": 1}, [])
