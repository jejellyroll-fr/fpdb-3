"""Synthetic Merge XML preserves the original two-part hand identifier."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, eligible_for_statistics
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.MergeToFpdb import Merge
from tests.test_study_provenance_2164 import study_db


def history(first, second):
    return f"""<game id="{first}-{second}" starttime="20260101120000" numholecards="2" gametype="1" seats="2" realmoney="true" data="20260101|Synthetic|{first}|{first}-{second}|true">
<description type="Holdem" stakes="No Limit ($0.05/$0.10)" />
<players dealer="0">
<player seat="0" nickname="Aster" balance="$10" dealtin="true" />
<player seat="1" nickname="Beryl" balance="$10" dealtin="true" />
</players>
<event sequence="1" type="SMALL_BLIND" player="0" amount="0.05" />
<event sequence="2" type="BIG_BLIND" player="1" amount="0.10" />
<round id="PREFLOP" sequence="3">
<cards type="HOLE" cards="As,Kc" player="0" />
<event sequence="4" type="FOLD" player="0" />
</round>
<round id="END_OF_GAME" sequence="5">
<winner amount="0.10" uncalled="false" potnumber="0" player="1" />
</round>
</game>
"""


def test_merge_header_does_not_identify_native_source(legacy_config):
    parser = Merge(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history("12", "34"))
    assert hand.source_provenance.reason == SourceReason.COMPATIBILITY
    assert hand.source_provenance.source_hand_id == "12-34"
    assert not eligible_for_statistics(hand)
    parser.source_declaration = SourceDeclaration("Merge", SourceKind.NATIVE)
    assert eligible_for_statistics(parser.processHand(history("123", "4")))
    for declaration in (
        SourceDeclaration("Other", SourceKind.NATIVE),
        SourceDeclaration("Merge", SourceKind.CONVERTED),
        SourceDeclaration("Merge", SourceKind.NATIVE, id_namespace="Other"),
    ):
        parser.source_declaration = declaration
        with pytest.raises(FpdbParseError, match="Conflicting Merge"):
            parser.processHand(history("12", "34"))


def test_merge_manual_and_folder_import(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("Merge", SourceKind.NATIVE)
    try:
        for first, options in (("11", {}), ("12", {"source_declaration": declaration}),
                               ("13", {"folder_source_declaration": declaration})):
            path = tmp_path / f"synthetic-{first}.txt"
            path.write_text(history(first, "34"), encoding="utf-8")
            assert importer.addImportFile(str(path), **options)
        assert importer.runImport()[:3] == (3, 0, 0)
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_bytes((tmp_path / "synthetic-12.txt").read_bytes())
        assert importer.addImportFile(str(duplicate), source_declaration=declaration)
        assert importer.runImport()[:3] == (0, 1, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT sourceResolved FROM Hands ORDER BY siteHandNo")
        assert [bool(row[0]) for row in cursor.fetchall()] == [False, True, True]
        cursor.close()
    finally:
        importer.database = None
        importer.close()


def test_merge_concatenated_id_collision_is_not_a_duplicate(tmp_path, legacy_config, study_db):
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("Merge", SourceKind.NATIVE)
    try:
        for first, second in (("12", "34"), ("123", "4")):
            path = tmp_path / f"{first}-{second}.txt"
            path.write_text(history(first, second), encoding="utf-8")
            assert importer.addImportFile(str(path), source_declaration=declaration)
        assert importer.runImport()[:3] == (1, 0, 1)
        cursor = study_db.get_cursor()
        try:
            cursor.execute("SELECT COUNT(*) FROM Hands")
            assert cursor.fetchone() == (1,)
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
