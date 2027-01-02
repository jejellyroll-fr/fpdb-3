"""Unknown room headers must not become part of a neighboring hand."""

import itertools

from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


def test_fallback_split_keeps_foreign_and_incomplete_hands_separate(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    native = history("PokerStars", 1001).strip()
    foreign = history("Unknown Room", 1002).strip()
    bros = history("PokerBros", 1003).strip()
    incomplete = history("MysteryPoker", 1004).split("*** SUMMARY ***")[0].strip()
    assert parser._split_multiple_hands("\n\n".join((native, foreign, incomplete, bros))) == [native, foreign, bros]


def test_mixed_unknown_headers_do_not_inherit_neighbor_identity(tmp_path, importer, fresh_db):
    samples = [history("PokerStars", 1001), history("MysteryPoker", 1001), history("PokerBros", 1002)]
    # Keep a supported header first so automatic format detection is exercised.
    for index, order in enumerate(itertools.permutations(samples)):
        path = tmp_path / f"mixed-{index}.txt"
        path.write_text("\n".join((samples[0], *order)), encoding="utf-8")
        assert importer.addImportFile(str(path))
        result = importer.runImport()
        assert result[0] == (2 if index == 0 else 0)
        cursor = fresh_db.get_cursor()
        try:
            cursor.execute("SELECT h.siteHandNo,s.name FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                           "JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo")
            assert cursor.fetchall() == [(1001, "PokerStars.COM"), (1002, "PokerBros")]
            cursor.execute("SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
                           "JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=hp.playerId "
                           "WHERE p.siteId<>g.siteId")
            assert cursor.fetchone() == (0,)
        finally:
            cursor.close()


def test_player_name_with_hand_number_does_not_split_actions(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    native = history("PokerStars", 1001).replace("Aster", "My Hand #1").strip()
    assert parser._split_multiple_hands(native) == [native]
    assert parser._split_multiple_hands(native + "\n" + history("Unknown Room", 1002).strip()) == [
        native, history("Unknown Room", 1002).strip()
    ]
