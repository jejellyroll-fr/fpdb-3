"""Captured native hands and their local-first outbox entries commit together."""

from pathlib import Path
from threading import Event

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.http_capture_db_import import import_http_capture_hand
from fpdb_3_legacy.local_first_sync import LocalFirstSync, close_capture_sync
from tests.helpers import analytics_golden as golden
from tests.test_swc_native_stud_import import _hand

_REAL_START = LocalFirstSync.start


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
    close_capture_sync(db.db_path)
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


def test_failed_mark_rolls_back_the_capture(local, monkeypatch):
    def fail_mark(_self, db, ids):
        db.connection.cursor().execute("INSERT INTO fpdb_sync_outbox (local_hand_id) VALUES (?)", (ids[0],))
        raise OSError("outbox unavailable")

    monkeypatch.setattr(LocalFirstSync, "mark_in_transaction", fail_mark)
    with pytest.raises(OSError, match="outbox unavailable"):
        import_http_capture_hand(local, _hand())
    assert queued(local) == []
    cursor = local.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone()[0] == 0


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
        assert sync._users == 2  # The capture session also owns the worker.
        assert queued(local) == [result.row_id]
    finally:
        sync.release()


def test_standalone_capture_keeps_polling_after_the_hand(local, monkeypatch):
    from fpdb_3_legacy import http_capture_db_import

    empty_poll = Event()
    pushed = Event()
    import_hand = http_capture_db_import.import_fpdb_hand

    def wait_for_initial_poll(*args, **kwargs):
        assert empty_poll.wait(5)
        return import_hand(*args, **kwargs)

    def push_pending(sync):
        with sync._outbox_transaction() as cursor:
            cursor.execute("SELECT COUNT(*) FROM fpdb_sync_outbox")
            if cursor.fetchone()[0]:
                pushed.set()
            else:
                empty_poll.set()

    monkeypatch.setattr(LocalFirstSync, "start", _REAL_START)
    monkeypatch.setattr(LocalFirstSync, "push_once", push_pending)
    monkeypatch.setattr(http_capture_db_import, "import_fpdb_hand", wait_for_initial_poll)
    result = import_http_capture_hand(local, _hand())
    assert result.status == "imported"
    sync = LocalFirstSync.shared(local, lambda: None, local.db_path)
    try:
        sync.poll_s = 0.01
        assert pushed.wait(5), "the capture worker must poll again after the mark"
    finally:
        sync.release()


def test_local_only_capture_does_not_create_an_outbox(local):
    local.config.get_db_parameters()["db-local-first"] = "0"
    result = import_http_capture_hand(local, _hand())
    assert result.status == "imported"
    cursor = local.get_cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE name = ?", ("fpdb_sync_outbox",))
    assert cursor.fetchone() is None


def test_outer_transaction_commits_the_hand_and_mark_together(local):
    sync = LocalFirstSync.shared(local, lambda: None, local.db_path)
    try:
        with local.transaction():
            result = import_http_capture_hand(local, _hand())
            assert result.status == "imported"
        assert queued(local) == [result.row_id]
        assert sync.reconcile() == 0
    finally:
        sync.release()


def test_outer_rollback_removes_the_capture_and_mark(local):
    with pytest.raises(RuntimeError, match="cancel"):
        with local.transaction():
            assert import_http_capture_hand(local, _hand()).status == "imported"
            raise RuntimeError("cancel")
    assert queued(local) == []
    cursor = local.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone()[0] == 0
