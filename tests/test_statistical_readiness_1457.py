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


@pytest.mark.parametrize("reason", [None, "", "  ", 1, True])
def test_exclusion_requires_a_nonempty_text_reason(reason):
    rule = "squeeze"
    item = WorkEvidence(WorkKey(rule, RULES[rule].version, 1), "original", "excluded", reason)
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: "original"}, [item])


def test_invalid_revisions_and_noninteger_evidence_ids_cannot_be_ready():
    rule = "squeeze"
    item = WorkEvidence(WorkKey(rule, RULES[rule].version, 1), "original", "calculated")
    for revision in (1, True, "", "  "):
        with pytest.raises(ValueError):
            statistical_readiness([rule], {1: revision}, [replace(item, source_revision=revision)])
    for hand in (1.0, True):
        with pytest.raises(ValueError):
            statistical_readiness([rule], {1: "original"}, [replace(item, key=replace(item.key, hand_id=hand))])
    with pytest.raises(ValueError):
        statistical_readiness([rule], {1: "original"}, [replace(item, source_revision=1)])
