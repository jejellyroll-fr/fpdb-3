"""Compare PLO4 check-through evidence on disposable SQL engines (#1694)."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.plo_checkthrough_research import grouped_summary
from fpdb_3_legacy.research_export import build_checkthrough_export
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.helpers.plo_river_golden import build_config
from tests.test_wave2_plo_semantics import _history
from tools.wave9_database_parity import _server


def _snapshot(db):
    summary = grouped_summary(db)
    for line in ("R1", "R2"):
        counts = summary["line_totals"][line]
        assert tuple(counts[key] for key in ("decisions", "hands", "folds", "calls", "raises", "censored")) == (
            3, 3, 1, 1, 1, 0,
        )
    export = build_checkthrough_export(summary)
    assert export["suppression"]["withheld"] is True
    assert export["groups"] == [] and export["line_totals"] is None
    return summary, export


def _exercise(directory, backend):
    with _server(backend, directory, os.environ.get("FPDB_PLO_MYSQL_BINARY")) as params:
        config = build_config(directory)
        config.get_db_parameters = lambda: params
        db = Database(config)
        importer = None
        try:
            db.recreate_tables()
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.database.disconnect()
            importer.database = db
            files = []
            for number, (line, response) in enumerate(
                [(line, response) for line in ("R1", "R2") for response in ("folds", "calls $7.50", "raises $7.50 to $15.00")],
                1,
            ):
                path = directory / f"synthetic-{number}.txt"
                path.write_text(_history(number, line, response), encoding="utf-8")
                files.append(path)
                importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
            assert importer.runImport()[0] == 6
            initial = _snapshot(db)
            for path in files:
                duplicate = directory / ("duplicate-" + path.name)
                shutil.copyfile(path, duplicate)
                importer.addImportFile(str(duplicate), "PokerStars", source_declaration=NATIVE_POKERSTARS)
                assert importer.runImport()[:5] == (0, 1, 0, 0, 0)
            assert _snapshot(db) == initial
            db.rebuild_cache(None, None, "HudCache")
            db.commit()
            db.disconnect()
            db = Database(config)
            assert _snapshot(db) == initial
            return initial
        finally:
            if importer is not None:
                importer.database = None
                importer.close()
            db.disconnect()


@pytest.mark.parametrize("backend", ["sqlite", "postgresql", "mariadb", "mysql"])
def test_checkthrough_sql_parity(backend):
    requested = set(filter(None, os.environ.get("FPDB_PLO_ENGINES", "").split(",")))
    if backend != "sqlite" and (os.name != "posix" or backend not in requested):
        pytest.skip("Disposable server not requested or POSIX unavailable")
    with tempfile.TemporaryDirectory(prefix="fpdb-plo-", dir="/tmp" if os.name == "posix" else None) as temporary:
        root = Path(temporary)
        reference = root / "reference"
        reference.mkdir()
        expected = _exercise(reference, "sqlite")
        if backend != "sqlite":
            target = root / "target"
            target.mkdir()
            assert _exercise(target, backend) == expected
