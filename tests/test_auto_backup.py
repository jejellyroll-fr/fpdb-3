"""The daily verified backup of the SQLite database (#969)."""

import datetime
import os
import sqlite3
import threading

import pytest

from fpdb_3_legacy import auto_backup, db_backup


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "fpdb.db3"
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("CREATE TABLE Settings (version INTEGER)")
    connection.execute("INSERT INTO Settings VALUES (1)")
    connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY, body BLOB)")
    connection.executemany("INSERT INTO Hands (body) VALUES (zeroblob(?))", [(4000,)] * 3000)
    connection.commit()
    connection.close()
    return path


def _later(delta):
    return datetime.datetime.now(tz=datetime.UTC) + delta


def test_the_folder_is_beside_the_database_unless_one_is_configured(database, tmp_path):
    assert auto_backup.backup_folder(database) == database.parent / "backups"
    assert auto_backup.backup_folder(database, "  ") == database.parent / "backups"
    assert auto_backup.backup_folder(database, str(tmp_path / "elsewhere")) == tmp_path / "elsewhere"


def test_a_backup_is_made_when_there_is_none_and_not_again_the_same_day(database, tmp_path):
    folder = tmp_path / "backups"

    first = auto_backup.run_backup(database, folder)
    assert first is not None
    assert db_backup.verify_backup(first.path).integrity == "ok"

    assert auto_backup.run_backup(database, folder) is None
    assert db_backup.list_backups(folder, database.stem) == [first.path]


def test_a_backup_is_due_again_after_a_day(database, tmp_path):
    folder = tmp_path / "backups"
    auto_backup.run_backup(database, folder)

    assert not auto_backup.backup_due(database, folder, _later(datetime.timedelta(hours=23)))
    assert auto_backup.backup_due(database, folder, _later(datetime.timedelta(hours=25)))


def test_a_backup_dated_in_the_future_does_not_stop_backups(database, tmp_path):
    folder = tmp_path / "backups"
    auto_backup.run_backup(database, folder)

    assert auto_backup.backup_due(database, folder, _later(datetime.timedelta(days=-30)))


def test_a_new_backup_resets_the_day_when_an_older_one_is_dated_in_the_future(database, tmp_path):
    folder = tmp_path / "backups"
    first = auto_backup.run_backup(database, folder)
    # Made while the clock was a month ahead: by name it stays the newest.
    future = _later(datetime.timedelta(days=30))
    first.path.rename(folder / db_backup.backup_name(database.stem, future, set()))

    assert auto_backup.run_backup(database, folder) is not None
    assert auto_backup.run_backup(database, folder) is None
    assert auto_backup.backup_due(database, folder, _later(datetime.timedelta(hours=25)))


def test_asking_for_a_backup_makes_one_even_when_none_is_due(database, tmp_path):
    folder = tmp_path / "backups"
    auto_backup.run_backup(database, folder)

    assert auto_backup.run_backup(database, folder, force=True) is not None
    assert len(db_backup.list_backups(folder, database.stem)) == 2


def test_only_the_configured_number_of_backups_is_kept(database, tmp_path):
    folder = tmp_path / "backups"
    for _ in range(4):
        auto_backup.run_backup(database, folder, keep=2, force=True)

    assert len(db_backup.list_backups(folder, database.stem)) == 2


def test_a_damaged_database_costs_no_earlier_backup(database, tmp_path):
    folder = tmp_path / "backups"
    good = auto_backup.run_backup(database, folder, keep=1)
    with database.open("r+b") as handle:
        handle.write(b"not a database" * 100)

    with pytest.raises(db_backup.BackupError):
        auto_backup.run_backup(database, folder, keep=1, force=True)

    assert db_backup.list_backups(folder, database.stem) == [good.path]
    assert db_backup.verify_backup(good.path).integrity == "ok"


def test_a_folder_that_cannot_be_made_is_reported_as_a_failed_backup(database, tmp_path):
    taken = tmp_path / "backups"
    taken.write_text("a file where the folder should be")

    with pytest.raises(db_backup.BackupError, match="Cannot use"):
        auto_backup.run_backup(database, taken)


def test_only_old_unfinished_files_of_this_database_are_removed(database, tmp_path):
    folder = tmp_path / "backups"
    folder.mkdir()
    abandoned = folder / ".fpdb-20260101-000000-000000.db.partial"
    in_progress = folder / ".fpdb-20260102-000000-000000.db.partial"
    other = folder / ".other-20260101-000000-000000.db.partial"
    for path in (abandoned, in_progress, other):
        path.write_bytes(b"x")
    two_days_ago = _later(datetime.timedelta(days=-2)).timestamp()
    for path in (abandoned, other):
        os.utime(path, (two_days_ago, two_days_ago))

    auto_backup.run_backup(database, folder)

    assert not abandoned.exists()
    assert in_progress.exists()
    assert other.exists()


def test_a_backup_finishes_while_another_connection_keeps_writing(database, tmp_path, monkeypatch):
    # Small steps, so that many commits land during the copy. Without a pinned snapshot each
    # of them restarts it, and it never ends.
    monkeypatch.setattr(db_backup, "BACKUP_PAGES_PER_STEP", 50)
    stop = threading.Event()
    started = threading.Event()

    def write():
        connection = sqlite3.connect(database, timeout=30)
        while not stop.is_set():
            connection.execute("INSERT INTO Hands (body) VALUES (zeroblob(100))")
            connection.commit()
            started.set()
            stop.wait(0.002)
        connection.close()

    writer = threading.Thread(target=write)
    writer.start()
    outcome = []
    backup = threading.Thread(
        target=lambda: outcome.append(auto_backup.run_backup(database, tmp_path / "backups")), daemon=True
    )
    try:
        assert started.wait(10)
        backup.start()
        backup.join(30)
        finished_while_writing = not backup.is_alive()
    finally:
        stop.set()
        writer.join()
        backup.join(30)

    assert finished_while_writing
    assert db_backup.verify_backup(outcome[0].path).integrity == "ok"
