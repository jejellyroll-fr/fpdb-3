"""SQLite/PostgreSQL parity of the longitudinal windows, on a live server (#1062).

The window series is compiled by the engine's own pieces, and the engine's
PostgreSQL portability is covered without a server in
``tests/test_analytics_postgres_portability.py``. What compiling cannot show
is whether the same window still *means* the same thing once a server plans
it: a NUMERIC column that psycopg hands back as ``Decimal`` where SQLite hands
back a float, a timestamp that comes back as a ``datetime`` where SQLite
returns text -- each of those compiles identically on both backends and would
silently change a report on one of them.

So this module seeds the *same* hand-checked corpus (shared with
``tests/test_research_longitudinal.py``) on a live PostgreSQL and on a
throwaway SQLite, builds the same window reports on both, and compares them
field for field. It is marked ``integration`` and skips unless
``FPDB_TEST_DATABASES`` names ``postgresql``, exactly like the other live
tests: the skip is on the *request*, never on the connection.

Verified locally against a throwaway database on a local PostgreSQL (the
``FPDB_POSTGRES_*`` environment variables point the harness at it); the
default run skips, as the other live tests do.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_export import verify_manifest
from fpdb_3_legacy.research_longitudinal import Window, compare_windows, window_report
from fpdb_3_legacy.research_longitudinal_export import export_longitudinal_study
from fpdb_3_legacy.research_longitudinal_paired import PairedConsent, export_paired
from fpdb_3_legacy.research_longitudinal_series import (
    SeriesWatermark,
    read_series_since,
    session_quotes,
    stake_transitions,
)
from fpdb_3_legacy.SQL import Sql
from tests.helpers import analytics_golden as golden
from tests.test_database_backend_integration import (
    _connection,
    _create_schema,
    _enabled_backends,
    _LiveDatabase,
)
from tests.test_research_longitudinal import DAY1, DAY2_PLUS, HERO, seed_longitudinal_corpus

pytestmark = pytest.mark.integration

#: The analytics tables the window series joins that the generic live-schema
#: list does not create.
EXTRA_SCHEMA_KEYS = (
    "createHandsSituationsTable",
    "createHandStatesTable",
    "createBoardFeaturesTable",
    "createActionBubbleFactorsTable",
)


class _LiveWindowDatabase(_LiveDatabase):
    """A live connection as the engine's ``db``: a cursor, a backend, its catalogue."""

    def __init__(self, connection: Any, backend: str) -> None:
        super().__init__(connection, backend)
        self.sql = Sql(db_server=backend)


def _skip_unrequested(backend: str) -> None:
    """Skip only when the run did not ask for this backend."""
    if backend not in _enabled_backends():
        pytest.skip(f"live {backend} service not requested (FPDB_TEST_DATABASES)")


@contextmanager
def _seeded_live_database(backend: str) -> Iterator[_LiveWindowDatabase]:
    """An empty schema on the live server, holding the shared synthetic corpus."""
    with _connection(backend) as connection:
        _create_schema(connection, backend)
        sql = Sql(db_server=backend)
        with connection.cursor() as cursor:
            for key in EXTRA_SCHEMA_KEYS:
                cursor.execute(sql.query[key])
        connection.commit()
        with connection.cursor() as cursor:
            seed_longitudinal_corpus(cursor, "%s")
        connection.commit()
        yield _LiveWindowDatabase(connection, backend)
        connection.rollback()


def _sqlite_database(tmp_path: Any) -> Database:
    """A throwaway SQLite holding the same corpus."""
    config = golden.build_config(tmp_path)
    database = Database(config)
    database.recreate_tables()
    seed_longitudinal_corpus(database.get_cursor(), "?")
    database.commit()
    return database


@pytest.mark.parametrize("backend", ["postgresql"])
def test_the_window_reports_mean_the_same_on_both_backends(backend: str, tmp_path: Any) -> None:
    _skip_unrequested(backend)
    sqlite_db = _sqlite_database(tmp_path)
    sqlite_day1 = window_report(sqlite_db, HERO, DAY1).as_dict()
    sqlite_comparison = compare_windows(sqlite_db, HERO, DAY1, DAY2_PLUS).as_dict()
    sqlite_counted = window_report(sqlite_db, HERO, Window(end=datetime(2026, 3, 4), hand_count=5)).as_dict()

    with _seeded_live_database(backend) as live:
        live_day1 = window_report(live, HERO, DAY1).as_dict()
        live_comparison = compare_windows(live, HERO, DAY1, DAY2_PLUS).as_dict()
        live_counted = window_report(live, HERO, Window(end=datetime(2026, 3, 4), hand_count=5)).as_dict()

    assert live_day1 == sqlite_day1
    assert live_comparison == sqlite_comparison
    assert live_counted == sqlite_counted


@pytest.mark.parametrize("backend", ["postgresql"])
def test_the_incremental_read_and_its_derivatives_mean_the_same_on_both_backends(backend: str, tmp_path: Any) -> None:
    _skip_unrequested(backend)
    mark = SeriesWatermark(last_start_time=datetime(2026, 3, 1, 11, 10), last_hand_id=8)
    sqlite_db = _sqlite_database(tmp_path)
    sqlite_rows, sqlite_mark = read_series_since(sqlite_db, HERO, mark)

    with _seeded_live_database(backend) as live:
        live_rows, live_mark = read_series_since(live, HERO, mark)

    # The rows after the watermark are the same hands on both backends, the
    # watermark they advance to is the same, and the dated derivatives of
    # those rows -- transitions and quotes -- agree field for field.
    assert [row.hand_id for row in live_rows] == [row.hand_id for row in sqlite_rows] == [9, 10, 11, 12, 13, 14, 15]
    assert live_mark.as_dict() == sqlite_mark.as_dict()
    assert [t.as_dict() for t in stake_transitions(live_rows)] == [t.as_dict() for t in stake_transitions(sqlite_rows)]
    assert [q.as_dict() for q in session_quotes(live_rows)] == [q.as_dict() for q in session_quotes(sqlite_rows)]


@pytest.mark.parametrize("backend", ["postgresql"])
def test_the_longitudinal_export_is_byte_identical_on_both_backends(backend: str, tmp_path: Any) -> None:
    _skip_unrequested(backend)
    sqlite_db = _sqlite_database(tmp_path)
    sqlite_export = export_longitudinal_study(sqlite_db, HERO, DAY1)

    with _seeded_live_database(backend) as live:
        live_export = export_longitudinal_study(live, HERO, DAY1)

    # The whole document agrees field for field, so the deterministic content
    # hash agrees too: the same study exports the same bytes on both backends.
    assert live_export.document == sqlite_export.document
    assert live_export.manifest["content_hash"] == sqlite_export.manifest["content_hash"]
    assert verify_manifest(live_export.manifest, live_export.document)


@pytest.mark.parametrize("backend", ["postgresql"])
def test_the_paired_export_is_byte_identical_on_both_backends(backend: str, tmp_path: Any) -> None:
    _skip_unrequested(backend)
    consent = PairedConsent(granted=True, statement="parity check")
    sqlite_db = _sqlite_database(tmp_path)
    sqlite_export = export_paired(sqlite_db, HERO, DAY1, DAY2_PLUS, consent=consent)

    with _seeded_live_database(backend) as live:
        live_export = export_paired(live, HERO, DAY1, DAY2_PLUS, consent=consent)

    # The paired document agrees field for field, so the deterministic content
    # hash agrees too: the same comparison exports the same bytes on both
    # backends, interval included (same seed, same sessions).
    assert live_export.document == sqlite_export.document
    assert live_export.manifest["content_hash"] == sqlite_export.manifest["content_hash"]
    assert verify_manifest(live_export.manifest, live_export.document)
