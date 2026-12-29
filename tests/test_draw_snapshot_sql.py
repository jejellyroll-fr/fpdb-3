"""Opt-in repeatable-read checks on guarded disposable SQL databases."""

from contextlib import closing
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.research_draw_stream import _consistent_draw_read
from fpdb_3_legacy.research_worker_db import WorkerDatabase
from tests.helpers.hh1619_disposable_db import require_hh1619_disposable_backend
from tests.test_database_backend_integration import _connection


@pytest.mark.integration
@pytest.mark.parametrize(("backend", "backend_id"), [("postgresql", 3), ("mysql", 2)])
def test_draw_snapshot_is_repeatable_and_released(backend, backend_id):
    require_hh1619_disposable_backend(backend)
    with _connection(backend) as writer, _connection(backend) as reader:
        created = False
        try:
            with closing(writer.cursor()) as cursor:
                cursor.execute("CREATE TABLE draw_snapshot_1607 (id INTEGER PRIMARY KEY, value INTEGER)")
                created = True
                cursor.execute("INSERT INTO draw_snapshot_1607 VALUES (1, 10)")
            writer.commit()
            db = WorkerDatabase(SimpleNamespace(backend=backend_id, sql=None), reader)
            with _consistent_draw_read(db, custom_loader=False), closing(reader.cursor()) as cursor:
                cursor.execute("SELECT value FROM draw_snapshot_1607 WHERE id=1")
                assert cursor.fetchone()[0] == 10
                with closing(writer.cursor()) as update:
                    update.execute("UPDATE draw_snapshot_1607 SET value=20 WHERE id=1")
                writer.commit()
                cursor.execute("SELECT value FROM draw_snapshot_1607 WHERE id=1")
                assert cursor.fetchone()[0] == 10
            with closing(reader.cursor()) as cursor:
                cursor.execute("SELECT value FROM draw_snapshot_1607 WHERE id=1")
                assert cursor.fetchone()[0] == 20
            reader.rollback()
        finally:
            reader.rollback()
            if created:
                with closing(writer.cursor()) as cursor:
                    cursor.execute("DROP TABLE IF EXISTS draw_snapshot_1607")
                writer.commit()
