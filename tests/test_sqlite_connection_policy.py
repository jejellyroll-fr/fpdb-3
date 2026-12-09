"""Every SQLite connection fpdb opens is crash-safe (#969, WP3).

The incident database was created by a release that ran WAL with ``synchronous=OFF``,
where a power cut or an operating-system crash can corrupt the file and not only lose
the last transactions (#436 fixed this to NORMAL). These tests keep it fixed on every
connection factory, on the real connections rather than on the constant.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from tests.helpers import analytics_golden as golden

PACKAGE = Path(__file__).resolve().parent.parent / "fpdb_3_legacy"
SYNCHRONOUS_OFF = 0
SYNCHRONOUS_NORMAL = 1


@pytest.fixture
def database(tmp_path) -> Database:
    db = Database(golden.build_config(tmp_path))
    yield db
    db.connection.close()


PRAGMAS = {
    "journal_mode": "PRAGMA journal_mode",
    "synchronous": "PRAGMA synchronous",
    "busy_timeout": "PRAGMA busy_timeout",
}


def pragma(connection, name: str):
    return connection.execute(PRAGMAS[name]).fetchone()[0]


def test_the_main_connection_is_wal_and_never_synchronous_off(database) -> None:
    assert pragma(database.connection, "journal_mode") == "wal"
    assert pragma(database.connection, "synchronous") >= SYNCHRONOUS_NORMAL
    assert pragma(database.connection, "busy_timeout") == 60000


def test_the_worker_connection_is_wal_and_never_synchronous_off(database) -> None:
    worker = database._create_sqlite_worker_connection()
    try:
        assert pragma(worker, "journal_mode") == "wal"
        assert pragma(worker, "synchronous") >= SYNCHRONOUS_NORMAL
        assert pragma(worker, "busy_timeout") == 60000
    finally:
        worker.close()


def test_a_connection_that_sets_no_synchronous_level_is_at_least_normal(database) -> None:
    """The local-first sync opens its own connection without setting one: SQLite's default is FULL."""
    import sqlite3

    plain = sqlite3.connect(database.db_path)
    try:
        assert pragma(plain, "synchronous") > SYNCHRONOUS_NORMAL
    finally:
        plain.close()


def test_no_source_file_turns_synchronous_off() -> None:
    """A guard on the text: a connection built somewhere new cannot quietly bring #436 back."""
    pattern = re.compile(r"synchronous\s*=\s*(off|0)\b", re.IGNORECASE)
    offenders = [
        f"{path.relative_to(PACKAGE.parent)}:{number}"
        for path in PACKAGE.rglob("*.py*")
        if path.suffix in {".py", ".pyw"}
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1)
        if pattern.search(line) and not line.lstrip().startswith("#")
    ]
    assert not offenders, offenders
