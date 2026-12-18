"""SQLite/PostgreSQL parity of the research export, on a live server (#1061).

The export compiles the engine's own queries, and the engine's PostgreSQL
portability is covered without a server in
``tests/test_analytics_postgres_portability.py``. What compiling cannot show
is whether the same export still *means* the same thing once a server plans
it: a NUMERIC column that psycopg hands back as ``Decimal`` where SQLite
hands back a float, a timestamp that renders differently, a boolean that
comes back as an int -- each of those compiles identically on both backends
and would silently change the exported bytes on one of them.

So this module seeds the *same* synthetic corpus (shared with
``tests/test_research_export.py``) on a live PostgreSQL and on a throwaway
SQLite, builds the same export on both, and compares the documents byte for
byte. It is marked ``integration`` and skips unless ``FPDB_TEST_DATABASES``
names ``postgresql``, exactly like the other live tests: the skip is on the
*request*, never on the connection -- a backend that was asked for and cannot
be reached fails here rather than quietly passing.

Verified locally against a throwaway database on a local PostgreSQL (the
``FPDB_POSTGRES_*`` environment variables point the harness at it); the
default run skips, as the other live tests do.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from fpdb_3_legacy.analytics_query import Query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_export import ExportConfig, build_export, canonical_json
from fpdb_3_legacy.SQL import Sql
from tests.helpers import analytics_golden as golden
from tests.test_database_backend_integration import (
    _connection,
    _create_schema,
    _enabled_backends,
    _LiveDatabase,
)
from tests.test_research_export import seed_corpus

pytestmark = pytest.mark.integration

#: The analytics tables the export's queries join that the generic live-schema
#: list does not create.
EXTRA_SCHEMA_KEYS = (
    "createHandsSituationsTable",
    "createHandStatesTable",
    "createBoardFeaturesTable",
    "createActionBubbleFactorsTable",
)


class _LiveExportDatabase(_LiveDatabase):
    """A live connection as the engine's ``db``: a cursor, a backend, its catalogue."""

    def __init__(self, connection: Any, backend: str) -> None:
        super().__init__(connection, backend)
        self.sql = Sql(db_server=backend)


def _skip_unrequested(backend: str) -> None:
    """Skip only when the run did not ask for this backend."""
    if backend not in _enabled_backends():
        pytest.skip(f"live {backend} service not requested (FPDB_TEST_DATABASES)")


@contextmanager
def _seeded_live_database(backend: str) -> Iterator[_LiveExportDatabase]:
    """An empty schema on the live server, holding the shared synthetic corpus."""
    with _connection(backend) as connection:
        _create_schema(connection, backend)
        sql = Sql(db_server=backend)
        with connection.cursor() as cursor:
            for key in EXTRA_SCHEMA_KEYS:
                cursor.execute(sql.query[key])
        connection.commit()
        with connection.cursor() as cursor:
            seed_corpus(cursor, "%s")
        connection.commit()
        yield _LiveExportDatabase(connection, backend)
        connection.rollback()


def _sqlite_export(tmp_path: Any) -> Any:
    """The same export built on a throwaway SQLite holding the same corpus."""
    config = golden.build_config(tmp_path)
    database = Database(config)
    database.recreate_tables()
    seed_corpus(database.get_cursor(), "?")
    database.commit()
    return database


@pytest.mark.parametrize("backend", ["postgresql"])
def test_the_export_means_the_same_thing_on_both_backends(backend: str, tmp_path: Any) -> None:
    _skip_unrequested(backend)
    query = Query(metric="fold_frequency", filters={}, group_by=("game", "big_blind"))

    sqlite_db = _sqlite_export(tmp_path)
    config = ExportConfig(include_rake=True)
    sqlite_export = build_export(sqlite_db, query, config=config)

    with _seeded_live_database(backend) as live:
        live_export = build_export(live, query, config=config)

    # The window is the one field whose rendering is the server's own (a
    # timestamp type against a stored string); every other byte must match.
    sqlite_document = {**sqlite_export.document, "population": {**sqlite_export.document["population"], "window": None}}
    live_document = {**live_export.document, "population": {**live_export.document["population"], "window": None}}
    assert canonical_json(live_document) == canonical_json(sqlite_document)
    assert live_export.csv_text == sqlite_export.csv_text
    assert live_export.hash == sqlite_export.hash
