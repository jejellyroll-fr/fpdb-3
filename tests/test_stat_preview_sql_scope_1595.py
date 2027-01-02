"""Verify reference-population checks against imported synthetic decisions."""

import os
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from fpdb_3_legacy import stat_editor as editor
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]

HAND = """PokerStars Hand #1001: Hold'em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster: calls $0.05
Beryl: checks
*** FLOP *** [2h 3d 4c]
Beryl: checks
Aster: bets $0.10
Beryl: folds
Uncalled bet ($0.10) returned to Aster
Aster collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0.00
Board [2h 3d 4c]
Seat 1: Aster collected ($0.20)
Seat 2: Beryl folded on the Flop
"""


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))])
def test_preview_reference_and_aggregate_use_same_population(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(TemporaryDirectory(prefix="fpdb-preview-", dir="/tmp" if os.name == "posix" else None))
            config.get_db_parameters().update(stack.enter_context(
                _server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY"))
            ))
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database.disconnect()
        importer.database = db
        try:
            _check_preview(tmp_path, importer, db)
        finally:
            importer.database = None
            importer.close()


def _check_preview(tmp_path, importer, fresh_db):
    source = tmp_path / "synthetic.txt"
    source.write_text(HAND, encoding="utf-8")
    assert importer.addImportFile(str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == 1
    definition = editor.draft_definition({
        "name": "test.preview", "metric": "frequency", "filters": {"street": "flop"},
        "numerator": {"action_taken": "folds"}, "display": {"label": "Preview", "format": "percentage"},
    })
    with pytest.raises(ValueError, match="Widen the reference filters"):
        editor.preview(fresh_db, definition, {"street": "preflop"})
    result = editor.preview(fresh_db, definition, {})
    assert result["eligible"] == 3 and result["numerator"] == 1
    # The unfiltered reference also includes the two blind posts.
    assert result["candidates"] == 7 and result["excluded"] == 4
    assert (result["rows"][0].opportunities, result["rows"][0].actions) == (3, 1)
    assert result["metric_sample"] == {"unit": "decisions", "opportunities": 3, "numerator": 1}
    assert sum(state == "numerator" for _, state in result["decisions"]) == 1
    hand_definition = editor.draft_definition({
        **definition.as_dict(), "metric": "hand_frequency",
    })
    hand_result = editor.preview(fresh_db, hand_definition, {})
    assert hand_result["eligible"] == 3
    assert hand_result["metric_sample"] == {"unit": "hands", "opportunities": 1, "numerator": 1}
    assert (hand_result["rows"][0].opportunities, hand_result["rows"][0].actions) == (1, 1)
