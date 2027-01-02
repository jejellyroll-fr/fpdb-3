"""Exercise the desktop cache rebuild against a real disposable database and process."""

import multiprocessing
import sqlite3
import sys
from functools import partial
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import interlocks
from tests.test_maintenance_lock import _method
from tests.test_native_posix_lock_lifecycle import _lock_worker, _request
from tools.benchmark_wave9_draw_research import _database

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="requires real POSIX flock")


def test_cache_write_failure_releases_lock_and_retry_rebuilds(tmp_path, monkeypatch):  # noqa: PLR0915 - lifecycle scenario
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    # The worker uses the same fixed name in its isolated directory.
    lock = interlocks.InterProcessLockFcntl("wave2-test")
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_lock_worker, args=(str(tmp_path), child))
    process.start()
    child.close()
    db = None
    try:
        db = _database(Path(__file__).resolve().parents[1], tmp_path / "database", 2)
        db.rebuild_cache(None, None)

        def cache_rows():
            cursor = db.get_cursor()
            cursor.execute("SELECT * FROM HudCache ORDER BY id")
            return cursor.fetchall()

        before = cache_rows()
        assert before
        namespace = {name: MagicMock() for name in (
            "QDialog", "QVBoxLayout", "QHBoxLayout", "QLabel", "QDateEdit", "QDate", "QPushButton",
            "QDialogButtonBox", "log",
        )}
        namespace["QDialog"].return_value.exec.return_value = 1
        namespace["QDateEdit"].return_value.date.return_value.toString.return_value = "1900-01-01"
        namespace.update(partial=partial, _=str)
        window = SimpleNamespace(lock=lock, lockTakenBy=None, db=db, warning_box=MagicMock(), _fpdb__calendar_dialog=MagicMock())
        for name in ("obtain_global_lock", "release_global_lock"):
            setattr(window, name, MethodType(_method(name, namespace), window))
        action = MethodType(_method("dia_recreate_hudcache", namespace), window)

        assert _request(parent, "acquire:active import")[1] is True
        action(None)
        window.warning_box.assert_called_once()
        assert cache_rows() == before
        _request(parent, "release")

        original = db._rebuild_ring_cache
        attempts = []

        def fail_after_write(*args, **kwargs):
            assert _request(parent, "acquire:contender")[1] is False
            assert interlocks.read_lock_owner(lock.name) == "dia_recreate_hudcache"
            original(*args, **kwargs)
            attempts.append("written")
            raise sqlite3.DatabaseError("injected failure after cache insert")

        monkeypatch.setattr(db, "_rebuild_ring_cache", fail_after_write)
        with pytest.raises(sqlite3.DatabaseError, match="injected failure"):
            action(None)
        assert attempts == ["written"]
        assert cache_rows() == before
        assert window.lockTakenBy is None
        assert _request(parent, "acquire:retry contender")[1] is True
        _request(parent, "release")

        def guarded_write(*args, **kwargs):
            assert _request(parent, "acquire:contender")[1] is False
            return original(*args, **kwargs)

        monkeypatch.setattr(db, "_rebuild_ring_cache", guarded_write)
        for _ in range(5):
            action(None)
            assert cache_rows() == before
            assert _request(parent, "acquire:after retry")[1] is True
            _request(parent, "release")
    finally:
        lock.release()
        if db is not None:
            db.disconnect()
        parent.send("quit")
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(10)
        parent.close()
        assert process.exitcode == 0
