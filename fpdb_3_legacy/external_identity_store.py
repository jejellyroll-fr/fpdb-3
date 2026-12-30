"""Additive storage for room-scoped source identifiers (#1613).

This module does not activate opaque IDs in importers. Schema installation is an
explicit migration step. Callers own transactions and must roll back and retry
after a concurrent uniqueness violation.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_from_legacy

IdentityKind = Literal["hand", "tournament"]
Backend = Literal["sqlite", "postgresql", "mysql", "mariadb"]


class ExternalIdentityConflict(ValueError):
    """An external key is already associated with a different source or record."""


@dataclass(frozen=True)
class ExternalIdentity:
    kind: IdentityKind
    site_id: int
    format_name: str
    token: str
    scope: str = ""
    comparison: str | None = None
    hero_seat: int | None = None  # Public hand databases distinguish the hero seat.

    def key(self) -> tuple[int, bytes, bytes, bytes, int]:
        if self.kind not in ("hand", "tournament") or type(self.site_id) is not int or not 0 < self.site_id < 2**31:
            raise ValueError("Invalid external identity scope")
        if self.hero_seat is not None and (
            self.kind != "hand" or type(self.hero_seat) is not int or not 0 <= self.hero_seat <= 32767
        ):
            raise ValueError("Invalid external hero seat")
        format_key = _encoded(self.format_name, 64, required=True)
        scope_key = _encoded(self.scope, 128)
        _encoded(self.token, 512, required=True)
        comparison_key = _encoded(self.token if self.comparison is None else self.comparison, 512, required=True)
        return self.site_id, format_key, scope_key, comparison_key, -1 if self.hero_seat is None else self.hero_seat


def _encoded(value: str, limit: int, *, required: bool = False) -> bytes:
    if not isinstance(value, str):
        raise ValueError("Invalid external identity text")
    encoded = value.encode("utf-8")
    if len(encoded) > limit or (required and not encoded):
        raise ValueError("External identity text outside storage limits")
    return encoded


def _table(kind: IdentityKind) -> str:
    if kind == "hand":
        return "HandExternalIds"
    if kind == "tournament":
        return "TourneyExternalIds"
    raise ValueError("Invalid external identity kind")


def schema_statements(backend: Backend) -> tuple[str, ...]:
    """DDL for a new installation or an explicitly managed migration.

    MySQL and MariaDB DDL commits implicitly. Run it outside import transactions.
    Existing tables must be verified by the migration runner before reuse.
    """
    if backend == "sqlite":
        binary, hand_id, tourney_id, suffix = ("BLOB",) * 4, "INTEGER", "INTEGER", ""
    elif backend == "postgresql":
        binary, hand_id, tourney_id, suffix = ("BYTEA",) * 4, "BIGINT", "INTEGER", ""
    elif backend in ("mysql", "mariadb"):
        binary = ("VARBINARY(64)", "VARBINARY(128)", "VARBINARY(512)", "VARBINARY(512)")
        hand_id, tourney_id, suffix = "BIGINT UNSIGNED", "INT UNSIGNED", " ENGINE=INNODB"
    else:
        raise ValueError("Unsupported external identity backend")
    fmt, scope, comparison, raw = binary
    statements = []
    for kind, owner, owner_type, root in (
        ("hand", "handId", hand_id, "Hands"),
        ("tournament", "tourneyId", tourney_id, "Tourneys"),
    ):
        table = _table(kind)
        statements.append(
            f"CREATE TABLE {table} ("
            f"{owner} {owner_type} NOT NULL, siteId INTEGER NOT NULL, "
            f"formatKey {fmt} NOT NULL, scopeKey {scope} NOT NULL, "
            f"comparisonKey {comparison} NOT NULL, sourceToken {raw} NOT NULL, heroSeat INTEGER NOT NULL, "
            f"UNIQUE (siteId, formatKey, scopeKey, comparisonKey, heroSeat), "
            f"FOREIGN KEY ({owner}) REFERENCES {root}(id)){suffix}"
        )
        statements.append(f"CREATE INDEX {table}Owner ON {table} ({owner})")
    return tuple(statements)


class ExternalIdentityStore:
    """Look up and bind exact external keys using a caller-owned connection."""

    def __init__(self, connection, backend: Backend):
        if backend not in ("sqlite", "postgresql", "mysql", "mariadb"):
            raise ValueError("Unsupported external identity backend")
        if backend == "sqlite" and not connection.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise ValueError("SQLite foreign keys must be enabled")
        self.connection = connection
        self.placeholder = "?" if backend == "sqlite" else "%s"

    def lookup(self, identity: ExternalIdentity) -> int | None:
        key = identity.key()
        table = _table(identity.kind)
        owner = "handId" if identity.kind == "hand" else "tourneyId"
        p = self.placeholder
        cursor = self.connection.cursor()
        try:
            cursor.execute(
                f"SELECT {owner}, sourceToken FROM {table} WHERE siteId={p} AND formatKey={p} "
                f"AND scopeKey={p} AND comparisonKey={p} AND heroSeat={p}",
                key,
            )
            row = cursor.fetchone()
        finally:
            cursor.close()
        if row is None:
            return None
        if bytes(row[1]) != identity.token.encode("utf-8"):
            raise ExternalIdentityConflict("External comparison key has a different source token")
        return int(row[0])

    def for_owner(self, kind: IdentityKind, owner_id: int) -> tuple[ExternalIdentity, ...]:
        """Return the original tokens for export without reconstructing them from keys."""
        if type(owner_id) is not int or owner_id <= 0:
            raise ValueError("Invalid internal identity")
        table = _table(kind)
        owner = "handId" if kind == "hand" else "tourneyId"
        cursor = self.connection.cursor()
        try:
            cursor.execute(
                f"SELECT siteId, formatKey, scopeKey, comparisonKey, sourceToken, heroSeat FROM {table} "
                f"WHERE {owner}={self.placeholder} ORDER BY siteId, formatKey, scopeKey, comparisonKey, heroSeat",
                (owner_id,),
            )
            rows = cursor.fetchall()
        finally:
            cursor.close()
        result = []
        for site, fmt, scope, comparison, raw, seat in rows:
            token = bytes(raw).decode("utf-8")
            key = bytes(comparison).decode("utf-8")
            result.append(
                ExternalIdentity(
                    kind,
                    int(site),
                    bytes(fmt).decode("utf-8"),
                    token,
                    bytes(scope).decode("utf-8"),
                    key if key != token else None,
                    None if seat == -1 else int(seat),
                )
            )
        return tuple(result)

    def bind(self, identity: ExternalIdentity, owner_id: int) -> None:
        if type(owner_id) is not int or owner_id <= 0:
            raise ValueError("Invalid internal identity")
        existing = self.lookup(identity)
        if existing is not None:
            if existing != owner_id:
                raise ExternalIdentityConflict("External key belongs to a different record")
            return
        table = _table(identity.kind)
        owner = "handId" if identity.kind == "hand" else "tourneyId"
        p = self.placeholder
        cursor = self.connection.cursor()
        try:
            cursor.execute(
                f"INSERT INTO {table} ({owner}, siteId, formatKey, scopeKey, comparisonKey, heroSeat, sourceToken) "
                f"VALUES ({', '.join([p] * 7)})",
                (owner_id, *identity.key(), identity.token.encode("utf-8")),
            )
        finally:
            cursor.close()


@dataclass(frozen=True)
class LegacyPhenomHand:
    hand_id: int
    legacy_number: int | str
    hero_seat: int | None = None


def backfill_phenom_hands(store: ExternalIdentityStore, site_id: int, rows: Sequence[LegacyPhenomHand]) -> int:
    """Backfill one caller-selected batch of proven fixed-width Phenom hand IDs.

    The caller must establish the format and public-seat scope before selecting
    rows. Commit the batch and its checkpoint together, or roll back on error.
    """
    if len(rows) > 1000:
        raise ValueError("External identity backfill batch exceeds 1000 rows")
    for row in rows:
        token = phenom_hand_id_from_legacy(row.legacy_number)
        store.bind(ExternalIdentity("hand", site_id, "phenom-hex12", token, hero_seat=row.hero_seat), row.hand_id)
    return len(rows)
