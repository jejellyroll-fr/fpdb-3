"""A finished detached import must relinquish its lock even if close fails."""

from importlib import import_module
from types import MethodType, SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest

from fpdb_3_legacy import Importer, interlocks
from fpdb_3_legacy.GuiAutoImport import GuiAutoImport
from fpdb_3_legacy.GuiBulkImport import GuiBulkImport


class Worker:
    running = True

    def isRunning(self):
        return self.running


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
    worker = Worker()

    assert shared.acquire(source="first import")
    try:
        Importer.adopt_orphaned_import(worker, tab_type._detached_cleanup(tab))
        Importer.reap_orphaned_imports()
        assert not contender.acquire(source="contender")
        importer.close.assert_not_called()

        worker.running = False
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
    monkeypatch.setattr(bulk.Importer, "ImportProgressDialog", Mock())
    tab = Mock()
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
