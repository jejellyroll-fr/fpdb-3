"""Prefixed generic Poker Hand headers cannot establish a GGPoker origin."""

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason
from fpdb_3_legacy.Importer import Importer
from tests.test_gg_button_straddle_2205 import history
from tests.test_study_provenance_2164 import study_db

__all__ = ["study_db"]


def test_tab_separated_header_keeps_source_identity(legacy_config):
    source = history().replace("Poker Hand #", "Poker\tHand\t#", 1)
    parser = GGPoker(legacy_config, in_path="synthetic.txt", autostart=False, sitename="GGPoker")
    parser.setFileType("", "utf8")
    parser.whole_file = source
    hand = parser.processHand(source)
    assert hand.source_provenance.source_hand_id == "SD123456789"


@pytest.mark.parametrize("prefix", ["SD", "OM"])
def test_prefixed_header_is_provisional_unless_declared(legacy_config, prefix):
    source = history().replace("SD123456789", prefix + "123456789")
    parser = GGPoker(legacy_config, in_path="synthetic.txt", autostart=False, sitename="GGPoker")
    parser.setFileType("", "utf8")
    parser.whole_file = source
    hand = parser.processHand(source)
    assert hand.source_provenance.reason == SourceReason.COMPATIBILITY
    assert not hand.source_provenance.resolved

    parser.source_declaration = SourceDeclaration("GGPoker", SourceKind.NATIVE)
    declared = parser.processHand(source)
    assert declared.source_provenance.resolved
    assert declared.source_provenance.room == "GGPoker"
    assert declared.source_provenance.reason == SourceReason.DECLARED


def test_prefixed_provenance_survives_import_and_reload(tmp_path, legacy_config, study_db):
    paths = [tmp_path / "provisional.txt", tmp_path / "declared.txt"]
    for path, number in zip(paths, ("123456789", "123456790"), strict=True):
        path.write_text(history().replace("123456789", number), encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    sent = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    importer.callHud = True
    importer.zmq_sender = Sender()
    try:
        assert importer.addImportFile(str(paths[0]))
        assert importer.runImport()[0] == 1
        assert not sent
        assert importer.addImportFile(str(paths[1]), source_declaration=SourceDeclaration("GGPoker", SourceKind.NATIVE))
        assert importer.runImport()[0] == 1
        assert len(sent) == 1
        study_db.commit()
    finally:
        importer.database = None
        importer.close()
    restarted = Database(legacy_config)
    try:
        cursor = restarted.get_cursor()
        cursor.execute("SELECT sourceResolved, sourceProvenance FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        assert [bool(row[0]) for row in rows] == [False, True]
        assert all(row[1] for row in rows)
        cursor.close()
        from fpdb_3_legacy.hand_provenance import statistics_eligibility_sql

        cursor = restarted.get_cursor()
        cursor.execute("SELECT COUNT(*) FROM Hands h WHERE " + statistics_eligibility_sql(restarted, "h"))  # nosemgrep - repository SQL with fixed alias
        assert cursor.fetchone()[0] == 1
        cursor.close()
    finally:
        restarted.disconnect()
