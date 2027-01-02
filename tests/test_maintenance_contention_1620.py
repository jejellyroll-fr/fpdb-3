"""Exercise the maintenance dialog against a real disposable SQLite database and process lock."""

import multiprocessing
import sqlite3
import sys
from pathlib import Path
from shutil import copyfile
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest

from fpdb_3_legacy import interlocks
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from tests.test_maintenance_lock import _method

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="requires native POSIX flock")
ROOT = Path(__file__).resolve().parents[1]


def _contender(directory, name, pipe):
    interlocks.LOCK_FILE_DIRECTORY = directory
    interlocks.owner_file_path = lambda lock_name: str(Path(directory) / f"{lock_name}.owner")
    lock = interlocks.InterProcessLock(name)
    try:
        while True:
            command = pipe.recv()
            if command == "quit":
                break
            if command == "acquire":
                pipe.send(lock.acquire("contender"))
            elif command == "release":
                lock.release()
                pipe.send(True)
            else:
                raise ValueError(command)
    finally:
        lock.release()
        pipe.close()


def _request(pipe, command):
    pipe.send(command)
    assert pipe.poll(10), f"Contender timed out on {command}"
    return pipe.recv()


def _index_names(db):
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT name FROM sqlite_master WHERE type='index' ORDER BY name")
        return {row[0] for row in cursor.fetchall()}
    finally:
        cursor.close()


def _database(tmp_path):
    config_path = tmp_path / "HUD_config.xml"
    copyfile(ROOT / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": 4, "db-path": "", "db-databaseName": str(tmp_path / "db.sqlite3")})
    config.get_db_parameters = lambda: params
    db = Database(config)
    db.recreate_tables()
    return db


def _window(db, lock):
    box = MagicMock()
    box.return_value.exec.return_value = box.Yes
    namespace = {"QMessageBox": box, "log": MagicMock()}
    window = SimpleNamespace(lock=lock, lockTakenBy=None, db=db, warning_box=MagicMock())
    for method in ("obtain_global_lock", "release_global_lock", "dia_rebuild_indexes"):
        setattr(window, method, MethodType(_method(method, namespace), window))
    return window


def _isolated_lock(tmp_path, monkeypatch):
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    name = f"test-maintenance-{uuid4().hex}"
    return name, interlocks.InterProcessLock(name)


def _successful_rebuild(window, db, parent, name, original, monkeypatch):
    def real_write():
        assert not _request(parent, "acquire")
        assert interlocks.read_lock_owner(name) == "dia_rebuild_indexes"
        original()

    monkeypatch.setattr(db, "rebuild_indexes", real_write)
    statements = []
    db.connection.set_trace_callback(lambda sql: statements.append(sql.strip().upper()))
    try:
        window.dia_rebuild_indexes(None)
    finally:
        db.connection.set_trace_callback(None)
    for operation in ("DROP INDEX", "CREATE INDEX", "VACUUM", "ANALYZE"):
        assert any(sql.startswith(operation) for sql in statements)


def test_real_maintenance_refuses_contention_and_retries_after_failure(tmp_path, monkeypatch):
    db = _database(tmp_path)
    name, lock = _isolated_lock(tmp_path, monkeypatch)
    window = _window(db, lock)
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_contender, args=(str(tmp_path), name, child))
    process.start()
    child.close()
    original = db.rebuild_indexes
    rebuild = Mock(wraps=original)
    monkeypatch.setattr(db, "rebuild_indexes", rebuild)
    try:
        before = _index_names(db)
        assert before and _request(parent, "acquire")
        window.dia_rebuild_indexes(None)
        rebuild.assert_not_called()
        assert _index_names(db) == before
        assert interlocks.read_lock_owner(name) == "contender"
        assert _request(parent, "release")

        def fail_write():
            assert not _request(parent, "acquire")
            db.get_cursor().execute("INSERT INTO synthetic_missing_table VALUES (1)")

        monkeypatch.setattr(db, "rebuild_indexes", fail_write)
        with pytest.raises(sqlite3.OperationalError):
            window.dia_rebuild_indexes(None)
        db.rollback()
        assert lock.heldBy is None and interlocks.read_lock_owner(name) is None
        assert _request(parent, "acquire")
        assert _request(parent, "release")

        _successful_rebuild(window, db, parent, name, original, monkeypatch)
        assert _index_names(db) == before
        cursor = db.get_cursor()
        try:
            assert cursor.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        finally:
            cursor.close()
        assert _request(parent, "acquire")
        assert _request(parent, "release")
    finally:
        lock.release()
        if process.is_alive():
            parent.send("quit")
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(5)
        parent.close()
        db.close_connection()
