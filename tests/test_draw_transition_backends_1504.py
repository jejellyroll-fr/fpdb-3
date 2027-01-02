"""Verify Draw transition identities and invalidation on disposable SQL engines."""

import os
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.test_closure_wave1_1565_reconciliation import _triple_with_raise
from tests.test_draw_transition_dependencies import _assert_projections, _assert_transition_groups, _report, _targets

ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_DRAW_TRANSITION_ENGINES", "").split(","))]
if any(engine not in {"sqlite", "postgresql", "mariadb", "mysql"} for engine in ENGINES):
    raise pytest.UsageError("Unsupported FPDB_DRAW_TRANSITION_ENGINES value")


@pytest.mark.parametrize("backend", ENGINES)
def test_transition_reload_rebuild_and_pressure_mutation(legacy_config, backend):  # noqa: PLR0915 - existing cohesive routine
    from tools.wave9_database_parity import _server

    with tempfile.TemporaryDirectory(prefix="fpdb-draw-tr-", dir="/tmp" if os.name == "posix" else None) as temporary:
        root = Path(temporary)
        with _server(backend, root, os.environ.get("FPDB_DRAW_TRANSITION_MYSQL_BINARY")) as params:
            legacy_config.get_db_parameters().update(params)
            db = Database(legacy_config)
            importer = None
            try:
                db.recreate_tables()
                source = root / "synthetic.txt"
                source.write_text("\n\n".join(_triple_with_raise(991000000002 + i) for i in range(2)), encoding="utf-8")
                importer = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
                importer.database.disconnect()
                importer.database = db
                importer.setCallHud(False)
                importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
                assert importer.runImport()[0] == 2
                db.commit()
                before = _report(db)
                assert before.transition_ledger
                _assert_transition_groups(before)
                db.rebuild_cache(None, None, "HudCache")
                db.disconnect()
                db = Database(legacy_config)
                assert _report(db).as_dict() == before.as_dict()

                action, removed = _targets(before)["pressure"]
                cursor = db.get_cursor()
                if backend == "sqlite":
                    select = "SELECT id, streetActionNo FROM HandsActions WHERE handId=? AND actionNo=?"
                    update = "UPDATE HandsActions SET streetActionNo=? WHERE id=?"
                else:
                    select = "SELECT id, streetActionNo FROM HandsActions WHERE handId=%s AND actionNo=%s"
                    update = "UPDATE HandsActions SET streetActionNo=%s WHERE id=%s"
                cursor.execute(select, (1, action))
                row_id, street_no = cursor.fetchone()
                cursor.execute(update, (street_no + 1000, row_id))
                cursor.close()
                db.commit()
                db.disconnect()
                db = Database(legacy_config)
                changed = _report(db)
                assert [
                    (r["database_hand_id"], r["action_no"]) for r in changed.coverage["unreconciled_decisions"]
                ] == [(1, action)]
                _assert_projections(before, changed, removed)
                _assert_transition_groups(changed)
                cursor = db.get_cursor()
                cursor.execute(update, (street_no, row_id))
                cursor.close()
                db.commit()
                assert _report(db).as_dict() == before.as_dict()
            finally:
                if importer is not None:
                    importer.database = None
                    importer.close()
                db.disconnect()
