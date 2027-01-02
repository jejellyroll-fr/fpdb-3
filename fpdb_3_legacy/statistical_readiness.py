"""Read-only readiness of statistical work at the rule and hand grain.

Evidence must come from the calculation producer. A database-wide rule stamp
alone cannot prove that an individual hand was evaluated.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Literal

from fpdb_3_legacy.statistical_repair import RULES

Outcome = Literal["calculated", "pending", "failed", "excluded"]
State = Literal["ready", "pending", "failed", "stale", "excluded"]


@dataclass(frozen=True, order=True)
class WorkKey:
    rule: str
    version: int
    hand_id: int


@dataclass(frozen=True)
class WorkEvidence:
    key: WorkKey
    source_revision: str | None
    outcome: Outcome
    exclusion_reason: str | None = None


@dataclass(frozen=True)
class WorkStatus:
    key: WorkKey
    state: State


def _state(expected_revision, evidence):
    if evidence is None:
        return "pending"
    if (evidence.key.version != RULES[evidence.key.rule].version or not _revision_present(expected_revision)
            or evidence.source_revision != expected_revision):
        return "stale"
    if evidence.outcome == "calculated":
        return "ready"
    if evidence.outcome == "excluded":
        return "excluded"
    return evidence.outcome


def _revision_present(value):
    return isinstance(value, str) and bool(value.strip())


def _positive_integer(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _valid_evidence(item, names, source_revisions, indexed):
    key = (item.key.rule, item.key.hand_id)
    if (not isinstance(key[0], str) or not _positive_integer(key[1])
            or key[0] not in names or key[1] not in source_revisions or key in indexed):
        return False
    if not isinstance(item.key.version, int) or isinstance(item.key.version, bool) or item.key.version < 1:
        return False
    if item.outcome not in {"calculated", "pending", "failed", "excluded"}:
        return False
    if item.source_revision is not None and not isinstance(item.source_revision, str):
        return False
    return item.outcome != "excluded" or _revision_present(item.exclusion_reason)


def statistical_readiness(rules: Iterable[str], source_revisions: Mapping[int, str | None],
                          evidence: Iterable[WorkEvidence]) -> tuple[WorkStatus, ...]:
    """Classify each requested work item once without publishing or modifying it.

    Missing evidence is pending. An unverified or changed source makes existing
    evidence stale. An exclusion requires an explicit evaluated reason.
    """
    names = tuple(sorted(set(rules)))
    if not names or any(name not in RULES for name in names):
        raise ValueError("Unknown or empty statistical rule selection")
    if any(not _positive_integer(hand) for hand in source_revisions):
        raise ValueError("Invalid hand scope")
    if any(revision is not None and not isinstance(revision, str) for revision in source_revisions.values()):
        raise ValueError("Invalid source revision")
    indexed = {}
    for item in evidence:
        key = (item.key.rule, item.key.hand_id)
        if not _valid_evidence(item, names, source_revisions, indexed):
            raise ValueError("Invalid or duplicate statistical work evidence")
        indexed[key] = item
    return tuple(
        WorkStatus(WorkKey(name, RULES[name].version, hand), _state(source_revisions[hand], indexed.get((name, hand))))
        for name in names for hand in sorted(source_revisions)
    )
