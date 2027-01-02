"""Exercise real opportunity repairs under an independent process lock."""

import multiprocessing
import sqlite3
import sys
from functools import partial
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import interlocks
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_maintenance_lock import _method
from tests.test_native_posix_lock_lifecycle import _lock_worker, _request
from tests.test_stars_room_boundaries_2163 import history

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="requires real POSIX flock")


def snapshot(db):
    cursor = db.get_cursor()
    cursor.execute(
        "SELECT id, street0VPIChance, street0AggrChance, street0VPI FROM HandsPlayers ORDER BY id"
    )
    players = cursor.fetchall()
    cursor.execute("SELECT id, playersVpi FROM Hands ORDER BY id")
    hands = cursor.fetchall()
    cursor.execute(
        "SELECT playerId, gametypeId, seats, position, styleKey, street0VPIChance, street0VPI "
        "FROM HudCache ORDER BY playerId, gametypeId, seats, position, styleKey"
    )
    return players, hands, cursor.fetchall()


@pytest.mark.parametrize(
    ("kind", "player", "chance", "aggr"),
    [("walk", "Beryl", True, True), ("blind", "Aster", False, False)],
)
def test_opportunity_repair_failure_and_retry(  # noqa: PLR0915
    tmp_path, monkeypatch, fresh_db, importer, kind, player, chance, aggr,
):
    source = tmp_path / "synthetic.txt"
    source.write_text(history("PokerStars", 93010), encoding="utf-8")
    importer.setCallHud(False)
    assert importer.addImportFile(
        str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsPlayers SET street0VPIChance = ?, street0AggrChance = ? "
        "WHERE playerId = (SELECT id FROM Players WHERE name = ?)",
        (chance, aggr, player),
    )
    fresh_db.commit()
    count = getattr(fresh_db, "count_wrong_walk_chances" if kind == "walk" else "count_missing_blind_chances")
    repair_name = f"repair_{kind}_chances"
    repair = getattr(fresh_db, repair_name)
    assert count() == 1
    before = snapshot(fresh_db)
    fresh_db.commit()

    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    lock = interlocks.InterProcessLockFcntl("wave2-test")
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    process = context.Process(target=_lock_worker, args=(str(tmp_path), child))
    process.start()
    child.close()
    try:
        box = MagicMock()
        box.Yes = 1
        box.return_value.exec.return_value = 1
        namespace = {"QMessageBox": box, "log": MagicMock(), "partial": partial, "_": str}
        window = SimpleNamespace(lock=lock, lockTakenBy=None, db=fresh_db,
                                 warning_box=MagicMock(), info_box=MagicMock())
        for name in ("obtain_global_lock", "release_global_lock"):
            setattr(window, name, MethodType(_method(name, namespace), window))
        action = MethodType(_method(f"dia_repair_{kind}_chances", namespace), window)

        assert _request(parent, "acquire:active import")[1] is True
        action(None)
        window.warning_box.assert_called_once()
        _request(parent, "release")
        assert snapshot(fresh_db) == before

        def fail_commit():
            raise sqlite3.DatabaseError("injected repair commit failure")

        def failing_repair():
            assert _request(parent, "acquire:contender")[1] is False
            assert interlocks.read_lock_owner(lock.name) == f"dia_repair_{kind}_chances"
            with monkeypatch.context() as patch:
                patch.setattr(fresh_db, "commit", fail_commit)
                return repair()

        monkeypatch.setattr(fresh_db, repair_name, failing_repair)
        with pytest.raises(sqlite3.DatabaseError, match="injected repair commit failure"):
            action(None)
        assert window.lockTakenBy is None
        assert snapshot(fresh_db) == before
        assert count() == 1
        assert _request(parent, "acquire:after failure")[1] is True
        _request(parent, "release")

        def guarded_repair():
            assert _request(parent, "acquire:contender")[1] is False
            return repair()

        monkeypatch.setattr(fresh_db, repair_name, guarded_repair)
        action(None)
        assert count() == 0
        after = snapshot(fresh_db)
        assert after != before
        assert after[2]  # The rebuilt HUD cache is populated.
        cursor.execute(
            "SELECT hp.street0VPIChance FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE p.name=?",
            (player,),
        )
        assert cursor.fetchone()[0] == (kind == "blind")
        cursor.execute("SELECT SUM(street0VPIChance), SUM(street0VPI) FROM HandsPlayers")
        expected = cursor.fetchone()
        cursor.execute("SELECT SUM(street0VPIChance), SUM(street0VPI) FROM HudCache")
        assert cursor.fetchone() == expected
        action(None)
        assert snapshot(fresh_db) == after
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
