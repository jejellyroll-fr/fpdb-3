"""Run a database backup off the GUI thread and report back to it (#969)."""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from fpdb_3_legacy.auto_backup import run_backup
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("auto_backup")


class BackupRunner(QObject):
    """One backup at a time, on a daemon thread so that quitting never waits for it."""

    #: (BackupResult or None when nothing was due, error message or "", asked for by the user)
    finished = Signal(object, str, bool)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: threading.Thread | None = None

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, db_path: str, folder: Path, keep: int, *, manual: bool) -> bool:
        """Start a backup; False when one is already running."""
        if self.running():
            return False
        self._thread = threading.Thread(
            target=self._run, args=(db_path, folder, keep, manual), name="fpdb-backup", daemon=True
        )
        self._thread.start()
        return True

    def _run(self, db_path: str, folder: Path, keep: int, manual: bool) -> None:
        try:
            result = run_backup(db_path, folder, keep, force=manual)
        except Exception as error:  # noqa: BLE001 - whatever went wrong, the user has to hear of it
            log.exception("Database backup failed")
            self.finished.emit(None, str(error), manual)
            return
        self.finished.emit(result, "", manual)
