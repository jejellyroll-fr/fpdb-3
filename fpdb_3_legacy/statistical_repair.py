"""Conservative, opt-in coordination of historical statistical repairs.

The family-specific rederiver must establish complete source evidence. A
present action stream alone never proves that a hand can be repaired.
No importer, startup migration or UI invokes this module automatically.
"""

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class Rule:
    name: str
    version: int
    fields: tuple[str, ...]


# These are independent rule versions. Unrecorded historical data remains
# unknown until a complete, verified rebuild stamps the corresponding rule.
RULES = {
    rule.name: rule
    for rule in (
        Rule("squeeze", 1, ("street0_SqueezeChance", "street0_SqueezeDone")),
        Rule("opener_four_bet", 1, ("street0_4BChance", "street0_4BDone")),
        Rule(
            "direct_cbet",
            1,
            tuple(f"foldToStreet{street}CB{kind}" for street in (1, 2, 3) for kind in ("Chance", "Done"))
            + ("enum_f_cbet_action", "enum_t_cbet_action", "enum_r_cbet_action"),
        ),
        Rule(
            "check_raise_v2",
            1,
            tuple(f"street{street}CheckRaise{kind}V2" for street in (1, 2, 3, 4) for kind in ("Chance", "Done")),
        ),
    )
}

Assessment = Literal["unchanged", "repairable", "reimport_required"]
Assessor = Callable[[Any, int, Rule], Assessment]


@dataclass(frozen=True)
class Finding:
    rule: str
    hand_id: int
    status: str
    reason: str


@dataclass(frozen=True)
class Preview:
    versions: tuple[tuple[str, int | None], ...]
    findings: tuple[Finding, ...]
    whole_database: bool


def _read_versions(db: Any) -> dict[str, int]:
    cursor = db.get_cursor()
    cursor.execute("SELECT name, value FROM AnalyticsMeta")
    values = {}
    for name, value in cursor.fetchall():
        if str(name).startswith("statistical_rule_"):
            try:
                values[str(name)] = int(value)
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid statistical rule version") from exc
    return values


def stale_rules(db: Any, rules: Iterable[str]) -> tuple[str, ...]:
    """Return rules whose persisted version cannot be combined with current data."""
    names = tuple(sorted(set(rules)))
    if any(name not in RULES for name in names):
        raise ValueError("Unknown statistical rule")
    versions = _read_versions(db)
    return tuple(name for name in names if versions.get(f"statistical_rule_{name}") != RULES[name].version)


_SOURCE_QUERIES = {
    "?": (
        "SELECT playerId FROM HandsPlayers WHERE handId = ?",
        "SELECT ha.actionNo, ha.streetActionNo, ha.street, ha.playerId, a.name, ha.amount, ha.raiseTo "
        "FROM HandsActions ha LEFT JOIN Actions a ON ha.actionId = a.id "
        "WHERE ha.handId = ? ORDER BY ha.actionNo",
    ),
    "%s": (
        "SELECT playerId FROM HandsPlayers WHERE handId = %s",
        "SELECT ha.actionNo, ha.streetActionNo, ha.street, ha.playerId, a.name, ha.amount, ha.raiseTo "
        "FROM HandsActions ha LEFT JOIN Actions a ON ha.actionId = a.id "
        "WHERE ha.handId = %s ORDER BY ha.actionNo",
    ),
}


def _action_problem(actions: Any, players: list[int]) -> str | None:
    if not actions:
        return "saved_actions_missing"
    if [row[0] for row in actions] != list(range(1, len(actions) + 1)):
        return "missing_or_duplicate_action_numbers"
    for _, street_no, street, player, action_name, amount, raise_to in actions:
        if street_no is None or street_no < 1 or street is None or player not in players or not action_name:
            return "legacy_or_ambiguous_action_identity"
        if action_name.lower() in {"raises", "raise", "completes", "complete"} and not raise_to:
            return "raise_amount_missing"
        if action_name.lower() in {"calls", "call", "bets", "bet"} and not amount:
            return "wager_amount_missing"
    return None


def _source_problem(db: Any, hand_id: int) -> str | None:
    """Reject missing or ambiguous saved actions before asking a rederiver."""
    cursor = db.get_cursor()
    player_query, action_query = _SOURCE_QUERIES[db.sql.query["placeholder"]]
    cursor.execute(player_query, (hand_id,))
    players = [row[0] for row in cursor.fetchall()]
    if not players or len(set(players)) != len(players):
        return "missing_or_duplicate_player_rows"
    cursor.execute(action_query, (hand_id,))
    return _action_problem(cursor.fetchall(), players)


def preview(
    db: Any,
    rules: Iterable[str],
    hand_ids: Iterable[int] | None = None,
    *,
    assess: Assessor | None = None,
) -> Preview:
    """Read only. Without a verified assessor, complete-looking hands stay unresolved.

    An assessor must independently establish source completeness, variant
    support and exact rule attribution before returning 'repairable'.
    """
    names = tuple(sorted(set(rules)))
    if not names or any(name not in RULES for name in names):
        raise ValueError("Unknown or empty statistical rule selection")
    versions = _read_versions(db)
    recorded = tuple((name, versions.get(f"statistical_rule_{name}")) for name in names)
    if any(version is not None and version > RULES[name].version for name, version in recorded):
        raise ValueError("A newer statistical rule version is recorded")
    if hand_ids is None:
        cursor = db.get_cursor()
        cursor.execute("SELECT id FROM Hands ORDER BY id")
        ids = tuple(int(row[0]) for row in cursor.fetchall())
    else:
        ids = tuple(sorted(set(hand_ids)))
    findings = []
    for name, version in recorded:
        if version == RULES[name].version:
            continue
        for hand_id in ids:
            problem = _source_problem(db, hand_id)
            if problem:
                findings.append(Finding(name, hand_id, "reimport_required", problem))
            elif assess is None:
                findings.append(Finding(name, hand_id, "replay_required", "source_completeness_unverified"))
            else:
                status = assess(db, hand_id, RULES[name])
                if status not in {"unchanged", "repairable", "reimport_required"}:
                    raise ValueError("Invalid statistical repair assessment")
                findings.append(Finding(name, hand_id, status, "verified_assessment"))
    return Preview(recorded, tuple(findings), hand_ids is None)


def _stamp(db: Any, name: str, version: int, previous: int | None) -> None:
    cursor = db.get_cursor()
    ph = db.sql.query["placeholder"]
    key = f"statistical_rule_{name}"
    statements = {
        "?": ("INSERT INTO AnalyticsMeta (name, value) VALUES (?, ?)", "UPDATE AnalyticsMeta SET value = ? WHERE name = ?"),
        "%s": ("INSERT INTO AnalyticsMeta (name, value) VALUES (%s, %s)", "UPDATE AnalyticsMeta SET value = %s WHERE name = %s"),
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


def repair(
    db: Any,
    expected: Preview,
    *,
    assess: Assessor,
    apply: Callable[[Any, int, Rule], None],
    rebuild_caches: Callable[[Any], None],
    verify: Callable[[Any, int, Rule], bool],
    verify_caches: Callable[[Any], bool],
    maintenance_lock: AbstractContextManager,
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
    names = tuple(name for name, _ in expected.versions)
    with maintenance_lock:
        if getattr(db, "_in_transaction", 0):
            raise RuntimeError("Statistical repair requires an independent transaction")
        with db.transaction():
            fresh = preview(db, names, assess=assess)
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
