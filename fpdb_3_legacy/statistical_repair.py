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


_SOURCE_BATCH_SIZE = 256

# Fixed, parameterized statements keep data out of SQL text. Short batches
# are padded with NULL, which cannot match a hand ID in the IN predicate.
_PLAYER_QUERY = (
    "SELECT handId, playerId FROM HandsPlayers WHERE handId IN ("
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?'
    ")"
)
_ACTION_QUERY = (
    "SELECT ha.handId, ha.actionNo, ha.streetActionNo, ha.street, ha.playerId, a.name, ha.amount, ha.raiseTo "
    "FROM HandsActions ha LEFT JOIN Actions a ON ha.actionId = a.id WHERE ha.handId IN ("
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '
    '?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?'
    ") ORDER BY ha.handId, ha.actionNo"
)
_SOURCE_QUERIES = {
    "?": (_PLAYER_QUERY, _ACTION_QUERY),
    "%s": (_PLAYER_QUERY.replace("?", "%s"), _ACTION_QUERY.replace("?", "%s")),
}


def _valid_action_identity(street_no: Any, street: Any, player: Any, action_name: Any, players: list[int]) -> bool:
    valid_index = isinstance(street_no, int) and not isinstance(street_no, bool) and street_no >= 1
    valid_street = isinstance(street, int) and not isinstance(street, bool) and street >= -1
    return valid_index and valid_street and player in players and bool(action_name)


def _wager_problem(action_name: str, amount: Any, raise_to: Any) -> str | None:
    if action_name.lower() in {"raises", "raise", "completes", "complete"} and not raise_to:
        return "raise_amount_missing"
    if action_name.lower() in {"calls", "call", "bets", "bet"} and not amount:
        return "wager_amount_missing"
    return None


def _action_problem(actions: Any, players: list[int]) -> str | None:
    if not actions:
        return "saved_actions_missing"
    if [row[0] for row in actions] != list(range(1, len(actions) + 1)):
        return "missing_or_duplicate_action_numbers"
    previous_street = None
    street_index = 0
    for _, street_no, street, player, action_name, amount, raise_to in actions:
        if not _valid_action_identity(street_no, street, player, action_name, players):
            return "legacy_or_ambiguous_action_identity"
        out_of_order = previous_street is not None and street < previous_street
        street_index = street_index + 1 if street == previous_street else 1
        if out_of_order or street_no != street_index:
            return "ambiguous_street_action_sequence"
        previous_street = street
        problem = _wager_problem(action_name, amount, raise_to)
        if problem:
            return problem
    return None


def _source_problems(db: Any, ids: tuple[int, ...]) -> dict[int, str]:
    """Read bounded batches once for all rules. Never infer source completeness."""
    placeholder = db.sql.query["placeholder"]
    if placeholder not in _SOURCE_QUERIES:
        raise ValueError("Unsupported database placeholder")
    player_query, action_query = _SOURCE_QUERIES[placeholder]
    cursor = db.get_cursor()
    problems: dict[int, str] = {}
    for start in range(0, len(ids), _SOURCE_BATCH_SIZE):
        batch = ids[start : start + _SOURCE_BATCH_SIZE]
        parameters = batch + (None,) * (_SOURCE_BATCH_SIZE - len(batch))
        players: dict[int, list[int]] = {hand_id: [] for hand_id in batch}
        actions: dict[int, list[Any]] = {hand_id: [] for hand_id in batch}
        cursor.execute(player_query, parameters)
        for hand_id, player_id in cursor.fetchall():
            players[hand_id].append(player_id)
        cursor.execute(action_query, parameters)
        for hand_id, *action in cursor.fetchall():
            actions[hand_id].append(action)
        for hand_id in batch:
            people = players[hand_id]
            problem = (
                "missing_or_duplicate_player_rows"
                if not people or len(set(people)) != len(people)
                else _action_problem(actions[hand_id], people)
            )
            if problem:
                problems[hand_id] = problem
    return problems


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
    problems = _source_problems(db, ids) if any(version != RULES[name].version for name, version in recorded) else {}
    findings = []
    for name, version in recorded:
        if version == RULES[name].version:
            continue
        for hand_id in ids:
            problem = problems.get(hand_id)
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
