"""An iPoker filename cannot establish the skin of a synthetic hand."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, eligible_for_statistics
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.iPoker.base import iPoker
from tests import test_study_provenance_2164


def history():
    return """<session sessioncode="555"><general>
<gametype>Holdem NL 0.05/0.10</gametype>
<tablename>Synthetic</tablename>
<currency>USD</currency>
<nickname>Aster</nickname>
</general>
<game gamecode="123456789"><general><startdate>2026-01-01 12:00:00</startdate>
<players><player seat="1" name="Aster" chips="10" dealer="1" win="0"/>
<player seat="2" name="Beryl" chips="10" dealer="0" win="0.10"/></players></general>
<round no="1"><action no="1" player="Aster" type="1" sum="0.05"/>
<action no="2" player="Beryl" type="2" sum="0.10"/>
<cards type="Pocket" player="Aster">SA CK</cards>
<action no="3" player="Aster" type="0" sum="0"/></round></game></session>"""


def test_requeue_does_not_restore_an_earlier_declaration(tmp_path, importer):
    path = tmp_path / "history.xml"
    path.write_text(history())
    declaration = SourceDeclaration("PMU Poker", SourceKind.NATIVE)
    assert importer.addImportFile(str(path), source_declaration=declaration)
    assert importer.filelist[str(path)].source_declaration == declaration
    importer.clearFileList()
    path.write_text(history().replace('sessioncode="555"', 'sessioncode="556"'))
    assert importer.addImportFile(str(path))
    assert importer.filelist[str(path)].source_declaration is None


def parse(config, path, declaration=None):
    parser = iPoker(config, in_path=path, autostart=False, sitename="PMU Poker", source_declaration=declaration)
    parser.whole_file = history()
    return parser.processHand(history())


def test_paths_and_selected_site_do_not_prove_skin(legacy_config):
    for path in ("/synthetic/pmu/history.xml", "/synthetic/bet365/history.xml"):
        hand = parse(legacy_config, path)
        assert (hand.sitename, hand.siteId) == ("iPoker", 14)
        assert (hand.source_provenance.room, hand.source_provenance.network) == (None, "iPoker")
        assert hand.source_provenance.reason == SourceReason.COMPATIBILITY
        assert not eligible_for_statistics(hand)


def test_declared_skin_is_used_and_conflicts_are_refused(legacy_config):
    hand = parse(legacy_config, "/synthetic/bet365/history.xml", SourceDeclaration("PMU Poker", SourceKind.NATIVE))
    assert (hand.sitename, hand.siteId) == ("PMU Poker", 56)
    assert (hand.source_provenance.room, hand.source_provenance.network) == ("PMU Poker", "iPoker")
    assert eligible_for_statistics(hand)
    with pytest.raises(FpdbParseError, match="Conflicting iPoker"):
        parse(legacy_config, "/synthetic/pmu/history.xml", SourceDeclaration("GGPoker", SourceKind.NATIVE))


def test_only_explicit_agreeing_hero_choices_declare_a_room():
    from fpdb_3_legacy.IdentifySite import IdentifySite

    identifier = IdentifySite.__new__(IdentifySite)
    identifier.chosen_ipoker_rooms = {"Aster": "PMU Poker", "Beryl": "Bet365 Poker"}
    assert identifier._declared_ipoker_source(history()).room == "PMU Poker"
    assert identifier._declared_ipoker_source(history() + history().replace("<nickname>Aster", "<nickname>Beryl")) is None
    assert identifier._declared_ipoker_source(history() + "<session></session>") is None
    identifier.chosen_ipoker_rooms = {}
    assert identifier._declared_ipoker_source(history()) is None


def test_live_import_requires_a_declared_allowed_skin(tmp_path, importer, monkeypatch):
    import importlib

    module = importlib.import_module("fpdb_3_legacy.Importer")
    monkeypatch.setattr(module, "allows_live_use", lambda room: room == "PMU Poker")
    path = tmp_path / "history.xml"
    path.write_text(history())
    assert not importer.addImportFile(str(path), live=True)
    assert not importer.addImportFile(
        str(path), live=True, source_declaration=SourceDeclaration("Bet365 Poker", SourceKind.NATIVE),
    )
    assert importer.addImportFile(
        str(path), live=True, source_declaration=SourceDeclaration("PMU Poker", SourceKind.NATIVE),
    )


def test_import_and_reload_do_not_assign_filename_skin(tmp_path, legacy_config, study_db):
    from fpdb_3_legacy.hand_provenance import load_hand_provenance
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for folder in ("pmu", "bet365"):
            directory = tmp_path / folder
            directory.mkdir()
            path = directory / f"{folder}.xml"
            path.write_text(history())
            assert importer.addImportFile(str(path))
            result = importer.runImport()[:3]
            assert result == ((1, 0, 0) if folder == "pmu" else (0, 0, 1))
        declared = tmp_path / "declared.xml"
        declared.write_text(history())
        assert importer.addImportFile(str(declared), source_declaration=SourceDeclaration("PMU Poker", SourceKind.NATIVE))
        assert importer.runImport()[:3] == (1, 0, 0)
        importer.setIpokerRooms({"Aster": "PMU Poker"})
        chosen = tmp_path / "chosen.xml"
        chosen.write_text(history())
        assert importer.addImportFile(str(chosen))
        assert importer.runImport()[:3] == (0, 1, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT h.id,s.name,h.sourceResolved FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                       "JOIN Sites s ON s.id=g.siteId ORDER BY h.id")
        rows = cursor.fetchall()
        cursor.execute("SELECT file,site FROM Files ORDER BY file")
        assert list(cursor.fetchall()) == [
            ("bet365", "iPoker"), ("chosen", "PMU Poker"), ("declared", "PMU Poker"), ("pmu", "iPoker"),
        ]
        cursor.close()
        assert [(site, bool(resolved)) for _, site, resolved in rows] == [("iPoker", False), ("PMU Poker", True)]
        assert [load_hand_provenance(study_db, hand_id).network for hand_id, _, _ in rows] == ["iPoker", "iPoker"]
    finally:
        importer.database = None
        importer.close()


study_db = test_study_provenance_2164.study_db
