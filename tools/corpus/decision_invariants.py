"""Compare independently labelled decisions before aggregating counters.

This module compares evidence; it does not determine poker legality. Callers must
provide the complete filtered candidate population on both sides. A missing
classification is not an excluded decision. Source action numbers are global
hand action numbers, never street-local indexes. IDs must be sanitized before
including findings in a shared report.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from fpdb_3_legacy.decision_identity import DecisionId

__all__ = [
    "annotations",
    "Iterable",
    "dataclass",
    "StrEnum",
    "DecisionId",
    "Eligibility",
    "DecisionLabel",
    "DecisionFinding",
    "partition_decisions",
    "compare_decisions",
]


class Eligibility(StrEnum):
    ELIGIBLE = "eligible"
    EXCLUDED = "excluded"
    UNKNOWN = "unknown"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class DecisionLabel:
    decision: DecisionId
    eligibility: Eligibility
    reason: str
    done: bool | None
    facing_actor: int | None = None
    facing_action: int | None = None


@dataclass(frozen=True)
class DecisionFinding:
    decision: DecisionId
    reason: str


def partition_decisions(labels: Iterable[DecisionLabel]) -> dict[Eligibility, dict[str, int]]:
    """Count candidates by status and primary reason without losing unknowns.

    The caller supplies one label per candidate. Reject duplicate joins rather
    than allowing them to inflate the resulting population.
    """
    counts: dict[Eligibility, dict[str, int]] = {status: {} for status in Eligibility}
    seen: set[DecisionId] = set()
    for label in labels:
        if label.decision in seen:
            raise ValueError(f"duplicate decision: {label.decision}")
        if not isinstance(label.eligibility, Eligibility) or not isinstance(label.reason, str) or not label.reason.strip():
            raise ValueError(f"invalid classification: {label.decision}")
        if label.eligibility in (Eligibility.ELIGIBLE, Eligibility.EXCLUDED) and not isinstance(label.done, bool):
            raise ValueError(f"missing or invalid event: {label.decision}")
        if label.eligibility in (Eligibility.UNKNOWN, Eligibility.UNSUPPORTED) and label.done is not None:
            raise ValueError(f"unavailable event: {label.decision}")
        seen.add(label.decision)
        reasons = counts[label.eligibility]
        reasons[label.reason] = reasons.get(label.reason, 0) + 1
    return counts


def _index_labels(
    labels: Iterable[DecisionLabel], side: str, done_requires_eligible: bool, findings: list[DecisionFinding]
) -> dict[DecisionId, DecisionLabel]:
    result: dict[DecisionId, DecisionLabel] = {}
    # The representative of a duplicate must not depend on join row order.
    for label in sorted(labels, key=repr):
        key = label.decision
        if key in result:
            findings.append(DecisionFinding(key, f"duplicate_{side}"))
            if label != result[key]:
                findings.append(DecisionFinding(key, f"conflicting_duplicate_{side}"))
            continue
        result[key] = label
        if not isinstance(label.eligibility, Eligibility) or not isinstance(label.reason, str) or not label.reason.strip():
            findings.append(DecisionFinding(key, f"invalid_classification_{side}"))
        if label.done is not None and not isinstance(label.done, bool):
            findings.append(DecisionFinding(key, f"invalid_done_{side}"))
        if label.eligibility in (Eligibility.ELIGIBLE, Eligibility.EXCLUDED) and label.done is None:
            findings.append(DecisionFinding(key, f"missing_done_{side}"))
        if label.eligibility in (Eligibility.UNKNOWN, Eligibility.UNSUPPORTED) and label.done is not None:
            findings.append(DecisionFinding(key, f"unavailable_done_{side}"))
        if done_requires_eligible and label.done is True and label.eligibility != Eligibility.ELIGIBLE:
            findings.append(DecisionFinding(key, f"done_without_eligibility_{side}"))
    return result


def compare_decisions(
    expected: Iterable[DecisionLabel],
    observed: Iterable[DecisionLabel],
    *,
    done_requires_eligible: bool,
) -> list[DecisionFinding]:
    """Compare exact decisions, including the aggression being answered.

    Set ``done_requires_eligible`` only for matching event/opportunity
    definitions. In particular, observed fold vs pat is not a raise right.
    """
    findings: list[DecisionFinding] = []
    left = _index_labels(expected, "expected", done_requires_eligible, findings)
    right = _index_labels(observed, "observed", done_requires_eligible, findings)
    for key in sorted(left.keys() | right.keys(), key=repr):
        if key not in left:
            findings.append(DecisionFinding(key, "unexpected_decision"))
        elif key not in right:
            findings.append(DecisionFinding(key, "missing_decision"))
        else:
            a, b = left[key], right[key]
            for field in ("eligibility", "reason", "done", "facing_actor", "facing_action"):
                if getattr(a, field) != getattr(b, field):
                    findings.append(DecisionFinding(key, f"{field}_mismatch"))
    return findings
