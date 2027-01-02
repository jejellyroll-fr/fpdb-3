"""Synthetic Winamax source identity checks."""

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_admission import classify_hands
from fpdb_3_legacy.hand_provenance import (
    SourceDeclaration,
    SourceKind,
    SourceReason,
    eligible_for_statistics,
    load_hand_provenance,
    native_room_names,
)
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests import test_study_provenance_2164


def history(last):
    return f"""Winamax Poker - CashGame - HandId: #123456789-12-{last} - Holdem no limit (0.05€/0.10€) - 2026/01/01 12:00:00 UTC
Table: 'Synthetic' 2-max (real money)
Seat 1: Aster (10€)
Seat 2: Beryl (10€)
*** ANTE/BLINDS ***
Aster posts small blind 0.05€
Beryl posts big blind 0.10€
*** PRE-FLOP ***
Dealt to Aster [As Kc]
Aster folds
Uncalled bet (0.05€) returned to Beryl
Beryl collected 0.10€ from pot
*** SUMMARY ***
Total pot 0.10€ | No rake
Seat 1: Aster folded
Seat 2: Beryl won 0.10€
"""


def test_distinct_source_ids_are_preserved(legacy_config):
    parser = Winamax(legacy_config, in_path="synthetic.txt", autostart=False)
    first = parser.processHand(history(1))
    second = parser.processHand(history(2))
    assert first.handid == second.handid
    assert first.source_provenance.source_hand_id == "123456789-12-1"
    assert second.source_provenance.source_hand_id == "123456789-12-2"
    assert first.source_provenance.reason == SourceReason.COMPATIBILITY
    assert not eligible_for_statistics(first)
    accepted, duplicates, conflicts = classify_hands([first, second, first], [])
    assert accepted == [first]
    assert (duplicates, conflicts) == (0, 2)
    declared = Winamax(legacy_config, in_path="synthetic.txt", autostart=False,
                       source_declaration=SourceDeclaration("Winamax", SourceKind.NATIVE))
    first, second = declared.processHand(history(1)), declared.processHand(history(2))
    accepted, duplicates, conflicts = classify_hands([first, second, first], [])
    assert accepted == [first]
    assert (duplicates, conflicts) == (1, 1)


def test_declaration_must_match_winamax(legacy_config):
    assert "Winamax" in native_room_names()
    for declaration in (
        SourceDeclaration("Other", SourceKind.NATIVE),
        SourceDeclaration("Winamax", SourceKind.UNKNOWN),
    ):
        parser = Winamax(legacy_config, in_path="synthetic.txt", autostart=False, source_declaration=declaration)
        with pytest.raises(FpdbParseError, match="Conflicting Winamax"):
            parser.processHand(history(1))
    parser = Winamax(legacy_config, in_path="synthetic.txt", autostart=False,
                     source_declaration=SourceDeclaration("Winamax", SourceKind.NATIVE, id_namespace="Winamax"))
    hand = parser.processHand(history(1))
    assert hand.source_provenance.resolved
    assert eligible_for_statistics(hand)


def test_folder_declaration_only_applies_to_matching_format(tmp_path, importer):
    path = tmp_path / "synthetic.txt"
    path.write_text(history(1))
    declaration = SourceDeclaration("Winamax", SourceKind.NATIVE)
    assert importer.addImportFile(str(path), folder_source_declaration=declaration)
    assert importer.filelist[str(path)].source_declaration == declaration
    other = tmp_path / "other.txt"
    other.write_text(history(1))
    assert importer.addImportFile(str(other), folder_source_declaration=SourceDeclaration("GGPoker", SourceKind.NATIVE))
    assert importer.filelist[str(other)].source_declaration is None


def test_conflicting_winamax_ids_after_restart(tmp_path, legacy_config, study_db):
    path = tmp_path / "synthetic.txt"
    path.write_text(history(1))
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    declaration = SourceDeclaration("Winamax", SourceKind.NATIVE)
    try:
        assert importer.addImportFile(str(path), source_declaration=declaration)
        assert importer.runImport()[:3] == (1, 0, 0)
        study_db.commit()
    finally:
        importer.database = None
        importer.close()
    reopened = Database(legacy_config)
    retry = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    retry.database.disconnect()
    retry.database = reopened
    try:
        cursor = reopened.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
        assert cursor.fetchone() is None
        cursor.close()
        assert load_hand_provenance(reopened, hand_id).source_hand_id == "123456789-12-1"
        other = tmp_path / "other-synthetic.txt"
        other.write_text(history(2))
        assert retry.addImportFile(str(other), source_declaration=declaration)
        assert retry.runImport()[:3] == (0, 0, 1)
        same = tmp_path / "same-synthetic.txt"
        same.write_text(history(1))
        assert retry.addImportFile(str(same), source_declaration=declaration)
        assert retry.runImport()[:3] == (0, 1, 0)
    finally:
        retry.database = None
        retry.close()
        reopened.disconnect()


study_db = test_study_provenance_2164.study_db

def test_winamax_preview_counts_and_identifier_limit(legacy_config):
    from fpdb_3_legacy.import_origin_preview import PreviewStatus, preview_stars_origins

    declaration = SourceDeclaration("Winamax", SourceKind.NATIVE)
    parser = Winamax(legacy_config, in_path="synthetic.txt", autostart=False, source_declaration=declaration)
    parser.processHand(history(1))
    assert parser.provenance_counts == {SourceReason.DECLARED.value: 1}
    preview = preview_stars_origins(history(1) + "\n" + history(1), legacy_config, declaration)
    assert [hand.status for hand in preview.hands] == [PreviewStatus.DECLARED, PreviewStatus.DUPLICATE]
    oversized = history("1" * 510)
    with pytest.raises(FpdbParseError, match="provenance limit"):
        parser.processHand(oversized)
    assert parser.provenance_counts == {SourceReason.DECLARED.value: 1}
