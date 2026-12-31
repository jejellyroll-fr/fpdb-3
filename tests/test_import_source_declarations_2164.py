from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, load_hand_provenance
from tests.test_stars_room_boundaries_2163 import history


def test_file_declarations_reach_storage_without_leaking(tmp_path, importer, fresh_db):
    declarations = [SourceDeclaration("PokerStars.FR", SourceKind.NATIVE, id_namespace="stars-fr"), None]
    for index, declaration in enumerate(declarations):
        path = tmp_path / f"synthetic-{index}.txt"
        path.write_text(history("PokerStars", 1001 + index))
        assert importer.addImportFile(str(path), source_declaration=declaration)
        assert importer.runImport()[0] == 1

    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, sourceResolved FROM Hands ORDER BY siteHandNo")
    rows = cursor.fetchall()
    cursor.close()
    assert [bool(row[1]) for row in rows] == [True, False]
    first, second = [load_hand_provenance(fresh_db, row[0]) for row in rows]
    assert first.room == "PokerStars.FR" and first.id_namespace == "stars-fr"
    assert first.reason == SourceReason.DECLARED
    assert second.reason == SourceReason.COMPATIBILITY and second.room is None


def test_converted_declaration_is_refused_at_import(tmp_path, importer, fresh_db):
    path = tmp_path / "converted.txt"
    path.write_text(history("PokerStars", 1001))
    declaration = SourceDeclaration("Example", SourceKind.CONVERTED, producer="converter")
    assert importer.addImportFile(str(path), source_declaration=declaration)
    assert importer.runImport()[0] == 0
    assert importer.provenance_counts == {"conversion_requires_storage": 1}
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone() == (0,)
    cursor.close()


def test_invalid_declaration_is_not_silently_ignored(tmp_path, importer):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    with pytest.raises(TypeError, match="SourceDeclaration"):
        importer.addImportFile(str(path), source_declaration="PokerStars.FR")


@pytest.mark.parametrize("file_type", ["summary", "both"])
def test_declarations_do_not_apply_to_tournament_summaries(tmp_path, importer, monkeypatch, file_type):
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    process_file = importer.idsite.processFile

    def identify(filename):
        process_file(filename)
        importer.idsite.filelist[filename].ftype = file_type

    monkeypatch.setattr(importer.idsite, "processFile", identify)
    with pytest.raises(ValueError, match="hand-history-only"):
        importer.addImportFile(str(path), source_declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE))


def test_cli_declaration_requires_supported_skin_and_single_file(tmp_path):
    from fpdb_3_legacy.GuiBulkImport import _validate_cli_args

    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001))
    args = SimpleNamespace(
        xtables=True, filename=str(path), declare_native_room="PokerStars.FR",
        overwrite_regression_sidecars=False, write_regression_sidecars=False,
        accept_current_output_as_expected=False,
    )
    assert _validate_cli_args(args, None) is None
    args.filename = str(tmp_path)
    assert _validate_cli_args(args, None) == 2
    args.filename = str(path)
    args.declare_native_room = "UnverifiedRoom"
    assert _validate_cli_args(args, None) == 2


def test_cli_queues_explicit_declaration():
    from unittest.mock import Mock

    from fpdb_3_legacy.GuiBulkImport import _queue_cli_import

    importer = Mock()
    args = SimpleNamespace(filename="synthetic.txt", site="auto", declare_native_room="PokerStars.FR")
    assert _queue_cli_import(importer, args)
    importer.addImportFile.assert_called_once_with(
        "synthetic.txt", site="auto", source_declaration=SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
    )
