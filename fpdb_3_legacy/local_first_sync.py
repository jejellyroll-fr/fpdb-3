"""Local-first sync: push locally imported hands to the server asynchronously (#680).

POC for the architecture explored in docs/680-hud-live-latency.md: when the
measured LAN RTT is above ~2-3 ms, the HUD reads a local embedded SQLite (0
RTT per statement) and a background worker pushes each imported hand to the
server database, which stays the source of truth for reports and other
machines.

Design notes:

* The server assigns hand ids (its own auto-increment); the local id is kept
  in ``fpdb_sync_outbox`` together with the server id, so notifications can be
  mapped. Dedup on the server is by the unique ``(siteHandNo, gametypeId)``
  index, so re-pushing is idempotent.
* Only the tables the HUD and the reports need are pushed here
  (Hands, HandsPlayers, HandsActions, and for tournament hands Tourneys and
  TourneysPlayers); the full list for production is in the design doc.
* The push runs in a transaction per batch, in a daemon thread, and never
  blocks the importer: failures are retried on the next poll.
"""

from __future__ import annotations

import atexit
import os
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any
from uuid import uuid4

from fpdb_3_legacy import latency_profile
from fpdb_3_legacy.action_enum_stats import derive_counters as derive_action_enum_counters
from fpdb_3_legacy.hud_room_policy import WPN_SITE_IDS
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("local_first_sync")

OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS fpdb_sync_outbox (
    local_hand_id INTEGER PRIMARY KEY,
    server_hand_id INTEGER,
    pushed INTEGER NOT NULL DEFAULT 0,
    pushed_at TEXT
)
"""
RESULT_OUTBOX_DDL = """CREATE TABLE IF NOT EXISTS fpdb_sync_tourney_results (
    local_tourney_id BIGINT PRIMARY KEY, token VARCHAR(32) NOT NULL
)"""

# Tables pushed per hand, in FK-safe order. (table, local select cols)
PUSH_TABLES = ("Hands", "HandsPlayers", "HandsActions")

# Reconciliation (#684): every local hand stored since the outbox began gets an
# outbox row, however it was stored. It closes the window between an import's
# commit and its mark, and covers the hands stored outside Importer (the HTTP
# and SwC captures write to the same local database).
#
# Hands at or below a floor are never queued, so hands stored before local-first
# was turned on are never pushed by surprise. The floor is recorded once, when
# the worker first opens the local database, and kept in fpdb_sync_state: worked
# out again after a restart, it would leave out a hand committed before the
# process died and never marked. It is just below the oldest outbox row (an
# outbox from before the floor was kept), else the newest hand.
#
# Each worker's first pass starts at the floor; later ones start that many ids
# below the newest hand they saw, since an import transaction still open then
# may commit a lower id afterwards.
RECONCILE_MARGIN = 1000
# Polls between two passes (about 30 s at the default poll_s).
RECONCILE_EVERY = 15
STATE_DDL = "CREATE TABLE IF NOT EXISTS fpdb_sync_state (name VARCHAR(64) PRIMARY KEY, value BIGINT NOT NULL)"
STATE_FLOOR_NAME = "reconcile_floor"
STATE_GET_SQLITE = "SELECT value FROM fpdb_sync_state WHERE name = ?"
STATE_GET_MYSQL = "SELECT value FROM fpdb_sync_state WHERE name = %s"
STATE_SET_SQLITE = "INSERT INTO fpdb_sync_state (name, value) VALUES (?, ?)"
STATE_SET_MYSQL = "INSERT INTO fpdb_sync_state (name, value) VALUES (%s, %s)"
RECONCILE_FLOOR = (
    "SELECT COALESCE((SELECT MIN(local_hand_id) FROM fpdb_sync_outbox) - 1, (SELECT MAX(id) FROM Hands), 0)"
)
# The floor of a local database with no Hands table yet: no hand to leave out.
RECONCILE_FLOOR_NO_HANDS = "SELECT COALESCE(MIN(local_hand_id) - 1, 0) FROM fpdb_sync_outbox"
RECONCILE_NEWEST = "SELECT COALESCE(MAX(id), 0) FROM Hands"
RECONCILE_SQLITE = (
    "INSERT OR IGNORE INTO fpdb_sync_outbox (local_hand_id) SELECT h.id FROM Hands h"
    " LEFT JOIN fpdb_sync_outbox o ON o.local_hand_id = h.id WHERE o.local_hand_id IS NULL AND h.id > ?"
)
RECONCILE_MYSQL = (
    "INSERT IGNORE INTO fpdb_sync_outbox (local_hand_id) SELECT h.id FROM Hands h"
    " LEFT JOIN fpdb_sync_outbox o ON o.local_hand_id = h.id WHERE o.local_hand_id IS NULL AND h.id > %s"
)

# One worker per local database, shared by every Importer of this process: two
# would push the same outbox at once, and one of them would lose its whole batch
# on the unique index, or, with the indexes dropped, insert every hand twice.
_shared_workers: dict[str, LocalFirstSync] = {}
_shared_workers_lock = threading.Lock()
# Captures can arrive individually without an Importer owning the worker.
# Keep one reference for the capture session until it is explicitly closed.
_capture_workers: dict[str, LocalFirstSync] = {}
_capture_workers_lock = threading.Lock()


class LocalFirstSync:
    """Asynchronous push of local hands to the server database."""

    # pylint: disable=too-many-instance-attributes

    def __init__(
        self,
        local_db: Any,
        server_db_factory: Callable[[], Any],
        batch_size: int = 50,
        poll_s: float = 2.0,
        local_db_path: str | None = None,
    ) -> None:
        self.local_db = local_db
        self.server_db_factory = server_db_factory
        self.batch_size = batch_size
        self.poll_s = poll_s
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._bool_columns: dict[str, set[str]] = {}
        self._own_conn = None
        # The importer's thread marks hands while the worker marks them pushed, on one
        # connection, and a connection has only one transaction (#680).
        self._outbox_lock = threading.Lock()
        if local_db_path:
            import sqlite3

            self._own_conn = sqlite3.connect(local_db_path, check_same_thread=False)
            self._own_conn.execute("PRAGMA busy_timeout=60000")
        self._id_maps: dict[str, dict[Any, int]] = {}
        self._tourney_types: dict[int, int] = {}  # server tourney id -> server type id
        self._last_tourney_result_id = 0
        self._batch_hero_ids: set[int] | None = None
        self._ensure_outbox()
        self._users = 0
        self._shared_key = ""
        # Reconciliation bounds (#684). The floor is read, or recorded, before any
        # import of this process can commit a hand.
        self._reconcile_floor: int | None = None
        self._reconciled_up_to = 0
        try:
            with self._outbox_transaction() as c:
                self._reconcile_floor = self._persisted_floor(c)
        except Exception:  # noqa: BLE001 - a busy file: the first pass retries.
            log.debug("Outbox reconciliation floor not read yet", exc_info=True)

    @classmethod
    def shared(cls, local_db: Any, server_db_factory: Callable[[], Any], local_db_path: str) -> LocalFirstSync:
        """The running worker for this local database, started if there is none.

        Each call is paired with a :meth:`release`.
        """
        key = os.path.abspath(local_db_path)
        with _shared_workers_lock:
            sync = _shared_workers.get(key)
            if sync is None:
                sync = cls(local_db, server_db_factory, local_db_path=local_db_path)
                sync._shared_key = key
                _shared_workers[key] = sync
            sync._users += 1
        sync.start()
        return sync

    def release(self) -> None:
        """Give up a :meth:`shared` worker; the last user stops it."""
        with _shared_workers_lock:
            self._users -= 1
            if self._users > 0:
                return
            _shared_workers.pop(self._shared_key, None)
        self.stop()

    def _local_conn(self):
        """The worker's own SQLite connection when a path is known, so its
        commits never interleave with an in-flight import transaction (#680)."""
        return self._own_conn if self._own_conn is not None else self.local_db.connection

    @contextmanager
    def _outbox_transaction(self) -> Iterator[Any]:
        """A cursor for one whole outbox transaction, committed or rolled back as a unit."""
        with self._outbox_lock:
            conn = self._local_conn()
            c = conn.cursor()
            try:
                yield c
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                c.close()

    def _ensure_outbox(self) -> None:
        with self._outbox_transaction() as c:
            c.execute(OUTBOX_DDL)  # nosemgrep
            c.execute(RESULT_OUTBOX_DDL)  # nosemgrep

    def queue_tournament_result(self, connection: Any, tourney_id: int) -> None:
        """Queue a summary on the import connection, inside its transaction."""
        if tourney_id is None:
            return
        cursor = connection.cursor()
        try:
            token = uuid4().hex
            if self.local_db.backend == 4:
                cursor.execute(
                    "INSERT INTO fpdb_sync_tourney_results (local_tourney_id, token) VALUES (?, ?) "
                    "ON CONFLICT(local_tourney_id) DO UPDATE SET token = excluded.token",
                    (tourney_id, token),
                )
            else:
                cursor.execute(
                    "INSERT INTO fpdb_sync_tourney_results (local_tourney_id, token) VALUES (%s, %s) "
                    "ON DUPLICATE KEY UPDATE token = VALUES(token)",
                    (tourney_id, token),
                )
        finally:
            cursor.close()

    def mark(self, local_hand_ids: list) -> None:
        """Register locally imported hands for pushing (call after local commit)."""
        if not local_hand_ids:
            return
        with self._outbox_transaction() as c:
            c.executemany(
                "INSERT OR IGNORE INTO fpdb_sync_outbox (local_hand_id) VALUES (?)"
                if self.local_db.backend == 4
                else "INSERT IGNORE INTO fpdb_sync_outbox (local_hand_id) VALUES (%s)",
                [(int(h),) for h in local_hand_ids],
            )

    def _persisted_floor(self, c: Any) -> int:
        """The reconciliation floor kept in the local database, recorded the first time."""
        sqlite = self.local_db.backend == 4
        c.execute(STATE_DDL)  # nosemgrep
        c.execute(STATE_GET_SQLITE if sqlite else STATE_GET_MYSQL, (STATE_FLOOR_NAME,))
        row = c.fetchone()
        if row is not None:
            return int(row[0])
        try:
            c.execute(RECONCILE_FLOOR)
        except Exception:  # noqa: BLE001 - no Hands table yet
            c.execute(RECONCILE_FLOOR_NO_HANDS)
        floor = int(c.fetchone()[0] or 0)
        c.execute(STATE_SET_SQLITE if sqlite else STATE_SET_MYSQL, (STATE_FLOOR_NAME, floor))
        return floor

    def reconcile(self) -> int:
        """Give an outbox row to every local hand stored since the outbox began (#684).

        Returns how many hands were added. A worker's first pass searches from
        the floor kept in ``fpdb_sync_state``; later ones from
        :data:`RECONCILE_MARGIN` ids below the newest hand the previous pass
        saw, never below that floor. A local database with no Hands table yet
        adds nothing.
        """
        insert = RECONCILE_SQLITE if self.local_db.backend == 4 else RECONCILE_MYSQL
        try:
            with self._outbox_transaction() as c:
                if self._reconcile_floor is None:
                    self._reconcile_floor = self._persisted_floor(c)
                if self._reconciled_up_to == 0:
                    lower = self._reconcile_floor
                else:
                    lower = max(self._reconciled_up_to - RECONCILE_MARGIN, self._reconcile_floor)
                c.execute(insert, (lower,))
                added = max(c.rowcount, 0)
                c.execute(RECONCILE_NEWEST)
                self._reconciled_up_to = int(c.fetchone()[0] or 0)
        except Exception:  # noqa: BLE001 - a missing table or a busy file: the next pass retries.
            log.debug("Outbox reconciliation skipped", exc_info=True)
            return 0
        if added:
            log.info("Local-first outbox: %d hand(s) stored without a mark are queued for the server", added)
        latency_profile.count("sync_outbox_reconciled", added)
        return added

    def pending(self) -> list[int]:
        with self._outbox_lock:
            c = self._local_conn().cursor()
            c.execute(  # nosemgrep
                "SELECT local_hand_id FROM fpdb_sync_outbox WHERE pushed = 0 "
                f"ORDER BY local_hand_id LIMIT {self.batch_size}"  # nosec B608  # nosemgrep
            )
            rows = [r[0] for r in c.fetchall()]
            c.close()
        return rows

    def push_once(self) -> int:
        """Push one batch of pending hands; returns how many were pushed."""
        local_ids = self.pending()
        latency_profile.gauge("sync_outbox_pending", len(local_ids))
        if not local_ids:
            return 0
        pushed = 0
        done: list[tuple[int, int | None]] = []
        self._batch_hero_ids = None
        try:
            server = self.server_db_factory()
            sph = server.sql.query["placeholder"]
            with latency_profile.scope("sync_push_batch"):
                with server.transaction():
                    self._push_referentials(server, local_ids, sph)
                    self._push_tournaments(server, local_ids, sph)
                    for local_id in local_ids:
                        # Marked locally only after the server commit: if this
                        # batch fails, nothing is marked and all of it is
                        # retried (#680 P0).
                        done.append((local_id, self._push_hand(server, local_id, sph)))
                    # In the same transaction, so a hand and its statistics land
                    # together. Nothing to add buffers nothing: this only flushes.
                    server.storeHudCache(None, None, {}, None, {}, doinsert=True)
            for local_id, server_id in done:
                self._mark_pushed(local_id, server_id)
            pushed = sum(server_id is not None for _local_id, server_id in done)
        except Exception:
            latency_profile.count("sync_push_errors")
            raise
        finally:
            server = locals().get("server")
            if server is not None:
                try:
                    server.close_connection()
                except Exception:
                    pass  # nosec B110  # nosemgrep
        latency_profile.gauge("sync_outbox_pending", len(self.pending()))
        return pushed

    def push_tournament_results_once(self) -> bool:
        """Push one queued summary, acknowledging only the version actually read."""
        ph = self._ph()
        cursor = self._local_conn().cursor()
        try:
            last_id = getattr(self, "_last_tourney_result_id", 0)
            cursor.execute(
                f"SELECT local_tourney_id, token FROM fpdb_sync_tourney_results WHERE local_tourney_id > {ph} "
                "ORDER BY local_tourney_id LIMIT 1",  # nosec B608  # nosemgrep
                (last_id,),
            )
            job = cursor.fetchone()
            if job is None:
                cursor.execute("SELECT local_tourney_id, token FROM fpdb_sync_tourney_results ORDER BY local_tourney_id LIMIT 1")
                job = cursor.fetchone()
        finally:
            cursor.close()
        if job is None:
            return False
        tourney_id, token = job
        # A permanently failing entry must not starve the rest of the queue.
        self._last_tourney_result_id = tourney_id
        server = self.server_db_factory()
        try:
            sph = server.sql.query["placeholder"]
            self._id_maps = {}
            self._tourney_types = {}
            with server.transaction():
                types = self._referenced_ids("Tourneys", "tourneyTypeId", "id", [tourney_id])
                sites = self._referenced_ids("TourneyTypes", "siteId", "id", types)
                self._push_referenced(server, {"Sites": sites, "TourneyTypes": types}, sph)
                self._push_tournament_records(server, [tourney_id], [], sph)
                cursor = self._local_conn().cursor()
                try:
                    cursor.execute(f"SELECT id, playerId FROM TourneysPlayers WHERE tourneyId = {ph}", (tourney_id,))
                    while rows := cursor.fetchmany(100):
                        players = list({row[1] for row in rows if row[1] is not None})
                        sites = self._referenced_ids("Players", "siteId", "id", players)
                        self._push_referenced(server, {"Sites": sites, "Players": players}, sph)
                        self._push_tournament_records(server, [], [row[0] for row in rows], sph)
                finally:
                    cursor.close()
        finally:
            server.close_connection()
        with self._outbox_transaction() as cursor:
            cursor.execute(
                f"DELETE FROM fpdb_sync_tourney_results WHERE local_tourney_id = {ph} AND token = {ph}",
                (tourney_id, token),
            )
        return True

    # Referential tables pushed before any hand, deduped by their natural keys,
    # so the server's foreign keys hold. (table, dedup columns)
    # None means every column but id: hands at other stakes, in another currency
    # or at another table size must not share a server game type, and likewise
    # for the buy-in and format of a tourney type.
    REFERENTIALS = (
        ("Sites", ("name",)),
        ("Players", ("name", "siteId")),
        ("Files", ("file",)),
        ("Gametypes", None),
        ("TourneyTypes", None),
    )

    def _server_bool_columns(self, server: Any, table: str) -> set[str]:
        """Boolean columns of ``table`` on the server, so SQLite's 0/1 ints are
        cast to real booleans (PostgreSQL rejects smallint into boolean)."""
        if table in self._bool_columns:
            return self._bool_columns[table]
        from fpdb_3_legacy.Database import Database

        cols: set[str] = set()
        if server.backend == Database.PGSQL:
            c = server.connection.cursor()
            c.execute(  # nosemgrep
                "SELECT column_name FROM information_schema.columns WHERE table_name = %s AND data_type = 'boolean'",
                (table.lower(),),
            )
            cols = {r[0].lower() for r in c.fetchall()}
            c.close()
        self._bool_columns[table] = cols
        return cols

    @staticmethod
    def _server_value(column: str, value: Any, bools: set[str]) -> Any:
        """``value`` as the server's ``column`` expects it (see _server_bool_columns)."""
        return bool(value) if column.lower() in bools and value is not None else value

    def _server_id(self, table: str, local_id: Any) -> Any:
        """The server id ``local_id`` of ``table`` was mapped to in this batch."""
        return self._id_maps.get(table, {}).get(local_id, local_id)

    @staticmethod
    def _server_column(server: Any, column: str) -> str:
        """``column`` as the server's SQL names it: ``rank`` is reserved on MySQL."""
        from fpdb_3_legacy.Database import Database

        return f"`{column}`" if column == "rank" and server.backend == Database.MYSQL_INNODB else column

    def _find_or_insert(self, server: Any, table: str, record: dict, keys: Any, sph: str) -> None:
        """Map ``record``'s local id to the server row with the same natural key,
        inserting that row if the server has none."""
        c = server.connection.cursor()
        bools = self._server_bool_columns(server, table)
        # NULL never matches "=", and PostgreSQL rejects an int against a
        # boolean column, so the lookup is built from the row's values.
        where = " AND ".join(f"{k} IS NULL" if record[k] is None else f"{k} = {sph}" for k in keys)
        params = [self._server_value(k, record[k], bools) for k in keys if record[k] is not None]
        c.execute(f"SELECT id FROM {table} WHERE {where}", params)  # nosec B608  # nosemgrep
        existing = c.fetchone()
        if existing:
            server_id = existing[0]
        else:
            insert_cols = [k for k in record if k != "id"]
            names = ", ".join(self._server_column(server, k) for k in insert_cols)
            values = [self._server_value(k, record[k], bools) for k in insert_cols]
            ph_values = ", ".join([sph] * len(insert_cols))
            q = f"INSERT INTO {table} ({names}) VALUES ({ph_values})"  # nosec B608  # nosemgrep
            c.execute(q, values)  # nosemgrep
            server_id = self._last_insert_id(server, c)
        # local id -> server id, so child FKs can be remapped (#680 P0)
        self._id_maps.setdefault(table, {})[record["id"]] = server_id
        c.close()

    def _referenced_ids(self, table: str, column: str, key: str, values: list) -> list:
        """The distinct ``column`` of the local ``table`` rows whose ``key`` is in ``values``."""
        if not values:
            return []
        marks = ", ".join([self._ph()] * len(values))
        lc = self._local_conn().cursor()
        lc.execute(  # nosec B608  # nosemgrep
            f"SELECT DISTINCT {column} FROM {table} WHERE {column} IS NOT NULL AND {key} IN ({marks})",  # nosec B608  # nosemgrep
            values,
        )
        ids = [r[0] for r in lc.fetchall()]
        lc.close()
        return ids

    def _push_referentials(self, server: Any, local_ids: list, sph: str) -> None:
        """Push the referential rows this batch's hands reference.

        Only those: each row costs a round trip inside the batch's transaction,
        and Players and Files only ever grow, so reading them whole would make a
        batch slower with every hand ever imported.
        """
        gametypes = self._referenced_ids("Hands", "gametypeId", "id", local_ids)
        tourneys = self._referenced_ids("Hands", "tourneyId", "id", local_ids)
        referenced = {
            "Sites": self._referenced_ids("Gametypes", "siteId", "id", gametypes),
            "Players": self._referenced_ids("HandsPlayers", "playerId", "handId", local_ids),
            "Files": self._referenced_ids("Hands", "fileId", "id", local_ids),
            "Gametypes": gametypes,
            "TourneyTypes": self._referenced_ids("Tourneys", "tourneyTypeId", "id", tourneys),
        }
        self._push_referenced(server, referenced, sph)

    def _push_referenced(self, server: Any, referenced: dict, sph: str) -> None:
        for table, keys in self.REFERENTIALS:
            for record in self._local_rows(table, referenced.get(table, [])):
                if "siteId" in record:
                    record["siteId"] = self._server_id("Sites", record["siteId"])
                self._find_or_insert(server, table, record, keys or [k for k in record if k != "id"], sph)

    def _local_rows(self, table: str, ids: list) -> list[dict]:
        """The local rows of ``table`` with these ids, as dicts."""
        if not ids:
            return []
        lc = self._local_conn().cursor()
        marks = ", ".join([self._ph()] * len(ids))
        lc.execute(f"SELECT * FROM {table} WHERE id IN ({marks})", ids)  # nosec B608  # nosemgrep
        cols = [d[0] for d in lc.description]
        rows = [dict(zip(cols, row)) for row in lc.fetchall()]
        lc.close()
        return rows

    def _push_tournaments(self, server: Any, local_ids: list, sph: str) -> None:
        """Push the Tourneys and TourneysPlayers this batch's hands reference.

        Unlike the referentials these only ever grow with the number of hands
        played, so they are not re-read in full for every batch. Known server
        results are preserved while compatible missing player results are filled in.
        A later summary can change a tournament's type. Match a known tournament
        by its room and source number before considering the derived type.
        """
        tourney_ids = self._referenced_ids("Hands", "tourneyId", "id", local_ids)
        tourneys_players_ids = self._referenced_ids("HandsPlayers", "tourneysPlayersId", "handId", local_ids)
        self._push_tournament_records(server, tourney_ids, tourneys_players_ids, sph)

    def _push_tournament_records(self, server: Any, tourney_ids: list, tourneys_players_ids: list, sph: str) -> None:

        for record in self._local_rows("Tourneys", tourney_ids):
            record["tourneyTypeId"] = self._server_id("TourneyTypes", record["tourneyTypeId"])
            record["sessionId"] = None  # see _remap_hand_fks
            existing = self._existing_tournament(server, record, sph)
            if existing is None:
                self._find_or_insert(server, "Tourneys", record, ("siteTourneyNo", "tourneyTypeId"), sph)
                server_id = self._server_id("Tourneys", record["id"])
                server_type = record["tourneyTypeId"]
            else:
                server_id, server_type = existing
                self._id_maps.setdefault("Tourneys", {})[record["id"]] = server_id
                # The pool belongs to the tournament type's currency. A retyped
                # local tournament must not fill a differently typed server row.
                if server_type == record["tourneyTypeId"] and record.get("prizepool") is not None:
                    cursor = server.connection.cursor()
                    try:
                        cursor.execute(
                            f"UPDATE Tourneys SET prizepool = {sph} WHERE id = {sph} "
                            f"AND tourneyTypeId = {sph} AND prizepool IS NULL",  # nosec B608  # nosemgrep
                            (record["prizepool"], server_id, server_type),
                        )
                    finally:
                        cursor.close()
            self._tourney_types[server_id] = server_type
        for record in self._local_rows("TourneysPlayers", tourneys_players_ids):
            record["tourneyId"] = self._server_id("Tourneys", record["tourneyId"])
            record["playerId"] = self._server_id("Players", record["playerId"])
            self._find_or_insert(server, "TourneysPlayers", record, ("tourneyId", "playerId", "entryId"), sph)
            self._merge_tournament_result(server, self._server_id("TourneysPlayers", record["id"]), record, sph)

    @classmethod
    def _merge_tournament_result(cls, server: Any, server_id: int, record: dict, sph: str) -> None:
        """Fill missing results only when every known value agrees with the local entry."""
        fields = []
        if record.get("rank") is not None:
            fields.append((cls._server_column(server, "rank"), record["rank"]))
        # An amount without its currency cannot safely be merged.
        if record.get("winnings") is not None and record.get("winningsCurrency") is not None:
            fields.extend((name, record[name]) for name in ("winnings", "winningsCurrency"))
        if not fields:
            return
        assignments = ", ".join(f"{name} = COALESCE({name}, {sph})" for name, _ in fields)
        compatible = " AND ".join(f"({name} IS NULL OR {name} = {sph})" for name, _ in fields)
        values = [value for _, value in fields]
        cursor = server.connection.cursor()
        try:
            cursor.execute(  # nosec B608  # nosemgrep
                f"UPDATE TourneysPlayers SET {assignments} WHERE id = {sph} AND {compatible}",
                [*values, server_id, *values],
            )
        finally:
            cursor.close()

    @staticmethod
    def _existing_tournament(server: Any, record: dict, sph: str) -> tuple | None:
        """Find an unambiguous room-scoped source ID, preserving server results and type."""
        if record["siteTourneyNo"] is None or record["tourneyTypeId"] is None:
            return None
        cursor = server.connection.cursor()
        try:
            queries = {
                "?": (
                    "SELECT t.id, t.tourneyTypeId FROM Tourneys t "
                    "JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId "
                    "WHERE t.siteTourneyNo = ? AND tt.siteId = "
                    "(SELECT siteId FROM TourneyTypes WHERE id = ?)"
                ),
                "%s": (
                    "SELECT t.id, t.tourneyTypeId FROM Tourneys t "
                    "JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId "
                    "WHERE t.siteTourneyNo = %s AND tt.siteId = "
                    "(SELECT siteId FROM TourneyTypes WHERE id = %s)"
                ),
            }
            cursor.execute(queries[sph], (record["siteTourneyNo"], record["tourneyTypeId"]))
            matches = cursor.fetchall()
        finally:
            cursor.close()
        if len(matches) > 1:
            raise ValueError("Ambiguous server tournament identity")
        return tuple(matches[0]) if matches else None

    def _push_hand(self, server: Any, local_id: int, sph: str) -> int | None:
        """Insert one hand server-side, dedup by (siteHandNo, gametypeId), plus heroSeat on a public database.

        Returns the server hand id, the existing one if the server has the hand.
        None means the local row is gone: there is nothing left to push, and the
        outbox entry is closed with no server id. Left pending, enough of those
        would fill every batch, since the oldest pending ids are read first.
        """
        lc = self._local_conn().cursor()
        lc.execute(f"SELECT * FROM Hands WHERE id = {self._ph()} ", (local_id,))  # nosec B608  # nosemgrep
        row = lc.fetchone()
        if row is None:
            lc.close()
            return None
        cols = [d[0] for d in lc.description]
        hand = dict(zip(cols, row))

        lc.close()

        self._remap_hand_fks(hand)

        # dedup check
        c = server.connection.cursor()
        lookup = f"SELECT id FROM Hands WHERE siteHandNo = {sph} AND gametypeId = {sph}"  # nosec B608  # nosemgrep
        key = [hand["siteHandNo"], hand["gametypeId"]]
        if server.publicDB:
            # A public database keeps one row per hero seat, as isDuplicate and its unique index do.
            lookup += f" AND heroSeat = {sph}"  # nosec B608  # nosemgrep
            key.append(hand["heroSeat"])
        c.execute(lookup, key)  # nosemgrep
        existing = c.fetchone()
        if existing:
            return existing[0]

        # insert the hand without its local id; the server assigns one
        insert_cols = [k for k in cols if k != "id"]
        bools = self._server_bool_columns(server, "Hands")
        q = f"INSERT INTO Hands ({', '.join(insert_cols)}) VALUES ({', '.join([sph] * len(insert_cols))})"  # nosec B608  # nosemgrep
        values = [bool(hand[k]) if k.lower() in bools and hand[k] is not None else hand[k] for k in insert_cols]
        c.execute(q, values)  # nosemgrep
        server_id = self._last_insert_id(server, c)

        # child rows, remapped to the server hand id and server referential ids
        for table in ("HandsPlayers", "HandsActions"):
            self._push_children(server, table, local_id, server_id, sph)
        self._buffer_hud_cache(server, local_id, hand)
        return server_id

    def _buffer_hud_cache(self, server: Any, local_id: int, hand: dict) -> None:
        """Add a newly inserted hand to the server's HudCache buffer.

        A hand the server already had is not added again, and the counters are
        the server's own: HudCache rows are never copied, since another machine
        may be adding to the same ones. ``hand`` has its server ids already.
        """
        # Match hand_provenance.STATISTICS_ELIGIBILITY_H used by cache
        # rebuilds. Copy the hand for replay, but never count unresolved
        # provenance in the HUD merely because it arrived through sync.
        resolved = hand.get("sourceResolved")
        if resolved != 1 and not (resolved is None and hand.get("sourceProvenance") is None):
            return
        lc = self._local_conn().cursor()
        lc.execute(
            "SELECT g.siteId FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId WHERE h.id = ?",
            (local_id,),
        )
        site = lc.fetchone()
        if site and self._server_id("Sites", site[0]) in WPN_SITE_IDS:
            # Resolve configured names in the destination database, where
            # player IDs may differ from the local IDs. Resolve once per batch.
            if self._batch_hero_ids is None:
                self._batch_hero_ids = set(server.hero_hands_only_user_ids())
            hero_ids = self._batch_hero_ids
        else:
            hero_ids = None
        lc.execute(f"SELECT * FROM HandsPlayers WHERE handId = {self._ph()}", (local_id,))  # nosec B608  # nosemgrep
        cols = [d[0] for d in lc.description]
        pdata, pids = {}, {}
        for row in lc.fetchall():
            stats = dict(zip(cols, row))
            player = stats["playerId"]
            # storeHudCache takes what the parser produces: seat positions as
            # numbers, where the column holds them as text.
            stats["position"] = int(stats["position"]) if str(stats["position"]).isdigit() else stats["position"]
            stats["tourneyTypeId"] = self._tourney_types.get(hand["tourneyId"])
            shown = stats["sawShowdown"]
            stats["showdownWinnings"] = stats["totalProfit"] if shown else 0
            stats["nonShowdownWinnings"] = 0 if shown else stats["totalProfit"]
            if stats.get("street0OpenLimpChance") is None:
                # Legacy rows have unknown opportunity eligibility. Exclude both
                # numerator and denominator from the synchronized cache cohort.
                stats["street0OpenLimpChance"] = 0
                stats["street0OpenLimp"] = 0
                stats["cnt_gp_limp"] = 0
            derive_action_enum_counters(stats)
            pdata[player] = stats
            pids[player] = self._server_id("Players", player)
        lc.close()
        if hero_ids is not None and not hero_ids.intersection(pids.values()):
            return
        start = hand["startTime"]
        start = datetime.fromisoformat(start) if isinstance(start, str) else start
        server.storeHudCache(hand["gametypeId"], None, pids, start, pdata)

    def _remap_hand_fks(self, hand: dict) -> None:
        """Rewrite the hand's referential FKs from local ids to server ids
        using the maps built by _push_referentials (#680 P0)."""
        for fk_col, ref_table in (
            ("gametypeId", "Gametypes"),
            ("fileId", "Files"),
            ("siteId", "Sites"),
            ("tourneyId", "Tourneys"),
        ):
            if hand.get(fk_col) is not None:
                hand[fk_col] = self._server_id(ref_table, hand[fk_col])
        # Sessions are a cache, recomputed server-side and never pushed (see the
        # design doc): the local id means nothing on the server, where it either
        # breaks the foreign key or points at someone else's session.
        hand["sessionId"] = None

    def _push_children(self, server: Any, table: str, local_id: int, server_id: int, sph: str) -> None:
        lc = self._local_conn().cursor()
        lc.execute(f"SELECT * FROM {table} WHERE handId = {self._ph()}", (local_id,))  # nosec B608  # nosemgrep
        child_rows = lc.fetchall()
        child_cols = [d[0] for d in lc.description]
        lc.close()
        if not child_rows:
            return
        c = server.connection.cursor()
        bools = self._server_bool_columns(server, table)
        ins_cols = [k for k in child_cols if k != "id"]  # server assigns its own PKs
        for child in child_rows:
            values = []
            for k, v in zip(child_cols, child):
                if k == "id":
                    continue
                if k == "handId":
                    values.append(server_id)
                elif k == "playerId" and v is not None:
                    values.append(self._server_id("Players", v))
                elif k == "tourneysPlayersId" and v is not None:
                    values.append(self._server_id("TourneysPlayers", v))
                elif k.lower() in bools and v is not None:
                    values.append(bool(v))
                else:
                    values.append(v)

            cph = ", ".join([sph] * len(ins_cols))
            cq = f"INSERT INTO {table} ({', '.join(ins_cols)}) VALUES ({cph})"  # nosec B608  # nosemgrep
            c.execute(cq, values)  # nosemgrep
        c.close()

    def _ph(self) -> str:
        return self.local_db.sql.query["placeholder"]

    def _last_insert_id(self, server: Any, cursor: Any) -> int:
        getter = getattr(server, "get_last_insert_id", None)
        if getter is not None:
            return int(getter(cursor))
        row = cursor.fetchone()
        return int(row[0]) if row else 0

    def _mark_pushed(self, local_id: int, server_id: int | None) -> None:
        ph = self._ph()
        with self._outbox_transaction() as c:
            c.execute(  # nosec B608  # nosemgrep
                "UPDATE fpdb_sync_outbox SET pushed = 1, server_hand_id = "  # nosec B608
                + ph
                + ", pushed_at = "
                + ph
                + f" WHERE local_hand_id = {ph}",  # nosec B608  # nosemgrep
                (server_id, time.strftime("%Y-%m-%d %H:%M:%S"), local_id),
            )

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="local-first-sync")
        self._thread.start()

    def stop(self) -> None:
        """Stop the push thread and close the dedicated local connection."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        with self._outbox_lock:
            if self._own_conn is not None:
                try:
                    self._own_conn.close()
                except Exception:
                    pass  # nosec B110
                self._own_conn = None

    def _loop(self) -> None:
        polls = 0
        while not self._stop.is_set():
            if polls % RECONCILE_EVERY == 0:
                self.reconcile()
            polls += 1
            try:
                self.push_once()
            except Exception:
                log.exception("local-first push failed; will retry")
            try:
                self.push_tournament_results_once()
            except Exception:
                log.exception("local-first tournament result push failed; will retry")
            self._stop.wait(self.poll_s)


class ServerConfigView:
    """Adapts a Config so Database opens the *server* database while the main
    config is switched to local-first: every method delegates, only
    get_db_parameters returns the server params (#680)."""

    def __init__(self, config: Any) -> None:
        self._config = config

    def get_db_parameters(self) -> dict:
        return self._config.get_server_db_parameters()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._config, name)


@contextmanager
def capture_sync(db: Any) -> Iterator[LocalFirstSync | None]:
    """Keep the local-first worker alive while a capture writes a hand.

    Acquire before the import so the reconciliation floor precedes the first
    captured hand, including in the standalone capture console.
    """
    config = getattr(db, "config", None)
    if config is None or config.get_db_parameters().get("db-local-first") != "1":
        yield None
        return
    from fpdb_3_legacy.Database import Database  # noqa: PLC0415

    if db.backend != Database.SQLITE or not db.db_path or db.db_path == ":memory:":
        raise ValueError("Local-first capture requires a file-backed SQLite database")
    key = os.path.abspath(db.db_path)
    with _capture_workers_lock:
        sync = _capture_workers.get(key)
        if sync is None:
            sync = LocalFirstSync.shared(db, lambda: Database(ServerConfigView(config)), db.db_path)
            _capture_workers[key] = sync
    yield sync


def close_capture_sync(local_db_path: str | None = None) -> None:
    """Release capture-owned workers at session shutdown."""
    with _capture_workers_lock:
        if local_db_path is None:
            workers = list(_capture_workers.values())
            _capture_workers.clear()
        else:
            worker = _capture_workers.pop(os.path.abspath(local_db_path), None)
            workers = [worker] if worker is not None else []
    for worker in workers:
        worker.release()


atexit.register(close_capture_sync)
