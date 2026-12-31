"""Independent paid-entry ledger across disposable SQL engines (#2053)."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.test_gg_reentries_2053 import detailed, graph, reimport_summary, results, summary_text
from tools.wave9_database_parity import _server

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_GG_LEDGER_ENGINES", "").split(","))])
def test_paid_entry_ledger_after_restart_and_conflicting_reimport(tmp_path, backend):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    with ExitStack() as stack:
        if backend != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(
                prefix="fpdb-gg-ledger-", dir="/tmp" if os.name == "posix" else None,
            ))
            params = stack.enter_context(_server(backend, Path(directory), os.environ.get("FPDB_GG_LEDGER_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        path = tmp_path / "gg-summary.txt"
        path.write_text(summary_text(2, ranked=False), encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        try:
            assert importer.addImportFile(str(path), "auto")
            assert importer.runImport()[4] == 0
        finally:
            importer.close()

        def ledger():
            reopened = Database(config)
            try:
                cursor = reopened.get_cursor()
                cursor.execute("SELECT entryId, rank, winnings FROM TourneysPlayers ORDER BY entryId")
                return [tuple(row) for row in cursor.fetchall()]
            finally:
                reopened.disconnect()

        # The source states two paid re-entries and one aggregate $30 prize.
        expected = [(1, 2, 3000), (2, None, 0), (3, None, 0)]
        assert ledger() == expected
        assert reimport_summary(config, path, summary_text(2, ranked=False)) == 0
        assert ledger() == expected
        assert reimport_summary(config, path, summary_text(1, ranked=False)) == 1
        assert ledger() == expected
        (row,) = results(config)
        assert (row.paid_entries, row.cost, row.won, row.net) == (3, 33, 30, -3)
        assert [point[1] for point in graph(config)] == [-300]
        (stats,) = detailed(config)
        assert (stats["spent"], stats["won"], stats["net"]) == (33, 30, -3)
        assert float(stats["roi"]) == pytest.approx(-300 / 33)
