"""Embedded summaries require complete, resolved hand provenance."""

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history
from tests.test_study_provenance_2164 import study_db


def test_embedded_summary_is_scheduled_only_for_resolved_hands(tmp_path, monkeypatch, legacy_config, study_db):
    original = PokerStars.processHand

    def with_summary(parser, text):
        hand = original(parser, text)
        parser.summaryInFile = True
        return hand

    monkeypatch.setattr(PokerStars, "processHand", with_summary)
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        paths = []
        for number, declaration in ((1001, None), (1002, SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))):
            path = tmp_path / f"synthetic-{number}.txt"
            path.write_text(history("PokerStars", number).replace(
                "Hold'em No Limit ($0.05/$0.10 USD) -",
                "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
            ), encoding="utf-8")
            assert importer.addImportFile(str(path), source_declaration=declaration)
            paths.append(path)
        assert importer.runImport()[:3] == (2, 0, 0)
        assert importer.filelist[str(paths[0])].ftype == "hh"
        assert importer.filelist[str(paths[1])].ftype == "both"
    finally:
        importer.database = None
        importer.close()


def test_mixed_provenance_cannot_schedule_a_whole_file_summary(tmp_path, monkeypatch, legacy_config, study_db):
    original = PokerStars.processHand

    def mixed_source(parser, text):
        previous = parser.source_declaration
        try:
            if "1002" in text.splitlines()[0]:
                parser.source_declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
            hand = original(parser, text)
            parser.summaryInFile = True
            return hand
        finally:
            parser.source_declaration = previous

    monkeypatch.setattr(PokerStars, "processHand", mixed_source)
    path = tmp_path / "synthetic-mixed.txt"
    path.write_text("\n".join(history("PokerStars", number).replace(
        "Hold'em No Limit ($0.05/$0.10 USD) -",
        "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
    ) for number in (1001, 1002)), encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(path))
        assert importer.runImport()[:3] == (2, 0, 0)
        assert importer.filelist[str(path)].ftype == "hh"
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
