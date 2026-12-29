"""Exercise the same persisted stream checks used by the local SQL harness."""

from tools.wave9_database_parity import _server, run_workload


def test_stream_parity_on_disposable_sqlite(tmp_path):
    with _server("sqlite", tmp_path) as params:
        report = run_workload(params, tmp_path, stream_parity=True)
    assert len(report["ledger"]) == 70
    assert report["coverage"]["loaded_hands"] == 2


def test_stream_and_boundaries_share_reconnected_database(tmp_path, monkeypatch):
    from tools import wave9_database_parity as parity

    def boundaries(db, importer, _directory):
        assert importer.database is db
        cursor = importer.database.get_cursor()
        try:
            cursor.execute("SELECT 1")
            assert cursor.fetchone() == (1,)
        finally:
            cursor.close()
        return {"connected": True}

    monkeypatch.setattr(parity, "_check_boundaries", boundaries)
    with _server("sqlite", tmp_path) as params:
        report = run_workload(params, tmp_path, stream_parity=True, boundaries=True)
    assert report["boundaries"] == {"connected": True}
