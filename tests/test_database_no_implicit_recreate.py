"""An existing SQLite database is never recreated because its Settings table is unreadable (#969).

``_connect_sqlite`` always passes ``create=True``, and ``check_version`` used to answer
any failure to read ``Settings`` with ``recreate_tables()``, which drops every table.
Only a file with no tables at all may be initialised.
"""

import sqlite3

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Exceptions import FpdbError


@pytest.fixture
def no_recreate(monkeypatch) -> list[str]:
    """Record calls to recreate_tables instead of running them."""
    calls: list[str] = []
    monkeypatch.setattr(Database, "recreate_tables", lambda self: calls.append("recreate"))
    return calls


def make_db(path) -> Database:
    db = Database.__new__(Database)
    db.backend = Database.SQLITE
    db.db_path = str(path)
    db.wrongDbVersion = False
    db.connection = sqlite3.connect(str(path))
    db.cursor = db.connection.cursor()
    return db


def test_a_new_empty_file_is_initialised(tmp_path, no_recreate, monkeypatch) -> None:
    db = make_db(tmp_path / "new.db")
    # after recreation the second check_version pass must find a readable Settings
    monkeypatch.setattr(Database, "recreate_tables", lambda self: (no_recreate.append("recreate"), self.cursor.execute("CREATE TABLE Settings (version INT)"), self.cursor.execute("INSERT INTO Settings VALUES (0)")))
    monkeypatch.setattr("fpdb_3_legacy.database_connection.DB_VERSION", 0, raising=False)

    db.check_version(database=str(tmp_path / "new.db"), create=True)

    assert no_recreate == ["recreate"]


def test_an_existing_database_without_settings_is_not_recreated(tmp_path, no_recreate) -> None:
    path = tmp_path / "existing.db"
    db = make_db(path)
    db.cursor.execute("CREATE TABLE Hands (id INTEGER)")
    db.cursor.execute("INSERT INTO Hands VALUES (1)")
    db.connection.commit()

    with pytest.raises(FpdbError, match="NOT recreated"):
        db.check_version(database=str(path), create=True)

    assert no_recreate == []
    assert db.wrongDbVersion is True
    assert db.connection is None
    check = sqlite3.connect(str(path))
    assert check.execute("SELECT count(*) FROM Hands").fetchone()[0] == 1
    check.close()


def test_a_corrupt_file_is_not_recreated(tmp_path, no_recreate) -> None:
    path = tmp_path / "corrupt.db"
    path.write_bytes(b"this is not a sqlite database" * 200)
    db = make_db(path)

    with pytest.raises(FpdbError):
        db.check_version(database=str(path), create=True)

    assert no_recreate == []
    assert path.stat().st_size > 0
