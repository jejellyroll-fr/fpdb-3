"""Read-only comparison of FPDB Fold-to-4Bet import and fresh replay evidence.

This is an experimental evidence adapter. It does not open databases, replay
poker rules, or authorize writes. Callers must obtain both records from
independent imports of the same complete source using the normal FPDB importer.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256

# Only this controlled comparison has been demonstrated for #1450.
BASE_REVISION = "3b7ad2cdb728082fb03daac8055affb1828f741d"
FIX_REVISION = "153142f85c6296931391bc908df193277b1bd0ee"
PREFLOP_ACTIONS = frozenset({"raises", "folds", "calls", "checks", "bets", "small blind", "big blind", "ante"})


class Verdict(StrEnum):
    HEALTHY = "HEALTHY"
    CACHE_ONLY = "CACHE_ONLY"
    RECALCULABLE = "RECALCULABLE_ON_COPY"
    REIMPORT = "REIMPORT_REQUIRED"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class Evidence:
    # Site, site hand number and site player identity (never database row IDs).
    identity: tuple[str, str, str]
    source_sha256: str | None
    # Ordered preflop actions, including actor, type, amount and all-in state.
    # None denotes unavailable evidence; an empty tuple is not a full trace.
    actions: tuple[tuple[int, str, str, tuple[int, int, int], bool], ...] | None
    complete: bool
    action_format: str
    flags: tuple[int | None, int | None]  # chance, done
    revision: str


@dataclass(frozen=True)
class Preview:
    identity: tuple[str, str, str]
    verdict: Verdict
    reason: str
    before: tuple[int | None, int | None]
    after: tuple[int | None, int | None] | None
    evidence_digest: str


def _digest(old: Evidence, fresh: Evidence | None, cache_matches: bool | None) -> str:
    from dataclasses import asdict

    payload = (asdict(old), asdict(fresh) if fresh else None, cache_matches)
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _valid_flags(flags: tuple[int | None, int | None]) -> bool:
    return all(type(v) is int and v in (0, 1) for v in flags) and flags[1] <= flags[0]  # type: ignore[operator]


def _valid_actions(actions: tuple[tuple[int, str, str, tuple[int, int, int], bool], ...] | None) -> bool:
    if not actions:
        return False
    return all(
        type(n) is int
        and n == i
        and bool(actor)
        and kind in PREFLOP_ACTIONS
        and isinstance(amount, tuple)
        and len(amount) == 3
        and all(type(value) is int and value >= 0 for value in amount)
        and type(all_in) is bool
        for i, (n, actor, kind, amount, all_in) in enumerate(actions)
    )


def _evidence_problem(old: Evidence, fresh: Evidence | None) -> tuple[Verdict, str] | None:
    if len(old.identity) != 3 or not all(old.identity) or not re.fullmatch(r"[0-9a-f]{40}", old.revision):
        return Verdict.UNKNOWN, "missing identity or revision"
    if fresh is None or old.identity != fresh.identity or not re.fullmatch(r"[0-9a-f]{40}", fresh.revision):
        return Verdict.UNKNOWN, "missing or ambiguous replay identity"
    if (old.revision, fresh.revision) != (BASE_REVISION, FIX_REVISION):
        return Verdict.UNKNOWN, "revision pair outside the demonstrated comparison"
    if not old.source_sha256 or not re.fullmatch(r"[0-9a-f]{64}", old.source_sha256):
        return Verdict.UNKNOWN, "source fingerprint unavailable"
    if old.source_sha256 != fresh.source_sha256:
        return Verdict.UNKNOWN, "source changed since import"
    if not old.complete or not fresh.complete or not _valid_actions(old.actions) or not _valid_actions(fresh.actions):
        return Verdict.REIMPORT, "complete ordered actions unavailable"
    if old.action_format != "canonical-v1" or fresh.action_format != "canonical-v1":
        return Verdict.REIMPORT, "legacy or unsupported action format"
    if old.actions != fresh.actions:
        return Verdict.UNKNOWN, "action traces differ"
    if not _valid_flags(old.flags) or not _valid_flags(fresh.flags):
        return Verdict.UNKNOWN, "invalid or unknown flag"
    return None


def preview(old: Evidence, fresh: Evidence | None, *, cache_matches: bool | None = None) -> Preview:
    """Compare exact identities and source traces. Never mutates either input.

    A fresh record must be produced by a separately pinned corrected import.
    A cache comparison is meaningful only when performed independently against
    the stored hand facts. The digest binds the evidence, not a write lock.
    """
    digest = _digest(old, fresh, cache_matches)

    def result(verdict: Verdict, reason: str) -> Preview:
        return Preview(old.identity, verdict, reason, old.flags, fresh.flags if fresh else None, digest)

    problem = _evidence_problem(old, fresh)
    if problem:
        return result(*problem)
    assert fresh is not None
    if old.flags == fresh.flags:
        if cache_matches is False:
            return result(Verdict.CACHE_ONLY, "stored facts agree; cache differs")
        return result(Verdict.HEALTHY, "stored facts agree with replay; cache status may be unknown")
    # The demonstrated #1450 defect can remove a spurious chance and,
    # optionally, a done flag. Other changes need separate investigation.
    if (old.revision, fresh.revision) == (BASE_REVISION, FIX_REVISION) and old.flags[0] == 1 and fresh.flags == (0, 0):
        return result(Verdict.RECALCULABLE, "spurious Fold-to-4Bet opportunity in old import")
    return result(Verdict.UNKNOWN, "difference outside demonstrated defect")


def preview_many(old: tuple[Evidence, ...], fresh: tuple[Evidence, ...]) -> tuple[Preview, ...]:
    """Compare a batch, refusing duplicate identities on either side.

    Missing replay rows remain unknown. Extra replay rows never authorize a change.
    """
    old_counts = Counter(row.identity for row in old)
    fresh_counts = Counter(row.identity for row in fresh)
    by_identity = {row.identity: row for row in fresh}
    results = []
    for row in old:
        if old_counts[row.identity] != 1 or fresh_counts[row.identity] > 1:
            result = preview(row, None)
        else:
            result = preview(row, by_identity.get(row.identity))
        results.append(result)
    return tuple(results)
