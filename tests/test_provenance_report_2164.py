"""Versioned, private-data-free source decision summaries."""

import json

from fpdb_3_legacy import GuiBulkImport
from fpdb_3_legacy.hand_provenance import summarize_provenance_counts
from tests.test_bulk_cli_lock_1620 import cli as cli
from tests.test_stars_room_boundaries_2163 import history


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
