"""Compare stat editor decision previews on isolated SQL backends (#1595)."""

from pathlib import Path

import pytest

from fpdb_3_legacy import analytics_definitions as definitions
from fpdb_3_legacy import stat_editor as editor
from fpdb_3_legacy import stat_packs
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_decision_explanations import OPENER_FOUR_BET
from tests.helpers.analytics_golden import build_config
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_wave3_preflop_decisions import FIXTURES

ROOT = Path(__file__).resolve().parents[1]


def _snapshot(config, db, folder):
    folder.mkdir(parents=True, exist_ok=True)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    try:
        importer.addImportFile(str(FIXTURES / "99000000005.txt"), "PokerStars",
                               source_declaration=NATIVE_POKERSTARS)
        assert importer.runImport()[0] == 1
        db.commit()
        registry = definitions.load_default_registry(include_packs=False)
        original = next(d for d in registry.all() if d.name == "fold_to_3bet_preflop")
        data = editor.editable_data(original, registry.fragments)
        data["display"]["label"] = {"en": "SQL control", "fr": "Contrôle SQL"}
        data["display"]["min_sample"] = 1
        clone = editor.draft_definition(data)
        pack = editor.save_draft(data, "sqlcontrol", folder / "local")
        archive = folder / "control.fpdbstats"
        stat_packs.export_pack(pack.id, archive, folder / "local")
        restored = stat_packs.install_pack(archive, folder / "other").definitions[0]
        previews = [editor.preview(db, definition, {}) for definition in (original, clone, restored)]
        assert previews[0]["decisions"] and all(p["decisions"] == previews[0]["decisions"] for p in previews)
        legal = [editor.legal_preview(db, definition, OPENER_FOUR_BET) for definition in (original, restored)]
        assert legal[0]["decisions"] and legal[0]["decisions"] == legal[1]["decisions"]
        assert legal[0]["excluded"] == 1 and legal[0]["rate"] is None
        return [(p["candidates"], p["eligible"], p["numerator"], p["excluded"], p["decisions"])
                for p in previews], legal[0]["decisions"]
    finally:
        # The caller owns the database connection used for subsequent previews.
        importer.database = None
        importer.close()


def test_editor_sqlite_reference(tmp_path):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    try:
        db.recreate_tables()
        previews, legal = _snapshot(config, db, tmp_path)
        assert all(p == previews[0] for p in previews)
        assert legal and all(state != "numerator" for _, state, _ in legal)
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_editor_preview_matches_sqlite_on_disposable_server(tmp_path, backend):
    config, db = open_disposable_server(tmp_path / "server", backend, ROOT)
    (tmp_path / "sqlite").mkdir()
    local_config = build_config(tmp_path / "sqlite", config_file=ROOT / "HUD_config.xml.example")
    local = Database(local_config)
    try:
        db.recreate_tables()
        local.recreate_tables()
        expected = _snapshot(local_config, local, tmp_path / "sqlite")
        actual = _snapshot(config, db, tmp_path / "server")
        assert actual == expected
    finally:
        try:
            db.rollback()
            db.drop_tables()
            db.commit()
        finally:
            db.disconnect()
            local.disconnect()
