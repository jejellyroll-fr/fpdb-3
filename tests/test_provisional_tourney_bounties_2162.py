"""Provisional tournament hands must not update canonical bounty results."""

from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.test_stars_room_boundaries_2163 import history
from tests.test_study_provenance_2164 import study_db


def test_only_declared_tournament_hands_update_bounties(tmp_path, monkeypatch, legacy_config, study_db):
    seen = []
    original = Hand.updateTourneyResults

    def track(hand, db):
        seen.append(str(hand.handid))
        return original(hand, db)

    monkeypatch.setattr(Hand, "updateTourneyResults", track)
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        for number, declaration in ((1001, None), (1002, SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))):
            path = tmp_path / f"synthetic-{number}.txt"
            text = history("PokerStars", number).replace(
                "Hold'em No Limit ($0.05/$0.10 USD) -",
                "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
            )
            path.write_text(text, encoding="utf-8")
            assert importer.addImportFile(str(path), source_declaration=declaration)
        assert importer.runImport()[:3] == (2, 0, 0)
        assert seen == ["1002"]
    finally:
        importer.database = None
        importer.close()


__all__ = ['study_db']
