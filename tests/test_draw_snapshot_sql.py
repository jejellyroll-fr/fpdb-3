"""Opt-in repeatable-read checks on guarded disposable SQL databases."""

from contextlib import closing
from types import SimpleNamespace
from uuid import uuid4

import pytest

from fpdb_3_legacy.research_draw_stream import _consistent_draw_read
from fpdb_3_legacy.research_worker_db import WorkerDatabase
from tests.helpers.hh1619_disposable_db import require_hh1619_disposable_backend
from tests.test_database_backend_integration import _connection


@pytest.mark.integration
@pytest.mark.parametrize(("backend", "backend_id"), [("postgresql", 3), ("mysql", 2)])
def test_draw_snapshot_is_repeatable_and_released(backend, backend_id):
    require_hh1619_disposable_backend(backend)
    table = "draw_snapshot_" + uuid4().hex
    with _connection(backend) as writer, _connection(backend) as reader:
        try:
            with closing(writer.cursor()) as cursor:
                cursor.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, value INTEGER)")  # nosec B608
                cursor.execute(f"INSERT INTO {table} VALUES (1, 10)")  # nosec B608
            writer.commit()
            db = WorkerDatabase(SimpleNamespace(backend=backend_id, sql=None), reader)
            with _consistent_draw_read(db, custom_loader=False), closing(reader.cursor()) as cursor:
                cursor.execute(f"SELECT value FROM {table} WHERE id=1")  # nosec B608
                assert cursor.fetchone()[0] == 10
                with closing(writer.cursor()) as update:
                    update.execute(f"UPDATE {table} SET value=20 WHERE id=1")  # nosec B608
                writer.commit()
                cursor.execute(f"SELECT value FROM {table} WHERE id=1")  # nosec B608
                assert cursor.fetchone()[0] == 10
            with closing(reader.cursor()) as cursor:
                cursor.execute(f"SELECT value FROM {table} WHERE id=1")  # nosec B608
                assert cursor.fetchone()[0] == 20
            reader.rollback()
        finally:
            reader.rollback()
            with closing(writer.cursor()) as cursor:
                cursor.execute(f"DROP TABLE IF EXISTS {table}")  # nosec B608
            writer.commit()
