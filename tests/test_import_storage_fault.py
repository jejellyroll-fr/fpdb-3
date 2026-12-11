"""A damaged SQLite file stops the import; it is not a bad hand history (#969).

The importer used to catch every error per file, roll back, count one error, move the
source file to the "failed" folder and go on to the next file. On a corrupt database
that meant writing on into a failing file and relocating the only copy of the hands
that could not be stored. A storage fault now halts imports: no further write, no
file moved, no read offset advanced, and the three SQLite files are kept.
"""

from __future__ import annotations

import shutil
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Exceptions import FpdbError, FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.storage_faults import FpdbStorageFaultError, is_storage_fault, preserve_database_files


def _sqlite_error(code: int, message: str = "boom") -> sqlite3.DatabaseError:
    error = sqlite3.DatabaseError(message)
    error.sqlite_errorcode = code
    return error


def _corrupt_database(path) -> None:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, body TEXT)")
    connection.executemany("INSERT INTO t (body) VALUES (?)", [("x" * 200,)] * 200)
    connection.commit()
    connection.close()
    with open(path, "r+b") as handle:
        handle.seek(4096)  # page 2: the table's root
        handle.write(b"\xff" * 4096)


# --- classification -------------------------------------------------------------------


@pytest.mark.parametrize(
    "code",
    [
        sqlite3.SQLITE_CORRUPT,
        sqlite3.SQLITE_NOTADB,
        sqlite3.SQLITE_IOERR,
        sqlite3.SQLITE_FULL,
        sqlite3.SQLITE_READONLY,
        sqlite3.SQLITE_CANTOPEN,
        sqlite3.SQLITE_IOERR | (12 << 8),  # an extended code carries its primary code in the low byte
    ],
)
def test_storage_errors_are_fatal(code) -> None:
    assert is_storage_fault(_sqlite_error(code))


@pytest.mark.parametrize("code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_BUSY | (2 << 8)])
def test_a_lock_is_not_damage(code) -> None:
    assert not is_storage_fault(_sqlite_error(code, "database is locked"))


def test_parse_errors_and_plain_errors_are_not_storage_faults() -> None:
    assert not is_storage_fault(FpdbParseError("bad hand"))
    assert not is_storage_fault(ValueError("nope"))
    assert not is_storage_fault(None)


def test_a_wrapped_storage_error_is_still_one() -> None:
    try:
        try:
            raise _sqlite_error(sqlite3.SQLITE_CORRUPT)
        except sqlite3.DatabaseError as inner:
            raise RuntimeError("wrapper") from inner
    except RuntimeError as outer:
        assert is_storage_fault(outer)


def test_a_really_corrupt_file_raises_a_storage_fault(tmp_path) -> None:
    path = str(tmp_path / "corrupt.db")
    _corrupt_database(path)
    connection = sqlite3.connect(path)
    with pytest.raises(sqlite3.DatabaseError) as caught:
        connection.execute("SELECT * FROM t").fetchall()
    connection.close()
    assert is_storage_fault(caught.value)


def test_a_failed_commit_on_a_damaged_file_raises_a_storage_fault() -> None:
    db = Database.__new__(Database)
    db.backend = Database.SQLITE
    db._in_transaction = 0
    db.connection = MagicMock()
    db.connection.commit.side_effect = _sqlite_error(sqlite3.SQLITE_IOERR, "disk I/O error")

    with pytest.raises(FpdbStorageFaultError):
        db.commit()
    assert db.connection.commit.call_count == 1  # not retried: it fails the same way every time


def test_a_failed_commit_on_a_lock_stays_a_plain_error(monkeypatch) -> None:
    monkeypatch.setattr("fpdb_3_legacy.database_connection.sleep", lambda _s: None)
    db = Database.__new__(Database)
    db.backend = Database.SQLITE
    db._in_transaction = 0
    db.connection = MagicMock()
    db.connection.commit.side_effect = _sqlite_error(sqlite3.SQLITE_BUSY, "database is locked")

    with pytest.raises(FpdbError) as caught:
        db.commit()
    assert not isinstance(caught.value, FpdbStorageFaultError)


# --- preserving the files ---------------------------------------------------------------


def test_the_three_files_are_copied_together_and_the_originals_left_alone(tmp_path) -> None:
    db_path = tmp_path / "fpdb.db"
    connection = sqlite3.connect(db_path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE t (x)")
    connection.execute("INSERT INTO t VALUES (1)")
    connection.commit()  # committed, but only in the -wal until a checkpoint
    wal = tmp_path / "fpdb.db-wal"
    assert wal.exists()
    before = {p.name: p.read_bytes() for p in (db_path, wal)}

    kept = preserve_database_files(db_path, "test")

    assert kept is not None
    assert {p.name for p in kept.iterdir()} >= {"fpdb.db", "fpdb.db-wal"}
    assert (kept / "fpdb.db-wal").read_bytes() == before["fpdb.db-wal"]
    assert {p.name: p.read_bytes() for p in (db_path, wal)} == before
    connection.close()


def test_the_first_preserved_copy_is_never_replaced(tmp_path) -> None:
    db_path = tmp_path / "fpdb.db"
    db_path.write_bytes(b"first state")

    first = preserve_database_files(db_path, "first")
    db_path.write_bytes(b"later state")
    second = preserve_database_files(db_path, "second")

    assert first is not None
    assert second is None
    assert (first / "fpdb.db").read_bytes() == b"first state"


def test_nothing_is_preserved_for_a_missing_or_memory_database(tmp_path) -> None:
    assert preserve_database_files(tmp_path / "absent.db") is None
    assert preserve_database_files(":memory:") is None


# --- the importer -----------------------------------------------------------------------


def _bulk_importer(tmp_path, names, db_path=None):
    importer = Importer.__new__(Importer)
    failed_dir = tmp_path / "failed"
    importer.settings = {"movefailedfiles": True, "moveFailedFilesDir": str(failed_dir), "threads": 0}
    importer.mode = "bulk"
    importer.parent = None
    importer.progress_start_cb = lambda _n: None
    importer.progress_update_cb = lambda _f, _n: None
    importer.progress_end_cb = lambda: None
    importer.database = SimpleNamespace(
        getHandCount=lambda: 0,
        rollback=MagicMock(),
        backend="sqlite",
        SQLITE="sqlite",
        db_path=str(db_path) if db_path else None,
    )
    importer.caller = MagicMock()
    importer.pos_in_file = {}
    importer.file_results = {}
    importer._cancel_event = SimpleNamespace(is_set=lambda: False)
    importer.logImport = MagicMock()
    importer._start_equity_prefetch = lambda: None
    importer.filelist = {}
    for name in names:
        source = tmp_path / name
        source.write_text("hand", encoding="utf-8")
        importer.filelist[str(source)] = SimpleNamespace(
            fileId=1, site=SimpleNamespace(name="PokerStars"), ftype="hh", path=str(source)
        )
    return importer, failed_dir


def test_a_storage_fault_stops_the_bulk_import_and_moves_nothing(tmp_path) -> None:
    importer, failed_dir = _bulk_importer(tmp_path, ["a.txt", "b.txt"])
    first = next(iter(importer.filelist))
    importer.pos_in_file[first] = 42
    seen: list[str] = []

    def despatch(fpdbfile):
        seen.append(fpdbfile.path)
        importer.pos_in_file[fpdbfile.path] = 9999  # advanced by the parse, before the write failed
        raise _sqlite_error(sqlite3.SQLITE_CORRUPT, "database disk image is malformed")

    importer._import_despatch = despatch

    result = importer.importFiles(None)

    assert seen == [first], "the second file must not be tried"
    assert not failed_dir.exists(), "a source file must stay where it is"
    assert all((tmp_path / n).exists() for n in ("a.txt", "b.txt"))
    assert importer.pos_in_file[first] == 42, "the read position is where it was before the write"
    assert isinstance(importer.storage_fault, FpdbStorageFaultError)
    assert result[4] == 1
    importer.caller.addText.assert_called_once()
    assert importer.caller.addText.call_args[0][1] == "error"


def test_a_parse_failure_still_moves_the_file_and_goes_on(tmp_path) -> None:
    importer, failed_dir = _bulk_importer(tmp_path, ["a.txt", "b.txt"])
    seen: list[str] = []

    def despatch(fpdbfile):
        seen.append(fpdbfile.path)
        raise FpdbParseError("not a hand history")

    importer._import_despatch = despatch

    importer.importFiles(None)

    assert len(seen) == 2
    assert (failed_dir / "a.txt").exists()
    assert importer.storage_fault is None


def test_a_halted_importer_writes_nothing_more(tmp_path) -> None:
    importer, _failed_dir = _bulk_importer(tmp_path, ["a.txt"])
    importer.storage_fault = FpdbStorageFaultError("damaged")
    importer._import_despatch = MagicMock()
    importer.database.cleanUpTourneyTypes = MagicMock()

    importer.importFiles(None)
    importer.runPostImport()
    importer.runUpdated()
    importer.autoSummaryGrab(force=True)

    importer._import_despatch.assert_not_called()
    importer.database.cleanUpTourneyTypes.assert_not_called()


def test_the_database_files_are_kept_when_the_import_halts(tmp_path) -> None:
    db_path = tmp_path / "fpdb.db"
    _corrupt_database(str(db_path))
    importer, _failed_dir = _bulk_importer(tmp_path, ["a.txt"], db_path=db_path)
    importer._import_despatch = MagicMock(side_effect=_sqlite_error(sqlite3.SQLITE_CORRUPT))

    importer.importFiles(None)

    kept = list(tmp_path.glob("fpdb.db.fault-*"))
    assert len(kept) == 1
    assert (kept[0] / "fpdb.db").read_bytes() == db_path.read_bytes()


def test_a_database_already_damaged_halts_before_the_first_file(tmp_path) -> None:
    db_path = tmp_path / "fpdb.db"
    _corrupt_database(str(db_path))
    importer, failed_dir = _bulk_importer(tmp_path, ["a.txt"], db_path=db_path)
    importer.database.getHandCount = MagicMock(side_effect=_sqlite_error(sqlite3.SQLITE_CORRUPT))
    importer._import_despatch = MagicMock()

    result = importer.importFiles(None)

    importer._import_despatch.assert_not_called()
    assert isinstance(importer.storage_fault, FpdbStorageFaultError)
    assert result[4] == 1
    assert not failed_dir.exists()
    assert (tmp_path / "a.txt").exists()
    assert len(list(tmp_path.glob("fpdb.db.fault-*"))) == 1
    importer.caller.addText.assert_called_once()


def test_an_ordinary_error_while_counting_hands_is_still_raised(tmp_path) -> None:
    importer, _failed_dir = _bulk_importer(tmp_path, ["a.txt"])
    importer.database.getHandCount = MagicMock(side_effect=KeyError("not storage"))

    with pytest.raises(KeyError):
        importer.importFiles(None)
    assert importer.storage_fault is None


def test_starting_again_lifts_the_halt() -> None:
    importer = Importer.__new__(Importer)
    importer.storage_fault = FpdbStorageFaultError("damaged")

    importer.reset_storage_fault()

    assert importer.storage_fault is None


# --- auto-import ------------------------------------------------------------------------


def _auto_importer(hand_file):
    importer = Importer.__new__(Importer)
    tracked = SimpleNamespace(fileId=7, site=SimpleNamespace(name="PokerStars"))
    importer.dirlist = {}
    importer.filelist = {str(hand_file): tracked}
    importer.updatedsize = {str(hand_file): 0}
    importer.updatedtime = {str(hand_file): 0}
    importer.pos_in_file = {str(hand_file): 10}
    importer.removeFromFileList = {}
    importer.logImport = MagicMock()
    importer.caller = MagicMock()
    importer.database = MagicMock()
    importer.database.backend = "sqlite"
    importer.database.SQLITE = "sqlite"
    importer.database.db_path = None
    importer.runPostImport = MagicMock()
    importer._cancel_event = SimpleNamespace(is_set=lambda: False)
    return importer


def test_auto_import_halts_on_a_storage_fault_and_keeps_its_state(tmp_path) -> None:
    hand_file = tmp_path / "hand-123456.txt"
    hand_file.write_text("hand", encoding="utf-8")
    importer = _auto_importer(hand_file)

    def despatch(_fpdbfile):
        importer.pos_in_file[str(hand_file)] = 500
        raise _sqlite_error(sqlite3.SQLITE_IOERR, "disk I/O error")

    importer._import_despatch = despatch

    importer.runUpdated()

    assert isinstance(importer.storage_fault, FpdbStorageFaultError)
    assert importer.pos_in_file[str(hand_file)] == 10
    assert importer.updatedsize[str(hand_file)] == 0, "the file is still due: it is read again from the same place"
    importer.logImport.assert_not_called()
    importer.runPostImport.assert_not_called()
    assert hand_file.exists()

    # The next cycle does nothing at all.
    importer._import_despatch = MagicMock()
    importer.runUpdated()
    importer._import_despatch.assert_not_called()


def test_auto_import_still_raises_an_ordinary_error(tmp_path) -> None:
    hand_file = tmp_path / "hand-123456.txt"
    hand_file.write_text("hand", encoding="utf-8")
    importer = _auto_importer(hand_file)
    importer._import_despatch = MagicMock(side_effect=KeyError("not storage"))

    with pytest.raises(KeyError):
        importer.runUpdated()
    assert importer.storage_fault is None


def test_a_copy_that_stops_half_way_does_not_block_the_next_try(tmp_path, monkeypatch) -> None:
    db_path = tmp_path / "fpdb.db"
    db_path.write_bytes(b"db")
    (tmp_path / "fpdb.db-wal").write_bytes(b"wal")
    real_copy = shutil.copy2

    def failing_second_copy(src, dst, **kwargs):
        if str(src).endswith("-wal"):
            raise OSError("disk I/O error")
        return real_copy(src, dst, **kwargs)

    monkeypatch.setattr("fpdb_3_legacy.storage_faults.shutil.copy2", failing_second_copy)
    assert preserve_database_files(db_path, "first try") is None
    assert not list(tmp_path.glob("fpdb.db.fault-*")), "no half copy may stand for the kept one"
    assert not list(tmp_path.glob("fpdb.db.partial-*"))

    monkeypatch.setattr("fpdb_3_legacy.storage_faults.shutil.copy2", real_copy)
    kept = preserve_database_files(db_path, "second try")

    assert kept is not None
    assert {p.name for p in kept.iterdir()} == {"fpdb.db", "fpdb.db-wal"}


def test_starting_a_bulk_import_lifts_a_halt_from_the_previous_run(tmp_path) -> None:
    importer, _failed_dir = _bulk_importer(tmp_path, ["a.txt"])
    importer.storage_fault = FpdbStorageFaultError("disk full, since freed")
    importer._local_first_sync = None
    importer._cancel_event = threading.Event()
    importer.event_bus = None
    importer.settings.update({"dropIndexes": "never", "dropHudCache": "never"})
    importer.database.analyzeDB = MagicMock()
    importer.database.cleanUpTourneyTypes = MagicMock()
    importer.database.cleanUpWeeksMonths = MagicMock()
    importer.database.resetClean = MagicMock()
    importer._refresh_bubble_factors = MagicMock()
    importer._import_despatch = MagicMock(return_value=(1, 0, 0, 0, 0, 0.1, "PokerStars"))

    importer.runImport()

    importer._import_despatch.assert_called_once()
    assert importer.storage_fault is None
