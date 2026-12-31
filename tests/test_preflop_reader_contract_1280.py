"""Synthetic producer/reader contract for the three PLO4 preflop spots."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_review_filters import tag_ids_for
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.research_export_manifest import content_hash
from fpdb_3_legacy.research_preflop_opportunities import build_opportunities_export, select_opportunities
from tests.helpers.declared_history import NATIVE_POKERSTARS

ROOT = Path(__file__).resolve().parents[1]
HANDS = ROOT / "tests/fixtures/hands/pokerstars/review"
GOLDEN = ROOT / "tests/fixtures/preflop_reader_1280"
FILES = ("plo_bu_unopened_6max.txt", "plo_bu_facing_limpers_6max.txt", "plo_bb_vs_bu_open_6max.txt",
         "plo_3bet_6max.txt", "nl_3bet_6max.txt")


def _import_sample(importer, db, tmp_path):
    for name in FILES:
        path = tmp_path / name
        shutil.copyfile(HANDS / name, path)
        importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == len(FILES)
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return tuple(int(row[0]) for row in cursor.fetchall())


def _identity_rows(export):
    return [(row["hand_id"], row["action_index"], row["spot"]) for row in export.document["decisions"]]


def test_synthetic_export_and_tag_deduplication(importer, fresh_db, tmp_path):
    ids = _import_sample(importer, fresh_db, tmp_path)
    filters = {"game": ["omahahi", "holdem"]}
    export = build_opportunities_export(fresh_db, filters)
    rows = _identity_rows(export)
    assert rows == [(ids[0], 3, "bu_unopened"), (ids[1], 3, "bu_facing_limpers"),
                    (ids[2], 5, "bb_vs_bu_open")]
    assert export.document["coverage"] == {
        "candidate_hands": 5, "eligible_hands": 4, "eligible_decisions": 4,
        "exported_decisions": 3, "exclusions": {"out_of_scope_game": 1, "spot_not_matched": 1}, "unavailable": 0,
    }
    assert build_opportunities_export(fresh_db, filters).hash == export.hash
    paths = export.write(tmp_path / "export")
    # Keep the local identity map separate from the file handed to the reader.
    (tmp_path / "local-row-map.json").write_text(json.dumps({
        "manifest": export.hash, "rows": rows, "excluded_hand_ids": list(ids[3:]),
    }), encoding="utf-8")
    assert rows == [tuple(row) for row in json.loads((GOLDEN / "local-row-map.json").read_text())["rows"]]
    golden_document = json.loads((GOLDEN / "opportunities.json").read_text())
    golden_hash = json.loads((GOLDEN / "local-row-map.json").read_text())["manifest"]
    assert content_hash(golden_document) == golden_hash
    assert {k: v for k, v in export.document.items() if k != "generator"} == {
        k: v for k, v in golden_document.items() if k != "generator"
    }
    assert export.hash == content_hash(export.document)
    assert [row[2] for row in rows] == ["bu_unopened", "bu_facing_limpers", "bb_vs_bu_open"]
    assert json.loads((GOLDEN / "manifest.json").read_text())["content_hash"] == (
        json.loads((GOLDEN / "local-row-map.json").read_text())["manifest"]
    )
    repo = HandBookmarkRepository(fresh_db)
    repo.mark(ids[0])
    repo.assign_tag(ids[0], "synthetic-a")
    repo.assign_tag(ids[0], "synthetic-b")
    tags = tag_ids_for(repo, ["synthetic-a", "synthetic-b"])
    selected = select_opportunities(fresh_db, {**filters, "hand_tag_any": tags})
    assert [(row.hand_id, row.action_index, row.spot) for row in selected.decisions] == rows[:1]
    empty = build_opportunities_export(fresh_db, {**filters, "favorite": False, "hand_tag_all": tags})
    assert empty.document["coverage"]["exported_decisions"] == 0
    # Preview alone creates no export files.
    assert export.preview()["decisions"] == 3
    assert set(paths) == {"document", "manifest"}


def test_repeated_hero_turn_keeps_its_own_index():
    from tests.test_research_preflop_opportunities import FakeDb, bb_vs_bu_hand, loader_for

    hand = bb_vs_bu_hand()
    actions = hand.actions["PREFLOP"]
    actions[-1] = ("P3", "raises", 4, 5.75, None, False)
    actions.extend([("P1", "raises", 12, 17.75, None, False), ("P3", "calls", 12)])
    export = build_opportunities_export(FakeDb([1]), {}, load_hand=loader_for({1: hand}))
    assert _identity_rows(export) == [(1, 5, "bb_vs_bu_open")]
    assert export.document["coverage"]["eligible_decisions"] == 2
    assert export.document["coverage"]["exclusions"] == {"spot_not_matched": 1}


@pytest.mark.skipif(not os.environ.get("FPDB_PREFLOP_READER_ROOT"), reason="local reader checkout not supplied")
def test_actual_reader_accepts_generated_export_and_rejects_tampering(importer, fresh_db, tmp_path):
    _import_sample(importer, fresh_db, tmp_path)
    export = build_opportunities_export(fresh_db, {"game": ["omahahi", "holdem"]})
    paths = export.write(tmp_path / "export")
    command = [sys.executable, str(ROOT / "tools/check_preflop_reader_contract.py"), "--reader-root",
               os.environ["FPDB_PREFLOP_READER_ROOT"], "--export", str(paths["document"])]
    report = json.loads(subprocess.check_output(command, text=True))  # nosec B603  # nosemgrep - local integration reader
    assert report == {"candidate_hands": 5, "eligible_hands": 4, "eligible_decisions": 4,
                      "exported_decisions": 3, "unavailable": 0,
                      "exclusions": {"out_of_scope_game": 1, "spot_not_matched": 1},
                      "matched": 0, "priced": 0,
                      "spots": {"bu_unopened": 1, "bu_facing_limpers": 1, "bb_vs_bu_open": 1}}
    document = json.loads(paths["document"].read_text())
    document["decisions"][0]["action_index"] += 1
    paths["document"].write_text(json.dumps(document), encoding="utf-8")
    rejected = subprocess.run(command, capture_output=True, text=True, check=False)  # nosec B603  # nosemgrep - local reader
    assert rejected.returncode and "content_hash" in rejected.stderr

    empty = build_opportunities_export(fresh_db, {"player": ["absent-synthetic-player"]})
    empty_paths = empty.write(tmp_path / "empty")
    command[-1] = str(empty_paths["document"])
    empty_report = json.loads(subprocess.check_output(command, text=True))  # nosec B603  # nosemgrep - local reader
    assert empty_report["exported_decisions"] == 0 and not any(empty_report["spots"].values())


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_native_export_matches_synthetic_map(backend, tmp_path, monkeypatch):
    if backend not in os.environ.get("FPDB_PREFLOP_TEST_DATABASES", "").split(","):
        pytest.skip(f"dedicated {backend} scratch database not requested")
    prefix = "POSTGRES" if backend == "postgresql" else "MYSQL"
    name = os.environ.get(f"FPDB_PREFLOP_{prefix}_DB", "")
    if not name.startswith("fpdb_wave10_1280_"):
        pytest.fail("a dedicated fpdb_wave10_1280_ database is required")
    for field in ("DB", "PORT", "USER", "PASSWORD"):
        value = os.environ.get(f"FPDB_PREFLOP_{prefix}_{field}")
        if value is None:
            pytest.fail(f"missing FPDB_PREFLOP_{prefix}_{field}")
        monkeypatch.setenv(f"FPDB_{prefix}_{field}", value)
    monkeypatch.setenv("FPDB_TEST_DATABASES", backend)
    monkeypatch.setenv(f"FPDB_{prefix}_HOST", "127.0.0.1")
    from fpdb_3_legacy.Importer import Importer
    from tests.test_wave10_backend_parity import _config, _open_scratch_database

    config = _config(tmp_path, backend)
    db = _open_scratch_database(config)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = db
    try:
        _import_sample(importer, db, tmp_path)
        export = build_opportunities_export(db, {"game": ["omahahi", "holdem"]})
        golden = json.loads((GOLDEN / "local-row-map.json").read_text())
        assert _identity_rows(export) == [tuple(row) for row in golden["rows"]]
        assert export.document["coverage"] == json.loads((GOLDEN / "manifest.json").read_text())["coverage"]
    finally:
        importer.close()
        db.disconnect()
