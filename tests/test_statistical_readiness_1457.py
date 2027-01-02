from collections import Counter
from dataclasses import replace

import pytest

from fpdb_3_legacy.statistical_readiness import WorkEvidence, WorkKey, statistical_readiness
from fpdb_3_legacy.statistical_repair import RULES


def test_readiness_is_exclusive_and_repeatable_after_interruption():
    rule = "squeeze"
    version = RULES[rule].version
    revisions = {hand: f"source-{hand}" for hand in range(1, 13)}

    def evidence(hand, outcome, **kwargs):
        return WorkEvidence(WorkKey(rule, version, hand), revisions[hand], outcome, **kwargs)

    rows = [*(evidence(i, "calculated") for i in range(1, 7)), evidence(9, "failed"),
            evidence(10, "calculated"), evidence(11, "calculated"), evidence(12, "excluded", exclusion_reason="not_applicable")]
    rows[-3] = replace(rows[-3], key=replace(rows[-3].key, version=version + 1))
    rows[-2] = replace(rows[-2], source_revision="changed")
    before = tuple(rows)
    first = statistical_readiness([rule], revisions, rows)
    assert Counter(item.state for item in first) == {"ready": 6, "pending": 2, "failed": 1, "stale": 2, "excluded": 1}
    assert len({item.key for item in first}) == 12
    # Resume with one completed item. Repeated reads never duplicate work.
    resumed = [*rows, evidence(7, "calculated")]
    second = statistical_readiness([rule], revisions, resumed)
    assert Counter(item.state for item in second)["ready"] == 7
    assert statistical_readiness([rule], revisions, resumed) == second
    assert tuple(rows) == before


def test_readiness_requires_matching_version_source_and_evaluated_exclusion():
    rule = "direct_cbet"
    key = WorkKey(rule, RULES[rule].version, 1)
    item = WorkEvidence(key, "original", "calculated")
    assert statistical_readiness([rule], {1: None}, [item])[0].state == "stale"
    assert statistical_readiness([rule], {1: "original"}, [replace(item, outcome="failed")])[0].state == "failed"
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: "original"}, [item, item])
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: "original"}, [replace(item, outcome="excluded")])
    with pytest.raises(ValueError):
        statistical_readiness(["unknown"], {1: "original"}, [])


@pytest.mark.parametrize("revision", [None, "", "  "])
def test_missing_revision_never_marks_work_ready(revision):
    rule = "squeeze"
    key = WorkKey(rule, RULES[rule].version, 1)
    item = WorkEvidence(key, revision, "calculated")
    assert statistical_readiness([rule], {1: revision}, [item])[0].state == "stale"


@pytest.mark.parametrize("hand", [True, 1.0, "1", 0, -1])
def test_evidence_requires_exact_integer_hand_identity(hand):
    rule = "squeeze"
    item = WorkEvidence(WorkKey(rule, RULES[rule].version, hand), "source", "calculated")
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: "source"}, [item])


def test_invalid_revision_and_blank_exclusion_are_refused():
    rule = "squeeze"
    item = WorkEvidence(WorkKey(rule, RULES[rule].version, 1), "source", "excluded", "  ")
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: "source"}, [item])
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: 123}, [])
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: "source"}, [replace(item, source_revision=123)])
