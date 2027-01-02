"""Check real raise-count repair rollback while a separate process contends."""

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


def test_raise_repair_rolls_back_and_releases_owner(  # noqa: PLR0915 - full maintenance lifecycle
    tmp_path, monkeypatch, fresh_db, importer,
):
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(history("PokerStars", n) for n in (93001, 93002)))
    importer.setCallHud(False)
    assert importer.addImportFile(str(source))
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE Hands SET street0Raises = 99 WHERE id = (SELECT MIN(id) FROM Hands)")
    fresh_db.commit()
    assert fresh_db.count_wrong_hand_raises() == 1

    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    lock = interlocks.InterProcessLockFcntl("wave2-test")
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_lock_worker, args=(str(tmp_path), child))
    process.start()
    child.close()
    try:
        namespace = {name: MagicMock() for name in ("QMessageBox", "log")}
        namespace.update(partial=partial, _=str)
        namespace["QMessageBox"].Yes = 1
        namespace["QMessageBox"].return_value.exec.return_value = 1
        window = SimpleNamespace(lock=lock, lockTakenBy=None, db=fresh_db,
                                 warning_box=MagicMock(), info_box=MagicMock())
        for name in ("obtain_global_lock", "release_global_lock"):
            setattr(window, name, MethodType(_method(name, namespace), window))
        action = MethodType(_method("dia_repair_hand_raises", namespace), window)
        assert _request(parent, "acquire:active import")[1] is True
        action(None)
        window.warning_box.assert_called_once()
        assert fresh_db.count_wrong_hand_raises() == 1
        _request(parent, "release")

        repair = fresh_db.repair_hand_raises

        def fail_commit():
            raise sqlite3.DatabaseError("injected commit failure")

        def failing_repair():
            assert _request(parent, "acquire:contender")[1] is False
            assert interlocks.read_lock_owner(lock.name) == "dia_repair_hand_raises"
            with monkeypatch.context() as patch:
                patch.setattr(fresh_db, "commit", fail_commit)
                return repair()

        monkeypatch.setattr(fresh_db, "repair_hand_raises", failing_repair)
        with pytest.raises(sqlite3.DatabaseError, match="injected commit failure"):
            action(None)
        assert window.lockTakenBy is None
        assert fresh_db.count_wrong_hand_raises() == 1
        assert _request(parent, "acquire:after failure")[1] is True
        _request(parent, "release")

        def guarded_repair():
            assert _request(parent, "acquire:contender")[1] is False
            return repair()

        monkeypatch.setattr(fresh_db, "repair_hand_raises", guarded_repair)
        action(None)
        assert fresh_db.count_wrong_hand_raises() == 0
        action(None)  # The no-op path must also release the lock.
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
