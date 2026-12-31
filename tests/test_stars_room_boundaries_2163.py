"""Synthetic room-boundary tests for the PokerStars-format importer."""

import itertools

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars


def history(room, number):
    return f"""{room} Hand #{number}: Hold'em No Limit ($0.05/$0.10 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster: folds
Uncalled bet ($0.05) returned to Beryl
Beryl collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0.00
Seat 1: Aster folded before Flop
Seat 2: Beryl collected ($0.10)
"""


def test_room_detection_is_independent_of_previous_hand(legacy_config):
    samples = [history("PokerStars", 1001), history("PokerBros", 1002), history("PokerMaster", 1003)]
    expected = []
    for sample in samples:
        hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(sample)
        expected.append((hand.sitename, hand.siteId))
    for order in itertools.permutations(range(3)):
        parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
        for index in order:
            hand = parser.processHand(samples[index])
            assert (hand.sitename, hand.siteId) == expected[index]
            with pytest.raises(FpdbParseError, match=".*"):
                parser.processHand(history("MysteryPoker", 1004))


@pytest.mark.parametrize("room", ["MysteryPoker", "UnknownRoom"])
def test_unsupported_explicit_room_is_never_assigned_to_stars(legacy_config, room):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbParseError, match=".*"):
        parser.processHand(history(room, 1005))


def test_failed_hand_resets_previous_room_identity(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    initial = (parser.sitename, parser.site_id)
    parser.processHand(history("PokerBros", 1002))
    with pytest.raises(FpdbParseError):
        parser.processHand(history("888Poker", 1004).replace("Hold'em No Limit", "Unknown No Limit"))
    assert (parser.sitename, parser.site_id) == initial


def test_mixed_import_reorder_and_reimport(tmp_path, importer, fresh_db):
    samples = [history("PokerStars", 1001), history("PokerBros", 1002), history("PokerMaster", 1003)]
    for pass_no, order in enumerate(itertools.permutations(range(3))):
        path = tmp_path / f"mixed-{pass_no}.txt"
        invalid = history("888Poker", 1004).replace("Hold'em No Limit", "Unknown No Limit")
        path.write_text("\n".join([invalid, *(samples[i] for i in order)]))
        assert importer.addImportFile(str(path))
        result = importer.runImport()
        assert result[0] == (3 if pass_no == 0 else 0)
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT h.siteHandNo, s.name FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId "
        "JOIN Sites s ON s.id = g.siteId ORDER BY h.siteHandNo"
    )
    assert cursor.fetchall() == [(1001, "PokerStars.COM"), (1002, "PokerBros"), (1003, "PokerMaster")]
    cursor.execute(
        "SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId "
        "JOIN Gametypes g ON g.id = h.gametypeId JOIN Players p ON p.id = hp.playerId "
        "WHERE p.siteId <> g.siteId"
    )
    assert cursor.fetchone() == (0,)


def test_tournament_ownership_is_per_room(tmp_path, importer, fresh_db):
    def tournament(room, number):
        return history(room, number).replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        )

    path = tmp_path / "tournaments.txt"
    path.write_text("\n".join([tournament("PokerBros", 2001), tournament("PokerStars", 2002)]))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT s.name FROM Tourneys t JOIN TourneyTypes tt ON tt.id = t.tourneyTypeId "
        "JOIN Sites s ON s.id = tt.siteId ORDER BY s.name"
    )
    assert cursor.fetchall() == [("PokerBros",), ("PokerStars.COM",)]
