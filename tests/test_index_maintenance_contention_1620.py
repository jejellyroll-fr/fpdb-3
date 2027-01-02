"""Exercise real index maintenance with a disposable DB and a competing process."""

import multiprocessing
import sqlite3
import sys
from functools import partial
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import interlocks
from tests.test_maintenance_lock import _method
from tests.test_native_posix_lock_lifecycle import _lock_worker, _request
from tests.test_stars_room_boundaries_2163 import history

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="requires real POSIX flock")


def test_index_maintenance_refuses_contention_and_retries(  # noqa: PLR0915 - full maintenance lifecycle
    tmp_path, monkeypatch, fresh_db, importer,
):
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(history("PokerStars", n) for n in (92001, 92002)))
    importer.setCallHud(False)
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 2
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    lock = interlocks.InterProcessLockFcntl("wave2-test")
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_lock_worker, args=(str(tmp_path), child))
    process.start()
    child.close()
    try:
        def facts():
            cursor = fresh_db.get_cursor()
            cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY id")
            rows = cursor.fetchall()
            cursor.close()
            return rows

        def indexes():
            cursor = fresh_db.get_cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL ORDER BY name")
            rows = cursor.fetchall()
            cursor.close()
            return rows

        before = facts()
        before_indexes = indexes()
        assert before_indexes
        namespace = {name: MagicMock() for name in ("QMessageBox", "log")}
        namespace.update(partial=partial, _=str)
        namespace["QMessageBox"].Yes = 1
        namespace["QMessageBox"].return_value.exec.return_value = 1
        window = SimpleNamespace(lock=lock, lockTakenBy=None, db=fresh_db, warning_box=MagicMock())
        for name in ("obtain_global_lock", "release_global_lock"):
            setattr(window, name, MethodType(_method(name, namespace), window))
        action = MethodType(_method("dia_rebuild_indexes", namespace), window)
        assert _request(parent, "acquire:active import")[1] is True
        action(None)
        window.warning_box.assert_called_once()
        assert facts() == before
        _request(parent, "release")

        vacuum = fresh_db.vacuumDB

        def fail_after_vacuum():
            assert _request(parent, "acquire:contender")[1] is False
            assert interlocks.read_lock_owner(lock.name) == "dia_rebuild_indexes"
            vacuum()
            raise sqlite3.DatabaseError("injected maintenance failure")

        monkeypatch.setattr(fresh_db, "vacuumDB", fail_after_vacuum)
        with pytest.raises(sqlite3.DatabaseError, match="injected maintenance failure"):
            action(None)
        assert facts() == before and window.lockTakenBy is None
        assert indexes() == before_indexes
        assert _request(parent, "acquire:retry contender")[1] is True
        _request(parent, "release")
        monkeypatch.setattr(fresh_db, "vacuumDB", vacuum)
        analyze = fresh_db.analyzeDB

        def guarded_analyze():
            assert _request(parent, "acquire:contender")[1] is False
            analyze()

        monkeypatch.setattr(fresh_db, "analyzeDB", guarded_analyze)
        for _ in range(3):
            action(None)
            assert facts() == before
            assert indexes() == before_indexes
            assert _request(parent, "acquire:after retry")[1] is True
            _request(parent, "release")
    finally:
        lock.release()
        parent.send("quit")
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(10)
        parent.close()
        assert process.exitcode == 0
