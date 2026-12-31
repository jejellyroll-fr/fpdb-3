"""Plan lossless Poker Mavens identities for the legacy numeric database.

The importer must hold the hand admission lock and a transaction from planning
through binding. A numeric projection is never evidence of source identity.
"""

import hashlib
import json
import re
from dataclasses import dataclass
from typing import cast

from fpdb_3_legacy.external_identity_store import (
    Backend,
    ExternalIdentity,
    ExternalIdentityConflict,
    ExternalIdentityStore,
    IdentityKind,
)

_ROOTS = {
    "hand": "SELECT h.id FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId WHERE g.siteId=? AND h.siteHandNo=?",
    "tournament": (
        "SELECT t.id FROM Tourneys t JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
        "WHERE tt.siteId=? AND t.siteTourneyNo=?"
    ),
}


def _legacy_number(identity):
    site, fmt, scope, comparison, seat = identity.key()
    payload = json.dumps(
        [identity.kind, site, fmt.decode(), scope.decode(), comparison.decode(), seat],
        ensure_ascii=True, separators=(",", ":"),
    ).encode("ascii")
    digest = hashlib.blake2b(payload, digest_size=8, person=b"fpdb-pm-id-v1").digest()
    return (int.from_bytes(digest, "big") & ((1 << 63) - 1)) or 1


def _scoped_identity(kind, site_id, format_name, token, scope_parts):
    # The indexed scope is fixed-width. Keep the complete source context in
    # the stored token so a digest collision is detected and export is lossless.
    scope_text = json.dumps(scope_parts, ensure_ascii=False, separators=(",", ":"))
    scope = hashlib.sha256(scope_text.encode("utf-8")).hexdigest()
    source = json.dumps([token, scope_parts], ensure_ascii=False, separators=(",", ":"))
    identity = ExternalIdentity(kind, site_id, format_name, source, scope=scope, comparison=token)
    identity.key()  # Validate the store's source-token limit before planning.
    return identity


def _identities(header, site_id, server_scope):
    if not re.fullmatch(r"[0-9]+-[0-9]+", header.hand_number, re.ASCII):
        raise ValueError("Invalid Poker Mavens hand number")
    if not header.tournament or not re.fullmatch(r"[0-9]+", header.tournament, re.ASCII):
        raise ValueError("Poker Mavens tournament run identity is required")
    if not isinstance(server_scope, str) or not server_scope.strip() or not header.host.strip():
        raise ValueError("An explicit Poker Mavens server scope and host are required")
    return (
        _scoped_identity("hand", site_id, "poker-mavens-hand", header.hand_number,
                         [server_scope, header.host, header.tournament]),
        _scoped_identity("tournament", site_id, "poker-mavens-tournament", header.tournament,
                         [server_scope, header.host]),
    )


@dataclass(frozen=True)
class MavensIdentity:
    source: ExternalIdentity
    number: int
    owner_id: int | None


class MavensIdentityPlanner:
    """Reserve numeric projections in one locked import transaction."""

    def __init__(self, store: ExternalIdentityStore, site_id: int, *, server_scope: str):
        self.store = store
        self.site_id = site_id
        self.server_scope = server_scope
        self.reserved: dict[tuple[str, int], ExternalIdentity] = {}
        cursor = store.connection.cursor()
        try:
            query = "SELECT name FROM Sites WHERE id=?" if store.placeholder == "?" else "SELECT name FROM Sites WHERE id=%s"
            cursor.execute(query, (site_id,))
            row = cursor.fetchone()
        finally:
            cursor.close()
        if row is None or row[0] != "PokerMavens":
            raise ExternalIdentityConflict("Poker Mavens site registration does not match")

    def _root(self, kind, number):
        cursor = self.store.connection.cursor()
        try:
            cursor.execute(_ROOTS[kind].replace("?", self.store.placeholder), (self.site_id, number))
            rows = cursor.fetchmany(2)
        finally:
            cursor.close()
        if len(rows) > 1:
            raise ExternalIdentityConflict("Ambiguous numeric Poker Mavens identity")
        return int(rows[0][0]) if rows else None

    def plan(self, header) -> tuple[MavensIdentity, MavensIdentity]:
        """Check both roots before creating any player or tournament rows."""
        identities = _identities(header, self.site_id, self.server_scope)
        return tuple(self._plan(identity) for identity in identities)

    def _plan(self, identity):
        number = _legacy_number(identity)
        key = identity.kind, number
        if key in self.reserved and self.reserved[key] != identity:
            raise ExternalIdentityConflict("Poker Mavens numeric projection collision")
        owner = self.store.lookup(identity)
        root = self._root(identity.kind, number)
        if owner != root:
            raise ExternalIdentityConflict("Poker Mavens source and numeric root disagree")
        self.reserved[key] = identity
        return MavensIdentity(identity, number, owner)

    def bind(self, planned: MavensIdentity, owner_id: int) -> None:
        """Bind only after the caller has inserted the matching root."""
        key = planned.source.kind, planned.number
        if self.reserved.get(key) != planned.source or self._root(*key) != owner_id:
            raise ExternalIdentityConflict("Poker Mavens root does not match planned identity")
        self.store.bind(planned.source, owner_id)


def _source_token(identity, scope_count):
    """Recover the displayed token after verifying the stored scope envelope."""
    try:
        token, parts = json.loads(identity.token)
        if (not isinstance(token, str) or not isinstance(parts, list) or len(parts) != scope_count
                or not all(isinstance(part, str) and part for part in parts)):
            raise ValueError
        scope_text = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
        if token != identity.comparison or hashlib.sha256(scope_text.encode("utf-8")).hexdigest() != identity.scope:
            raise ValueError
    except (ValueError, TypeError) as exc:
        raise ExternalIdentityConflict("Invalid Poker Mavens source identity envelope") from exc
    return token


def restore_mavens_identities(db, hand, hand_id, site_id):
    """Restore source identifiers for display and export after a database read."""
    cursor = db.get_cursor()
    try:
        query = "SELECT tourneyId FROM Hands WHERE id=?" if db.sql.query["placeholder"] == "?" else "SELECT tourneyId FROM Hands WHERE id=%s"
        cursor.execute(query, (hand_id,))
        row = cursor.fetchone()
    finally:
        cursor.close()
    if not row or row[0] is None:
        raise ExternalIdentityConflict("Poker Mavens hand has no tournament root")
    backend = cast(Backend, {db.SQLITE: "sqlite", db.PGSQL: "postgresql", db.MYSQL_INNODB: "mysql"}[db.backend])
    store = ExternalIdentityStore(db.connection, backend, read_only=True)
    identities = []
    owners: tuple[tuple[IdentityKind, int, str], ...] = (
        ("hand", hand_id, "poker-mavens-hand"),
        ("tournament", int(row[0]), "poker-mavens-tournament"),
    )
    for kind, owner, fmt in owners:
        matches = [i for i in store.for_owner(kind, owner) if i.site_id == site_id and i.format_name == fmt]
        if len(matches) != 1:
            raise ExternalIdentityConflict("Poker Mavens source identity is missing or ambiguous")
        identities.append(matches[0])
    hand.source_hand_identity, hand.source_tournament_identity = identities
    hand.handid = _source_token(identities[0], 3)
    hand.tourNo = _source_token(identities[1], 2)
