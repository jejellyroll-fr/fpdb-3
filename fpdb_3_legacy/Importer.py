#!/usr/bin/env python
from __future__ import annotations

# Copyright 2008-2011 Steffen Schaumburg
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
# In the "official" distribution you can find the license in agpl-3.0.txt.
import builtins
import contextlib
import datetime
import os
import re
import shutil
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from time import process_time, time
from typing import TYPE_CHECKING, Any

import zmq as _zmq
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout

from fpdb_3_legacy import Configuration, Database, IdentifySite, db_profile, import_prefetch, latency_profile
from fpdb_3_legacy.disabled_sites import allows_live_use
from fpdb_3_legacy.equity import load_poker_eval
from fpdb_3_legacy.Exceptions import (
    FpdbHandPartial,
    FpdbParseError,
    FpdbSummaryNotFound,
)
from fpdb_3_legacy.hud_lifecycle import encode_hand
from fpdb_3_legacy.import_failure_cache import SIDECAR_EXTENSIONS, FailureCache
from fpdb_3_legacy.import_review import MAX_FILE_BYTES, ImportReviewBatch, file_digest, source_stamp
from fpdb_3_legacy.import_source_revision import SourceRevisionChanged
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.offline_stars_rooms import OFFLINE_STARS_SITES
from fpdb_3_legacy.parser_registry import get_parser_class, get_summary_class
from fpdb_3_legacy.phh_import import PHH_SITE_NAME, PHHImportResult, is_phh_path, phh_file_name
from fpdb_3_legacy.phh_import import import_file as import_phh_file
from fpdb_3_legacy.storage_faults import FpdbStorageFaultError, is_storage_fault, preserve_database_files
from fpdb_3_legacy.work_priority import BackgroundWorkCancelled, background_checkpoint, background_work

if TYPE_CHECKING:
    from fpdb_3_legacy.hand_provenance import SourceDeclaration

zmq: Any = _zmq

# Event-driven imports (optional, for new architecture)
try:
    from fpdb.domain.events.domain_events import BatchImportCompletedEvent, HandImportedEvent
except ImportError:
    BatchImportCompletedEvent = None
    HandImportedEvent = None

# import L10n
# _ = L10n.get_translation()

#    Standard Library modules


#    fpdb/FreePokerTools modules


try:
    import xlrd
except ImportError:
    xlrd = None

if __name__ == "__main__":
    Configuration.set_logfile("fpdb-log.txt")
# logging has been set up in fpdb.py or HUD_main.py, use their settings:
log = get_logger("importer")

IMPORTER_FILE_READ_ERRORS = (OSError, UnicodeDecodeError)


def _naive_utc(value: Any) -> datetime.datetime | None:
    """A Files.lastUpdate value as a naive UTC datetime, or None if it is not one.

    ``logImport`` stores ``datetime.utcnow()``; SQLite may return it as ISO text and a
    driver may return an aware datetime.
    """
    if isinstance(value, str):
        try:
            value = datetime.datetime.fromisoformat(value.strip())
        except ValueError:
            return None
    if not isinstance(value, datetime.datetime):
        return None
    if value.tzinfo is not None:
        value = value.astimezone(datetime.UTC).replace(tzinfo=None)
    return value


ZMQ_CLOSE_ERRORS = (RuntimeError, zmq.ZMQError)

#: How often an adopted import is checked for having finished, in milliseconds.
ORPHAN_POLL_MS = 500

#: Imports still running after the tab that started them was closed (#347), each
#: mapped to the cleanup its tab owed. The thread is kept referenced here for a
#: second reason: dropping the last reference to a running QThread destroys it
#: mid-run.
_orphaned_imports: dict[Any, Any] = {}
_orphan_timer: Any = None


def adopt_orphaned_import(thread: Any, cleanup: Any) -> None:
    """Take over a closed tab's running import and clean up after it (#347).

    A tab that closes while its import overruns cannot wait for it -- the wait
    runs on the UI thread and is bounded on purpose -- so the worker outlives
    the widget. What it leaves behind is not only database connections: the
    global lock is released by a slot of that widget, and a lock held past the
    tab blocks every later import and every database maintenance action until
    the application is restarted.

    So the thread is kept here and ``cleanup`` is run once it has really
    finished. ``cleanup`` must touch nothing owned by the UI, because by then
    the widget it came from is gone.

    Finishing is detected by polling ``isRunning()`` rather than by connecting
    to the worker's ``finished`` signal: both import threads shadow QThread's
    own ``finished`` with a signal of their own, emitted from inside ``run()``
    and not at all on some paths -- the auto-import worker returns without
    emitting anything when the database is away. Polling is the only check that
    covers every way a run can end.
    """
    # A tab can receive more than one shutdown request. Keep the first
    # cleanup, which already owns resources detached from the widget.
    if thread in _orphaned_imports:
        return
    if thread is None or not thread.isRunning():
        _run_orphan_cleanup(cleanup)
        return
    _orphaned_imports[thread] = cleanup
    _start_orphan_timer()


def reap_orphaned_imports() -> None:
    """Run the cleanup owed by every adopted import that has finished."""
    for thread in [thread for thread in _orphaned_imports if not thread.isRunning()]:
        _run_orphan_cleanup(_orphaned_imports.pop(thread))
    if not _orphaned_imports and _orphan_timer is not None:
        _orphan_timer.stop()


def _run_orphan_cleanup(cleanup: Any) -> None:
    try:
        cleanup()
    except Exception:  # noqa: BLE001 - nothing is left to report this to
        log.exception("Could not clean up after an import that outlived its tab")


def _start_orphan_timer() -> None:
    global _orphan_timer  # noqa: PLW0603 - one timer for the process, owned by no widget
    if _orphan_timer is None:
        try:
            _orphan_timer = QTimer()
            _orphan_timer.timeout.connect(reap_orphaned_imports)
        except Exception:  # noqa: BLE001 - no Qt loop (a CLI import): nothing to poll with
            log.debug("No Qt timer available to reap orphaned imports", exc_info=True)
            _orphan_timer = None
            return
    if not _orphan_timer.isActive():
        _orphan_timer.start(ORPHAN_POLL_MS)


# Round-trip profiling (off unless FPDB_DB_PROFILE=1). Module-level rather than
# per-Importer: the profile it reports is process-wide anyway, and a profiling
# hook must not be something the import path can trip over.
_profile_reporter = db_profile.DeltaReporter("Auto-import round-trip profile:")


HUD_NOTIFY_ENV = "FPDB_HUD_NOTIFY"
"""Set to ``0`` to keep this process from notifying a running HUD.

A HUD looks every id it is sent up in its own database. A process importing
into a database of its own -- the test suite, a benchmark -- hands it ids that
name unrelated hands there, and the HUD goes looking for their tables' windows.
"""


class _DiscardingSocket:
    """Stands in for the PUSH socket when HUD notifications are switched off."""

    def send_string(self, *_args: Any) -> None:
        return None

    def setsockopt(self, *_args: Any) -> None:
        return None

    def close(self) -> None:
        return None


class ZMQSender:
    """ZMQ sender for sending hand IDs to the HUD."""

    def __init__(self, port="5555") -> None:
        """Initialize the ZMQSender and connect to the specified port.

        Args:
            port (str, optional): The port to connect to on localhost. Defaults to "5555".
        """
        self.context = zmq.Context()
        # Either a real zmq socket or its stand-in; they share only what is used.
        self.socket: Any
        if os.environ.get(HUD_NOTIFY_ENV) == "0":
            self.socket = _DiscardingSocket()
            log.info("HUD notifications disabled by %s=0", HUD_NOTIFY_ENV)
            return
        self.socket = self.context.socket(zmq.PUSH)
        # Set high water mark to prevent memory issues
        self.socket.setsockopt(zmq.SNDHWM, 1000)
        # Set send timeout to prevent blocking forever
        self.socket.setsockopt(zmq.SNDTIMEO, 100)  # 100ms timeout
        self.socket.connect(f"tcp://127.0.0.1:{port}")
        log.info(f"ZMQ sender connected to port {port}")

    def send_hand_id(self, hand_id, token: str | None = None) -> None:
        """Send a hand ID to the connected ZMQ server.

        Args:
            hand_id: The hand ID to send.
        """
        try:
            self.socket.send_string(encode_hand(hand_id, token), zmq.NOBLOCK)
            log.debug(f"Sent hand ID {hand_id} via ZMQ")
        except zmq.Again:
            log.warning(f"ZMQ queue full, dropping hand ID {hand_id}")
        except zmq.ZMQError as e:
            log.exception(f"Failed to send hand ID {hand_id}: {e}")

    def close(self) -> None:
        """Close the ZMQ socket and terminate the context.

        This method releases all ZMQ resources and logs the closure of the sender.
        """
        try:
            # Set linger to 0 to close immediately without waiting for pending messages
            self.socket.setsockopt(zmq.LINGER, 0)
            self.socket.close()
            # Terminate context with a timeout to prevent hanging
            self.context.term()
            log.info("ZMQ sender closed")
        except ZMQ_CLOSE_ERRORS as e:
            log.warning(f"Error during ZMQ sender close: {e}")
            # Force termination if there's an error
            with contextlib.suppress(builtins.BaseException):
                self.context.term()


@dataclass(frozen=True)
class FileImportResult:
    """What one file of the last bulk import gave, kept for per-room summaries (#612)."""

    site: str | None
    stored: int = 0
    duplicates: int = 0
    partial: int = 0
    skipped: int = 0
    errors: int = 0
    summaries: int = 0  # tournament summaries stored: not hands, so not in ``stored``
    is_summary_file: bool = False


def _site_name(fpdbfile: Any) -> str | None:
    site = getattr(fpdbfile, "site", None)
    return getattr(site, "name", None)


def _is_winamax_positioning_file(filepath: str) -> bool:
    """Winamax writes this sidecar alongside its hand histories."""
    return os.fsdecode(os.path.basename(filepath)).casefold() == "winamax_positioning_file.dat"


def is_valid_import_file(filepath: str) -> bool:
    """Check if a file is a valid candidate for import.

    Checks for:
    1. Hidden files (starting with .)
    2. Common system files
    3. Known binary, documentation, and ignored extensions

    Args:
        filepath: The full path to the file.

    Returns:
        bool: True if the file seems valid, False otherwise.
    """
    filename = os.path.basename(filepath)

    # 1. Skip hidden files and common system files
    if filename.startswith("."):
        return False

    if filename.lower() in ("desktop.ini", "thumbs.db") or _is_winamax_positioning_file(filepath):
        return False

    # 2. Check extension blacklist
    ext = os.path.splitext(filename)[1].lower()

    # List of extensions to explicitly ignore
    ignored_extensions = {
        # Images
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".bmp",
        ".ico",
        ".tiff",
        ".webp",
        ".svg",
        ".psd",
        # Archives
        ".zip",
        ".rar",
        ".7z",
        ".tar",
        ".gz",
        ".bz2",
        ".xz",
        ".iso",
        # Executables and Libraries
        ".exe",
        ".dll",
        ".so",
        ".dylib",
        ".bin",
        ".msi",
        ".app",
        ".bat",
        ".sh",
        ".cmd",
        # Media
        ".mp3",
        ".wav",
        ".mp4",
        ".avi",
        ".mkv",
        ".mov",
        ".flv",
        ".wmv",
        # Documents/Office (excluding xls/xlsx which are supported)
        ".md",
        ".pdf",
        ".doc",
        ".docx",
        ".ppt",
        ".pptx",
        ".odt",
        ".rtf",
        # Database
        ".db",
        ".db-wal",
        ".db-shm",
        ".sqlite",
        ".sqlite-wal",
        ".sqlite-shm",
        ".sqlite3",
        ".sqlite3-wal",
        ".sqlite3-shm",
        ".mdb",
        # Code/Compiled
        ".pyc",
        ".class",
        ".o",
        ".obj",
        ".py",
        # Test & sidecar reference data (shared with IdentifySite)
        *SIDECAR_EXTENSIONS,
    }

    if ext in ignored_extensions:
        return False

    return True


def cannot_list_directory(path: str) -> bool:
    """Whether ``path`` is a folder the system refuses to list, as macOS does an app's container."""
    if not os.path.isdir(path):
        return False
    try:
        os.listdir(path)
    except PermissionError:
        return True
    return False


class Importer:
    """Importer class for handling file imports and processing."""

    # Held on the class, not looked up through the module: at interpreter
    # shutdown CPython may set this module's globals (``sys`` among them) to
    # None before a leftover importer is freed (#1079).
    _is_finalizing = staticmethod(sys.is_finalizing)

    def __init__(self, caller, settings, config, sql=None, parent=None, event_bus=None) -> None:
        """Initialize the Importer for handling file imports and processing.

        Sets up configuration, database connections, and prepares internal state for importing files.

        Args:
            caller: The object that initiated the import process.
            settings: A dictionary of import settings.
            config: The configuration object.
            sql: Optional SQL connection or cursor.
            parent: Optional parent object, typically for GUI integration.
            event_bus: Optional EventBus for publishing domain events.
        """
        self.settings = settings
        self.caller = caller
        self.config = config
        self.sql = sql
        self.parent = parent
        self.event_bus = event_bus

        self.import_issues: list[Any] = []
        self.provenance_counts: dict[str, int] = {}
        self._last_provenance_counts: dict[str, int] = {}
        self.idsite = IdentifySite.IdentifySite(config)

        self.filelist: dict[str, IdentifySite.FPDBFile] = {}
        self._touched_tourneys: set[int] = set()  # their bubble factors are refreshed after the import (#446)
        self.file_results: dict[str, FileImportResult] = {}
        self.review_batch: ImportReviewBatch | None = None
        self.recovery_journal = None
        self.failed_files = FailureCache()
        self.dirlist: dict[Any, list[Any]] = {}
        self.dir_source_declarations: dict[tuple[str, str], SourceDeclaration] = {}
        self.refused_dirs: set[str] = set()  # watched folders the system refused to list
        self.removeFromFileList: dict[str, bool] = {}  # to remove deleted files
        self.monitor = False
        self.updatedsize: dict[str, int] = {}
        self.updatedtime: dict[str, float] = {}
        self.lines = None
        self.faobs = None  # File as one big string
        self.mode = None
        self.pos_in_file: dict[str, int] = {}  # dict to remember how far we have read in the file
        self._cancel_event = threading.Event()

        # Configuration of default parameters
        self.callHud = self.config.get_import_parameters().get("callFpdbHud")
        self.hud_notification_token: str | None = None
        self.hud_notification_guard: Callable[[], bool] | None = None
        self.settings.setdefault("handCount", 0)
        self.settings.setdefault("writeQSize", 1000)
        self.settings.setdefault("writeQMaxWait", 10)
        self.settings.setdefault("dropIndexes", "don't drop")
        self.settings.setdefault("dropHudCache", "don't drop")
        self.settings.setdefault("starsArchive", False)
        self.settings.setdefault("ftpArchive", False)
        self.settings.setdefault("testData", False)
        self.settings.setdefault("cacheHHC", False)
        # Populated only when cacheHHC is on (see runImport).
        self.handhistoryconverter: Any = None
        self.cached_hhcs: dict[str, Any] = {}

        self.writeq = None
        self.database = Database.Database(self.config, sql=self.sql)
        # Local-first (#680): when the config switches the effective database to
        # the embedded local SQLite, push imported hands asynchronously to the
        # configured server database. Activated only when the measured LAN RTT
        # justifies it (see docs/680-local-first-design.md).
        self._local_first_sync = None
        if self.config.get_db_parameters().get("db-local-first") == "1":
            from fpdb_3_legacy.local_first_sync import LocalFirstSync, ServerConfigView

            # self.sql is the local SQLite catalogue (its "?" placeholder): the
            # server connection builds its own from the server's db-server. The
            # path is the one Database resolved under dir_database, not the raw
            # local_path, so the worker opens the file the importer writes.
            # Running from construction so both runImport() and the live
            # runUpdated()/_run_updated_cycle() auto-import path are covered. The
            # worker can outlive this Importer, so it holds the config, not self.
            config = self.config
            self._local_first_sync = LocalFirstSync.shared(
                self.database,
                lambda: Database.Database(ServerConfigView(config)),
                self.database.db_path,
            )
            log.info(
                "Local-first sync enabled: writing %s, pushing to server %s",
                self.config.get_db_parameters().get("db-local-path"),
                self.config.get_db_parameters().get("db-host"),
            )
        # Explicit ids copied into PostgreSQL do not advance BIGSERIAL. Repair
        # every owned id sequence before auto/bulk import starts inserting rows.
        with self.database.transaction():
            self.database.repair_sequences()
        self.writerdbs: list[Any] = []
        # Workers computing a bulk import's all-in equities ahead of it (#443);
        # 1 is none. It used to open writer connections nothing wrote through.
        self.settings.setdefault("threads", 1)

        # Modification: specify port for ZMQ
        self.zmq_sender: ZMQSender | None = None

        # HandDataReporter for quality analysis
        self.hand_data_reporter = None
        #: What each PHH file imported (#381), for whoever wants more than the totals.
        self.phh_results: dict[str, PHHImportResult] = {}

        process_time()  # init clock in windows
        self.progress_start_cb: Callable[[int], None] | None = None
        self.progress_update_cb: Callable[[str, str], None] | None = None
        self.progress_end_cb: Callable[[], None] | None = None

    def enable_recovery_journal(self, profile_directory):
        """Explicitly opt in to local failure metadata for this importer."""
        from fpdb_3_legacy.import_recovery_journal import RecoveryJournal

        self.recovery_journal = RecoveryJournal(profile_directory, enabled=True)

    def disable_recovery_journal(self):
        """Stop capturing new failures without deleting existing metadata."""
        self.recovery_journal = None

    def set_progress_callbacks(
        self,
        start_cb: Callable[[int], None],
        update_cb: Callable[[str, str], None],
        end_cb: Callable[[], None],
    ) -> None:
        """Configure progress callbacks for thread-safe UI updates."""
        self.progress_start_cb = start_cb
        self.progress_update_cb = update_cb
        self.progress_end_cb = end_cb

    # Set functions
    def setMode(self, value) -> None:
        """Set the import mode for the Importer.

        Updates the mode attribute to control how files are processed during import.

        Args:
            value: The mode to set for the importer.
        """
        self.mode = value

    def setCallHud(self, value) -> None:
        """Enable or disable HUD calls during import.

        Sets the callHud attribute to control whether the HUD is notified during file imports.

        Args:
            value: Boolean or value indicating whether to call the HUD.
        """
        self.callHud = value

    def setCacheSessions(self, value) -> None:
        """Enable or disable session caching during import.

        Sets the cacheSessions attribute to control whether session data is cached.

        Args:
            value: Boolean or value indicating whether to cache sessions.
        """
        self.cacheSessions = value

    def setHandCount(self, value) -> None:
        """Set the hand count value in the import settings.

        Updates the 'handCount' setting to the specified integer value.

        Args:
            value: The new hand count to set.
        """
        self.settings["handCount"] = int(value)

    def setQuiet(self, value) -> None:
        """Set the quiet mode for the importer.

        Updates the 'quiet' setting to control the verbosity of the import process.

        Args:
            value: Boolean or value indicating whether to enable quiet mode.
        """
        self.settings["quiet"] = value

    def setHandsInDB(self, value) -> None:
        """Set the number of hands in the database.

        Updates the 'handsInDB' setting to the specified value.

        Args:
            value: The new number of hands to set in the database.
        """
        self.settings["handsInDB"] = value

    def setThreads(self, value) -> None:
        """Set how many worker processes a bulk import uses (#443).

        The workers parse the files ahead of the import and compute their exact
        all-in equities, which is where most of the time goes; the import
        itself stays sequential. 1 (the default) uses none, -1 every core but
        one, up to four. Auto-import never uses them.

        Args:
            value: The number of worker processes, or -1 for automatic.
        """
        self.settings["threads"] = value

    def setDropIndexes(self, value) -> None:
        """Set the dropIndexes setting for the importer.

        Updates the 'dropIndexes' setting to control index dropping behavior during import.

        Args:
            value: The value to set for the dropIndexes setting.
        """
        self.settings["dropIndexes"] = value

    def setHandDataReporter(self, reporter) -> None:
        """Enable HandDataReporter for detailed import analysis.

        Args:
            reporter: HandDataReporter instance
        """
        self.hand_data_reporter = reporter
        log.info(f"HandDataReporter enabled with level: {reporter.report_level}")

    def setDropHudCache(self, value) -> None:
        """Set the dropHudCache setting for the importer.

        Updates the 'dropHudCache' setting to control HUD cache dropping behavior during import.

        Args:
            value: The value to set for the dropHudCache setting.
        """
        self.settings["dropHudCache"] = value

    def setStarsArchive(self, value) -> None:
        """Set the starsArchive setting for the importer.

        Updates the 'starsArchive' setting to control PokerStars hand history archiving.

        Args:
            value: The value to set for the starsArchive setting.
        """
        self.settings["starsArchive"] = value

    def setFTPArchive(self, value) -> None:
        """Set the ftpArchive setting for the importer.

        Updates the 'ftpArchive' setting to control FTP hand history archiving.

        Args:
            value: The value to set for the ftpArchive setting.
        """
        self.settings["ftpArchive"] = value

    def setPrintTestData(self, value) -> None:
        """Set the testData setting for the importer.

        Updates the 'testData' setting to control whether test data is printed during import.

        Args:
            value: The value to set for the testData setting.
        """
        self.settings["testData"] = value

    def setFakeCacheHHC(self, value) -> None:
        """Set the cacheHHC setting for the importer.

        Updates the 'cacheHHC' setting to control fake hand history converter caching.

        Args:
            value: The value to set for the cacheHHC setting.
        """
        self.settings["cacheHHC"] = value

    def getCachedHHC(self, path: str | None = None):
        """Retrieve a cached hand history converter (``None`` when there is none).

        Args:
            path: return the converter for that file; defaults to the last one
                imported. Caching only happens when ``cacheHHC`` is enabled, so
                this used to raise AttributeError instead of answering "nothing
                cached".

        Returns:
            The cached hand history converter instance, or None.
        """
        if path is not None:
            return self.cached_hhcs.get(path, None)
        return self.handhistoryconverter

    #   def setWatchTime(self):
    #       self.updated = time()

    def setIpokerRooms(self, rooms: dict[str, str]) -> None:
        """Set the room the user chose for each iPoker hero nothing else could place (#702)."""
        self.idsite.choose_ipoker_rooms(rooms)

    def clearFileList(self) -> None:
        """Clear all tracked file lists and related state.

        Resets the updated size, update time, file position, and file list dictionaries to empty.
        """
        self.updatedsize = {}
        self.updatedtime = {}
        self.pos_in_file = {}
        self.filelist = {}
        self.phh_results = {}
        # Reassigned rather than cleared in place: callers that build an
        # Importer without running __init__ rely on this creating the cache.
        self.failed_files = FailureCache()

    def close(self) -> None:
        """Release every database connection this importer opened (#282).

        An importer holds its own connection plus one per writer thread, and
        nothing else owns them. Until this existed the only way to let them go
        was to end the process, so a caller that imports and then deletes or
        replaces the database file found it still in use -- harmless on POSIX,
        which unlinks an open file happily, and a ``WinError 32`` on Windows,
        where it is not allowed.

        Idempotent and best-effort: closing is what shutdown paths do while
        something else has already gone wrong, so one connection that refuses
        must not strand the others behind it.
        """
        sync = getattr(self, "_local_first_sync", None)
        if sync is not None:
            sync.release()
            self._local_first_sync = None
        databases = [getattr(self, "database", None), *(getattr(self, "writerdbs", None) or [])]
        self.writerdbs = []
        for database in databases:
            if database is None:
                continue
            try:
                database.close_connection()
            except Exception:  # noqa: BLE001 - one bad handle must not keep the rest open
                log.exception("Could not close an importer database connection")

    def _mark_outbox(self) -> None:
        """Register the hands just committed in the local-first outbox (#680).

        ``database.hids`` holds the ids inserted by the last bulk commit, so this
        runs right after a successful hand import, inside the same process.
        """
        sync = getattr(self, "_local_first_sync", None)
        if sync is None:
            return
        hids = list(getattr(self.database, "hids", []) or [])
        if hids:
            sync.mark(hids)

    def logImport(self, type, file, stored, dups, partial, skipped, errs, ttime, id) -> None:
        """Log the results of an import operation to the database.

        Records import statistics such as the number of hands processed, duplicates, partials, skipped, errors, and timing information.

        Args:
            type: The type of import operation.
            file: The file being imported.
            stored: Number of hands successfully stored.
            dups: Number of duplicate hands found.
            partial: Number of partially imported hands.
            skipped: Number of skipped hands.
            errs: Number of errors encountered.
            ttime: Time taken for the import operation.
            id: The database ID associated with the file.
        """
        hands = stored + dups + partial + skipped + errs
        now = datetime.datetime.utcnow()
        ttime100 = ttime * 100
        with self.database.transaction():
            self.database.updateFile(
                [
                    type,
                    now,
                    now,
                    hands,
                    stored,
                    dups,
                    partial,
                    skipped,
                    errs,
                    ttime100,
                    True,
                    id,
                ],
            )

    def addFileToList(self, fpdbfile) -> None:
        """Add a file to the database and assign a file ID.

        Extracts the file name, retrieves or stores its ID in the database, and updates the file object.

        Args:
            fpdbfile: The file object to add and update with a file ID.
        """
        if fpdbfile.site is None and fpdbfile.ftype != "phh":
            msg = f"Cannot register unidentified file: {fpdbfile.path}"
            raise ValueError(msg)
        source_name = fpdbfile.site.name if fpdbfile.site is not None else PHH_SITE_NAME
        if fpdbfile.site is not None and fpdbfile.site.filter_name == "iPoker":
            declaration = fpdbfile.source_declaration
            source_name = declaration.room if declaration else "iPoker"
        file = os.path.splitext(os.path.basename(fpdbfile.path))[0]
        # Filenames are str on Python 3; decode only if a bytes path slips in.
        if isinstance(file, bytes):
            file = file.decode("utf8", "replace")
        if fpdbfile.ftype == "phh":
            # Never a room file's row, nor another directory's 1.phh (see phh_file_name).
            file = phh_file_name(fpdbfile.path)
        fpdbfile.fileId = self.database.get_id(file)
        if not fpdbfile.fileId:
            now = datetime.datetime.utcnow()
            with self.database.transaction():
                fpdbfile.fileId = self.database.storeFile(
                    [file, source_name, now, now, 0, 0, 0, 0, 0, 0, 0, False],
                )

    # Add an individual file to filelist
    def addImportFile(self, filename, site="auto", *, live=False, source_declaration=None, folder_source_declaration=None,
                      expected_source_digest=None) -> bool:
        """Add a single file to the import list and associate it with a site.

        Processes the file, determines its site, adds it to the file list, and updates site IDs as needed.

        Args:
            filename: The path to the file to import.
            site: The site identifier or "auto" to detect automatically.
            source_declaration: Optional explicit source for this file. Currently
                supported by the PokerStars-format converter.

        Returns:
            bool: True if the file was successfully added, False otherwise.
        """
        if source_declaration is not None or folder_source_declaration is not None:
            from fpdb_3_legacy.hand_provenance import SourceDeclaration

            if any(value is not None and not isinstance(value, SourceDeclaration)
                   for value in (source_declaration, folder_source_declaration)):
                raise TypeError("source_declaration must be a SourceDeclaration")
        # DEBUG->print("addimportfile: filename is a", filename.__class__, filename)
        # filename not guaranteed to be unicode
        # A positioning sidecar is never a failed history. Do not cache it.
        if _is_winamax_positioning_file(filename):
            return False
        if (
            self.filelist.get(filename) is not None
            or self.failed_files.failed(filename)
            or not os.path.exists(filename)
        ):
            return False

        if not self._is_valid_import_file(filename):
            self.failed_files.remember(filename)
            return False

        if is_phh_path(filename):
            if source_declaration is not None:
                raise ValueError("Source declarations are not supported for PHH files")
            # A PHH file is a format, not a room: it is recognised by its extension and
            # imported by the PHH adapter, never offered to the room identifier.
            fpdbfile = IdentifySite.FPDBFile(filename)
            fpdbfile.ftype = "phh"
            self.addFileToList(fpdbfile)
            self.filelist[filename] = fpdbfile
            return True

        self.idsite.processFile(filename)
        if self.idsite.get_fobj(filename):
            fpdbfile = self.idsite.filelist[filename]
        else:
            reason = self.idsite.unsupported_reason(filename)
            if reason:
                log.warning(f"Not imported: '{filename}': {reason}")
            else:
                log.warning(f"siteId Failed for: '{filename}'")
            self.failed_files.remember(filename)
            return False

        # A watched folder can also contain summaries or files in another format.
        # Its declaration applies only to matching hand histories.
        if (source_declaration is None and folder_source_declaration is not None and fpdbfile.site is not None
                and fpdbfile.ftype == "hh"):
            from fpdb_3_legacy.BetOnlineToFpdb import BETONLINE_ROOMS
            from fpdb_3_legacy.hand_provenance import ipoker_native_rooms
            from fpdb_3_legacy.WinningToFpdb import WPN_ROOMS

            filter_name = fpdbfile.site.filter_name
            if (filter_name == "PokerStars"
                    or (filter_name == "Merge" and folder_source_declaration.room == "Merge")
                    or (filter_name == "KingsClub" and folder_source_declaration.room == "KingsClub")
                    or (filter_name == "Unibet" and folder_source_declaration.room == "Unibet")
                    or (filter_name == "PartyPoker" and folder_source_declaration.room == "PartyPoker")
                    or (filter_name == "Fulltilt" and folder_source_declaration.room == "Full Tilt Poker")
                    or (filter_name == "GGPoker" and folder_source_declaration.room == "GGPoker")
                    or (filter_name == "Winamax" and folder_source_declaration.room == "Winamax")
                    or (filter_name == "BetRivers" and folder_source_declaration.room == "BetRivers")
                    or (filter_name == "CoinPoker" and folder_source_declaration.room == "CoinPoker")
                    or (filter_name == "BetOnline" and folder_source_declaration.room in BETONLINE_ROOMS)
                    or (filter_name == "Winning" and folder_source_declaration.room in WPN_ROOMS)
                    or (filter_name == "iPoker" and folder_source_declaration.room in ipoker_native_rooms(self.config))):
                source_declaration = folder_source_declaration
        if source_declaration is None:
            source_declaration = fpdbfile.source_declaration
        if source_declaration is not None:
            from fpdb_3_legacy.BetOnlineToFpdb import BETONLINE_ROOMS
            from fpdb_3_legacy.evenbet_rooms import canonical_evenbet_room
            from fpdb_3_legacy.hand_provenance import ipoker_native_rooms
            from fpdb_3_legacy.WinningToFpdb import WPN_ROOMS

            filter_name = fpdbfile.site.filter_name if fpdbfile.site else None
            merge_declaration = filter_name == "Merge" and source_declaration.room == "Merge"
            kingsclub_declaration = filter_name == "KingsClub" and source_declaration.room == "KingsClub"
            unibet_declaration = filter_name == "Unibet" and source_declaration.room == "Unibet"
            party_declaration = filter_name == "PartyPoker" and source_declaration.room == "PartyPoker"
            fulltilt_declaration = filter_name == "Fulltilt" and source_declaration.room == "Full Tilt Poker"
            gg_declaration = filter_name == "GGPoker" and (
                source_declaration.room == "GGPoker" or canonical_evenbet_room(source_declaration.room)
            )
            winamax_declaration = filter_name == "Winamax" and source_declaration.room == "Winamax"
            betrivers_declaration = filter_name == "BetRivers" and source_declaration.room == "BetRivers"
            coinpoker_declaration = filter_name == "CoinPoker" and source_declaration.room == "CoinPoker"
            betonline_declaration = filter_name == "BetOnline" and source_declaration.room in BETONLINE_ROOMS
            wpn_declaration = filter_name == "Winning" and source_declaration.room in WPN_ROOMS
            ipoker_declaration = filter_name == "iPoker" and source_declaration.room in ipoker_native_rooms(self.config)
            if (filter_name != "PokerStars" and not merge_declaration and not kingsclub_declaration and not unibet_declaration
                    and not party_declaration and not fulltilt_declaration
                    and not gg_declaration and not winamax_declaration
                    and not betrivers_declaration and not coinpoker_declaration and not betonline_declaration
                    and not wpn_declaration and not ipoker_declaration):
                raise ValueError("Source declaration is unsupported for this text format")
        if source_declaration is not None and fpdbfile.ftype != "hh":
            raise ValueError("Source declarations require a hand-history-only file")
        if live and fpdbfile.site is not None:
            live_room = source_declaration.room if source_declaration else fpdbfile.site.name
            if fpdbfile.site.filter_name == "iPoker" and source_declaration is None:
                return False
            if not allows_live_use(live_room):
                log.info("Not importing from a live folder: room has no live features")
                return False
        fpdbfile.source_declaration = source_declaration
        fpdbfile.expected_source_digest = expected_source_digest
        self.addFileToList(fpdbfile)
        self.filelist[filename] = fpdbfile
        return fpdbfile.site is not None

    def _is_valid_import_file(self, filepath: str) -> bool:
        return is_valid_import_file(filepath)

    # Called from GuiBulkImport to add a file or directory. Bulk import never monitors
    def addBulkImportImportFileOrDir(self, inputPath, site="auto"):
        """Add a file or all files in a directory to the bulk import list.

        Handles both individual files and directories, recursively adding all files in a directory to the import list.

        Args:
            inputPath: The path to a file or directory to import.
            site: The site identifier or "auto" to detect automatically.

        Returns:
            bool: True if files were successfully added, False otherwise.
        """
        # for windows platform, force os.walk variable to be unicode
        # see fpdb-main post 9th July 2011
        if self.config.posix:
            pass
        else:
            inputPath = str(inputPath)

        if os.path.isdir(inputPath):
            for subdir in os.walk(inputPath):
                for file in subdir[2]:
                    filepath = os.path.join(subdir[0], file)
                    if self._is_valid_import_file(filepath):
                        self.addImportFile(filepath, site=site)
            return True
        else:
            if _is_winamax_positioning_file(inputPath):
                return False
            if self._is_valid_import_file(inputPath):
                return self.addImportFile(inputPath, site=site)
            else:
                log.warning(f"Skipping invalid file: {inputPath}")
                return False

    # Add a directory of files to filelist. Each (site, content type) key owns
    # one path, so all enabled sites and both hand-history/tournament-summary
    # directories can be monitored concurrently.
    def addImportDirectory(
        self,
        dir,
        monitor=False,
        site=("default", "hh"),
        filter="passthrough",
        *,
        live=False,
        source_declaration=None,
    ) -> None:
        """Add all files from a directory to the import list, optionally enabling monitoring.

        Recursively scans the specified directory, adding files modified in the last 12 hours to the import list. Optionally enables monitoring for the directory.

        Args:
            dir: The directory path to import files from.
            monitor: Whether to enable monitoring for new files in the directory.
            site: The site identifier tuple.
            filter: The filter name to use for imported files.
        """
        # gets called by GuiAutoImport.
        # This should really be using os.walk
        # http://docs.python.org/library/os.html
        # A monitored folder feeds live import even when requested outside the
        # Auto Import dialog. Manual directory imports remain available.
        if monitor and isinstance(site, tuple) and site and not allows_live_use(site[0]):
            log.info("Not monitoring %s: this room has no live features", site[0])
            return
        if os.path.isdir(dir):
            if monitor is True:
                # A changed declaration must also apply to already tracked files.
                # Re-register the watch so incremental reads cannot retain old evidence.
                previous = self.dirlist.get(site)
                if previous is not None and (previous[0] != dir or
                        self.dir_source_declarations.get(site) != source_declaration):
                    self.removeImportDirectory(site=site)
                self.monitor = True
                self.dirlist[site] = [dir, filter]
                if source_declaration is None:
                    self.dir_source_declarations.pop(site, None)
                else:
                    self.dir_source_declarations[site] = source_declaration

            # os.walk drops a refused listing unless told otherwise, and a
            # folder macOS keeps fpdb out of then reads as one with no new
            # hands: auto-import ran, imported nothing and said nothing.
            refusals: list[OSError] = []
            for subdir in os.walk(dir, onerror=refusals.append):
                for file in subdir[2]:
                    filename = os.path.join(subdir[0], file)
                    # ignore symbolic links (Linux & Mac)
                    if os.path.islink(filename):
                        log.info(f"Ignoring symlink {filename}")
                        continue
                    if not self._is_valid_import_file(filename) or self.failed_files.failed(filename):
                        continue
                    try:
                        modified_at = os.stat(filename).st_mtime
                    except OSError as e:
                        # os.walk listed the name; the client can still rotate or
                        # delete it before we get to stat it. Raising here aborted
                        # the whole cycle -- every other tracked file included --
                        # over one file that is simply no longer there.
                        log.debug("Skipping %s: %s", filename, e)
                        continue
                    if (time() - modified_at) <= 43200:  # look all files modded in the last 12 hours
                        # need long time because FTP in Win does not
                        # update the timestamp on the HH during session
                        self.addImportFile(filename, "auto", live=monitor or live, folder_source_declaration=source_declaration)
            self._report_refused_listing(dir, refusals)
        else:
            log.warning(
                f"Attempted to add non-directory '{dir!s}' as an import directory",
            )

    def _report_refused_listing(self, dir: str, refusals: list[OSError]) -> None:
        """Warn once that ``dir`` could not be listed, and again only after it could be.

        Auto-import walks every watched folder on each cycle; one warning per
        refusal is enough to say why its hands stop arriving.
        """
        # Instances built without __init__ (tests) have no record yet.
        refused = self.__dict__.setdefault("refused_dirs", set())
        denied = [error for error in refusals if isinstance(error, PermissionError)]
        if not denied:
            refused.discard(dir)
            return
        if dir in refused:
            return
        refused.add(dir)
        log.warning(
            "Cannot list %s (%s): its new hands are not imported. On macOS, allow the app that "
            "launches fpdb (your terminal, or fpdb itself) in System Settings > Privacy & Security > "
            "Full Disk Access, then restart fpdb.",
            denied[0].filename or dir,
            denied[0].strerror,
        )

    def removeImportDirectory(self, dir=None, site=None) -> None:
        """Remove monitored import directories and stale files below them.

        ``GuiAutoImport`` can reload paths while running.  The importer keeps a
        persistent ``dirlist`` and ``filelist`` for incremental polling, so
        deleting only the config entry is not enough: files from removed
        directories would continue to be checked/imported.
        """
        removed_dirs = []
        for key, value in list(self.dirlist.items()):
            watched_dir = value[0]
            if (site is not None and key == site) or (dir is not None and watched_dir == dir):
                removed_dirs.append(watched_dir)
                del self.dirlist[key]
                self.dir_source_declarations.pop(key, None)

        if dir is not None and not removed_dirs:
            removed_dirs.append(dir)

        for watched_dir in removed_dirs:
            watched_prefix = os.path.abspath(watched_dir)
            for filename in list(self.filelist.keys()):
                try:
                    file_path = os.path.abspath(filename)
                    common = os.path.commonpath([watched_prefix, file_path])
                except ValueError:
                    continue
                if common == watched_prefix:
                    self.filelist.pop(filename, None)
                    self.updatedsize.pop(filename, None)
                    self.updatedtime.pop(filename, None)
                    self.pos_in_file.pop(filename, None)
            for failed_path in list(self.failed_files):
                try:
                    # The cache accepts bytes paths, which commonpath cannot mix
                    # with the str prefix, so normalise before comparing.
                    file_path = os.path.abspath(os.fsdecode(failed_path))
                    common = os.path.commonpath([watched_prefix, file_path])
                except ValueError:
                    continue
                if common == watched_prefix:
                    self.failed_files.discard(failed_path)

    def provenance_report(self):
        """Return aggregate source decisions recorded during the current import."""
        from fpdb_3_legacy.hand_provenance import summarize_provenance_counts

        return summarize_provenance_counts(self._last_provenance_counts)

    def _record_provenance(self, counts) -> None:
        for reason, count in counts.items():
            self.provenance_counts[reason] = self.provenance_counts.get(reason, 0) + count
            self._last_provenance_counts[reason] = self._last_provenance_counts.get(reason, 0) + count

    def runImport(self):
        """Run the import process for all files in the file list.

        Initializes import settings, processes all files, performs post-import cleanup, and returns import statistics and duration.

        Returns:
            tuple: A tuple containing the number of stored, duplicate, partial, skipped, and error hands, and the total import duration in seconds.
        """
        self._cancel_event.clear()
        # A bulk import is started by the user, who has had the chance to free the disk or
        # restore the file; a fault that is still there halts this run again at once.
        self.reset_storage_fault()
        if self._local_first_sync is not None:
            self._local_first_sync.start()

        # Initial setup
        start = datetime.datetime.now()
        starttime = time()
        log.info(
            f"Started at {start} -- {len(self.filelist)} files to import. indexes: {self.settings['dropIndexes']}",
        )
        if self.settings["dropIndexes"] == "auto":
            self.settings["dropIndexes"] = self.calculate_auto2(
                self.database,
                12.0,
                500.0,
            )
        if "dropHudCache" in self.settings and self.settings["dropHudCache"] == "auto":
            self.settings["dropHudCache"] = self.calculate_auto2(
                self.database,
                25.0,
                500.0,
            )  # returns "drop"/"don't drop"

        (totstored, totdups, totpartial, totskipped, toterrors) = self.importFiles(None)

        # Tidying up after import
        # if 'dropHudCache' in self.settings and self.settings['dropHudCache'] == 'drop':
        #    log.info(("rebuild_caches"))
        #    self.database.rebuild_caches()
        # else:
        #    log.info(("runPostImport"))
        self.runPostImport()
        if self.storage_fault is None:
            self.database.analyzeDB()
        endtime = time()

        # Publish BatchImportCompleted event (new architecture)
        if self.event_bus and BatchImportCompletedEvent:
            try:
                batch_id = f"batch_{start.strftime('%Y%m%d_%H%M%S')}"
                total_hands = totstored + totdups + totpartial + toterrors
                event = BatchImportCompletedEvent(
                    batch_id=batch_id,
                    total_hands=total_hands,
                    successful_hands=totstored,
                    failed_hands=toterrors,
                    duration_seconds=endtime - starttime,
                )
                self.event_bus.publish(event.event_type, event.to_dict())
                log.debug(f"Published BatchImportCompletedEvent: {batch_id}, {total_hands} hands")
            except Exception as e:  # intentional broad catch: event bus subscribers are optional runtime hooks.
                log.warning(f"Failed to publish BatchImportCompletedEvent: {e}")

        return (
            totstored,
            totdups,
            totpartial,
            totskipped,
            toterrors,
            endtime - starttime,
        )

    # end def runImport

    def request_cancel(self) -> None:
        """Ask the current import to stop at its next safe boundary."""
        self._cancel_event_for_run().set()

    def clear_cancel(self) -> None:
        """Prepare an importer for a new run after a previous stop request."""
        self._cancel_event_for_run().clear()

    def _cancel_event_for_run(self) -> threading.Event:
        """Return the run's cancellation event, including for legacy test doubles."""
        event = getattr(self, "_cancel_event", None)
        if event is None:
            event = threading.Event()
            self._cancel_event = event
        return event

    def _cancel_requested(self) -> bool:
        return self._cancel_event_for_run().is_set()

    # Set once the database file or its disk has failed (#969). From then on nothing is
    # written, no source file is moved and no read offset advances: the hand histories
    # are the only copy of what could not be stored.
    storage_fault: FpdbStorageFaultError | None = None

    def _halt_on_storage_fault(self, error: BaseException, filepath: str | None = None) -> None:
        """Stop every write after a damaged database: keep the evidence, tell the user, once."""
        already = self.storage_fault is not None
        if not already:
            fault = error if isinstance(error, FpdbStorageFaultError) else FpdbStorageFaultError(str(error))
            self.storage_fault = fault
        log.error(
            "The database is damaged (%s) while importing %s. Imports are stopped, no file was moved "
            "and the read position was kept; restart after the database is repaired or restored.",
            error,
            filepath or "a file",
        )
        # Abandon the open transaction without touching the damaged file any further.
        with contextlib.suppress(Exception):
            self.database.rollback(force=True)
        if already:
            return
        db_path = getattr(self.database, "db_path", None)
        kept = None
        if db_path and getattr(self.database, "backend", None) == getattr(self.database, "SQLITE", "sqlite"):
            kept = preserve_database_files(db_path, f"import fault: {error}")
        caller = getattr(self, "caller", None)
        add_text = getattr(caller, "addText", None)
        if callable(add_text):
            where = f" Copy kept in {kept}." if kept else ""
            add_text(
                f"\nDatabase damaged: imports stopped, no hand history was moved.{where} "
                "Back up the .db, -wal and -shm files together before any repair.",
                "error",
            )

    def reset_storage_fault(self) -> None:
        """Allow imports again: only the user starting a new run decides the database is back."""
        self.storage_fault = None

    def _read_offset(self, filepath: str) -> tuple[bool, int | None]:
        """Where a file was read up to, to put back if the write that follows fails."""
        # getattr: some callers build an Importer without __init__.
        offsets: dict[str, int] = getattr(self, "pos_in_file", {})
        return filepath in offsets, offsets.get(filepath)

    def _restore_read_offset(self, filepath: str, had: bool, before: int | None) -> None:
        """Put a file's read position back to where it was before a write that failed."""
        if had and before is not None:
            self.pos_in_file[filepath] = before
        else:
            self.pos_in_file.pop(filepath, None)

    def runPostImport(self) -> None:
        """Perform post-import cleanup operations on the database.

        Cleans up tournament types, weeks, and months, and resets the database clean state after import.
        """
        if self.storage_fault is not None:
            return
        self.database.cleanUpTourneyTypes()
        self.database.cleanUpWeeksMonths()
        self.database.resetClean()
        self._refresh_bubble_factors()

    def _note_tourney(self, tourney_id: Any) -> None:
        """Remember a tournament this import touched: its bubble factors are refreshed afterwards (#446)."""
        if tourney_id is not None:
            # getattr: some callers build an Importer without __init__.
            self._touched_tourneys = getattr(self, "_touched_tourneys", set()) | {int(tourney_id)}

    def _refresh_bubble_factors(self) -> None:
        touched: set[int] = getattr(self, "_touched_tourneys", set())
        self._touched_tourneys = set()
        if touched:
            from fpdb_3_legacy import bubble_factors

            bubble_factors.refresh_tourneys(self.database, touched)

    def importFiles(self, q):
        """Import all files in the file list and aggregate import statistics.

        Processes each file in the file list, updates progress, logs results, and handles file movement on success or failure.

        Args:
            q: Unused parameter, reserved for future use.

        Returns:
            tuple: A tuple containing the total number of stored, duplicate, partial, skipped, and error hands.
        """
        self._last_provenance_counts = {}
        totstored = 0
        totdups = 0
        totpartial = 0
        totskipped = 0
        toterrors = 0
        self.file_results = {}

        # prepare progress popup window
        has_callbacks = all(
            callback is not None for callback in (self.progress_start_cb, self.progress_update_cb, self.progress_end_cb)
        )

        if not has_callbacks:
            ProgressDialog = ImportProgressDialog(len(self.filelist), self.parent)
            ProgressDialog.resize(500, 200)
            ProgressDialog.show()
        else:
            assert self.progress_start_cb is not None
            self.progress_start_cb(len(self.filelist))

        prefetch = self._start_equity_prefetch()
        # Counted once and kept up to date: counting again for each file, only for
        # this display, is a scan of Hands and two network round trips (#705).
        try:
            hands_in_db = self.database.getHandCount()
        except Exception as e:  # intentional broad catch: only a storage fault is handled here.
            if not is_storage_fault(e):
                if prefetch is not None:
                    prefetch.close()
                raise
            # The file was damaged before this run started: halt like a failed write (#969).
            self._halt_on_storage_fault(e)
            hands_in_db = 0
            toterrors += 1
        try:
            for f in self.filelist:
                if self._cancel_requested() or self.storage_fault is not None:
                    break
                offset_had, offset_before = self._read_offset(f)
                if not has_callbacks:
                    ProgressDialog.progress_update(f, str(hands_in_db))
                else:
                    assert self.progress_update_cb is not None
                    self.progress_update_cb(f, str(hands_in_db))
                if prefetch is not None:
                    prefetch.before_import(f)

                try:
                    with background_work("bulk-import-file"):
                        (stored, duplicates, partial, skipped, errors, ttime, detected) = self._import_despatch(
                            self.filelist[f]
                        )
                    # Periodic latency report when FPDB_LATENCY_LOG_INTERVAL is set (#680).
                    latency_profile.maybe_log()
                    # The parser's room when it found one: a PokerTracker-format file is
                    # identified as "PokerTracker" and only parsing tells Merge from Everest.
                    room = detected if isinstance(detected, str) and detected else _site_name(self.filelist[f])
                    self.file_results[f] = (
                        FileImportResult(
                            room,
                            duplicates=duplicates,
                            partial=partial,
                            skipped=skipped,
                            errors=errors,
                            summaries=stored,
                            is_summary_file=True,
                        )
                        if self.filelist[f].ftype == "summary"
                        else FileImportResult(room, stored, duplicates, partial, skipped, errors)
                    )
                    totstored += stored
                    totdups += duplicates
                    totpartial += partial
                    totskipped += skipped
                    toterrors += errors
                    if self.filelist[f].ftype != "summary":
                        hands_in_db += stored

                    self.logImport(
                        "bulk",
                        f,
                        stored,
                        duplicates,
                        partial,
                        skipped,
                        errors,
                        ttime,
                        self.filelist[f].fileId,
                    )
                except BackgroundWorkCancelled:
                    self.database.rollback()
                    log.info("Bulk import cancelled at a safe file boundary.")
                    break
                except SourceRevisionChanged:
                    self.database.rollback()
                    self._restore_read_offset(f, offset_had, offset_before)
                    self.file_results[f] = FileImportResult(_site_name(self.filelist[f]), errors=1)
                    toterrors += 1
                    log.warning("Previewed source changed. A new preview is required.")
                    continue
                except Exception as e:  # intentional broad catch: file import must isolate per-file failures.
                    if is_storage_fault(e):
                        # Not this file's fault: leave it where it is, unread, and stop (#969).
                        self._restore_read_offset(f, offset_had, offset_before)
                        self._halt_on_storage_fault(e, f)
                        self.file_results[f] = FileImportResult(_site_name(self.filelist[f]), errors=1)
                        toterrors += 1
                        break
                    self.database.rollback()
                    log.exception(f"A fatal error occurred while processing file: {f}. Error: {e}")
                    self.file_results[f] = FileImportResult(_site_name(self.filelist[f]), errors=1)
                    toterrors += 1
                    self._relocate_processed_file(f, failed=True)
                    background_checkpoint("bulk-import-file")
                    continue

                # Optionally archive the file once processed: successful imports go to
                # the "imported" directory, files that produced errors to the "failed" one.
                self._relocate_processed_file(f, failed=errors > 0)
                # Files are the current import transaction boundary. Yield only
                # after offsets, duplicate handling and the transaction are settled.
                background_checkpoint("bulk-import-file")
        finally:
            if prefetch is not None:
                prefetch.close()

        if not has_callbacks:
            ProgressDialog.accept()
            del ProgressDialog
        else:
            assert self.progress_end_cb is not None
            self.progress_end_cb()

        return totstored, totdups, totpartial, totskipped, toterrors

    # end def importFiles

    def _start_equity_prefetch(self) -> import_prefetch.EquityPrefetch | None:
        """Start the workers that compute the files' all-in equities ahead of a bulk import (#443).

        None for auto-import, whose latency the HUD waits on, without the
        equity engine, with fewer than two hand history files, and in the
        packaged builds until their multiprocessing dispatch
        (subprocess_launch.dispatch_multiprocessing) is checked on a bundle.
        """
        workers = import_prefetch.worker_count(self.settings.get("threads"))
        if self.mode == "auto" or workers == 0 or getattr(sys, "frozen", False) or getattr(sys, "oxidized", False):
            return None
        jobs = [
            import_prefetch.PrefetchJob(path, fpdbfile.site.filter_name, fpdbfile.site.name, bool(fpdbfile.archive))
            for path, fpdbfile in self.filelist.items()
            if fpdbfile.ftype in ("hh", "both") and fpdbfile.site is not None
        ]
        if len(jobs) < 2 or load_poker_eval() is None:
            return None
        try:
            prefetch = import_prefetch.EquityPrefetch(self.config, min(workers, len(jobs)))
            prefetch.submit(jobs)
        except (OSError, RuntimeError, ValueError):
            log.warning("Importing without equity workers: they could not start", exc_info=True)
            return None
        return prefetch

    def _relocate_processed_file(self, filepath: str, *, failed: bool) -> None:
        """Move a just-processed file to the configured imported/failed directory.

        Controlled by the importer settings:
          - ``moveimportedfiles`` / ``moveImportedFilesDir`` for successful imports,
          - ``movefailedfiles`` / ``moveFailedFilesDir`` for files with errors.
        No-op if the relevant flag is disabled or no target directory is set, so
        the default behaviour is to leave files in place.

        Args:
            filepath: Path of the file that was just processed.
            failed: True if the file failed to import (errors or exception).
        """
        if failed:
            enabled = self.settings.get("movefailedfiles")
            target_dir = self.settings.get("moveFailedFilesDir")
        else:
            enabled = self.settings.get("moveimportedfiles")
            target_dir = self.settings.get("moveImportedFilesDir")

        if not enabled or not target_dir:
            return

        kind = "failed" if failed else "imported"
        try:
            os.makedirs(target_dir, exist_ok=True)
            dest = os.path.join(target_dir, os.path.basename(filepath))
            shutil.move(filepath, dest)
            log.info(f"Moved {kind} file {filepath!r} to {dest!r}")
        except (shutil.Error, OSError) as e:
            log.exception(f"Error moving {kind} file {filepath!r} to {target_dir!r}: {e}")

    def setMoveImportedFiles(self, enabled, target_dir=None) -> None:
        """Enable/disable moving successfully imported files, with an optional target dir."""
        self.settings["moveimportedfiles"] = bool(enabled)
        if target_dir is not None:
            self.settings["moveImportedFilesDir"] = target_dir

    def setMoveFailedFiles(self, enabled, target_dir=None) -> None:
        """Enable/disable moving files that failed to import, with an optional target dir."""
        self.settings["movefailedfiles"] = bool(enabled)
        if target_dir is not None:
            self.settings["moveFailedFilesDir"] = target_dir

    def _import_despatch(self, fpdbfile):
        """Dispatch the import process for a given file based on its type.

        Determines the file type and calls the appropriate import method, returning import statistics and detected site name.

        Args:
            fpdbfile: The file object to import.

        Returns:
            tuple: A tuple containing the number of stored, duplicate, partial, skipped, and error hands, the import time, and the detected site name.
        """
        stored, duplicates, partial, skipped, errors, ttime = 0, 0, 0, 0, 0, 0
        detected_sitename = None
        if fpdbfile.ftype in ("hh", "both"):
            (stored, duplicates, partial, skipped, errors, ttime, detected_sitename) = self._import_hh_file(fpdbfile)
        if fpdbfile.ftype == "summary":
            (stored, duplicates, partial, skipped, errors, ttime) = self._import_summary_file(fpdbfile)
        if fpdbfile.ftype == "phh":
            (stored, duplicates, partial, skipped, errors, ttime) = self._import_phh_file(fpdbfile)
            detected_sitename = PHH_SITE_NAME
        # Before the summary below: it resets the bulk buffers, database.hids included.
        self._mark_outbox()
        if fpdbfile.ftype == "both" and fpdbfile.path not in self.updatedsize:
            self._import_summary_file(fpdbfile)
        #    pass
        log.debug(f"_import_summary_file.ttime: {ttime:.3f} {fpdbfile.ftype}")

        return (stored, duplicates, partial, skipped, errors, ttime, detected_sitename)

    def phh_summary(self) -> PHHImportResult | None:
        """The PHH files of this run added up, or ``None`` when there were none."""
        if not self.phh_results:
            return None
        total = PHHImportResult()
        for result in self.phh_results.values():
            total.discovered += result.discovered
            total.imported += result.imported
            total.duplicates += result.duplicates
            total.unsupported += result.unsupported
            total.malformed += result.malformed
            total.partial += result.partial
            total.internal += result.internal
            total.seconds += result.seconds
            total.errors.extend(result.errors)
        return total

    def _import_phh_file(self, fpdbfile):
        """Import a PHH file (#381): partial histories count as partial, unsupported as skipped, the rest as errors."""
        sync = getattr(self, "_local_first_sync", None)
        result = import_phh_file(
            self.database,
            self.config,
            fpdbfile.path,
            file_id=fpdbfile.fileId or 0,
            on_stored=sync.mark if sync is not None else None,
        )
        self.phh_results[fpdbfile.path] = result
        log.info(result.summary())
        for error in result.errors:
            log.warning(f"PHH: {error}")
        return (
            result.imported,
            result.duplicates,
            result.partial,
            result.unsupported,
            result.malformed + result.internal,
            result.seconds,
        )

    def calculate_auto2(self, db, scale, increment):
        """Determine whether to drop indexes based on database and import file sizes.

        Calculates if indexes should be dropped by comparing the number of hands in the database and the total size of import files, using provided scale and increment values.

        Args:
            db: The database connection or object.
            scale: The scaling factor for the calculation.
            increment: The increment value for the calculation.

        Returns:
            str: "drop" if indexes should be dropped, otherwise "don't drop".
        """
        size_per_hand = 1300.0  # wag based on a PS 6-up FLHE file. Actual value not hugely important
        # as values of scale and increment compensate for it anyway.
        # decimal used to force float arithmetic

        # get number of hands in db
        if "handsInDB" not in self.settings:
            try:
                tmpcursor = db.get_cursor()
                tmpcursor.execute("SELECT COUNT(1) FROM Hands;")
                self.settings["handsInDB"] = tmpcursor.fetchone()[0]
            except Exception as e:  # intentional broad catch: DB cursor errors vary by configured backend.
                log.exception(f"Failed to retrieve hands count from database: {e}")
                return "don't drop"

        # add up size of import files
        total_size = 0.0
        for file in self.filelist:
            if os.path.exists(file):
                stat_info = os.stat(file)
                total_size += stat_info.st_size

        # if hands_in_db is zero or very low, we want to drop indexes, otherwise compare
        # import size with db size somehow:
        ret = "don't drop"
        if self.settings["handsInDB"] < scale * ((total_size) // (size_per_hand)) + increment:
            ret = "drop"
        # print "auto2: handsindb =", self.settings['handsInDB'], "total_size =", total_size, "size_per_hand =", \
        #      size_per_hand, "inc =", increment, "return:", ret
        return ret

    # Run import on updated files, then store latest update time. Called from GuiAutoImport.py
    def runUpdated(self) -> None:
        """Import updated files and refresh their tracked state.

        Scans the tracked directories and files, imports any files that have changed, updates their state, and performs post-import cleanup.
        """
        # Importing a file is a multi-statement transaction, so there is no safe
        # way to replay it after the connection dies half way through -- the
        # connection is checked here instead, between cycles. Skipping the cycle
        # (rather than raising) leaves the files untracked and un-timestamped,
        # so they are picked up by the next cycle once the database is back.
        if self.storage_fault is not None:
            log.debug("Auto-import cycle skipped: the database was found damaged.")
            return
        if not self.database.ensure_connection():
            log.warning("Auto-import cycle skipped: database unreachable.")
            return

        with db_profile.scope("import_cycle"):
            try:
                self._run_updated_cycle()
            except BackgroundWorkCancelled:
                # A cancelled file has not committed. Earlier files may have,
                # so close any open transaction and reconcile their caches.
                log.info("Auto-import cycle cancelled at a safe boundary.")
                self.database.rollback()
                self.runPostImport()
        _profile_reporter.maybe_log()

    def _consumed_on_first_sight(self, tracked_file: Any, modified_at: float) -> bool:
        """Whether a file auto-import sees for the first time is already in the database (#939).

        A file written in the last minute is always read, as before #939. An older one
        is consumed when its Files row says it was read to its end after its last
        write; a file never imported, or written since, is read from the start instead.
        Before #939 any file older than a minute counted as consumed, so a table closed
        before auto-import started was never imported. When the Files row cannot be
        read, the older file counts as consumed, as before.

        The recent-file rule comes first because a Files row is keyed by the base name
        without extension: a same-named file in another folder, imported after this
        one's last write, must not make a file still being written look consumed.
        """
        if (time() - modified_at) < 60:
            return False
        imported = self._imported_since_modified(tracked_file, modified_at)
        if imported is None:
            return True
        return imported

    def _imported_since_modified(self, tracked_file: Any, modified_at: float) -> bool | None:
        """True/False from the file's Files row; None when the row cannot tell."""
        file_id = getattr(tracked_file, "fileId", None)
        if not file_id:
            return None
        try:
            state = self.database.get_file_import_state(file_id)
        except Exception:  # noqa: BLE001 - a failed read falls back to the age rule.
            log.debug("Files row %s could not be read", file_id, exc_info=True)
            rollback = getattr(self.database, "_rollback_after_failed_read", None)
            if callable(rollback):
                rollback()
            return None
        if not isinstance(state, tuple) or len(state) != 2:
            return None
        finished, last_update = state
        if not finished:
            return False
        last_update_utc = _naive_utc(last_update)
        if last_update_utc is None:
            return None
        modified_utc = datetime.datetime.fromtimestamp(modified_at, tz=datetime.UTC).replace(tzinfo=None)
        return last_update_utc >= modified_utc

    def _run_updated_cycle(self) -> None:
        """One pass over the tracked directories and files."""
        self._last_provenance_counts = {}
        for site, type in self.dirlist:
            self.addImportDirectory(
                self.dirlist[(site, type)][0],
                False,
                (site, type),
                self.dirlist[(site, type)][1],
                live=True,
                source_declaration=self.dir_source_declarations.get((site, type)),
            )

        for f in list(self.filelist):
            if self._cancel_requested():
                break
            tracked_file = self.filelist.get(f)
            if tracked_file is None:
                continue
            if os.path.exists(f):
                stat_info = os.stat(f)
                if f in self.updatedsize:  # we should be able to assume that if we're in size, we're in time as well
                    if stat_info.st_size > self.updatedsize[f] or stat_info.st_mtime > self.updatedtime[f]:
                        if stat_info.st_size < self.updatedsize[f] and f in self.pos_in_file:
                            # The client truncated or recreated its export (#729):
                            # the old offset points past the new content and would
                            # skip every hand written since. Re-read from the start;
                            # hands already stored are duplicate-safe by hand id.
                            log.info(f"{f} shrank, re-reading it from the start")
                            self.pos_in_file[f] = 0
                        if not os.path.isdir(f):
                            log.debug(f"os.path.basename: {os.path.basename(f)}")
                            log.debug(f"self.caller: {self.caller}")

                        offset_had, offset_before = self._read_offset(f)
                        try:
                            with background_work("auto-import-file"):
                                (stored, duplicates, partial, skipped, errors, ttime, detected_sitename) = (
                                    self._import_despatch(tracked_file)
                                )
                            # Auto-import offsets are updated by the completed file;
                            # pause here so a user query never waits behind the next file.
                            self.logImport(
                                "auto",
                                f,
                                stored,
                                duplicates,
                                partial,
                                skipped,
                                errors,
                                ttime,
                                tracked_file.fileId,
                            )
                        except BackgroundWorkCancelled:
                            raise
                        except Exception as e:  # intentional broad catch: only a storage fault is handled here
                            if not is_storage_fault(e):
                                raise
                            # The size and time recorded for the file stay as they were, so
                            # it is read again from the same place once the database is back.
                            self._restore_read_offset(f, offset_had, offset_before)
                            self._halt_on_storage_fault(e, f)
                            return
                        if not os.path.isdir(f):
                            # Use detected sitename if available, otherwise fall back to config sitename
                            tracked_site = tracked_file.site
                            site_name = detected_sitename or (
                                tracked_site.name if tracked_site is not None else "Unknown"
                            )

                            # Extract hand number from filename
                            import re

                            hand_match = re.search(r"(\d{6,})", os.path.basename(f))
                            hand_number = hand_match.group(1) if hand_match else os.path.basename(f)[:20]

                            event_text = f"{site_name} - {hand_number}"

                            # Determine status
                            if errors > 0:
                                status = "error"
                                event_text += " KO"
                            elif stored > 0:
                                status = "import"
                                event_text += " OK"
                            elif duplicates > 0:
                                status = "warning"
                                event_text += " (duplicate)"
                            elif skipped > 0:
                                status = "warning"
                                event_text += " (skipped)"
                            else:
                                status = "info"
                                event_text += " (no changes)"

                            # Add details if there were any actions
                            if stored > 0 or duplicates > 0 or partial > 0 or skipped > 0 or errors > 0:
                                details = []
                                if stored > 0:
                                    details.append(f"{stored} stored")
                                if duplicates > 0:
                                    details.append(f"{duplicates} duplicates")
                                if partial > 0:
                                    details.append(f"{partial} partial")
                                if skipped > 0:
                                    details.append(f"{skipped} skipped")
                                if errors > 0:
                                    details.append(f"{errors} errors")
                                event_text += f" ({', '.join(details)})"

                            self.caller.addText(f"\n{event_text}", status)

                            log.debug(f"self.caller2: {self.caller}")
                        self.updatedsize[f] = stat_info.st_size
                        self.updatedtime[f] = time()
                        # A completed file is now fully accounted for; only
                        # then may cancellation interrupt the next unit.
                        background_checkpoint("auto-import-file", self._cancel_event_for_run())
                elif os.path.isdir(f) or not self._consumed_on_first_sight(tracked_file, stat_info.st_mtime):
                    # Read on the next cycle, from the start (duplicates are safe by hand id).
                    self.updatedsize[f] = 0
                    self.updatedtime[f] = 0
                else:
                    self.updatedsize[f] = stat_info.st_size
                    self.updatedtime[f] = time()
            else:
                self.removeFromFileList[f] = True

        for file in self.removeFromFileList:
            if file in self.filelist:
                del self.filelist[file]

        self.removeFromFileList = {}
        self.database.rollback()
        self.runPostImport()

    def _import_hh_file(self, fpdbfile):  # noqa: C901, PLR0912, PLR0915
        """Import a hand history file and process its contents.

        Loads the appropriate hand history converter, processes the file, updates the database, and handles HUD and summary processing as needed.

        Pipeline call order is asserted by
        ``tests/integration/test_importer_call_order.py``. Re-ordering the
        ``prepInsert -> assembleHand -> getHandId -> updateSessionsCache ->
        insertHands -> updateCardsCache -> updatePositionsCache ->
        updateHudCache -> updateTourneyResults`` sequence will fail that
        test; update its EXPECTED_ORDER if the change is intentional.

        Args:
            fpdbfile: The file object representing the hand history file to import.

        Returns:
            tuple: A tuple containing the number of stored, duplicate, partial, skipped, and error hands, the import time, and the detected site name.
        """
        (stored, duplicates, partial, skipped, errors, ttime) = (0, 0, 0, 0, 0, time())
        detected_sitename = None  # Will store the sitename detected by the parser

        # Load filter, process file, pass returned filename to import_fpdb_file
        log.info(f"Converting {fpdbfile.path}")

        # Start HandDataReporter file tracking if enabled
        if self.hand_data_reporter:
            self.hand_data_reporter.start_file(fpdbfile.path)

        fpdb_site = fpdbfile.site
        if fpdb_site is None:
            msg = f"Cannot import unidentified file: {fpdbfile.path}"
            raise ValueError(msg)
        filter_name = fpdb_site.filter_name
        obj = get_parser_class(filter_name)
        if filter_name == "GGPoker" and getattr(fpdbfile, "source_declaration", None):
            from fpdb_3_legacy.evenbet_rooms import canonical_evenbet_room

            if canonical_evenbet_room(fpdbfile.source_declaration.room):
                filter_name = "PokerStars"
                obj = get_parser_class(filter_name)
        if callable(obj):
            if fpdbfile.path in self.pos_in_file:
                idx = self.pos_in_file[fpdbfile.path]
            else:
                self.pos_in_file[fpdbfile.path], idx = 0, 0

            source_options = {}
            if getattr(fpdbfile, "source_declaration", None) is not None:
                source_options["source_declaration"] = fpdbfile.source_declaration
            hhc = obj(
                self.config,
                in_path=fpdbfile.path,
                index=idx,
                autostart=False,
                starsArchive=fpdbfile.archive,
                ftpArchive=fpdbfile.archive,
                sitename=fpdb_site.name,
                **source_options,
            )
            hhc.expected_source_digest = getattr(fpdbfile, "expected_source_digest", None)
            if filter_name == "PartyPoker":
                # Party tournament results are embedded in hand histories.
                # Reuse the Importer's connection without making standalone
                # hand parsing open a database by itself.
                setattr(hhc, "db", self.database)

            source = Path(fpdbfile.path)
            review_batch = getattr(self, "review_batch", None)
            journal = getattr(self, "recovery_journal", None)
            stamp = source_stamp(source) if review_batch is not None or journal is not None else None
            recorder = None
            if journal is not None:
                from fpdb_3_legacy.import_recovery_capture import ImportRecoveryRecorder

                recorder = ImportRecoveryRecorder(
                    journal, source, getattr(fpdbfile, "source_declaration", None), type(hhc).__name__, stamp
                )
            digest: str | None = None
            parsing = True

            def review_digest() -> str | None:
                nonlocal digest
                if stamp is None or stamp[2] > MAX_FILE_BYTES or source_stamp(source) != stamp:
                    return None
                if digest is None:
                    try:
                        digest = file_digest(source)
                    except OSError:
                        return None
                return digest if source_stamp(source) == stamp else None

            def capture_failed_hand(**record: Any) -> None:
                if recorder is not None and (parsing or record["failure_type"] == "partial"):
                    recorder.add_failure(record, hhc.kodec)
                if review_batch is not None and (parsing or record["failure_type"] == "partial") and review_batch.accepts_entry():
                    header = record.get("shared_header", "")
                    raw = record["raw_text"]
                    replay = f"{header.rstrip()}\n\n{raw.lstrip()}" if header.strip() else raw
                    review_batch.add(
                        source,
                        fpdb_site.name,
                        record["hand_index"],
                        record["failure_type"],
                        replay,
                        stamp,
                        review_digest(),
                    )
                # Keep the failure queue (and its Qt dialog) out of the normal
                # successful import path; the module loads only for an error.
                from fpdb_3_legacy.failed_hand_debug import failed_hands

                failed_hands.add(
                    site=getattr(hhc, "sitename", None) or fpdb_site.name,
                    converter=type(hhc).__name__,
                    source=str(fpdbfile.path),
                    mode=self.mode or "unknown",
                    **record,
                )

            hhc.failed_hand_callback = capture_failed_hand
            hhc.cooperative_checkpoint = lambda: background_checkpoint("import-hand", self._cancel_event_for_run())
            hhc.setAutoPop(self.mode == "auto")
            try:
                hhc.start()
            except (UnicodeError, OSError) as exc:
                source_error = isinstance(exc, UnicodeError) or (
                    isinstance(exc, OSError) and exc.filename == str(source) and not is_storage_fault(exc)
                )
                if review_batch is not None and source_error and review_batch.accepts_entry():
                    review_batch.add(source, fpdb_site.name, None, "file", None, stamp, review_digest())
                raise
            finally:
                parsing = False

            # Add parsing issues to the main importer's list
            for issue in hhc.parsing_issues:
                self.import_issues.append(f"In {fpdbfile.path}: {issue}")

                # Report parsing issues if HandDataReporter is enabled
                if self.hand_data_reporter:
                    # Extract the actual hand content from the error message
                    hand_context = ""
                    if "Hand starting with" in str(issue):
                        # Try to extract the hand snippet from the error message
                        import re

                        match = re.search(r"Hand starting with '([^']+)'", str(issue))
                        if match:
                            hand_snippet = match.group(1)
                            # Read directly a portion of the file for more context
                            try:
                                with open(fpdbfile.path, encoding="utf-8") as f:
                                    file_content = f.read()
                                    # Search for the snippet in the file to get more context
                                    if hand_snippet.replace("...", "") in file_content:
                                        start_pos = file_content.find(hand_snippet.replace("...", ""))
                                        if start_pos != -1:
                                            hand_context = file_content[
                                                start_pos : start_pos + 1000
                                            ]  # 1000 characters of context
                            except IMPORTER_FILE_READ_ERRORS:
                                hand_context = hand_snippet
                        else:
                            hand_context = str(issue)[:500]
                    else:
                        hand_context = str(issue)[:500]

                    # Create an enriched error for parsing issues
                    parsing_error = Exception(str(issue))
                    parsing_error.full_traceback = f"Parsing issue in {fpdbfile.path}: {issue}"
                    self.hand_data_reporter.report_hand_failure(fpdbfile.path, parsing_error, hand_context)

            # Capture the detected sitename from the parser (for iPoker skin detection)
            detected_sitename = getattr(hhc, "sitename", None)

            self.pos_in_file[fpdbfile.path] = hhc.getLastCharacterRead()

            # Tally the results
            partial = hhc.numPartial
            skipped = hhc.numSkipped
            errors = hhc.numErrors
            stored = hhc.numHands
            stored -= errors
            stored -= partial
            stored -= skipped

            # Initialize variables that are used later in the function
            (phands, ahands, ihands, to_hud) = ([], [], [], [])
            duplicate_hands: list[Any] = []

            if stored > 0:
                with self.database.hand_admission_guard(), self.database.transaction():
                    if self.caller:
                        self.progressNotify()
                    handlist = hhc.getProcessedHands()
                    self.pos_in_file[fpdbfile.path] = hhc.getLastCharacterRead()
                    self.database.resetBulkCache()

                    # Check source identity before creating players, games or
                    # tournaments. A duplicate must have no business side effects.
                    from fpdb_3_legacy.hand_admission import classify_hands

                    id = self.database.lock_hand_admission()
                    existing = self.database.stored_hand_identities(handlist)
                    handlist, early_duplicates, conflicts = classify_hands(handlist, existing, duplicate_hands)
                    duplicates += early_duplicates
                    partial += conflicts
                    stored -= conflicts
                    if conflicts:
                        self.import_issues.append(f"[CONFLICT] {conflicts} hand identities require review")

                    with self.database.tourney_lookups_for_file():
                        for hand in handlist:
                            hand.prepInsert(self.database, printtest=self.settings["testData"])
                            ahands.append(hand)

                    for hand in ahands:
                        hand.assembleHand()
                        log.debug(f"final import of hand: {hand}")
                        phands.append(hand)

                    # Everything below runs inside the surrounding
                    # database.transaction() context manager above.
                    # After nextHandId, which waits for any other importer to commit:
                    # asked earlier, a hand it has just stored would still look absent.
                    self.database.preload_duplicate_check(phands)
                    from fpdb_3_legacy.hand_provenance import eligible_for_statistics, store_hand_provenance

                    last_statistical_index = max(
                        (i for i, hand in enumerate(phands) if eligible_for_statistics(hand)), default=-1
                    )
                    for i in range(len(phands)):
                        doinsert = len(phands) == i + 1
                        hand = phands[i]
                        try:
                            id = hand.getHandId(self.database, id)
                            if eligible_for_statistics(hand):
                                # Session IDs must exist before the Hands bulk insert.
                                hand.updateSessionsCache(self.database, None, i == last_statistical_index)
                            hand.insertHands(
                                self.database,
                                fpdbfile.fileId,
                                doinsert,
                                self.settings["testData"],
                            )
                            ihands.append(hand)
                            if eligible_for_statistics(hand) and not (
                                hand.source_provenance is not None
                                and hand.source_provenance.text_format == "PokerStars"
                                and hand.sitename in OFFLINE_STARS_SITES
                            ):
                                to_hud.append(hand.dbid_hands)
                                log.info(f"Hand {hand.dbid_hands} added to HUD queue")

                        except Exception:
                            # Admission already reserved dependent rows. Any failure
                            # here must roll back the whole transaction and caches.
                            log.exception("Admitted hand failed; rolling back import transaction")
                            raise

                    # Flush each cache on its last eligible hand, including when
                    # the batch ends with provisional hands.
                    statistical_hands = [hand for hand in ihands if eligible_for_statistics(hand)]
                    for i, hand in enumerate(statistical_hands):
                        doinsert = i == len(statistical_hands) - 1
                        hand.updateCardsCache(self.database, None, doinsert)
                        hand.updatePositionsCache(self.database, None, doinsert)
                        hand.updateHudCache(self.database, doinsert)

                    for i in range(len(ihands)):
                        doinsert = len(ihands) == i + 1
                        hand = ihands[i]
                        hand.insertHandsPlayers(
                            self.database,
                            doinsert,
                            self.settings["testData"],
                        )
                        if eligible_for_statistics(hand):
                            hand.insertPlayerAutoNotes(self.database, i == last_statistical_index)
                        if eligible_for_statistics(hand):
                            hand.updateTourneyResults(self.database)
                        hand.insertHandsActions(
                            self.database,
                            doinsert,
                            self.settings["testData"],
                        )
                        hand.insertHandsStove(self.database, doinsert)
                        hand.insertHandsSituations(self.database, doinsert)
                        hand.insertHandStates(self.database, doinsert)
                        hand.insertHandsShowdown(self.database, doinsert)
                        hand.insertHandsCashout(self.database, doinsert)

                    store_hand_provenance(self.database, ihands)
                    from fpdb_3_legacy.draw_replacement_storage import store_replacements

                    store_replacements(self.database, ihands)

                    if filter_name == "Winamax":
                        from fpdb_3_legacy.winamax_stud_evidence_store import (
                            evidence_table_available,
                            store_winamax_stud_evidence,
                        )

                        if evidence_table_available(self.database):
                            for hand in ihands:
                                store_winamax_stud_evidence(self.database, hand.dbid_hands, hand.handText)

                    # Cache HHC if enabled
                    if self.settings.get("cacheHHC", False):
                        self.handhistoryconverter = hhc
                        # Keyed too, so a caller comparing a whole directory gets
                        # each file's own converter instead of the last one.
                        self.cached_hhcs[fpdbfile.path] = hhc

                # Report only after the transaction commits successfully.
                if self.hand_data_reporter:
                    for hand in ihands:
                        try:
                            self.hand_data_reporter.report_hand_success(fpdbfile.path, hand)
                        except Exception:
                            log.exception("Exception in report_hand_success")

                for hand in ihands:
                    if eligible_for_statistics(hand):
                        self._note_tourney(hand.tourneyId)

                # Notify the HUD only after the transaction above has committed.
                # The HUD reads each hand on its own DB connection; sending while
                # the write is still open lets that SELECT miss the uncommitted
                # row, so the hand is dropped ("table info not found in DB"). The
                # send is a non-blocking ZMQ push, so moving it out of the
                # transaction only shortens the write lock -- it costs nothing.
                if self.callHud:
                    log.info(f"ZMQ DEBUG - to_hud contains {len(to_hud)} hands: {to_hud}")
                    if self.zmq_sender is None:
                        self.zmq_sender = ZMQSender()
                    zmq_sender = self.zmq_sender
                    for hid in to_hud:
                        try:
                            log.info(f"Sending hand ID {hid} to HUD via ZMQ socket")
                            guard = self.hud_notification_guard
                            if guard is None or guard():
                                if self.hud_notification_token:
                                    zmq_sender.send_hand_id(hid, self.hud_notification_token)
                                else:
                                    zmq_sender.send_hand_id(hid)
                        except OSError as e:
                            log.exception(f"Failed to send hand ID to HUD via socket: {e}")
        elif self.mode == "auto":
            self._record_provenance(getattr(hhc, "provenance_counts", {}))
            return (0, 0, partial, skipped, errors, time() - ttime, detected_sitename)

        stored -= duplicates

        # Mark file for summary processing if it's a tournament with summary in file
        # Process even if stored=0 (duplicates) to ensure tournament summaries are processed
        # Use phands instead of ihands to include duplicates
        summary_hands = phands or duplicate_hands
        if summary_hands:
            gametype = summary_hands[0].gametype
            log.debug("Checking summary conditions:")
            log.debug(f"  len(phands): {len(phands)}")
            log.debug(f"  gametype: {gametype}")
            log.debug(f"  gametype['type']: {gametype.get('type', 'NOT_FOUND')}")
            log.debug(f"  summaryInFile: {getattr(hhc, 'summaryInFile', 'NOT_FOUND')}")
            log.debug(f"  hhc type: {type(hhc)}")
            log.debug(f"  hhc sitename: {getattr(hhc, 'sitename', 'NOT_FOUND')}")

            from fpdb_3_legacy.hand_provenance import eligible_for_statistics

            parsed_hands = hhc.getProcessedHands()
            summary_source_ok = (
                not (partial or errors or skipped)
                and len({hand.siteId for hand in parsed_hands}) == 1
                and all(eligible_for_statistics(hand) for hand in parsed_hands)
            )
            if gametype.get("type") == "tour" and getattr(hhc, "summaryInFile", False) and summary_source_ok:
                fpdbfile.ftype = "both"
                log.info(f"File {fpdbfile.path} marked as 'both' for summary processing")
            else:
                # Not an anomaly: a cash file has no tournament summary to grab, and
                # plenty of tournament histories are stored without one. This used to
                # log three WARNING lines per imported file - including the nonsense
                # "type is 'tour' (expected 'tour')" whenever only the summary was
                # missing - which buried the warnings that do matter.
                reasons = []
                if gametype.get("type") != "tour":
                    reasons.append(f"type is {gametype.get('type')!r}, not 'tour'")
                if not getattr(hhc, "summaryInFile", False):
                    reasons.append("the file holds no tournament summary")
                if not summary_source_ok:
                    reasons.append("hand provenance or parsing is incomplete")
                log.debug(
                    "File %s not marked for summary processing: %s",
                    fpdbfile.path,
                    "; ".join(reasons),
                )
        else:
            log.debug("No hands parsed from %s, nothing to check for a summary", fpdbfile.path)

        ttime = time() - ttime

        # Finalize HandDataReporter file tracking if enabled
        if self.hand_data_reporter:
            self.hand_data_reporter.finish_file(fpdbfile.path)

        self._record_provenance(getattr(hhc, "provenance_counts", {}))
        return (stored, duplicates, partial, skipped, errors, ttime, detected_sitename)

    def autoSummaryGrab(self, force=False) -> None:
        """Automatically process summary files marked as 'both' if they are old enough or if forced.

        Iterates through the file list, processing tournament summary files that are ready, and updates their type after processing.

        Args:
            force: If True, process all 'both' files regardless of age.
        """
        if self.storage_fault is not None:
            return
        log.debug(f"autoSummaryGrab called with force={force}")
        log.debug(f"Total files in filelist: {len(self.filelist)}")

        both_files_count = 0
        for f, fpdbfile in list(self.filelist.items()):
            log.debug(f"Processing file: {f}, ftype: {fpdbfile.ftype}")

            if fpdbfile.ftype == "both":
                both_files_count += 1
                try:
                    stat_info = os.stat(f)
                except OSError as e:
                    # A tracked file can be deleted between two cycles. Raising
                    # here aborted the cycle before runUpdated() -- the only
                    # thing that purges a vanished file from filelist -- could
                    # run, so the next cycle stat'd the same missing file and
                    # failed the same way. Auto-import then imported nothing at
                    # all, every interval, until it was restarted. Skipping
                    # leaves the entry for runUpdated() to drop, this cycle.
                    log.debug("Skipping summary for %s: %s", f, e)
                    continue
                file_age = time() - stat_info.st_mtime
                log.debug(f"File {f} marked as 'both', age: {file_age:.1f}s, force: {force}")

                if file_age > 300 or force:
                    log.debug(f"Processing summary for file: {f}")
                    self._import_summary_file(fpdbfile)
                    fpdbfile.ftype = "hh"
                    log.debug(f"Summary processing completed for: {f}")
                else:
                    log.debug(f"File {f} too recent (age: {file_age:.1f}s), skipping summary processing")

        log.debug(f"autoSummaryGrab completed. Files marked as 'both': {both_files_count}")

    def _import_summary_file(self, fpdbfile):
        """Import and process a tournament summary file.

        Loads the appropriate summary converter, processes the file, updates the database, and handles errors and partial imports.

        Args:
            fpdbfile: The file object representing the summary file to import.

        Returns:
            tuple: A tuple containing the number of stored, duplicate, partial, skipped, and error summaries, and the import time.
        """
        log.debug(f"_import_summary_file called for: {fpdbfile.path}")
        log.debug(f"Site: {fpdbfile.site.name}, Summary module: {fpdbfile.site.summary}")

        (stored, duplicates, partial, skipped, errors, ttime) = (0, 0, 0, 0, 0, time())
        not_a_summary = 0  # chunks of the file that hold no tournament at all

        try:
            obj = get_summary_class(fpdbfile.site.summary)
            log.debug(f"Successfully resolved summary importer: {fpdbfile.site.summary}")
        except ImportError as e:
            log.exception(f"Failed to import summary module {fpdbfile.site.summary}: {e}")
            return (0, 0, 0, 0, 1, time())

        log.debug(f"Summary class object: {obj}")

        if callable(obj):
            if self.caller:
                self.progressNotify()
            summaryTexts = self.readFile(obj, fpdbfile.path, fpdbfile.site.name)
            log.debug(f"readFile returned: {type(summaryTexts)}, length: {len(summaryTexts) if summaryTexts else 0}")

            if summaryTexts is None:
                log.warning(
                    f"Found: '{fpdbfile.path}' with 0 characters... skipping",
                )
                return (0, 0, 0, 0, 1, time())  # File had 0 characters

            log.debug(f"Processing {len(summaryTexts)} summary texts")
            # Wrap the summary insertion loop in a single transaction so a
            # crash mid-file rolls back the whole batch instead of leaving
            # half-imported summaries committed (mirrors the hand-history
            # path in _import_hh_file above).
            with self.database.transaction():
                # A converter may file one summary of the file elsewhere than
                # the file's room (PokerStars, #888): a room's first day is
                # checked tournament by tournament.
                room_of_summary = getattr(obj, "room_of_summary", None)
                for j, summaryText in enumerate(summaryTexts, start=1):
                    log.debug(f"Processing summary {j}/{len(summaryTexts)}, length: {len(summaryText)}")
                    try:
                        site_name = fpdbfile.site.name
                        if callable(room_of_summary):
                            site_name = room_of_summary(self.config, site_name, summaryText, fpdbfile.path)
                        conv = obj(
                            db=self.database,
                            config=self.config,
                            siteName=site_name,
                            summaryText=summaryText,
                            in_path=fpdbfile.path,
                            header=summaryTexts[0],
                        )
                        self.database.resetBulkCache()
                        conv.insertOrUpdate(printtest=self.settings["testData"])
                        sync = getattr(self, "_local_first_sync", None)
                        if sync is not None:
                            sync.queue_tournament_result(self.database.connection, conv.tourneyId)
                        self._note_tourney(conv.tourneyId)
                    except FpdbSummaryNotFound as exc:
                        # Page furniture, not a half-imported tournament: an
                        # archive page splits into its head, its column headers
                        # and its totals row as well as its summaries. Counting
                        # those as partial told the user 15 summaries had failed
                        # in a file holding 5 tournaments, all of them imported.
                        not_a_summary += 1
                        log.debug("Not a tournament summary in %s: %s", fpdbfile.path, exc)
                    except FpdbHandPartial:
                        partial += 1
                        self.import_issues.append(
                            f"[PARTIAL] In {fpdbfile.path}: Summary starting with '{summaryText[:30]}...'"
                        )
                    except FpdbParseError:
                        log.exception(f"Summary import parse error in file: {fpdbfile.path}")
                        errors += 1
                        self.import_issues.append(
                            f"[ERROR] In {fpdbfile.path}: Summary starting with '{summaryText[:30]}...'"
                        )
                    if j != 1:
                        log.info(
                            f"Finished importing {j}/{len(summaryTexts)} tournament summaries",
                        )
                    stored = j
        stored -= errors + partial + not_a_summary
        ttime = time() - ttime
        log.debug(
            f"Import summary completed: {stored} stored, {duplicates} duplicates, {partial} partial, "
            f"{skipped} skipped, {errors} errors, {not_a_summary} non-summary chunks in {ttime:.3f} seconds",
        )
        return (stored, duplicates, partial, skipped, errors, ttime)

    def progressNotify(self) -> None:
        """Notify the application to process pending GUI events.

        Ensures the GUI remains responsive during long-running import operations.
        """
        QCoreApplication.processEvents()

    def readFile(self, obj, filename, site):
        """Read and split a tournament summary file into individual summaries.

        Handles both Excel and text summary files, splitting them into separate summaries and removing short headers or footers as needed.

        Args:
            obj: The summary converter object.
            filename: The path to the summary file.
            site: The site name associated with the summary file.

        Returns:
            list: A list of summary texts extracted from the file, or None if the file could not be read.
        """
        if filename.endswith(".xls") or (filename.endswith(".xlsx") and xlrd):
            obj.hhtype = "xls"
            tourNoField = "Tourney" if site == "PokerStars" else "tournament key"
            summaryTexts = obj.summaries_from_excel(filename, tourNoField)
        else:
            foabs = obj.readFile(obj, filename)
            if foabs is None:
                return None
            re_Split = obj.getSplitRe(obj, foabs)
            summaryTexts = re.split(re_Split, foabs)
            # Summary identified but not split
            if len(summaryTexts) == 1:
                return summaryTexts
            # The summary files tend to have a header
            # Remove the first entry if it has < 150 characters
            # Dropping the header/footer is the normal path for a summary file, not
            # a problem worth a warning on every import.
            if len(summaryTexts) > 1 and len(summaryTexts[0]) <= 150:
                del summaryTexts[0]
                log.debug("TourneyImport: removed header (< 150 characters) from start of %s", filename)

            # Sometimes the summary files also have a footer
            # Remove the last entry if it has < 100 characters
            if len(summaryTexts) > 1 and len(summaryTexts[-1]) <= 100:
                summaryTexts.pop()
                log.debug("TourneyImport: removed footer (< 100 characters) from end of %s", filename)
        return summaryTexts

    def get_hand_data_report(self, file_path: str | None = None) -> str:
        """Get a formatted report from HandDataReporter.

        Args:
            file_path: Path to specific file to report on. If None, returns session summary.

        Returns:
            Formatted report string
        """
        if not self.hand_data_reporter:
            return "HandDataReporter not enabled. Use setHandDataReporter() to enable detailed reporting."

        if file_path:
            return self.hand_data_reporter.generate_file_report(file_path)
        return self.hand_data_reporter.generate_session_summary()

    def export_hand_data_json(self, output_path: str) -> None:
        """Export HandDataReporter data to JSON file.

        Args:
            output_path: Path where to save the JSON report
        """
        if not self.hand_data_reporter:
            log.warning("HandDataReporter not enabled. Cannot export JSON report.")
            return

        self.hand_data_reporter.export_json(output_path)

    def cleanup(self) -> None:
        """Clean up database connections and ZMQ resources used by the importer.

        Closes any open database connections and ZMQ sender, logging the cleanup process or any errors encountered.
        """
        # Close ZMQ sender first
        if hasattr(self, "zmq_sender") and self.zmq_sender is not None:
            try:
                self.zmq_sender.close()
                self.zmq_sender = None
                log.debug("ZMQ sender closed during cleanup.")
            except Exception as e:  # intentional broad catch: cleanup should never mask caller outcome.
                log.warning(f"Error closing ZMQ sender during cleanup: {e}")

        # Close database connections
        if hasattr(self, "database") and self.database is not None:
            try:
                self.database.cleanup_connections()
                log.debug("Importer database connections cleaned up.")
            except Exception as e:  # intentional broad catch: DB cleanup spans driver/runtime backends.
                log.warning(f"Error during importer cleanup: {e}")

    def __del__(self) -> None:
        """Destructor to clean up resources used by the importer.

        Closes the ZMQ sender and database connections to prevent resource leaks and timeout issues.
        Does nothing at interpreter shutdown: the process is exiting, and the module globals the
        cleanup needs (``zmq``, ``log``, the caught exception classes) may already be None (#1079).
        """
        if self._is_finalizing():
            return
        try:
            if hasattr(self, "zmq_sender") and self.zmq_sender is not None:
                self.zmq_sender.close()
        except Exception as e:  # intentional broad catch: destructor cleanup must not raise.
            log.debug(f"ZMQ sender close failed in Importer.__del__: {e}")
        # Clean up database connections to prevent timeout issues
        if hasattr(self, "database") and self.database is not None:
            try:
                self.database.cleanup_connections()
            except Exception as e:  # intentional broad catch: destructor cleanup must not raise.
                log.debug(f"Database connection cleanup failed in Importer.__del__: {e}")


class ImportProgressDialog(QDialog):
    """Popup window to show progress.

    Init method sets up total number of expected iterations
    If no parent is passed to init, command line
    mode assumed, and does not create a progress bar
    """

    def __init__(self, total, parent) -> None:
        """Initialize the ImportProgressDialog to display import progress.

        Sets up the progress bar and labels for both GUI and command line modes, tracking the total number of import iterations.

        Args:
            total: The total number of expected iterations (files to import).
            parent: The parent widget or indicator for command line mode.
        """
        self.parent = parent
        self.fraction = 0
        self.total = total

        if self.parent is None or self.parent == "CLI_NO_PROGRESS":
            # Command line mode, no GUI
            return

        # GUI Mode
        QDialog.__init__(self, parent)
        self.setWindowTitle("Importing")
        self.setLayout(QVBoxLayout())

        self.pbar = QProgressBar()
        self.pbar.setRange(0, total)
        self.layout().addWidget(self.pbar)

        self.handcount = QLabel()
        self.handcount.setWordWrap(True)
        self.layout().addWidget(self.handcount)

        self.progresstext = QLabel()
        self.progresstext.setWordWrap(True)
        self.layout().addWidget(self.progresstext)

    def progress_update(self, filename, handcount) -> None:
        """Update the progress display for the import process.

        Increments the progress bar or command line indicator, updates the hand count, and displays the current file being imported.

        Args:
            filename: The name of the file currently being imported.
            handcount: The current number of hands in the database.
        """
        self.fraction += 1

        if self.parent is None:
            # Command line mode
            if self.total > 0:
                try:
                    progress = self.fraction / self.total
                    bar_length = 40
                    filled_len = round(bar_length * progress)
                    bar = "█" * filled_len + "─" * (bar_length - filled_len)
                    percentage = round(progress * 100, 1)
                    # Use sys.stdout.write for continuous line update
                    sys.stdout.write(f"\rProgress: |{bar}| {percentage}% Complete - {os.path.basename(filename)}")
                    sys.stdout.flush()
                except (ZeroDivisionError, ValueError):
                    pass  # Avoid errors if total is 0 for some reason
            return
        if self.parent == "CLI_NO_PROGRESS":
            return  # No output at all

        # GUI mode
        # update total if fraction exceeds expected total number of iterations
        if self.fraction > self.total:
            self.total = self.fraction
            self.pbar.setRange(0, self.total)

        self.pbar.setValue(self.fraction)

        self.handcount.setText(
            ("Database Statistics") + " - " + ("Number of Hands:") + " " + handcount,
        )

        now = datetime.datetime.now()
        now_formatted = now.strftime("%H:%M:%S")
        self.progresstext.setText(
            now_formatted + " - " + ("Importing") + " " + filename + "\n",
        )

    def accept(self) -> None:
        """Finalize and close the progress dialog.

        Handles both command line and GUI modes, ensuring proper cleanup and display behavior.
        """
        if self.parent is None:
            sys.stdout.write("\n")  # Newline after progress bar finishes
            return
        if self.parent == "CLI_NO_PROGRESS":
            return
        super().accept()

    def resize(self, *args) -> None:
        """Resize the progress dialog window.

        Adjusts the dialog size in GUI mode; does nothing in command line mode.
        """
        if self.parent is None or self.parent == "CLI_NO_PROGRESS":
            return
        super().resize(*args)

    def show(self) -> None:
        """Display the progress dialog window.

        Shows the dialog in GUI mode; does nothing in command line mode.
        """
        if self.parent is None or self.parent == "CLI_NO_PROGRESS":
            return
        super().show()
