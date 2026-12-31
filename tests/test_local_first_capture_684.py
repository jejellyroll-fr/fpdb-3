"""Captured native hands enter the local-first outbox after commit."""

from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.http_capture_db_import import import_http_capture_hand
from fpdb_3_legacy.local_first_sync import LocalFirstSync
from tests.helpers import analytics_golden as golden
from tests.test_swc_native_stud_import import _hand


@pytest.fixture
def local(tmp_path, monkeypatch):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    params = config.get_db_parameters()
    params["db-local-first"] = "1"
    config.get_db_parameters = lambda: params
    # Keep the real outbox and floor, with no network worker in the test.
    monkeypatch.setattr(LocalFirstSync, "start", lambda self: None)
    yield db
    db.disconnect()


def queued(db):
    cursor = db.get_cursor()
    cursor.execute("SELECT local_hand_id FROM fpdb_sync_outbox ORDER BY local_hand_id")
    return [row[0] for row in cursor.fetchall()]


def test_capture_is_queued_before_reconciliation(local):
    result = import_http_capture_hand(local, _hand())
    assert result.status == "imported"
    assert queued(local) == [result.row_id]
    duplicate = import_http_capture_hand(local, _hand())
    assert duplicate.status == "duplicate"
    assert queued(local) == [result.row_id]


def test_failed_mark_is_recovered_by_the_next_worker(local, monkeypatch):
    def fail_mark(self, ids):
        raise OSError("outbox unavailable")

    monkeypatch.setattr(LocalFirstSync, "mark", fail_mark)
    result = import_http_capture_hand(local, _hand())
    assert result.status == "imported"
    assert queued(local) == []
    sync = LocalFirstSync(local, lambda: None, local_db_path=local.db_path)
    try:
        assert sync.reconcile() == 1
        assert queued(local) == [result.row_id]
    finally:
        sync.stop()


def test_preview_never_initializes_the_outbox(local):
    result = import_http_capture_hand(local, _hand(), doinsert=False)
    assert result.status == "planned"
    cursor = local.get_cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE name = ?", ("fpdb_sync_outbox",))
    assert cursor.fetchone() is None


def test_capture_reuses_the_running_importer_worker(local):
    sync = LocalFirstSync.shared(local, lambda: None, local.db_path)
    try:
        result = import_http_capture_hand(local, _hand())
        assert result.status == "imported"
        assert sync._users == 1
        assert queued(local) == [result.row_id]
    finally:
        sync.release()


def test_local_only_capture_does_not_create_an_outbox(local):
    local.config.get_db_parameters()["db-local-first"] = "0"
    result = import_http_capture_hand(local, _hand())
    assert result.status == "imported"
    cursor = local.get_cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE name = ?", ("fpdb_sync_outbox",))
    assert cursor.fetchone() is None


def test_outer_transaction_defers_the_mark_until_reconciliation(local):
    sync = LocalFirstSync.shared(local, lambda: None, local.db_path)
    try:
        with local.transaction():
            result = import_http_capture_hand(local, _hand())
            assert result.status == "imported"
        assert queued(local) == []
        assert sync.reconcile() == 1
        assert queued(local) == [result.row_id]
    finally:
        sync.release()
