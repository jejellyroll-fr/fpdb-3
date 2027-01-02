"""Additive storage for room-scoped source identifiers (#1613).

This module does not activate opaque IDs in importers. Schema installation is an
explicit migration step. Callers own transactions and must roll back and retry
after a concurrent uniqueness violation or a retryable transaction conflict.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_from_legacy

IdentityKind = Literal["hand", "tournament"]
Backend = Literal["sqlite", "postgresql", "mysql", "mariadb"]


class ExternalIdentityConflict(ValueError):
    """An external key is already associated with a different source or record."""


@dataclass(frozen=True)
class ExternalIdentity:  # pylint: disable=too-many-instance-attributes
    """Immutable source identity, scope and provenance."""
    kind: IdentityKind
    site_id: int
    format_name: str
    token: str
    scope: str = ""
    comparison: str | None = None
    hero_seat: int | None = None  # Public hand databases distinguish the hero seat.
    derived: bool = False  # Reconstructed from a legacy number.

    def key(self) -> tuple[int, bytes, bytes, bytes, int]:
        if self.kind not in ("hand", "tournament") or not _integer(self.site_id) or not 0 < self.site_id < 2**31:
            raise ValueError("Invalid external identity scope")
        if self.hero_seat is not None and (
            self.kind != "hand" or not _integer(self.hero_seat) or not 0 <= self.hero_seat <= 32767
        ):
            raise ValueError("Invalid external hero seat")
        format_key = _encoded(self.format_name, 64, required=True)
        scope_key = _encoded(self.scope, 128)
        _encoded(self.token, 512, required=True)
        comparison = self.token if self.comparison is None else self.comparison
        if self.format_name == "phenom-hex12":
            if not re.fullmatch(r"[0-9a-fA-F]{12}", self.token):
                raise ValueError("Invalid Phenom token")
            canonical = self.token.lower()
            if self.comparison is not None and self.comparison != canonical:
                raise ValueError("Invalid Phenom comparison key")
            comparison = canonical
        comparison_key = _encoded(comparison, 512, required=True)
        return self.site_id, format_key, scope_key, comparison_key, -1 if self.hero_seat is None else self.hero_seat


def _integer(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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


def schema_statements(backend: str) -> tuple[str, ...]:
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
    definitions: tuple[tuple[IdentityKind, str, str, str], ...] = (
        ("hand", "handId", hand_id, "Hands"),
        ("tournament", "tourneyId", tourney_id, "Tourneys"),
    )
    for kind, owner, owner_type, root in definitions:
        table = _table(kind)
        statements.append(
            f"CREATE TABLE {table} ("
            f"{owner} {owner_type} NOT NULL, siteId INTEGER NOT NULL, "
            f"formatKey {fmt} NOT NULL, scopeKey {scope} NOT NULL, "
            f"comparisonKey {comparison} NOT NULL, sourceToken {raw} NOT NULL, heroSeat INTEGER NOT NULL, "
            f"sourceDerived SMALLINT NOT NULL, "
            f"UNIQUE (siteId, formatKey, scopeKey, comparisonKey, heroSeat), "
            f"UNIQUE (siteId, formatKey, scopeKey, sourceToken, heroSeat), "
            f"FOREIGN KEY ({owner}) REFERENCES {root}(id)){suffix}"
        )
        # InnoDB creates the required foreign-key index automatically.
        if backend not in ("mysql", "mariadb"):
            statements.append(f"CREATE INDEX {table}Owner ON {table} ({owner})")
    return tuple(statements)


_LOOKUP = {
    "hand": "SELECT handId, sourceToken, sourceDerived FROM HandExternalIds WHERE siteId=? AND formatKey=? AND scopeKey=? AND comparisonKey=? AND heroSeat=?",
    "tournament": "SELECT tourneyId, sourceToken, sourceDerived FROM TourneyExternalIds WHERE siteId=? AND formatKey=? AND scopeKey=? AND comparisonKey=? AND heroSeat=?",
}
_RAW_LOOKUP = {
    "hand": "SELECT handId, comparisonKey FROM HandExternalIds WHERE siteId=? AND formatKey=? AND scopeKey=? AND sourceToken=? AND heroSeat=?",
    "tournament": "SELECT tourneyId, comparisonKey FROM TourneyExternalIds WHERE siteId=? AND formatKey=? AND scopeKey=? AND sourceToken=? AND heroSeat=?",
}
_OWNED = {
    "hand": "SELECT siteId, formatKey, scopeKey, comparisonKey, sourceToken, heroSeat, sourceDerived FROM HandExternalIds WHERE handId=? ORDER BY siteId, formatKey, scopeKey, comparisonKey, heroSeat",
    "tournament": "SELECT siteId, formatKey, scopeKey, comparisonKey, sourceToken, heroSeat, sourceDerived FROM TourneyExternalIds WHERE tourneyId=? ORDER BY siteId, formatKey, scopeKey, comparisonKey, heroSeat",
}
_INSERT = {
    "hand": "INSERT INTO HandExternalIds (handId, siteId, formatKey, scopeKey, comparisonKey, heroSeat, sourceToken, sourceDerived) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
    "tournament": "INSERT INTO TourneyExternalIds (tourneyId, siteId, formatKey, scopeKey, comparisonKey, heroSeat, sourceToken, sourceDerived) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
}


class ExternalIdentityStore:
    """Look up and bind exact external keys using a caller-owned connection."""

    def __init__(self, connection, backend: Backend, *, read_only: bool = False):
        if backend not in ("sqlite", "postgresql", "mysql", "mariadb"):
            raise ValueError("Unsupported external identity backend")
        if backend == "sqlite" and not read_only and not connection.execute("PRAGMA foreign_keys").fetchone()[0]:
            raise ValueError("SQLite foreign keys must be enabled")
        self.connection = connection
        self.backend = backend
        self.read_only = read_only
        self.placeholder = "?" if backend == "sqlite" else "%s"

    def _query(self, sql: str, values: tuple):
        cursor = self.connection.cursor()
        try:
            cursor.execute(sql.replace("?", self.placeholder), values)
            return cursor.fetchall()
        finally:
            cursor.close()

    def lookup(self, identity: ExternalIdentity) -> int | None:
        match = self.lookup_with_provenance(identity)
        return None if match is None else match[0]

    def lookup_with_provenance(self, identity: ExternalIdentity) -> tuple[int, bool] | None:
        """Return the owner and provenance for this exact source key only."""
        key = identity.key()
        rows = self._query(_LOOKUP[identity.kind], key)
        if not rows:
            return None
        owner, raw, derived = rows[0]
        stored = bytes(raw)
        supplied = identity.token.encode("utf-8")
        if stored != supplied and not (identity.format_name == "phenom-hex12" and stored.lower() == supplied.lower()):
            raise ExternalIdentityConflict("External comparison key has a different source token")
        if derived not in (0, 1):
            raise ExternalIdentityConflict("External source has invalid provenance")
        return int(owner), bool(derived)

    def for_owner(self, kind: IdentityKind, owner_id: int) -> tuple[ExternalIdentity, ...]:
        """Return source tokens and their provenance for export."""
        _table(kind)
        if not _integer(owner_id) or owner_id <= 0:
            raise ValueError("Invalid internal identity")
        rows = self._query(_OWNED[kind], (owner_id,))
        result = []
        for site, fmt, scope, comparison, raw, seat, derived in rows:
            try:
                if derived not in (0, 1) or not _integer(seat) or seat < -1:
                    raise ValueError("Invalid stored provenance or seat")
                token = bytes(raw).decode("utf-8")
                key = bytes(comparison).decode("utf-8")
                identity = ExternalIdentity(
                    kind,
                    int(site),
                    bytes(fmt).decode("utf-8"),
                    token,
                    bytes(scope).decode("utf-8"),
                    None if key == token or (bytes(fmt) == b"phenom-hex12" and key == token.lower()) else key,
                    None if seat == -1 else int(seat),
                    bool(derived),
                )
                if identity.key() != (int(site), bytes(fmt), bytes(scope), bytes(comparison), int(seat)):
                    raise ValueError("Stored comparison differs from source identity")
            except (TypeError, ValueError, OverflowError) as exc:
                raise ExternalIdentityConflict("Invalid stored external identity") from exc
            result.append(identity)
        return tuple(result)

    def bind(self, identity: ExternalIdentity, owner_id: int) -> None:
        if self.read_only:
            raise ValueError("External identity store is read-only")
        if not _integer(owner_id) or owner_id <= 0:
            raise ValueError("Invalid internal identity")
        existing = self.lookup(identity)
        if existing is not None:
            if existing != owner_id:
                raise ExternalIdentityConflict("External key belongs to a different record")
            return
        site, fmt, scope, comparison, seat = identity.key()
        raw = identity.token.encode("utf-8")
        raw_matches = self._query(_RAW_LOOKUP[identity.kind], (site, fmt, scope, raw, seat))
        if raw_matches:
            raw_owner, raw_comparison = raw_matches[0]
            if bytes(raw_comparison) != comparison:
                raise ExternalIdentityConflict("Source token has a different comparison key")
            if int(raw_owner) != owner_id:
                raise ExternalIdentityConflict("External key belongs to a different record")
            return
        cursor = self.connection.cursor()
        try:
            cursor.execute(
                _INSERT[identity.kind].replace("?", self.placeholder),
                (owner_id, site, fmt, scope, comparison, seat, raw, int(identity.derived)),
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
        store.bind(
            ExternalIdentity("hand", site_id, "phenom-hex12", token, hero_seat=row.hero_seat, derived=True), row.hand_id
        )
    return len(rows)
