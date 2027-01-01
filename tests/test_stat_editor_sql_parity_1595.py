"""Compare stat editor decision previews on isolated SQL backends (#1595)."""

from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy import analytics_definitions as definitions
from fpdb_3_legacy import stat_editor as editor
from fpdb_3_legacy import stat_packs
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.raise_eligibility import HandDecisionTimeline
from fpdb_3_legacy.research_decision_explanations import OPENER_FOUR_BET
from tests.helpers.analytics_golden import build_config
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_wave3_preflop_decisions import FIXTURES

ROOT = Path(__file__).resolve().parents[1]


def _snapshot(config, db, folder, monkeypatch):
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
        for filters in ({"game": "plo4"}, {"street": "flop"}):
            unavailable = editor.draft_definition({**data, "filters": filters})
            with pytest.raises(ValueError, match="NLHE preflop"):
                editor.legal_preview(db, unavailable, OPENER_FOUR_BET)
        from fpdb_3_legacy import research_decision_explanations as explanations

        partitions = []
        timeline = explanations.hand_decision_timeline
        for state in ("unknown", "unsupported"):
            def incomplete(hand, state=state):
                result = timeline(hand)
                if state == "unsupported":
                    return HandDecisionTimeline(None, "unsupported_betting_structure")
                return replace(result, decisions={
                    key: replace(decision, actions=replace(decision.actions, can_raise=None))
                    for key, decision in result.decisions.items()
                })

            with monkeypatch.context() as patch:
                patch.setattr(explanations, "hand_decision_timeline", incomplete)
                results = [editor.legal_preview(db, definition, OPENER_FOUR_BET)
                           for definition in (original, clone, restored)]
                assert results[0] == results[1] == results[2]
                assert results[0][state] == results[0]["candidates"] == 1
                assert results[0]["eligible"] == results[0]["numerator"] == 0
                assert results[0]["rate"] is None
                partitions.append(results[0])
        return [(p["candidates"], p["eligible"], p["numerator"], p["excluded"], p["decisions"])
                for p in previews], legal[0]["decisions"], partitions
    finally:
        # The caller owns the database connection used for subsequent previews.
        importer.database = None
        importer.close()


def test_editor_sqlite_reference(tmp_path, monkeypatch):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    try:
        db.recreate_tables()
        previews, legal, partitions = _snapshot(config, db, tmp_path, monkeypatch)
        assert all(p == previews[0] for p in previews)
        assert legal and all(state != "numerator" for _, state, _ in legal)
        assert [p["decisions"][0][1] for p in partitions] == ["unknown", "unsupported"]
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_editor_preview_matches_sqlite_on_disposable_server(tmp_path, backend, monkeypatch):
    config, db = open_disposable_server(tmp_path / "server", backend, ROOT)
    (tmp_path / "sqlite").mkdir()
    local_config = build_config(tmp_path / "sqlite", config_file=ROOT / "HUD_config.xml.example")
    local = Database(local_config)
    try:
        db.recreate_tables()
        local.recreate_tables()
        expected = _snapshot(local_config, local, tmp_path / "sqlite", monkeypatch)
        actual = _snapshot(config, db, tmp_path / "server", monkeypatch)
        assert actual == expected
    finally:
        try:
            db.rollback()
            db.drop_tables()
            db.commit()
        finally:
            db.disconnect()
            local.disconnect()
