"""Exercise a real maintenance repair under an isolated desktop lock (#1620)."""

import multiprocessing
import sqlite3
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from fpdb_3_legacy import interlocks
from tests.test_maintenance_lock import _method
from tests.test_native_posix_lock_lifecycle import _request
from tests.test_stars_room_boundaries_2163 import history


def _contender_process(directory, name, connection):
    interlocks.LOCK_FILE_DIRECTORY = directory
    interlocks.owner_file_path = lambda lock_name: str(Path(directory) / f"{lock_name}.owner")
    lock = interlocks.InterProcessLock(name)
    try:
        while True:
            command = connection.recv()
            if command == "quit":
                break
            if command == "acquire":
                connection.send(lock.acquire("child contender"))
            elif command == "release":
                lock.release()
                connection.send(True)
    finally:
        lock.release()
        connection.close()


def maintenance_action(lock, db):
    box = MagicMock()
    box.Yes, box.No = 1, 0
    box.return_value.exec.return_value = box.Yes
    namespace = {"QMessageBox": box, "log": MagicMock(), "_": str}
    window = SimpleNamespace(lock=lock, lockTakenBy=None, db=db, warning_box=MagicMock(), info_box=MagicMock())
    for method in ("obtain_global_lock", "release_global_lock"):
        setattr(window, method, MethodType(_method(method, namespace), window))
    action = MethodType(_method("dia_repair_hand_raises", namespace), window)
    return action, window


def observed_repair(lock, contender, parent, repair, calls):
    def checked_repair():
        assert lock.heldBy and not contender.acquire("independent writer")
        assert not _request(parent, "acquire")
        calls.append(True)
        return repair()

    return checked_repair


def assert_child_cycles(parent, contender):
    for _ in range(10):
        assert _request(parent, "acquire")
        assert not contender.acquire("parent contender")
        assert _request(parent, "release")


def seed_broken_raise_count(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history("PokerStars", 6201), encoding="utf-8")
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE Hands SET street0Raises = 99")
    cursor.execute(
        "CREATE TRIGGER reject_repair BEFORE UPDATE OF street0Raises ON Hands "
        "BEGIN SELECT RAISE(ABORT, 'simulated failure'); END"
    )
    fresh_db.commit()
    return cursor


def test_raise_repair_releases_after_failure_and_can_retry(tmp_path, monkeypatch, importer, fresh_db):
    cursor = seed_broken_raise_count(tmp_path, importer, fresh_db)

    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    name = f"fpdb_maintenance_{uuid4().hex}"
    lock, contender = interlocks.InterProcessLock(name), interlocks.InterProcessLock(name)
    action, _window = maintenance_action(lock, fresh_db)
    repair = fresh_db.repair_hand_raises
    calls = []
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_contender_process, args=(str(tmp_path), name, child))
    process.start()
    child.close()

    monkeypatch.setattr(fresh_db, "repair_hand_raises", observed_repair(lock, contender, parent, repair, calls))
    try:
        assert contender.acquire("other operation")
        action(None)
        assert not calls
        contender.release()
        with pytest.raises(sqlite3.IntegrityError, match="simulated failure"):
            action(None)
        assert fresh_db.count_wrong_hand_raises() == 1
        assert contender.acquire("after failure")
        contender.release()
        assert_child_cycles(parent, contender)
        cursor.execute("DROP TRIGGER reject_repair")
        fresh_db.commit()
        action(None)
        assert fresh_db.count_wrong_hand_raises() == 0
        action(None)  # No second write is needed.
        assert len(calls) == 2
        assert contender.acquire("after retry")
    finally:
        lock.release()
        contender.release()
        cursor.close()
        parent.send("quit")
        process.join(10)
        if process.is_alive():
            process.terminate()
            process.join(10)
        parent.close()
        assert process.exitcode == 0
