"""Partition source decision candidates without treating missing evidence as zero."""

from collections import Counter
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

from fpdb_3_legacy.decision_identity import SourceDecisionId
from tools.corpus.decision_invariants import DecisionLabel, Eligibility, partition_decisions
from tools.corpus.preflop_reference import ACTION, SEAT


def _unclassified_rows(source: str, metrics: tuple[str, ...], status: str, reason: str) -> list[dict[str, Any]] | None:
    # Only identify candidates when the source provides an unambiguous seat
    # mapping and a recognizable action street. Unknown formats stay unknown.
    if not source.startswith(("PokerStars Hand #", "PokerStars Game #")) or "*** HOLE CARDS ***" not in source:
        return None
    seats = SEAT.findall(source)
    by_name = {name: int(seat) for seat, name, _ in seats}
    if not seats or len(by_name) != len(seats) or len(set(by_name.values())) != len(seats):
        return None
    street = source.partition("*** HOLE CARDS ***")[2].split("***", 1)[0]
    actions = [match for line in street.splitlines() if (match := ACTION.match(line))]
    if not actions or any(match[1] not in by_name for match in actions):
        return None
    return [
        {"action": index, "seat": by_name[match[1]], "metric": metric, "state": status, "reason": reason, "done": None}
        for index, match in enumerate(actions, 1)
        for metric in metrics
    ]


def source_partition(source: str, result: dict[str, Any], metrics: tuple[str, ...]) -> dict[str, Any]:
    """Count each identified source action once per metric, with its primary reason.

    A source whose candidate identities cannot be established has an unknown
    candidate count. It must not be reported as a measured zero.
    """
    if len(set(metrics)) != len(metrics):
        raise ValueError("duplicate metric")
    status = result["status"]
    reason = result.get("reason")
    rows: list[dict[str, Any]] | None
    if status == "available":
        rows = [row for row in result["rows"] if row["metric"] in metrics]
    else:
        rows = _unclassified_rows(source, metrics, status, reason or status)
    if rows is None:
        return {"source_status": status, "reason": reason, "candidate_count": None, "states": None, "counts": []}

    source_id = sha256(source.encode("utf-8")).hexdigest()
    labels = [
        DecisionLabel(
            SourceDecisionId("PokerStars", source_id, "cash_nlhe", row["seat"], "PREFLOP", row["action"]).for_statistic(
                row["metric"], "cash_nlhe_v1"
            ),
            Eligibility(row["state"]),
            row["reason"],
            row["done"],
            row.get("facing_seat"),
        )
        for row in rows
    ]
    partition_decisions(labels)
    counts = Counter((label.decision.statistic, label.eligibility.value, label.reason) for label in labels)
    states = Counter(label.eligibility.value for label in labels)
    result = {
        "source_status": status,
        "reason": reason,
        "candidate_count": len(labels),
        "states": {state.value: states[state.value] for state in Eligibility},
        "counts": [
            {"metric": metric, "state": state, "reason": primary, "count": count}
            for (metric, state, primary), count in sorted(counts.items())
        ],
    }
    if status != "available":
        result["unclassified"] = rows
    return result


class PartitionSummary:
    """Accumulate identified candidates without retaining individual hands."""

    def __init__(self) -> None:
        self.states: Counter[str] = Counter()
        self.counts: Counter[tuple[str, str, str]] = Counter()
        self.unavailable: Counter[tuple[str, str]] = Counter()
        self.identified_hands = 0
        self.candidates = 0

    def add(self, partition: Mapping[str, Any]) -> None:
        if partition["candidate_count"] is None:
            self.unavailable[(partition["source_status"], partition.get("reason") or "unspecified")] += 1
            return
        self.identified_hands += 1
        self.candidates += partition["candidate_count"]
        self.states.update(partition["states"])
        for row in partition["counts"]:
            self.counts[(row["metric"], row["state"], row["reason"])] += row["count"]

    def report(self) -> dict[str, Any]:
        return {
            "identified_hands": self.identified_hands,
            "unidentifiable_hands": self.unavailable.total(),
            "candidate_count": self.candidates,
            "states": {state.value: self.states[state.value] for state in Eligibility},
            "counts": [
                {"metric": metric, "state": state, "reason": reason, "count": count}
                for (metric, state, reason), count in sorted(self.counts.items())
            ],
            "unidentifiable": [
                {"source_status": status, "reason": reason, "hands": count}
                for (status, reason), count in sorted(self.unavailable.items())
            ],
        }
