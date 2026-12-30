"""Source decision partitions for the pinned corpus and incomplete histories."""

import re
from collections import Counter
from pathlib import Path

import pytest
from test_corpus_decision_reference import history

from tools.corpus.decision_reference import COLUMNS, compare_decisions, decisions
from tools.corpus.source_partition import PartitionSummary, source_partition

FIXTURE = (
    Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
)


def partition(source):
    return source_partition(source, decisions(source), tuple(COLUMNS))


def test_source_partition_preserves_each_action_and_primary_reason():
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "10")],
        "First: raises $0.20 to $0.30\nSecond: folds\nSmall: folds\nBig: calls $0.20",
    )
    result = partition(source)
    assert result["source_status"] == "available"
    assert result["candidate_count"] == 4 * len(COLUMNS)
    assert sum(result["states"].values()) == result["candidate_count"]
    assert result["states"]["unknown"] == result["states"]["unsupported"] == 0
    assert sum(row["count"] for row in result["counts"]) == result["candidate_count"]
    vpip = {(row["state"], row["reason"]): row["count"] for row in result["counts"] if row["metric"] == "vpip"}
    assert vpip == {("eligible", "voluntary_decision"): 4}
    assert compare_decisions(source, {})["partition"] == result


@pytest.mark.parametrize("kind", ["unknown", "unsupported"])
def test_unavailable_evidence_is_partitioned_without_inventing_eligibility(kind):
    source = history(
        [("First", "10"), ("Second", "10"), ("Small", "10"), ("Big", "10")],
        "First: raises $0.20 to $0.30\nSecond: folds\nSmall: folds\nBig: calls $0.20",
    )
    if kind == "unknown":
        source = source.replace("to $0.30", "to unknown")
    else:
        source = source.replace("*** HOLE CARDS ***", "Small: posts ante $0.01\n*** HOLE CARDS ***")
    result = partition(source)
    assert result["source_status"] == kind
    assert result["candidate_count"] == 4 * len(COLUMNS)
    assert result["states"][kind] == result["candidate_count"]
    assert all(row["state"] == kind and row["done"] is None for row in result["unclassified"])
    assert {row["reason"] for row in result["unclassified"]} == {result["reason"]}
    assert len({(row["action"], row["seat"], row["metric"]) for row in result["unclassified"]}) == 24


def test_unidentifiable_source_does_not_report_zero_candidates():
    source = history([("First", "10"), ("Small", "10"), ("Big", "10")], "First: folds")
    source = source.replace("Seat 3: Big", "Seat 2: Big")
    result = partition(source)
    assert result["source_status"] == "unknown"
    assert result["candidate_count"] is None
    assert result["states"] is None
    assert partition("unrecognized history")["candidate_count"] is None


def test_duplicate_decision_identity_is_rejected():
    row = {"action": 1, "seat": 2, "metric": "vpip", "state": "eligible", "reason": "voluntary_decision", "done": True}
    with pytest.raises(ValueError, match="duplicate decision"):
        source_partition("source", {"status": "available", "rows": [row, row]}, ("vpip",))


def test_pinned_corpus_partitions_all_recognized_preflop_actions():
    hands = [hand.strip() for hand in re.split(r"\n\s*\n", FIXTURE.read_text(encoding="utf-8-sig")) if hand.strip()]
    states = Counter()
    actions = 0
    assert len(hands) == 78
    for hand in hands:
        street = hand.partition("*** HOLE CARDS ***")[2].split("***", 1)[0]
        actions += len(re.findall(r"(?m)^.+?: (?:folds|checks|calls|raises|bets)\b", street))
        result = partition(hand)
        assert result["source_status"] == "available"
        assert sum(result["states"].values()) == result["candidate_count"]
        assert sum(row["count"] for row in result["counts"]) == result["candidate_count"]
        assert all(row["reason"] for row in result["counts"])
        states.update(result["states"])
    assert actions == 421
    assert sum(states.values()) == actions * len(COLUMNS)
    assert states == {"eligible": 1111, "excluded": 1415, "unknown": 0, "unsupported": 0}


def test_summary_preserves_unknown_hands_and_primary_reasons():
    source = history(
        [("First", "10"), ("Small", "10"), ("Big", "10")],
        "First: folds\nSmall: folds",
    )
    summary = PartitionSummary()
    summary.add(partition(source))
    summary.add(partition(source))
    summary.add(partition("unrecognized history"))
    report = summary.report()
    assert report["identified_hands"] == 2
    assert report["unidentifiable_hands"] == 1
    assert report["candidate_count"] == 2 * len(COLUMNS) * 2
    assert sum(report["states"].values()) == report["candidate_count"]
    assert sum(row["count"] for row in report["counts"]) == report["candidate_count"]
    assert report["unidentifiable"][0]["hands"] == 1


def test_partition_respects_metric_filter():
    source = history(
        [("First", "10"), ("Small", "10"), ("Big", "10")],
        "First: folds\nSmall: folds",
    )
    result = source_partition(source, decisions(source), ("vpip",))
    assert result["candidate_count"] == 2
    assert {row["metric"] for row in result["counts"]} == {"vpip"}
    with pytest.raises(ValueError, match="duplicate metric"):
        source_partition(source, decisions(source), ("vpip", "vpip"))


def test_report_aggregates_nested_opportunity_partitions():
    from tools.corpus.run import _report

    known = partition(history([("First", "10"), ("Small", "10"), ("Big", "10")], "First: folds"))
    unknown = partition("unrecognized history")
    records = [
        {"status": "read", "category": "", "decisions": {"opportunities": {"partition": value}}}
        for value in (known, unknown)
    ]
    rows = ((("fixture", "file"), record, ()) for record in records)
    report = _report({}, rows, iter(records))
    assert report["decision_partition"]["identified_hands"] == 1
    assert report["decision_partition"]["unidentifiable_hands"] == 1
    assert report["decision_partition"]["candidate_count"] == len(COLUMNS)
