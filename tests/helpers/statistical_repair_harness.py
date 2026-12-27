"""Test-only transaction harness; never use with user databases."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fpdb_3_legacy.statistical_repair import (
    RULES,
    Assessor,
    BatchAssessor,
    Finding,
    MaintenanceLock,
    Preview,
    Rule,
    preview,
)


def _stamp(db: Any, name: str, version: int, previous: int | None) -> None:
    cursor = db.get_cursor()
    ph = db.sql.query["placeholder"]
    key = f"statistical_rule_{name}"
    statements = {
        "?": (
            "INSERT INTO AnalyticsMeta (name, value) VALUES (?, ?)",
            "UPDATE AnalyticsMeta SET value = ? WHERE name = ?",
        ),
        "%s": (
            "INSERT INTO AnalyticsMeta (name, value) VALUES (%s, %s)",
            "UPDATE AnalyticsMeta SET value = %s WHERE name = %s",
        ),
    }
    insert, update = statements[ph]
    if previous is None:
        cursor.execute(insert, (key, str(version)))
    else:
        cursor.execute(update, (str(version), key))


def _verify_findings(
    db: Any,
    findings: tuple[Finding, ...],
    verify: Callable[[Any, int, Rule], bool],
    cancelled: Callable[[], bool],
) -> None:
    for finding in findings:
        if cancelled() or not verify(db, finding.hand_id, RULES[finding.rule]):
            raise RuntimeError("Statistical repair verification failed or cancelled")


def _stamp_versions(db: Any, versions: tuple[tuple[str, int | None], ...]) -> None:
    for name, previous in versions:
        if previous != RULES[name].version:
            _stamp(db, name, RULES[name].version, previous)


def _require_verified_backup(
    expected: Preview, confirmed: bool, reference: str, verify_backup: Callable[[str], bool]
) -> None:
    if not confirmed or not reference.strip() or not expected.whole_database:
        raise ValueError("Confirmed backup and whole-database preview required")
    if not verify_backup(reference):
        raise ValueError("Verified backup required")


def _apply_validated_plan(
    db: Any,
    fresh: Preview,
    expected: Preview,
    apply: Callable[[Any, int, Rule], None],
    rebuild_caches: Callable[[Any], None],
    verify: Callable[[Any, int, Rule], bool],
    verify_caches: Callable[[Any], bool],
    cancelled: Callable[[], bool],
) -> tuple[tuple[str, int], ...]:
    if fresh != expected:
        raise ValueError("Statistical repair preview changed")
    if any(f.status not in {"unchanged", "repairable"} for f in fresh.findings):
        raise ValueError("Unresolved hands require reimport or independent assessment")
    changed = tuple((f.rule, f.hand_id) for f in fresh.findings if f.status == "repairable")
    for name, hand_id in changed:
        if cancelled():
            raise RuntimeError("Statistical repair cancelled")
        apply(db, hand_id, RULES[name])
    stale = any(previous != RULES[name].version for name, previous in fresh.versions)
    if stale:
        rebuild_caches(db)
    _verify_findings(db, fresh.findings, verify, cancelled)
    if stale and not verify_caches(db):
        raise RuntimeError("Statistical cache verification failed")
    if cancelled():
        raise RuntimeError("Statistical repair cancelled")
    _stamp_versions(db, fresh.versions)
    return changed


def repair(
    db: Any,
    expected: Preview,
    *,
    assess: Assessor | None = None,
    assess_batch: BatchAssessor | None = None,
    apply: Callable[[Any, int, Rule], None],
    rebuild_caches: Callable[[Any], None],
    verify: Callable[[Any, int, Rule], bool],
    verify_caches: Callable[[Any], bool],
    maintenance_lock: MaintenanceLock,
    backup_reference: str,
    verify_backup: Callable[[str], bool],
    confirmed: bool = False,
    cancelled: Callable[[], bool] = lambda: False,
) -> tuple[tuple[str, int], ...]:
    """Apply a fully assessed whole-database plan under one maintenance transaction.

    Callbacks must use the same connection and must never commit. The caller
    supplies a real exclusive maintenance lock and a verified backup reference.
    No partial or unresolved plan may advance a global rule version.
    """
    _require_verified_backup(expected, confirmed, backup_reference, verify_backup)
    if getattr(db, "_in_transaction", 0):
        raise RuntimeError("Statistical repair requires an independent transaction")
    if not callable(getattr(maintenance_lock, "assert_held", None)):
        raise ValueError("A verified database maintenance lock is required")
    names = tuple(name for name, _ in expected.versions)
    with maintenance_lock:
        maintenance_lock.assert_held(db)
        if getattr(db, "_in_transaction", 0):
            raise RuntimeError("Statistical repair requires an independent transaction")
        with db.transaction():
            fresh = preview(db, names, assess=assess, assess_batch=assess_batch)
            changed = _apply_validated_plan(
                db, fresh, expected, apply, rebuild_caches, verify, verify_caches, cancelled
            )
    return changed
