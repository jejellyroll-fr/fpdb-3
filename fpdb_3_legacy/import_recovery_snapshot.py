"""Read-only recovery lookup for an explicitly supplied closed SQLite snapshot."""

import hashlib
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from fpdb_3_legacy.hand_admission import legacy_hand_number
from fpdb_3_legacy.hand_provenance import HandProvenance
from fpdb_3_legacy.import_recovery_preview import SavedRecovery, UnverifiableIdentity

_CHECK_SNAPSHOT_CONTENT = os.name == "nt"


def _snapshot_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as snapshot:
        for chunk in iter(lambda: snapshot.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.digest()


def _stamp(path):
    for suffix in ("-wal", "-journal"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise UnverifiableIdentity("Snapshot has an active journal")
    stat = path.stat()
    # Windows may expose creation time as ctime, so verify content there too.
    content = _snapshot_digest(path) if _CHECK_SNAPSHOT_CONTENT else None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns, content


def _revision(connection, hand_id):
    """Include the hand, its dependent rows and its identity in the revision."""
    cursor = connection.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")
    tables = [row[0] for row in cursor.fetchall() if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", row[0])]
    digest = hashlib.sha256()

    def include(label, rows):
        digest.update(repr((label, sorted(rows, key=repr))).encode("utf-8"))

    cursor.execute("SELECT * FROM Hands WHERE id=?", (hand_id,))
    include("Hands", cursor.fetchall())
    for table in tables:
        cursor.execute("SELECT name FROM pragma_table_info(?)", (table,))
        columns = {row[0].casefold() for row in cursor.fetchall()}
        if "handid" in columns:
            # Identifiers cannot be bound. Names above are restricted to ASCII identifiers.
            cursor.execute(f'SELECT * FROM "{table}" WHERE handId=?', (hand_id,))  # nosec B608  # nosemgrep
            include(table, cursor.fetchall())
    cursor.execute("SELECT p.* FROM Players p JOIN HandsPlayers hp ON hp.playerId=p.id WHERE hp.handId=?", (hand_id,))
    include("Players", cursor.fetchall())
    cursor.execute("SELECT g.*,s.name FROM Gametypes g JOIN Sites s ON s.id=g.siteId "
                   "JOIN Hands h ON h.gametypeId=g.id WHERE h.id=?", (hand_id,))
    include("Game", cursor.fetchall())
    cursor.execute("SELECT t.*,tt.* FROM Tourneys t JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
                   "JOIN Hands h ON h.tourneyId=t.id WHERE h.id=?", (hand_id,))
    include("Tournament", cursor.fetchall())
    # These tables are keyed by players or tournaments instead of handId.
    # Include all cache rows for the hand's players conservatively.
    indirect = {
        "TourneysPlayers": "SELECT p.* FROM TourneysPlayers p JOIN Hands h ON h.tourneyId=p.tourneyId WHERE h.id=?",
        "HudCache": "SELECT c.* FROM HudCache c JOIN HandsPlayers p ON p.playerId=c.playerId WHERE p.handId=?",
        "CardsCache": "SELECT c.* FROM CardsCache c JOIN HandsPlayers p ON p.playerId=c.playerId WHERE p.handId=?",
        "PositionsCache": "SELECT c.* FROM PositionsCache c JOIN HandsPlayers p ON p.playerId=c.playerId WHERE p.handId=?",
        "SessionsCache": "SELECT c.* FROM SessionsCache c JOIN HandsPlayers p ON p.playerId=c.playerId WHERE p.handId=?",
        "TourneysCache": "SELECT c.* FROM TourneysCache c JOIN HandsPlayers p ON p.playerId=c.playerId WHERE p.handId=?",
    }
    available = {table.casefold() for table in tables}
    for table, query in indirect.items():
        if table.casefold() in available:
            cursor.execute(query, (hand_id,))
            include(table, cursor.fetchall())
    cursor.close()
    return digest.hexdigest()


class _ReadDatabase:
    """The reads needed by Hand.select, backed only by the snapshot connection."""

    from fpdb_3_legacy.database_queries import DatabaseQueriesMixin

    get_hands_showdown = DatabaseQueriesMixin.get_hands_showdown
    get_hands_cashout = DatabaseQueriesMixin.get_hands_cashout
    get_hands_splash = DatabaseQueriesMixin.get_hands_splash

    def __init__(self, connection, config):
        from fpdb_3_legacy.research_worker_db import WorkerDatabase
        from fpdb_3_legacy.SQL import Sql

        self.connection = connection
        self.config = config
        self.sql = Sql(db_server="sqlite")
        self.backend = 4
        self._worker = WorkerDatabase(self, connection)

    def get_cursor(self):
        return self.connection.cursor()

    def get_gameinfo_from_hid(self, hand_id):
        return self._worker.get_gameinfo_from_hid(hand_id)

    def _rollback_after_failed_read(self):
        pass  # An optional SQLite read cannot invalidate the snapshot.


class SnapshotLookup:
    def __init__(self, connection, config, namespace, room):
        self.connection = connection
        self.db = _ReadDatabase(connection, config)
        self.namespace = namespace
        self.room = room

    def __call__(self, namespace, room, external_id, hero_seat):
        from fpdb_3_legacy.Exceptions import FpdbError
        from fpdb_3_legacy.Hand import hand_factory
        from fpdb_3_legacy.import_recovery_stars import state_from_hand
        from fpdb_3_legacy.parse_logging import private_parse_logging

        number = legacy_hand_number(external_id)
        if namespace != self.namespace or room != self.room or number is None or not self.room:
            raise UnverifiableIdentity("Identity is outside the verified room and namespace")
        try:
            cursor = self.connection.cursor()
            cursor.execute("SELECT h.id,h.heroSeat,h.sourceResolved,h.sourceProvenance FROM Hands h "
                           "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId "
                           "WHERE h.siteHandNo=? AND s.name=? AND (h.heroSeat=? OR h.heroSeat IS NULL)",
                           (number, self.room, hero_seat))
            rows = cursor.fetchall()
            cursor.close()
            matches = []
            for hand_id, seat, resolved, raw in rows:
                decision = HandProvenance.from_record(json.loads(raw)) if raw else None
                verified = (decision is not None and decision.resolved and decision.id_namespace == namespace
                            and decision.room == self.room)
                if seat != hero_seat or not resolved or not verified:
                    raise UnverifiableIdentity("Stored origin is unresolved")
                with private_parse_logging():
                    hand = hand_factory(hand_id, self.db.config, self.db)
                # The general hand factory does not reload the external tournament
                # number. Recover it from the stored ownership link for comparison.
                cursor = self.connection.cursor()
                cursor.execute("SELECT h.tourneyId,t.siteTourneyNo,tt.siteId,g.siteId FROM Hands h "
                               "JOIN Gametypes g ON g.id=h.gametypeId "
                               "LEFT JOIN Tourneys t ON t.id=h.tourneyId "
                               "LEFT JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId WHERE h.id=?", (hand_id,))
                tournament = cursor.fetchone()
                cursor.close()
                if tournament is None or (tournament[0] is not None and (
                    tournament[1] is None or tournament[2] != tournament[3]
                )):
                    raise UnverifiableIdentity("Stored tournament ownership cannot be verified")
                hand.tourNo = tournament[1]
                hand.source_provenance = decision
                state = state_from_hand(hand, namespace, stored=True)
                if state is None:
                    raise UnverifiableIdentity("Stored hand cannot be reconstructed")
                matches.append(SavedRecovery(state, _revision(self.connection, hand_id)))
            return tuple(matches)
        except (sqlite3.Error, FpdbError, KeyError, IndexError, TypeError, ValueError, AttributeError, ArithmeticError):
            raise UnverifiableIdentity("Stored identity cannot be verified") from None


@contextmanager
def recovery_snapshot(path, config, *, namespace, room):
    """Open only a caller-selected closed snapshot, never the default database."""
    path = Path(path).resolve(strict=True)
    if not path.is_file() or not namespace or not room:
        raise UnverifiableIdentity("An explicit snapshot and namespace are required")
    before = _stamp(path)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("PRAGMA trusted_schema=OFF")
        yield SnapshotLookup(connection, config, namespace, room)
    finally:
        connection.close()
        if _stamp(path) != before:
            raise UnverifiableIdentity("Snapshot changed during review")
