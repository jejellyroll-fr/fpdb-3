"""A finished detached import must relinquish its lock even if close fails."""

import subprocess
import sys
from importlib import import_module
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from PySide6.QtCore import QCoreApplication, QObject, Qt, Signal

from fpdb_3_legacy import Importer, interlocks
from fpdb_3_legacy.GuiAutoImport import GuiAutoImport
from fpdb_3_legacy.GuiBulkImport import GuiBulkImport, _BulkResultRelay


@pytest.mark.parametrize("tab_type", [GuiAutoImport, GuiBulkImport], ids=["auto", "bulk"])
def test_detached_close_failure_releases_only_after_worker_finishes(tmp_path, monkeypatch, tab_type):
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    monkeypatch.setattr(Importer, "_orphaned_imports", {})
    monkeypatch.setattr(Importer, "_start_orphan_timer", lambda: None)
    monkeypatch.setattr(Importer, "_orphan_timer", None)
    name = f"test-detached-{uuid4().hex}"
    shared = interlocks.InterProcessLock(name=name)
    contender = interlocks.InterProcessLock(name=name)
    importer = Mock()
    importer.close.side_effect = RuntimeError("close failed")
    pipe = Mock()
    pipe.poll.return_value = None
    tab = SimpleNamespace(importer=importer, settings={"global_lock": shared}, pipe_to_hud=pipe)
    tab._bulk_lease = interlocks.ImportLockLease(shared)
    tab._auto_lease = tab._bulk_lease
    worker = Mock()
    worker.isRunning.return_value = True

    assert shared.acquire(source="first import")
    try:
        Importer.adopt_orphaned_import(worker, tab_type._detached_cleanup(tab))
        Importer.reap_orphaned_imports()
        assert not contender.acquire(source="contender")
        importer.close.assert_not_called()

        worker.isRunning.return_value = False
        Importer.reap_orphaned_imports()
        importer.close.assert_called_once_with()
        if tab_type is GuiAutoImport:
            pipe.terminate.assert_called_once_with()
        assert contender.acquire(source="second import")
        try:
            # A later reap cannot release the new owner's lock.
            Importer.reap_orphaned_imports()
            assert not shared.acquire(source="late callback")
            assert contender.heldBy == "second import"
        finally:
            contender.release()
        assert shared.acquire(source="retry")
    finally:
        shared.release()
        contender.release()


def test_bulk_worker_launch_failure_releases_acquired_lock(tmp_path, monkeypatch):
    bulk = import_module("fpdb_3_legacy.GuiBulkImport")
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    lock = interlocks.InterProcessLock(name=f"test-bulk-start-{uuid4().hex}")
    worker = Mock()
    worker.start.side_effect = RuntimeError("launch failed")
    monkeypatch.setattr(bulk, "BulkImportThread", Mock(return_value=worker))
    monkeypatch.setattr(bulk, "_BulkResultRelay", Mock())
    monkeypatch.setattr(bulk.Importer, "ImportProgressDialog", Mock())
    tab = Mock()
    tab._origin_preview_required = False
    tab.declare_native.isChecked.return_value = False
    tab.settings = {"global_lock": lock}
    tab.import_tree.invisibleRootItem.return_value.childCount.return_value = 0
    tab.importDir.text.return_value = "/synthetic"
    tab.main_window.parser_debugger = None
    tab._start_bulk_import = MethodType(bulk.GuiBulkImport._start_bulk_import, tab)

    with pytest.raises(RuntimeError, match="launch failed"):
        bulk.GuiBulkImport.load_clicked(tab)
    try:
        assert lock.acquire(source="retry")
    finally:
        lock.release()


class ResultEmitter(QObject):
    finished = Signal(tuple)
    error = Signal(str)


class ResultTab(QObject):
    def __init__(self):
        super().__init__()
        self.results = []
        self._bulk_lease = None

    def import_finished(self, payload):
        self.results.append(payload)
        self._bulk_lease.release()

    def import_error(self, message):
        self.results.append(message)
        self._bulk_lease.release()


def _exercise_queued_result(directory, signal):
    core_app = QCoreApplication([])
    interlocks.LOCK_FILE_DIRECTORY = directory
    interlocks.owner_file_path = lambda name: str(Path(directory) / f"{name}.owner")
    name = f"test-queued-{uuid4().hex}"
    shared = interlocks.InterProcessLock(name=name)
    contender = interlocks.InterProcessLock(name=name)
    tab = ResultTab()
    emitter = ResultEmitter()
    assert shared.acquire(source="first import")
    first = tab._bulk_lease = interlocks.ImportLockLease(shared)
    relay = _BulkResultRelay(tab, first)
    getattr(emitter, signal).connect(getattr(relay, signal), Qt.ConnectionType.QueuedConnection)
    if signal == "finished":
        emitter.finished.emit(())
    else:
        emitter.error.emit("late error")
    first.release()
    assert shared.acquire(source="second import")
    tab._bulk_lease = interlocks.ImportLockLease(shared)
    try:
        core_app.processEvents()
        first.release()
        assert not tab.results
        assert shared.heldBy == "second import"
        assert not contender.acquire(source="contender")
    finally:
        tab._bulk_lease.release()
        contender.release()


@pytest.mark.parametrize("signal", ["finished", "error"])
def test_queued_result_cannot_release_a_later_import(tmp_path, signal):
    # Keep the Qt core application out of pytest's GUI application lifecycle.
    subprocess.run(["python", "-m", "tests.test_import_detached_lock_1620", str(tmp_path), signal],
                   executable=sys.executable, check=True)


def test_closing_after_worker_exit_releases_before_queued_result():
    lock = Mock()
    tab = SimpleNamespace(importer=Mock(), import_thread=Mock(), _bulk_lease=interlocks.ImportLockLease(lock), review_batch=None)
    tab.import_thread.isRunning.return_value = False
    GuiBulkImport.shutdown_workers(tab)
    GuiBulkImport.shutdown_workers(tab)
    lock.release.assert_called_once_with()


def test_stale_auto_stop_poll_cannot_finish_a_new_session():
    lock = Mock()
    first = interlocks.ImportLockLease(lock)
    first.release()
    second = interlocks.ImportLockLease(lock)
    tab = SimpleNamespace(_auto_lease=second, _stop_cleanup_pending=True,
                          import_thread=Mock(), _finalize_auto_import_stop=Mock())
    GuiAutoImport._wait_for_import_worker_stop(tab, first)
    tab._finalize_auto_import_stop.assert_not_called()
    assert second.active
    lock.release.assert_called_once_with()


def test_headless_auto_setup_failure_releases_lock():
    lock = Mock()
    importer = Mock()
    importer.setCallHud.side_effect = RuntimeError("setup failed")
    tab = SimpleNamespace(settings={"global_lock": lock}, importer=importer, pipe_to_hud=None)
    with pytest.raises(RuntimeError, match="setup failed"):
        GuiAutoImport.run_headless(tab, interval=1, launch_hud=False)
    lock.release.assert_called_once_with()


def test_auto_finalizer_releases_its_lease_if_cleanup_fails():
    lock = Mock()
    tab = SimpleNamespace(_auto_lease=interlocks.ImportLockLease(lock))
    with pytest.raises(AttributeError):
        GuiAutoImport._finalize_auto_import_stop(tab)
    lock.release.assert_called_once_with()


def test_repeated_auto_shutdown_keeps_first_detached_resources(monkeypatch):
    monkeypatch.setattr(Importer, "_orphaned_imports", {})
    monkeypatch.setattr(Importer, "_start_orphan_timer", lambda: None)
    monkeypatch.setattr(Importer, "_orphan_timer", None)
    lock, pipe, importer, worker = Mock(), Mock(), Mock(), Mock()
    pipe.poll.return_value = None
    worker.isRunning.return_value = True
    tab = SimpleNamespace(
        cli=True, doAutoImportBool=True, importtimer=None, import_thread=worker,
        _auto_lease=interlocks.ImportLockLease(lock), pipe_to_hud=pipe, importer=importer,
        _teardown_config_observer=Mock(), _cancel_swc_attach=Mock(), _stop_import_worker=Mock(return_value=False),
    )
    tab._detached_cleanup = MethodType(GuiAutoImport._detached_cleanup, tab)
    GuiAutoImport.shutdown_workers(tab)
    GuiAutoImport.shutdown_workers(tab)
    Importer.reap_orphaned_imports()
    importer.close.assert_not_called()
    lock.release.assert_not_called()
    worker.isRunning.return_value = False
    Importer.reap_orphaned_imports()
    Importer.reap_orphaned_imports()
    importer.close.assert_called_once_with()
    pipe.terminate.assert_called_once_with()
    lock.release.assert_called_once_with()


def test_readoption_after_worker_exit_preserves_pending_cleanup(monkeypatch):
    monkeypatch.setattr(Importer, "_orphaned_imports", {})
    monkeypatch.setattr(Importer, "_start_orphan_timer", lambda: None)
    monkeypatch.setattr(Importer, "_orphan_timer", None)
    worker, first, duplicate = Mock(), Mock(), Mock()
    worker.isRunning.return_value = True
    Importer.adopt_orphaned_import(worker, first)
    worker.isRunning.return_value = False
    Importer.adopt_orphaned_import(worker, duplicate)
    first.assert_not_called()
    duplicate.assert_not_called()
    Importer.reap_orphaned_imports()
    first.assert_called_once_with()
    duplicate.assert_not_called()


if __name__ == "__main__":
    _exercise_queued_result(sys.argv[1], sys.argv[2])
