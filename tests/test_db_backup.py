"""Backups and restores of a SQLite database are consistent, verified and never destructive (#969).

Every test runs on real files in WAL mode, because the failure modes are about the
files: a ``.db`` copied alone misses what is still in the ``-wal``, a half-written
backup must never look like a good one, and a restore must not leave a stale log
beside a different ``.db``.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import threading
from pathlib import Path

import pytest

from fpdb_3_legacy import db_backup
from fpdb_3_legacy.db_backup import (
    BackupError,
    RestoreError,
    backup_database,
    list_backups,
    restore_backup,
    restore_preflight,
    verify_backup,
)

SCHEMA_VERSION = 7


def make_database(path: Path, rows: int = 50, version: int = SCHEMA_VERSION) -> sqlite3.Connection:
    """A WAL database shaped like fpdb's: a Settings table and a little data. The connection stays open."""
    connection = sqlite3.connect(path, isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA wal_autocheckpoint=0")  # keep committed rows in the -wal
    connection.execute("CREATE TABLE Settings (version INTEGER)")
    connection.execute("INSERT INTO Settings VALUES (?)", (version,))
    connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY, body TEXT)")
    connection.execute("CREATE TABLE HandsPlayers (id INTEGER PRIMARY KEY, hand INTEGER)")
    connection.execute("BEGIN")
    for number in range(rows):
        connection.execute("INSERT INTO Hands (body) VALUES (?)", ("h" * 100,))
        connection.execute("INSERT INTO HandsPlayers (hand) VALUES (?)", (number,))
    connection.execute("COMMIT")
    return connection


def count(path: Path, table: str = "Hands") -> int:
    queries = {"Hands": "SELECT count(*) FROM Hands", "HandsPlayers": "SELECT count(*) FROM HandsPlayers"}
    connection = sqlite3.connect(path)
    try:
        return connection.execute(queries[table]).fetchone()[0]
    finally:
        connection.close()


@pytest.fixture
def live(tmp_path):
    path = tmp_path / "fpdb.db"
    connection = make_database(path)
    yield path, connection
    connection.close()


# --- backup ------------------------------------------------------------------------------


def test_a_backup_holds_commits_that_are_only_in_the_wal(live, tmp_path) -> None:
    path, _connection = live
    assert (tmp_path / "fpdb.db-wal").stat().st_size > 0
    alone = tmp_path / "copied-alone.db"
    shutil.copyfile(path, alone)

    result = backup_database(path, tmp_path / "backups")

    assert count(result.path) == 50
    # Everything is still in the log: the lone .db does not even hold the tables yet.
    with pytest.raises(sqlite3.OperationalError):
        count(alone)


def test_a_backup_is_one_self_contained_file(live, tmp_path) -> None:
    path, _connection = live
    result = backup_database(path, tmp_path / "backups")

    assert not list((tmp_path / "backups").glob("*.db-wal"))
    assert not list((tmp_path / "backups").glob("*.db-shm"))
    manifest = json.loads(Path(str(result.path) + ".json").read_text())
    assert manifest["sha256"] == result.sha256
    assert manifest["integrity"] == "ok"
    assert manifest["schema_version"] == SCHEMA_VERSION
    assert not [p for p in (tmp_path / "backups").iterdir() if p.name.endswith(".partial")]


def test_a_backup_taken_while_the_application_writes_is_consistent(live, tmp_path) -> None:
    path, _connection = live
    stop = threading.Event()
    failures: list[BaseException] = []

    def writer() -> None:
        writer_connection = sqlite3.connect(path, isolation_level=None, timeout=30)
        try:
            number = 1000
            while not stop.is_set():
                writer_connection.execute("BEGIN")
                writer_connection.execute("INSERT INTO Hands (body) VALUES ('x')")
                writer_connection.execute("INSERT INTO HandsPlayers (hand) VALUES (?)", (number,))
                writer_connection.execute("COMMIT")
                number += 1
        except BaseException as error:  # noqa: BLE001 - reported to the test thread
            failures.append(error)
        finally:
            writer_connection.close()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        results = [backup_database(path, tmp_path / "backups", keep=10) for _ in range(3)]
    finally:
        stop.set()
        thread.join()

    assert not failures
    for result in results:
        # Each transaction writes one row to each table: a snapshot never shows half of one.
        assert count(result.path) == count(result.path, "HandsPlayers")
        assert count(result.path) >= 50


def test_an_interrupted_backup_leaves_the_previous_one_and_no_partial_file(live, tmp_path, monkeypatch) -> None:
    path, _connection = live
    backups = tmp_path / "backups"
    first = backup_database(path, backups)

    real_connect = sqlite3.connect

    class InterruptedSource:
        def __init__(self, connection):
            self._connection = connection

        def backup(self, target, **_kwargs):
            target.execute("CREATE TABLE half (x)")  # something was already written to the temporary file
            target.commit()
            raise sqlite3.OperationalError("disk I/O error")

        def __getattr__(self, name):
            return getattr(self._connection, name)

    def connect(database, *args, **kwargs):
        connection = real_connect(database, *args, **kwargs)
        return InterruptedSource(connection) if Path(database) == path else connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    with pytest.raises(BackupError):
        backup_database(path, backups)

    assert list_backups(backups, "fpdb") == [first.path]
    assert sorted(p.name for p in backups.iterdir()) == sorted([first.path.name, first.path.name + ".json"])
    verify_backup(first.path)


def test_a_full_disk_is_refused_before_anything_is_written(live, tmp_path, monkeypatch) -> None:
    path, _connection = live
    monkeypatch.setattr(db_backup, "_free_space", lambda _directory: 10)

    with pytest.raises(BackupError, match="free space"):
        backup_database(path, tmp_path / "backups")

    assert not list((tmp_path / "backups").iterdir())


def test_a_corrupt_source_publishes_nothing(tmp_path) -> None:
    source = tmp_path / "fpdb.db"
    connection = make_database(source, rows=300)
    connection.close()
    source = tmp_path / "fpdb.db"
    with sqlite3.connect(source) as checkpoint:
        checkpoint.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    with source.open("r+b") as handle:
        handle.seek(4096 * 2)
        handle.write(b"\xff" * 4096)

    with pytest.raises(BackupError):
        backup_database(source, tmp_path / "backups")

    assert not list((tmp_path / "backups").glob("*.db"))
    assert not list((tmp_path / "backups").glob(".*partial"))


def test_retention_keeps_the_newest_and_only_removes_what_it_wrote(live, tmp_path) -> None:
    path, _connection = live
    backups = tmp_path / "backups"
    backups.mkdir()
    foreign = backups / "fpdb-notes.db"
    foreign.write_text("not a backup of ours")
    made = [backup_database(path, backups, keep=3).path for _ in range(5)]

    kept = list_backups(backups, "fpdb")

    assert kept == made[-3:]
    assert foreign.exists()
    assert not [p for p in backups.glob("*.json") if p.name.removesuffix(".json") not in {k.name for k in kept}]


def test_a_failed_run_never_costs_a_previous_backup_to_retention(live, tmp_path, monkeypatch) -> None:
    path, _connection = live
    backups = tmp_path / "backups"
    kept = [backup_database(path, backups, keep=2).path for _ in range(2)]
    monkeypatch.setattr(db_backup, "_free_space", lambda _directory: 0)

    with pytest.raises(BackupError):
        backup_database(path, backups, keep=2)

    assert list_backups(backups, "fpdb") == kept


def test_keeping_none_is_refused(live, tmp_path) -> None:
    path, _connection = live
    with pytest.raises(BackupError, match="at least 1"):
        backup_database(path, tmp_path / "backups", keep=0)


# --- verify ------------------------------------------------------------------------------


def test_a_backup_changed_after_it_was_made_fails_verification(live, tmp_path) -> None:
    path, _connection = live
    result = backup_database(path, tmp_path / "backups")
    with result.path.open("r+b") as handle:
        handle.seek(4096 * 2)
        handle.write(b"\x00" * 64)

    with pytest.raises(BackupError, match="manifest"):
        verify_backup(result.path)


def test_a_file_that_is_not_a_database_fails_verification(tmp_path) -> None:
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not sqlite" * 500)

    with pytest.raises(BackupError):
        verify_backup(junk)


# --- restore -----------------------------------------------------------------------------


def damaged_target(tmp_path) -> Path:
    path = tmp_path / "work" / "fpdb.db"
    path.parent.mkdir()
    connection = make_database(path, rows=5)
    connection.close()
    return path


def test_restore_replaces_the_database_and_keeps_the_old_one_with_its_log(live, tmp_path) -> None:
    path, connection = live
    result = backup_database(path, tmp_path / "backups")
    connection.close()
    target = damaged_target(tmp_path)
    other = sqlite3.connect(target, isolation_level=None)
    other.execute("PRAGMA wal_autocheckpoint=0")
    other.execute("INSERT INTO Hands (body) VALUES ('only in the wal')")
    other.close()
    stale_wal = Path(str(target) + "-wal")
    stale_wal.write_bytes(b"W" * 64)  # a log that belongs to the old file, whatever its content
    wal_before = stale_wal.read_bytes()

    aside = restore_backup(result.path, target, expected_version=SCHEMA_VERSION)

    assert count(target) == 50
    assert not Path(str(target) + "-wal").exists(), "a stale log must not stay beside the restored file"
    assert aside is not None
    assert (aside / "fpdb.db").exists()
    assert (aside / "fpdb.db-wal").read_bytes() == wal_before
    assert not [p for p in target.parent.iterdir() if p.name.endswith(".tmp")]


def test_restore_preserves_related_hand_player_annotation_tournament_and_cache_rows(live, tmp_path) -> None:
    path, connection = live
    connection.executescript(
        """
        CREATE TABLE Players (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE Notes (id INTEGER PRIMARY KEY, player_id INTEGER, text TEXT);
        CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE HudCache (id INTEGER PRIMARY KEY, player_id INTEGER, hands INTEGER);
        INSERT INTO Players VALUES (7, 'Synthetic player');
        INSERT INTO Notes VALUES (11, 7, 'synthetic annotation');
        INSERT INTO Tourneys VALUES (13, 'Synthetic tournament');
        INSERT INTO HudCache VALUES (17, 7, 50);
        """
    )
    result = backup_database(path, tmp_path / "backups")
    connection.close()
    target = damaged_target(tmp_path)

    restore_backup(result.path, target, expected_version=SCHEMA_VERSION)

    restored = sqlite3.connect(target)
    try:
        assert restored.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert restored.execute("SELECT id, name FROM Players").fetchall() == [(7, "Synthetic player")]
        assert restored.execute("SELECT id, player_id, text FROM Notes").fetchall() == [(11, 7, "synthetic annotation")]
        assert restored.execute("SELECT id, name FROM Tourneys").fetchall() == [(13, "Synthetic tournament")]
        assert restored.execute("SELECT id, player_id, hands FROM HudCache").fetchall() == [(17, 7, 50)]
        assert restored.execute("SELECT count(*) FROM Hands").fetchone() == (50,)
        assert restored.execute("SELECT count(*) FROM HandsPlayers").fetchone() == (50,)
    finally:
        restored.close()


def test_restore_into_an_empty_place_has_nothing_to_set_aside(live, tmp_path) -> None:
    path, _connection = live
    result = backup_database(path, tmp_path / "backups")
    target = tmp_path / "fresh" / "fpdb.db"

    assert restore_backup(result.path, target, expected_version=SCHEMA_VERSION) is None
    assert count(target) == 50


@pytest.mark.parametrize(("version", "relation"), [(SCHEMA_VERSION + 1, "newer"), (SCHEMA_VERSION - 1, "older")])
def test_restore_refuses_a_backup_of_another_schema_version(tmp_path, version, relation) -> None:
    """fpdb cannot upgrade a database: any other version would leave it unusable."""
    other = tmp_path / "other.db"
    make_database(other, version=version).close()
    target = damaged_target(tmp_path)
    before = target.read_bytes()

    with pytest.raises(RestoreError, match=relation):
        restore_backup(other, target, expected_version=SCHEMA_VERSION)

    assert target.read_bytes() == before
    assert not list(target.parent.glob("*.replaced-*"))


def test_restore_refuses_a_file_that_is_not_an_fpdb_database(tmp_path) -> None:
    other = tmp_path / "other.db"
    connection = sqlite3.connect(other)
    connection.execute("CREATE TABLE unrelated (x)")
    connection.commit()
    connection.close()

    with pytest.raises(RestoreError, match="not an fpdb database"):
        restore_preflight(other, tmp_path / "fpdb.db", expected_version=SCHEMA_VERSION)


def test_restore_refuses_a_corrupt_backup_and_touches_nothing(live, tmp_path) -> None:
    path, _connection = live
    result = backup_database(path, tmp_path / "backups")
    with result.path.open("r+b") as handle:
        handle.seek(4096 * 2)
        handle.write(b"\xff" * 4096)
    target = damaged_target(tmp_path)
    before = target.read_bytes()

    with pytest.raises(RestoreError):
        restore_backup(result.path, target, expected_version=SCHEMA_VERSION)

    assert target.read_bytes() == before
    assert not list(target.parent.glob("*.replaced-*"))


@pytest.mark.skipif(
    not hasattr(sqlite3, "SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE"),
    reason="the in-use check needs Python 3.12+ to leave the files untouched",
)
def test_restore_refuses_while_the_database_is_open(live, tmp_path) -> None:
    path, _connection = live  # the fixture's connection is still attached
    result = backup_database(path, tmp_path / "backups")

    with pytest.raises(RestoreError, match="in use"):
        restore_backup(result.path, path, expected_version=SCHEMA_VERSION)

    assert count(path) == 50


def test_a_failure_while_swapping_puts_the_old_database_back(live, tmp_path, monkeypatch) -> None:
    path, connection = live
    result = backup_database(path, tmp_path / "backups")
    connection.close()
    target = damaged_target(tmp_path)
    original = {p.name: p.read_bytes() for p in target.parent.iterdir()}

    def failing_replace(source, destination):
        raise OSError("disk I/O error")

    monkeypatch.setattr(db_backup.os, "replace", failing_replace)
    with pytest.raises(RestoreError):
        restore_backup(result.path, target, expected_version=SCHEMA_VERSION)

    after = {p.name: p.read_bytes() for p in target.parent.iterdir()}
    assert {name: after[name] for name in original} == original, "nothing that was there is gone or changed"
    assert set(after) - set(original) <= {"fpdb.db-wal", "fpdb.db-shm"}, "only the log files SQLite opens"


def test_the_command_line_backs_up_verifies_and_restores(live, tmp_path, capsys, monkeypatch) -> None:
    monkeypatch.setattr(db_backup, "_current_schema_version", lambda: SCHEMA_VERSION)
    path, connection = live
    backups = tmp_path / "backups"

    assert db_backup.main(["backup", str(path), str(backups), "--keep", "2"]) == 0
    made = list_backups(backups, "fpdb")[-1]
    assert db_backup.main(["verify", str(made)]) == 0
    connection.close()
    target = damaged_target(tmp_path)
    assert db_backup.main(["restore", str(made), str(target)]) == 0, "without --yes it only reports"
    assert count(target) == 5
    capsys.readouterr()
    assert db_backup.main(["verify", str(tmp_path / "missing.db")]) == 1
    assert "No such backup" in capsys.readouterr().err


def test_repeating_a_restore_keeps_one_exact_copy_and_each_replaced_database(live, tmp_path) -> None:
    path, connection = live
    result = backup_database(path, tmp_path / "backups")
    connection.close()
    target = damaged_target(tmp_path)

    first_aside = restore_backup(result.path, target, expected_version=SCHEMA_VERSION)
    second_aside = restore_backup(result.path, target, expected_version=SCHEMA_VERSION)

    assert first_aside is not None and second_aside is not None
    assert first_aside != second_aside
    assert count(target) == 50
    assert count(target, "HandsPlayers") == 50
    for replaced in (first_aside / "fpdb.db", second_aside / "fpdb.db"):
        assert count(replaced) in {5, 50}
        check = sqlite3.connect(replaced)
        try:
            assert check.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        finally:
            check.close()
    assert not list(target.parent.glob(".fpdb.db.restore-*.tmp"))
