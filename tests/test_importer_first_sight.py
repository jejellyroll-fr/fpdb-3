"""Auto-import must not skip a hand history written before it started watching (#939).

The first time a cycle sees an existing file, it used to treat any file older than
a minute as already read: a table closed before fpdb (or auto-import) was started
was never imported. The cycle now asks the file's Files row whether it was read to
its end after its last write, and only falls back to the age rule when the row
cannot tell.
"""

from __future__ import annotations

import datetime
import os
import sqlite3
from time import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.database_queries import DatabaseQueriesMixin
from fpdb_3_legacy.Importer import Importer, _naive_utc
from fpdb_3_legacy.sql_queries_import_auxiliary import import_auxiliary_queries
from fpdb_3_legacy.sql_schema_import import import_schema_queries

FILE_ID = 7


def _utc(epoch: float) -> datetime.datetime:
    return datetime.datetime.fromtimestamp(epoch, tz=datetime.UTC).replace(tzinfo=None)


def _hand_history(tmp_path, age_seconds: float):
    path = tmp_path / "HH20261202 Table 1.txt"
    path.write_text("PokerStars Hand #1: ...\n", encoding="utf-8")
    modified = time() - age_seconds
    os.utime(path, (modified, modified))
    return path, modified


def _importer(path, database) -> Importer:
    """An Importer that has just discovered ``path`` (not in updatedsize yet)."""
    importer = Importer.__new__(Importer)
    tracked = SimpleNamespace(path=str(path), ftype="hh", fileId=FILE_ID, site=SimpleNamespace(name="PokerStars"))
    importer.filelist = {str(path): tracked}
    importer.dirlist = {}
    importer.updatedsize = {}
    importer.updatedtime = {}
    importer.pos_in_file = {}
    importer.removeFromFileList = {}
    importer.offsets_seen = []

    def despatch(_tracked):
        importer.offsets_seen.append(importer.pos_in_file.get(str(path), 0))
        return (1, 0, 0, 0, 0, 0.1, "PokerStars")

    # The Importer's own method names, stubbed by name (camelCase and private).
    for name, stub in (("_import_despatch", despatch), ("logImport", MagicMock()), ("runPostImport", MagicMock())):
        setattr(importer, name, stub)
    importer.caller = MagicMock()
    importer.database = database
    return importer


def _database(state=None, error: Exception | None = None) -> MagicMock:
    database = MagicMock()
    if error is not None:
        database.get_file_import_state.side_effect = error
    else:
        database.get_file_import_state.return_value = state
    return database


def _two_cycles(importer: Importer) -> None:
    """The first cycle classifies the file; the second imports it if it must be read."""
    importer.runUpdated()
    importer.runUpdated()


def test_a_file_never_imported_is_read_on_the_next_cycle(tmp_path) -> None:
    """The row addFileToList just created is unfinished: the table closed an hour ago is imported."""
    path, _modified = _hand_history(tmp_path, age_seconds=3600)
    importer = _importer(path, _database(state=(False, _utc(time()))))

    _two_cycles(importer)

    assert importer.offsets_seen == [0]


def test_a_file_read_to_its_end_after_its_last_write_is_not_read_again(tmp_path) -> None:
    path, modified = _hand_history(tmp_path, age_seconds=3600)
    importer = _importer(path, _database(state=(True, _utc(modified + 5))))

    _two_cycles(importer)

    assert importer.offsets_seen == []
    assert importer.updatedsize[str(path)] == path.stat().st_size


def test_a_file_written_since_its_last_import_is_read_from_the_start(tmp_path) -> None:
    path, modified = _hand_history(tmp_path, age_seconds=3600)
    importer = _importer(path, _database(state=(True, _utc(modified - 600))))

    _two_cycles(importer)

    assert importer.offsets_seen == [0]


def test_a_recent_file_is_read_even_if_a_same_named_file_was_imported_after_it(tmp_path) -> None:
    """Files rows are keyed by base name: another folder's file of that name can share one.

    Here the shared row says "finished after this file's last write" because the other
    file was imported later. A file written in the last minute is still read, as before.
    """
    path, modified = _hand_history(tmp_path, age_seconds=5)
    database = _database(state=(True, _utc(modified + 2)))
    importer = _importer(path, database)

    _two_cycles(importer)

    assert importer.offsets_seen == [0]
    database.get_file_import_state.assert_not_called()


@pytest.mark.parametrize(
    ("database", "age_seconds", "imported"),
    [
        (_database(error=RuntimeError("database gone")), 3600, False),
        (_database(error=RuntimeError("database gone")), 5, True),
        (_database(state=None), 3600, False),
        (_database(state=(True, "not a date")), 3600, False),
    ],
    ids=["read-fails-old", "read-fails-recent", "no-row", "unreadable-date"],
)
def test_without_a_usable_files_row_the_age_rule_still_applies(tmp_path, database, age_seconds, imported) -> None:
    path, _modified = _hand_history(tmp_path, age_seconds=age_seconds)
    importer = _importer(path, database)

    _two_cycles(importer)

    assert importer.offsets_seen == ([0] if imported else [])


def test_a_failed_read_rolls_back_the_connection(tmp_path) -> None:
    path, _modified = _hand_history(tmp_path, age_seconds=3600)
    database = _database(error=RuntimeError("database gone"))
    importer = _importer(path, database)

    importer.runUpdated()

    assert [call[0] for call in database.mock_calls].count("_rollback_after_failed_read") == 1


def test_a_file_already_tracked_keeps_its_offset(tmp_path) -> None:
    """Only the first sight consults the Files row; a tracked file follows its size."""
    path, _modified = _hand_history(tmp_path, age_seconds=3600)
    database = _database(state=(True, _utc(time())))
    importer = _importer(path, database)
    importer.updatedsize[str(path)] = 3
    importer.updatedtime[str(path)] = 0
    importer.pos_in_file[str(path)] = 3

    importer.runUpdated()

    assert importer.offsets_seen == [3]
    database.get_file_import_state.assert_not_called()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime.datetime(2026, 12, 2, 21, 0, 0), datetime.datetime(2026, 12, 2, 21, 0, 0)),
        ("2026-12-02 21:00:00.123456", datetime.datetime(2026, 12, 2, 21, 0, 0, 123456)),
        (
            datetime.datetime(2026, 12, 2, 22, 0, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=1))),
            datetime.datetime(2026, 12, 2, 21, 0, 0),
        ),
        ("yesterday", None),
        (None, None),
        (42, None),
    ],
)
def test_last_update_values_are_read_as_naive_utc(value, expected) -> None:
    assert _naive_utc(value) == expected


class _SqliteQueries(DatabaseQueriesMixin):
    """Just enough of Database to run the Files queries on a real SQLite table."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self.connection = connection
        self.sql = SimpleNamespace(query={**import_auxiliary_queries(), "placeholder": "?"})

    def get_cursor(self, *_args):
        return self.connection.cursor()


def test_the_files_row_is_read_back_from_sqlite() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(import_schema_queries("sqlite")["createFilesTable"])
        queries = _SqliteQueries(connection)
        finished_at = datetime.datetime(2026, 12, 2, 21, 30, 0, 250000)
        # SQLite keeps a timestamp as ISO text: the form logImport's datetime ends up in.
        started, stored = "2026-12-02 20:00:00", str(finished_at)
        insert = queries.sql.query["store_file"].replace("%s", "?")
        connection.execute(insert, ["HH20261202 Table 1", "PokerStars", started, started, 0, 0, 0, 0, 0, 0, 0, False])
        update = queries.sql.query["update_file"].replace("%s", "?")
        connection.execute(update, ["auto", stored, stored, 3, 3, 0, 0, 0, 0, 10, True, 1])

        finished, last_update = queries.get_file_import_state(1)

        assert finished is True
        assert _naive_utc(last_update) == finished_at
        assert queries.get_file_import_state(99) is None
    finally:
        connection.close()
