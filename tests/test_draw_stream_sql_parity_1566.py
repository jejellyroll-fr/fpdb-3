"""Exercise the same persisted stream checks used by the local SQL harness."""

from tools.wave9_database_parity import _server, run_workload


def test_stream_parity_on_disposable_sqlite(tmp_path):
    with _server("sqlite", tmp_path) as params:
        report = run_workload(params, tmp_path, stream_parity=True)
    assert len(report["ledger"]) == 70
    assert report["coverage"]["loaded_hands"] == 2
