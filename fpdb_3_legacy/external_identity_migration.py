"""Explicit, resumable migrations for proven legacy external identifiers."""

from dataclasses import dataclass

from fpdb_3_legacy.external_identity_store import (
    ExternalIdentity,
    ExternalIdentityConflict,
    ExternalIdentityStore,
    LegacyPhenomHand,
    backfill_phenom_hands,
)
from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_from_legacy


@dataclass(frozen=True)
class PhenomBackfillBatch:
    """`done` means the current ID scan ended. Completion requires a quiescent full audit."""

    last_hand_id: int
    count: int
    done: bool


@dataclass(frozen=True)
class PhenomIdentityAudit:
    last_hand_id: int
    checked: int
    derived: int
    observed: int
    issues: tuple[tuple[int, str], ...]
    done: bool


def _require_idle(store: ExternalIdentityStore) -> None:
    """Checkpoint operations own their transaction and require a dedicated connection."""
    if store.read_only:
        raise ValueError("A writable migration connection is required")
    connection = store.connection
    if hasattr(connection, "in_transaction"):
        active = connection.in_transaction  # SQLite
    elif hasattr(connection, "info"):
        active = int(connection.info.transaction_status) != 0  # psycopg
    else:
        active = bool(connection.server_status & 1)  # PyMySQL SERVER_STATUS_IN_TRANS
    if active:
        raise ValueError("Migration requires an idle dedicated connection")


def install_phenom_checkpoint_table(store: ExternalIdentityStore) -> None:
    """Explicitly install the checkpoint table outside application transactions.

    MySQL and MariaDB commit DDL implicitly. Use a dedicated migration connection.
    No import or application startup invokes this function.
    """
    _require_idle(store)
    cursor = store.connection.cursor()
    try:
        if store.backend in ("mysql", "mariadb"):
            cursor.execute(
                "CREATE TABLE IF NOT EXISTS PhenomIdentityCheckpoints ("
                "siteId INTEGER NOT NULL, publicDb INTEGER NOT NULL, lastHandId BIGINT NOT NULL, "
                "PRIMARY KEY (siteId)) ENGINE=InnoDB"
            )
        else:
            cursor.execute(
                "CREATE TABLE IF NOT EXISTS PhenomIdentityCheckpoints ("
                "siteId INTEGER NOT NULL, publicDb INTEGER NOT NULL, lastHandId BIGINT NOT NULL, "
                "PRIMARY KEY (siteId))"
            )
        store.connection.commit()
    except Exception:
        store.connection.rollback()
        raise
    finally:
        cursor.close()


def advance_phenom_checkpoint(  # noqa: C901, PLR0912 - existing cohesive routine
    store: ExternalIdentityStore, *, site_id: int, limit: int, public_db: bool
) -> PhenomBackfillBatch:
    """Commit one proven batch and its checkpoint atomically.

    The caller must establish provenance and back up the database first.
    Failed batches roll back. A retry resumes from the last committed hand.
    Before declaring completion, stop imports and run the full read-only audit
    from ID zero against a stable database. IDs can commit out of order.
    """
    if not _integer(site_id) or not 0 < site_id < 2**31 or not isinstance(public_db, bool):
        raise ValueError("Invalid migration identity or checkpoint")
    if not _integer(limit) or not 1 <= limit <= 1000:
        raise ValueError("Invalid migration batch options")
    _require_idle(store)
    connection = store.connection
    cursor = connection.cursor()
    try:
        cursor.execute("BEGIN IMMEDIATE" if store.backend == "sqlite" else "START TRANSACTION")
        if store.backend in ("mysql", "mariadb"):
            cursor.execute(
                "INSERT INTO PhenomIdentityCheckpoints (siteId, publicDb, lastHandId) VALUES (%s, %s, 0) "
                "ON DUPLICATE KEY UPDATE lastHandId=lastHandId",
                (site_id, int(public_db)),
            )
        elif store.backend == "sqlite":
            cursor.execute(
                "INSERT INTO PhenomIdentityCheckpoints (siteId, publicDb, lastHandId) VALUES (?, ?, 0) "
                "ON CONFLICT (siteId) DO NOTHING",
                (site_id, int(public_db)),
            )
        else:
            cursor.execute(
                "INSERT INTO PhenomIdentityCheckpoints (siteId, publicDb, lastHandId) VALUES (%s, %s, 0) "
                "ON CONFLICT (siteId) DO NOTHING",
                (site_id, int(public_db)),
            )
        if store.backend == "sqlite":
            cursor.execute("SELECT lastHandId, publicDb FROM PhenomIdentityCheckpoints WHERE siteId=?", (site_id,))
        else:
            cursor.execute(
                "SELECT lastHandId, publicDb FROM PhenomIdentityCheckpoints WHERE siteId=%s FOR UPDATE", (site_id,)
            )
        after_id, checkpoint_public = cursor.fetchone()
        if bool(checkpoint_public) != public_db:
            raise ValueError("Migration database mode differs from the saved checkpoint")
        batch = backfill_phenom_cash_batch(
            store, site_id=site_id, after_id=int(after_id), limit=limit, public_db=public_db
        )
        if store.backend == "sqlite":
            cursor.execute(
                "UPDATE PhenomIdentityCheckpoints SET lastHandId=? WHERE siteId=? AND publicDb=?",
                (batch.last_hand_id, site_id, int(public_db)),
            )
        else:
            cursor.execute(
                "UPDATE PhenomIdentityCheckpoints SET lastHandId=%s WHERE siteId=%s AND publicDb=%s",
                (batch.last_hand_id, site_id, int(public_db)),
            )
        if store.backend == "sqlite":
            cursor.execute("COMMIT")
        else:
            connection.commit()
        return batch
    except Exception:
        if store.backend == "sqlite":
            if connection.in_transaction:
                cursor.execute("ROLLBACK")
        else:
            connection.rollback()
        raise
    finally:
        cursor.close()


_SITE_QUERY = {
    "?": "SELECT name FROM Sites WHERE id=?",
    "%s": "SELECT name FROM Sites WHERE id=%s",
}
_HAND_QUERY = {
    "?": ("SELECT H.id, H.siteHandNo, H.heroSeat FROM Hands H JOIN Gametypes G ON G.id=H.gametypeId "
          "WHERE G.siteId=? AND H.id>? AND G.base='draw' AND G.type='ring' "
          "AND G.category='27_3draw' AND G.limitType='fl' ORDER BY H.id LIMIT ?"),
    "%s": ("SELECT H.id, H.siteHandNo, H.heroSeat FROM Hands H JOIN Gametypes G ON G.id=H.gametypeId "
           "WHERE G.siteId=%s AND H.id>%s AND G.base='draw' AND G.type='ring' "
           "AND G.category='27_3draw' AND G.limitType='fl' ORDER BY H.id LIMIT %s"),
}


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _read_phenom_cash_batch(store, site_id, after_id, limit, public_db):
    if not _integer(site_id) or site_id <= 0 or not _integer(after_id) or after_id < 0:
        raise ValueError("Invalid migration identity or checkpoint")
    if not _integer(limit) or not 1 <= limit <= 1000 or not isinstance(public_db, bool):
        raise ValueError("Invalid migration batch options")
    cursor = store.connection.cursor()
    try:
        cursor.execute(_SITE_QUERY[store.placeholder], (site_id,))
        if cursor.fetchone() != ("Phenom",):
            raise ValueError("Migration requires the exact Phenom site")
        cursor.execute(_HAND_QUERY[store.placeholder], (site_id, after_id, limit + 1))
        rows = cursor.fetchall()
    finally:
        cursor.close()
    return rows[:limit], len(rows) <= limit


def backfill_phenom_cash_batch(
    store: ExternalIdentityStore, *, site_id: int, after_id: int, limit: int, public_db: bool
) -> PhenomBackfillBatch:
    """Bind proven 2-7 cash rows. The caller owns the transaction and checkpoint.

    The caller must establish the provenance of the selected legacy rows,
    back up the database and roll back on any error.
    """
    batch, done = _read_phenom_cash_batch(store, site_id, after_id, limit, public_db)
    if public_db and any(not _integer(seat) or not 0 <= seat <= 32767 for _, _, seat in batch):
        raise ValueError("Public database hand lacks a valid hero seat")
    hands = [LegacyPhenomHand(int(hand_id), number, seat if public_db else None) for hand_id, number, seat in batch]
    backfill_phenom_hands(store, site_id, hands)
    return PhenomBackfillBatch(int(batch[-1][0]) if batch else after_id, len(batch), done)


def audit_phenom_cash_batch(
    store: ExternalIdentityStore, *, site_id: int, after_id: int, limit: int, public_db: bool
) -> PhenomIdentityAudit:
    """Read-only verification of the same proven rows selected for backfill.

    Report internal IDs and reason codes only. Existing observed mappings are
    valid when they resolve to the same owner and source key.
    """
    batch, done = _read_phenom_cash_batch(store, site_id, after_id, limit, public_db)
    derived = observed = 0
    issues = []
    for hand_id, number, seat in batch:
        if public_db and (not _integer(seat) or not 0 <= seat <= 32767):
            issues.append((int(hand_id), "invalid_hero_seat"))
            continue
        try:
            token = phenom_hand_id_from_legacy(number)
        except ValueError:
            issues.append((int(hand_id), "invalid_legacy_id"))
            continue
        identity = ExternalIdentity("hand", site_id, "phenom-hex12", token, hero_seat=seat if public_db else None)
        try:
            match = store.lookup_with_provenance(identity)
        except ExternalIdentityConflict:
            issues.append((int(hand_id), "source_conflict"))
            continue
        if match is None:
            issues.append((int(hand_id), "missing_mapping"))
        elif match[0] != hand_id:
            issues.append((int(hand_id), "wrong_owner"))
        elif match[1]:
            derived += 1
        else:
            observed += 1
    return PhenomIdentityAudit(int(batch[-1][0]) if batch else after_id, len(batch), derived, observed, tuple(issues), done)
