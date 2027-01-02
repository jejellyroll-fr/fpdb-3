"""Exercise blind repair with real SQL and a separate maintenance lock holder."""

import logging
from types import MethodType
from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from fpdb_3_legacy import interlocks
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_maintenance_lock import _method
from tests.test_maintenance_process_contention_1620 import _cache_rows, _request, _window, _worker
from tests.test_stars_room_boundaries_2163 import history


def _rows(db):
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id, playersVpi FROM Hands ORDER BY id")
        hands = cursor.fetchall()
        cursor.execute(
            "SELECT handId, playerId, street0VPI, street0VPIChance FROM HandsPlayers ORDER BY handId, playerId"
        )
        return hands, cursor.fetchall(), _cache_rows(db)
    finally:
        cursor.close()


def test_blind_repair_holds_lock_rolls_back_and_retries(tmp_path, monkeypatch, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(history("PokerStars", 991000001621), encoding="utf-8")
    assert importer.addImportFile(
        str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 1
    fresh_db.commit()
    clean_cache = _cache_rows(fresh_db)
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsPlayers SET street0VPIChance = FALSE WHERE playerId IN (SELECT id FROM Players WHERE name = ?)",
        ("Aster",),
    )
    assert cursor.rowcount == 1
    fresh_db.commit()
    fresh_db.rebuild_hand_caches()
    assert fresh_db.count_missing_blind_chances() == 1
    before = _rows(fresh_db)
    fresh_db.commit()

    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    name = f"fpdb_blind_repair_{uuid4().hex}"
    lock = interlocks.InterProcessLock(name)
    window = _window(lock, fresh_db)
    box = MagicMock()
    box.return_value.exec.return_value = box.Yes
    namespace = {"QMessageBox": box, "_": str, "log": logging.getLogger(__name__)}
    window.dia_repair_blind_chances = MethodType(_method("dia_repair_blind_chances", namespace), window)
    window.info_box = MagicMock()

    try:
        _exercise_repair(tmp_path, monkeypatch, fresh_db, before, clean_cache, window, box, name)
    finally:
        lock.release()


def _exercise_repair(tmp_path, monkeypatch, fresh_db, before, clean_cache, window, box, name):
    with _worker(str(tmp_path), name) as parent:
        assert _request(parent, "acquire")
        window.dia_repair_blind_chances(None)
        window.warning_box.assert_called_once()
        box.assert_not_called()
        assert _rows(fresh_db) == before
        fresh_db.commit()
        assert _request(parent, "release")

        rebuild = fresh_db.rebuild_hand_caches
        reached = []

        def fail_after_rebuild(*args, **kwargs):
            rebuild(*args, **kwargs)
            assert not _request(parent, "acquire")
            assert interlocks.read_lock_owner(name) == "dia_repair_blind_chances"
            reached.append(True)
            raise RuntimeError("synthetic failure after blind cache rebuild")

        with monkeypatch.context() as patch:
            patch.setattr(fresh_db, "rebuild_hand_caches", fail_after_rebuild)
            with pytest.raises(RuntimeError, match="synthetic failure"):
                window.dia_repair_blind_chances(None)
        assert reached
        assert window.lockTakenBy is None
        fresh_db.commit()
        assert _rows(fresh_db) == before
        fresh_db.commit()

        assert _request(parent, "acquire")
        assert _request(parent, "release")
        window.dia_repair_blind_chances(None)
        assert window.lockTakenBy is None
        assert fresh_db.count_missing_blind_chances() == 0
        after = _rows(fresh_db)
        fresh_db.commit()
        assert after != before
        assert after[1] != before[1]
        assert after[2] == clean_cache
        window.dia_repair_blind_chances(None)
        assert _rows(fresh_db) == after
        assert window.lockTakenBy is None
        assert _request(parent, "acquire")
        assert _request(parent, "release")
