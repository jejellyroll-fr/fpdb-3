"""Versioned, private-data-free source decision summaries."""

import json

import pytest

from fpdb_3_legacy import GuiBulkImport
from fpdb_3_legacy.hand_provenance import summarize_provenance_counts
from tests import test_bulk_cli_lock_1620
from tests.test_stars_room_boundaries_2163 import history

cli = test_bulk_cli_lock_1620.cli


def test_summary_only_contains_known_positive_integer_counts():
    report = summarize_provenance_counts({
        "declared": 2, "format_compatibility": 3, "conflicting_evidence": 1,
        "private/path/player": 500, "missing_evidence": -1, "unsupported_room": True,
    })
    assert report == {
        "version": 1,
        "by_reason": {"declared": 2, "format_compatibility": 3, "conflicting_evidence": 1},
        "decisions": 6,
        "unresolved": 4,
    }


def test_import_reports_each_run_separately(importer, tmp_path):
    for index in range(2):
        path = tmp_path / f"private-{index}.txt"
        path.write_text("\n".join([history("PokerStars", 1001 + index), history("MPLPoker", 2001 + index)]))
        assert importer.addImportFile(str(path))
        assert importer.runImport()[0] == 1
        assert importer.provenance_report() == {
            "version": 1, "by_reason": {"format_compatibility": 1, "unsupported_room": 1},
            "decisions": 2, "unresolved": 2,
        }


def test_cli_opt_in_json(cli, capsys):
    args, _, _, importer, _, _ = cli
    importer.provenance_report.return_value = summarize_provenance_counts({"format_compatibility": 1})
    assert GuiBulkImport.main([*args, "--provenance-json"]) == 0
    line = next(line for line in capsys.readouterr().out.splitlines() if line.startswith("{"))
    assert json.loads(line)["hand_provenance"]["unresolved"] == 1


@pytest.mark.parametrize("rooms", [("PokerStars", "PokerBros"), ("PokerBros", "PokerStars")])
def test_equal_ids_keep_room_identity_after_rename_and_restart(importer, fresh_db, legacy_config, tmp_path, rooms):
    from fpdb_3_legacy.Importer import Importer

    source = "\n".join(history(room, 3001) for room in rooms)
    path = tmp_path / "first.txt"
    path.write_text(source)
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    expected = importer.provenance_report()
    renamed = tmp_path / "renamed.txt"
    renamed.write_text(source)
    restarted = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    try:
        assert restarted.addImportFile(str(renamed))
        assert restarted.runImport()[:2] == (0, 2)
        assert restarted.provenance_report() == expected
    finally:
        restarted.close()
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT s.name FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId "
        "JOIN Sites s ON s.id = g.siteId WHERE h.siteHandNo = 3001 ORDER BY s.name"
    )
    assert cursor.fetchall() == [("PokerBros",), ("PokerStars.COM",)]


def test_direct_import_and_empty_auto_cycle_clear_previous_report(importer, tmp_path):
    path = tmp_path / "direct.txt"
    path.write_text(history("PokerStars", 4001))
    assert importer.addImportFile(str(path))
    assert importer.importFiles(None)[0] == 1
    assert importer.provenance_report()["decisions"] == 1
    importer.filelist.clear()
    importer.dirlist.clear()
    importer._run_updated_cycle()
    assert importer.provenance_report()["decisions"] == 0
    assert sum(importer.provenance_counts.values()) == 1
