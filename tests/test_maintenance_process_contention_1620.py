"""Exercise a real maintenance dialog and SQLite writes against a separate lock holder."""

import logging
import multiprocessing
from contextlib import contextmanager
from functools import partial
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

from fpdb_3_legacy import interlocks
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_maintenance_lock import _method
from tests.test_stars_room_boundaries_2163 import history


def _lock_worker(directory, name, pipe):
    interlocks.LOCK_FILE_DIRECTORY = directory
    interlocks.owner_file_path = lambda lock_name: f"{directory}/{lock_name}.owner"
    lock = interlocks.InterProcessLock(name)
    try:
        pipe.send("ready")
        while True:
            command = pipe.recv()
            if command == "acquire":
                pipe.send(lock.acquire("worker"))
            elif command == "release":
                lock.release()
                pipe.send(True)
            elif command == "stop":
                break
    finally:
        lock.release()
        pipe.close()


def _request(pipe, command):
    pipe.send(command)
    assert pipe.poll(15), "lock worker timed out"
    return pipe.recv()


@contextmanager
def _worker(directory, name):
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_lock_worker, args=(directory, name, child))
    process.start()
    child.close()
    try:
        assert parent.poll(15) and parent.recv() == "ready"
        yield parent
    finally:
        if process.is_alive():
            parent.send("stop")
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join(5)
        parent.close()
    assert process.exitcode == 0


def _cache_rows(db):
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT * FROM HudCache")
        return sorted(cursor.fetchall(), key=repr)
    finally:
        cursor.close()


def _window(lock, db):
    namespace = {
        name: MagicMock()
        for name in (
            "QDialog",
            "QVBoxLayout",
            "QHBoxLayout",
            "QLabel",
            "QDateEdit",
            "QDate",
            "QPushButton",
            "QDialogButtonBox",
        )
    }
    namespace.update(log=logging.getLogger(__name__), _=str, partial=partial)
    namespace["QDialog"].return_value.exec.return_value = True
    namespace["QDateEdit"].return_value.date.return_value.toString.return_value = "2000-01-01"
    window = SimpleNamespace(lock=lock, lockTakenBy=None, db=db, warning_box=MagicMock())
    window._fpdb__calendar_dialog = MagicMock()
    for method in ("obtain_global_lock", "release_global_lock", "dia_recreate_hudcache"):
        setattr(window, method, MethodType(_method(method, namespace), window))
    return window


def test_real_maintenance_refuses_rolls_back_and_retries(tmp_path, monkeypatch, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history("PokerStars", 991000001620), encoding="utf-8")
    assert importer.addImportFile(
        str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 1
    fresh_db.commit()
    before = _cache_rows(fresh_db)
    assert before

    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    name = f"fpdb_maintenance_{uuid4().hex}"
    lock = interlocks.InterProcessLock(name)
    window = _window(lock, fresh_db)

    try:
        with _worker(str(tmp_path), name) as parent:
            _exercise_contention(parent, window, fresh_db, before, name, monkeypatch)
    finally:
        lock.release()


def _exercise_contention(parent, window, fresh_db, before, name, monkeypatch):
    assert _request(parent, "acquire")
    window.dia_recreate_hudcache(None)
    window.warning_box.assert_called_once()
    assert _cache_rows(fresh_db) == before
    assert _request(parent, "release")

    original = fresh_db._rebuild_ring_cache
    reached = []

    def fail_after_write(*args, **kwargs):
        original(*args, **kwargs)
        assert not _request(parent, "acquire")
        assert interlocks.read_lock_owner(name) == "dia_recreate_hudcache"
        reached.append(True)
        raise RuntimeError("synthetic failure after cache write")

    with monkeypatch.context() as patch:
        patch.setattr(fresh_db, "_rebuild_ring_cache", fail_after_write)
        try:
            window.dia_recreate_hudcache(None)
        except RuntimeError as exc:
            assert str(exc) == "synthetic failure after cache write"
        else:
            raise AssertionError("maintenance did not fail")
    assert reached and _cache_rows(fresh_db) == before
    assert window.lockTakenBy is None

    for _ in range(5):
        assert _request(parent, "acquire")
        assert _request(parent, "release")
        window.dia_recreate_hudcache(None)
        assert window.lockTakenBy is None
        assert _cache_rows(fresh_db) == before
