"""Conservative, opt-in coordination of historical statistical repairs.

The family-specific rederiver must establish complete source evidence. A
present action stream alone never proves that a hand can be repaired.
No importer, startup migration or UI invokes this module automatically.
"""

import re
import sqlite3
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from itertools import islice
from types import MappingProxyType, SimpleNamespace
from typing import Any, Literal, Protocol

from fpdb_3_legacy.dialects import MYSQL, PGSQL, SQLITE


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

Assessment = Literal[
    "unchanged",
    "repairable",
    "replay_required",
    "reimport_required",
    "unsupported",
    "insufficient_evidence",
]
Assessor = Callable[[Any, int, Rule], Assessment]
BatchAssessor = Callable[[Any, tuple[int, ...], tuple[Rule, ...]], Mapping[tuple[str, int], Assessment]]
_ASSESSMENTS = {
    "unchanged",
    "repairable",
    "replay_required",
    "reimport_required",
    "unsupported",
    "insufficient_evidence",
}


class _ReadOnlyCursor:
    """Restrict assessment callbacks to read queries on the supplied connection."""

    def __init__(self, cursor: Any):
        self._cursor = cursor

    def execute(self, statement: str, *args: Any) -> "_ReadOnlyCursor":
        sql = statement.strip()
        if not re.match(r"^SELECT\b", sql, re.IGNORECASE) or re.search(
            r";|--|/\*|#|@|\b(?:INTO|FOR\s+(?:UPDATE|SHARE|NO\s+KEY\s+UPDATE|KEY\s+SHARE)"
            r"|LOCK|GET_LOCK|RELEASE_LOCK|RELEASE_ALL_LOCKS|PG_ADVISORY_\w+|NEXTVAL|SETVAL"
            r"|DBLINK\w*|LOAD_EXTENSION|WRITEFILE)\b", sql, re.IGNORECASE
        ):
            raise ValueError("Statistical preview permits read-only SELECT statements")
        # The connection also enforces read-only transactions in _read_only_view.
        self._cursor.execute(statement, *args)  # nosec B608  # nosemgrep
        return self

    def fetchone(self) -> Any:
        return self._cursor.fetchone()

    @property
    def description(self) -> Any:
        return self._cursor.description

    def fetchall(self) -> Any:
        return self._cursor.fetchall()

    def fetchmany(self, size: int) -> Any:
        return self._cursor.fetchmany(size)

    def close(self) -> None:
        self._cursor.close()


class _ReadOnlyDatabase:
    def __init__(self, get_cursor: Callable, placeholder: str):
        self._get_cursor = get_cursor
        self.sql = SimpleNamespace(query=MappingProxyType({"placeholder": placeholder}))

    def get_cursor(self) -> _ReadOnlyCursor:
        return _ReadOnlyCursor(self._get_cursor())


@contextmanager
def _read_only_view(db: Any) -> Iterator[_ReadOnlyDatabase]:
    """Enforce database read-only mode for assessment, restoring it afterwards.

    Assessor Python and database functions with external side effects remain
    trusted. Read-only transactions protect persistent tables, not arbitrary
    external resources or a hostile Python callback.
    """
    placeholder = db.sql.query["placeholder"]
    connection = getattr(db, "connection", None)
    backend = getattr(db, "backend", None)
    if isinstance(connection, sqlite3.Connection) or backend == SQLITE:
        cursor = db.get_cursor()
        cursor.execute("PRAGMA query_only")
        previous = bool(cursor.fetchone()[0])
        cursor.execute("PRAGMA query_only = ON")
        try:
            yield _ReadOnlyDatabase(db.get_cursor, placeholder)
        finally:
            cursor.execute("PRAGMA query_only = ON" if previous else "PRAGMA query_only = OFF")
    elif backend == PGSQL:
        # A savepoint restores the transaction setting without ending the
        # enclosing repair transaction or releasing its maintenance lock.
        cursor = db.get_cursor()
        cursor.execute("SAVEPOINT statistical_preview_guard")
        try:
            cursor.execute("SET LOCAL transaction_read_only = on")
            yield _ReadOnlyDatabase(db.get_cursor, placeholder)
        finally:
            cursor.execute("ROLLBACK TO SAVEPOINT statistical_preview_guard")
            cursor.execute("RELEASE SAVEPOINT statistical_preview_guard")
    elif backend == MYSQL:
        # MySQL cannot switch an active transaction to read-only. Use a
        # dedicated read-only worker transaction, before repair writes begin.
        # The maintenance lock must also exclude outside writers.
        with db.worker_connection() as worker:
            if worker is None:
                raise RuntimeError("A dedicated read-only preview connection is required")
            cursor = worker.cursor()
            cursor.execute("START TRANSACTION READ ONLY")
            try:
                yield _ReadOnlyDatabase(worker.cursor, placeholder)
            finally:
                worker.rollback()
    else:
        raise ValueError("Unsupported database for read-only statistical assessment")


class MaintenanceLock(Protocol):
    """An exclusive database lock that can verify its ownership."""

    def __enter__(self) -> object: ...

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool | None: ...

    def assert_held(self, db: Any) -> None: ...


class SQLiteMaintenanceLock(AbstractContextManager):
    """Reserve the SQLite write lock for the entire repair transaction.

    Other backends require their own verified maintenance lock. A generic
    process lock alone does not exclude other database writers.
    """

    def __init__(self, db: Any):
        self.db = db
        self._held = False

    def __enter__(self) -> "SQLiteMaintenanceLock":
        connection = self.db.connection
        if not isinstance(connection, sqlite3.Connection) and getattr(self.db, "backend", None) != SQLITE:
            raise ValueError("SQLite maintenance lock requires a SQLite connection")
        if self._held or connection.in_transaction or getattr(self.db, "_in_transaction", 0):
            raise RuntimeError("Statistical repair requires an independent transaction")
        connection.execute("BEGIN IMMEDIATE")
        self._held = True
        return self

    def assert_held(self, db: Any) -> None:
        if db is not self.db or not self._held or not self.db.connection.in_transaction:
            raise RuntimeError("Statistical repair maintenance lock is not held")

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        try:
            # A transaction left open by an interrupted setup must not leak.
            if self._held and self.db.connection.in_transaction:
                self.db.connection.rollback()
        finally:
            self._held = False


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


@dataclass(frozen=True)
class WorkEvidence:
    """Latest assessment for one rule and hand, with its evaluated rule version."""

    rule: str
    hand_id: int
    version: int
    state: Literal["ready", "pending", "failed", "excluded"]
    reason: str


def _valid_work_evidence(item, key, scope, latest):
    valid_id = isinstance(item.hand_id, int) and not isinstance(item.hand_id, bool)
    valid_version = isinstance(item.version, int) and not isinstance(item.version, bool) and item.version >= 1
    valid_reason = isinstance(item.reason, str) and bool(item.reason.strip())
    return (valid_id and valid_version and valid_reason and key in scope and key not in latest
            and item.state in ("ready", "pending", "failed", "excluded"))


def summarize_work(
    requested: Iterable[tuple[str, int]],
    versions: Mapping[str, int],
    evidence: Iterable[WorkEvidence],
) -> dict:
    """Count work at rule/hand grain. Missing evidence remains pending.

    Evidence for a different version is stale, regardless of its prior state.
    Callers supply only the latest evidence per pair, so retries cannot inflate
    the denominator. Exclusion requires an explicit evaluated reason.
    """
    if not versions or any(
        name not in RULES or not isinstance(version, int) or isinstance(version, bool) or version < 1
        for name, version in versions.items()
    ):
        raise ValueError("Invalid statistical work versions")
    scope = set()
    for rule, hand_id in requested:
        key = (rule, hand_id)
        if rule not in versions or not isinstance(hand_id, int) or isinstance(hand_id, bool) or key in scope:
            raise ValueError("Invalid or repeated statistical work item")
        scope.add(key)
    latest = {}
    for item in evidence:
        key = (item.rule, item.hand_id)
        if not _valid_work_evidence(item, key, scope, latest):
            raise ValueError("Invalid or repeated statistical work evidence")
        latest[key] = item
    states = ("ready", "pending", "failed", "stale", "excluded")
    by_rule = {rule: dict.fromkeys(states, 0) for rule in sorted(versions)}
    for key in scope:
        item = latest.get(key)
        state = "pending" if item is None else "stale" if item.version != versions[key[0]] else item.state
        by_rule[key[0]][state] += 1
    return {
        "grain": "rule_hand",
        "versions": dict(sorted(versions.items())),
        "total": len(scope),
        "counts": {state: sum(counts[state] for counts in by_rule.values()) for state in states},
        "by_rule": by_rule,
    }


@dataclass(frozen=True)
class StoredRuleStatus:
    name: str
    expected: int
    recorded: int | None
    state: Literal["current", "older", "newer", "unknown", "invalid"]


def _parse_rule_version(raw: Any) -> int:
    text = str(raw)
    if not re.fullmatch(r"[0-9]{1,18}", text):
        raise ValueError("Invalid statistical rule version")
    return int(text)


def stored_rule_statuses(db: Any) -> tuple[StoredRuleStatus, ...]:
    """Read persisted counter versions without creating or changing metadata."""
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT name, value FROM AnalyticsMeta")
        values = dict(cursor.fetchall())
    finally:
        cursor.close()
    result = []
    for name, rule in RULES.items():
        raw = values.get(f"statistical_rule_{name}")
        version = None
        state: Literal["current", "older", "newer", "unknown", "invalid"]
        if raw is None:
            state = "unknown"
        else:
            try:
                version = _parse_rule_version(raw)
            except ValueError:
                state = "invalid"
            else:
                state = "current" if version == rule.version else "older" if version < rule.version else "newer"
        result.append(StoredRuleStatus(name, rule.version, version, state))
    return tuple(result)


def _read_versions(db: Any) -> dict[str, int]:
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT name, value FROM AnalyticsMeta")
        return {str(name): _parse_rule_version(value) for name, value in cursor.fetchall()
                if str(name).startswith("statistical_rule_")}
    finally:
        cursor.close()


def stale_rules(db: Any, rules: Iterable[str]) -> tuple[str, ...]:
    """Return rules whose persisted version cannot be combined with current data."""
    names = tuple(sorted(set(rules)))
    if any(name not in RULES for name in names):
        raise ValueError("Unknown statistical rule")
    versions = _read_versions(db)
    return tuple(name for name in names if versions.get(f"statistical_rule_{name}") != RULES[name].version)


_SOURCE_BATCH_SIZE = 512

# Parameterized statements stay below SQLite's conservative 999-variable limit.
_BATCH_PARAMETERS = ", ".join("?" for _ in range(_SOURCE_BATCH_SIZE))
# Only a fixed number of placeholders is interpolated. IDs are always bound.
_PLAYER_QUERY = "SELECT handId, playerId FROM HandsPlayers WHERE handId IN (" + _BATCH_PARAMETERS + ")"  # nosec B608  # nosemgrep
_ACTION_QUERY = (
    "SELECT ha.handId, ha.actionNo, ha.streetActionNo, ha.street, ha.playerId, "
    "CASE WHEN a.name IS NULL AND ha.actionId = 17 THEN 'cashout' ELSE a.name END, ha.amount, ha.raiseTo "
    "FROM HandsActions ha LEFT JOIN Actions a ON ha.actionId = a.id WHERE ha.handId IN ("
    + _BATCH_PARAMETERS  # nosec B608  # nosemgrep
    + ") ORDER BY ha.handId, ha.actionNo"
)
_SOURCE_QUERIES = {
    "?": (_PLAYER_QUERY, _ACTION_QUERY),
    "%s": (_PLAYER_QUERY.replace("?", "%s"), _ACTION_QUERY.replace("?", "%s")),
}


def _valid_action_identity(street_no: Any, street: Any, player: Any, action_name: Any, players: list[int]) -> bool:
    valid_index = isinstance(street_no, int) and not isinstance(street_no, bool) and street_no >= 1
    valid_street = isinstance(street, int) and not isinstance(street, bool) and street >= -1
    return (
        valid_index
        and valid_street
        and isinstance(player, int)
        and not isinstance(player, bool)
        and player in players
        and isinstance(action_name, str)
        and bool(action_name.strip())
    )


def _wager_problem(action_name: str, amount: Any, raise_to: Any) -> str | None:
    for value in (amount, raise_to):
        if value is not None:
            try:
                number = Decimal(str(value))
            except (InvalidOperation, ValueError):
                return "invalid_wager_amount"
            if not number.is_finite() or number < 0:
                return "invalid_wager_amount"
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
        cursor.execute(player_query, parameters)  # nosec B608  # nosemgrep
        for hand_id, player_id in cursor.fetchall():
            players[hand_id].append(player_id)
        cursor.execute(action_query, parameters)  # nosec B608  # nosemgrep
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


def _preview_versions(db: Any, rules: Iterable[str]) -> tuple[tuple[str, int | None], ...]:
    names = tuple(sorted(set(rules)))
    if not names or any(name not in RULES for name in names):
        raise ValueError("Unknown or empty statistical rule selection")
    versions = _read_versions(db)
    recorded = tuple((name, versions.get(f"statistical_rule_{name}")) for name in names)
    if any(version is not None and version > RULES[name].version for name, version in recorded):
        raise ValueError("A newer statistical rule version is recorded")
    return recorded


def _hand_batches(db: Any, hand_ids: Iterable[int] | None) -> Iterator[tuple[int, ...]]:
    if hand_ids is not None:
        iterator = iter(hand_ids)
        previous = None
        while batch := tuple(islice(iterator, _SOURCE_BATCH_SIZE)):
            for hand_id in batch:
                if not isinstance(hand_id, int) or isinstance(hand_id, bool) or (previous is not None and hand_id <= previous):
                    raise ValueError("Streaming hand IDs must be unique and increasing")
                previous = hand_id
            yield batch
        return
    ph = db.sql.query["placeholder"]
    if ph not in _SOURCE_QUERIES:
        raise ValueError("Unsupported database placeholder")
    cursor = db.get_cursor()
    previous = None
    queries = {
        "?": (
            "SELECT id FROM Hands ORDER BY id LIMIT ?",
            "SELECT id FROM Hands WHERE id > ? ORDER BY id LIMIT ?",
        ),
        "%s": (
            "SELECT id FROM Hands ORDER BY id LIMIT %s",
            "SELECT id FROM Hands WHERE id > %s ORDER BY id LIMIT %s",
        ),
    }[ph]
    while True:
        if previous is None:
            cursor.execute(queries[0], (_SOURCE_BATCH_SIZE,))
        else:
            cursor.execute(queries[1], (previous, _SOURCE_BATCH_SIZE))
        batch = tuple(int(row[0]) for row in cursor.fetchall())
        if not batch:
            return
        yield batch
        previous = batch[-1]


def _preview_batches(
    db: Any,
    recorded: tuple[tuple[str, int | None], ...],
    hand_ids: Iterable[int] | None,
    assess: Assessor | None,
    assess_batch: BatchAssessor | None,
) -> Iterator[Preview]:
    if assess is not None and assess_batch is not None:
        raise ValueError("Choose either a single-hand or batch assessor")
    stale = tuple(RULES[name] for name, version in recorded if version != RULES[name].version)
    if not stale:
        return
    for batch in _hand_batches(db, hand_ids):
        problems = _source_problems(db, batch)
        if assess is None and assess_batch is None:
            findings = _assess_page(None, batch, stale, problems, assess, assess_batch)
        else:
            with _read_only_view(db) as readonly:
                findings = _assess_page(readonly, batch, stale, problems, assess, assess_batch)
        yield Preview(recorded, findings, hand_ids is None)


def _assess_page(
    readonly: _ReadOnlyDatabase | None,
    batch: tuple[int, ...],
    stale: tuple[Rule, ...],
    problems: dict[int, str],
    assess: Assessor | None,
    assess_batch: BatchAssessor | None,
) -> tuple[Finding, ...]:
    valid = tuple(hand_id for hand_id in batch if hand_id not in problems)
    assessments = None
    if assess_batch is not None and valid:
        assessments = assess_batch(readonly, valid, stale)
        expected_keys = {(rule.name, hand_id) for rule in stale for hand_id in valid}
        if set(assessments) != expected_keys or any(s not in _ASSESSMENTS for s in assessments.values()):
            raise ValueError("Invalid or incomplete batch statistical repair assessment")
    findings = []
    for rule in stale:
        for hand_id in batch:
            problem = problems.get(hand_id)
            if problem:
                findings.append(Finding(rule.name, hand_id, "reimport_required", problem))
            elif assessments is not None or assess is not None:
                if assessments is not None:
                    status = assessments[(rule.name, hand_id)]
                else:
                    if assess is None:
                        raise ValueError("A statistical repair assessor is required")
                    status = assess(readonly, hand_id, rule)
                if status not in _ASSESSMENTS:
                    raise ValueError("Invalid statistical repair assessment")
                findings.append(Finding(rule.name, hand_id, status, "verified_assessment"))
            else:
                findings.append(Finding(rule.name, hand_id, "replay_required", "source_completeness_unverified"))
    return tuple(findings)


def preview_batches(
    db: Any,
    rules: Iterable[str],
    hand_ids: Iterable[int] | None = None,
    *,
    assess_batch: BatchAssessor | None = None,
) -> Iterator[Preview]:
    """Stream bounded, read-only preview pages. Explicit IDs must be increasing.

    The batch assessor receives one read-only connection facade and all stale
    rules for the valid IDs in the page. It must return every requested pair.
    """
    recorded = _preview_versions(db, rules)
    yield from _preview_batches(db, recorded, hand_ids, None, assess_batch)


def preview(
    db: Any,
    rules: Iterable[str],
    hand_ids: Iterable[int] | None = None,
    *,
    assess: Assessor | None = None,
    assess_batch: BatchAssessor | None = None,
) -> Preview:
    """Materialize a preview for small plans. Use preview_batches for large ones.

    The legacy single-hand assessor remains available for compatibility.
    Batch assessors avoid repeated queries for each hand and rule.
    """
    recorded = _preview_versions(db, rules)
    ids = None if hand_ids is None else tuple(sorted(set(hand_ids)))
    findings: list[Finding] = []
    for page in _preview_batches(db, recorded, ids, assess, assess_batch):
        findings.extend(page.findings)
    return Preview(recorded, tuple(sorted(findings, key=lambda f: (f.rule, f.hand_id))), hand_ids is None)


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
    """Historical writes are disabled until production safeguards are certified."""
    raise RuntimeError("Production statistical repair is disabled pending certified safeguards")
