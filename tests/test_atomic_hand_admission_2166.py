from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_admission import classify_hands, legacy_hand_number
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_stars_room_boundaries_2163 import history

TABLES = {
    "Hands": "SELECT COUNT(*) FROM Hands",
    "Players": "SELECT COUNT(*) FROM Players",
    "Gametypes": "SELECT COUNT(*) FROM Gametypes",
    "Tourneys": "SELECT COUNT(*) FROM Tourneys",
    "TourneyTypes": "SELECT COUNT(*) FROM TourneyTypes",
    "TourneysPlayers": "SELECT COUNT(*) FROM TourneysPlayers",
    "HandsPlayers": "SELECT COUNT(*) FROM HandsPlayers",
    "HudCache": "SELECT COUNT(*) FROM HudCache",
    "CardsCache": "SELECT COUNT(*) FROM CardsCache",
    "PositionsCache": "SELECT COUNT(*) FROM PositionsCache",
}


def counts(db):
    cursor = db.get_cursor()
    result = {}
    for table, query in TABLES.items():
        cursor.execute(query)
        result[table] = cursor.fetchone()[0]
    return result


def test_duplicate_and_conflict_do_not_create_business_rows(tmp_path, importer, fresh_db):
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    first = tmp_path / "first.txt"
    first.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(first), source_declaration=declaration)
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)
    repeat = tmp_path / "repeat.txt"
    repeat.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(repeat), source_declaration=declaration)
    result = importer.runImport()
    assert result[:2] == (0, 1)
    assert counts(fresh_db) == before

    conflict = tmp_path / "conflict.txt"
    conflict.write_text(
        history("PokerStars", 1001)
        .replace("Aster", "OtherA")
        .replace("Beryl", "OtherB")
        .replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        )
    )
    assert importer.addImportFile(str(conflict), source_declaration=declaration)
    result = importer.runImport()
    assert result[0] == 0 and result[2] == 1
    assert counts(fresh_db) == before


def test_failure_after_admission_rolls_back_file(tmp_path, importer, fresh_db, monkeypatch):
    before = counts(fresh_db)
    path = tmp_path / "failure.txt"
    path.write_text("\n".join([history("PokerStars", 1001), history("PokerStars", 1002)]))
    original = Hand.insertHands
    from unittest.mock import MagicMock

    importer.hand_data_reporter = MagicMock()
    failed = []

    def fail_second(self, *args, **kwargs):
        if int(self.handid) == 1002:
            failed.append(True)
            raise RuntimeError("synthetic insertion failure")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Hand, "insertHands", fail_second)
    assert importer.addImportFile(str(path))
    try:
        importer.runImport()
    except RuntimeError as error:
        assert str(error) == "synthetic insertion failure"
    assert failed
    importer.hand_data_reporter.report_hand_success.assert_not_called()
    assert counts(fresh_db) == before
    assert not getattr(importer, "_touched_tourneys", set())


def test_conflicting_tournament_does_not_create_tournament_rows(tmp_path, importer, fresh_db):
    cash = tmp_path / "cash.txt"
    cash.write_text(history("PokerStars", 1001))
    assert importer.addImportFile(str(cash))
    assert importer.runImport()[0] == 1
    before = counts(fresh_db)

    tournament = tmp_path / "tournament.txt"
    tournament.write_text(history("PokerStars", 1001).replace(
        "Hold'em No Limit ($0.05/$0.10 USD) -",
        "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
    ))
    assert importer.addImportFile(str(tournament))
    result = importer.runImport()
    assert result[0] == 0 and result[2] == 1
    assert counts(fresh_db) == before


def test_same_number_in_independent_rooms_and_conflicting_reuse(tmp_path, importer, fresh_db):
    path = tmp_path / "rooms.txt"
    path.write_text("\n".join([history("PokerStars", 1001), history("PokerBros", 1001)]))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    before = counts(fresh_db)
    conflict = tmp_path / "changed.txt"
    conflict.write_text(history("PokerBros", 1001).replace("Beryl", "Different"))
    assert importer.addImportFile(str(conflict))
    result = importer.runImport()
    assert result[0] == 0 and result[2] == 1
    assert counts(fresh_db) == before


def test_room_and_public_hero_seat_are_part_of_identity():
    def hand(site, hero):
        return SimpleNamespace(
            handid=1001,
            siteId=site,
            publicDB=True,
            hero=hero,
            players=[(1, "A"), (2, "B")],
            startTime="2026-01-01 12:00:00",
            gametype={
                "type": "ring",
                "base": "hold",
                "category": "holdem",
                "limitType": "nl",
                "currency": "USD",
                "sb": "0.05",
                "bb": "0.10",
                "ante": 0,
                "mix": "none",
            },
        )

    hands = [hand(1, "A"), hand(2, "A"), hand(1, "B"), hand(1, "A")]
    accepted, duplicates, conflicts = classify_hands(hands, [])
    assert accepted == hands[:3]
    assert (duplicates, conflicts) == (1, 0)
    changed = hand(1, "A")
    changed.gametype["bb"] = "0.20"
    assert classify_hands([hands[0], changed], [])[1:] == (0, 1)


def test_numeric_storage_refuses_lossy_identifiers():
    assert legacy_hand_number("123") == 123
    assert legacy_hand_number(2**63 - 1) == 2**63 - 1
    for value in ("00123", "12.3", "a123", "0000000000ab", "0000000000AB", "550e8400-e29b-41d4-a716-446655440000", "550e8400-e29b-41d4-a716-446655440001", 2**63, 1.5, True):
        assert legacy_hand_number(value) is None


def test_two_connections_importing_same_hand_are_serialized(tmp_path, legacy_config, fresh_db):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    paths = [tmp_path / f"worker-{i}.txt" for i in range(2)]
    for path in paths:
        path.write_text(history("PokerStars", 1001))
    barrier = Barrier(2)

    def run(path):
        db = Database(legacy_config)
        try:
            imp = Importer(caller=None, settings={"testData": False, "threads": 1}, config=legacy_config, sql=None)
            imp.database = db
            assert imp.addImportFile(str(path), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
            barrier.wait(timeout=10)
            return imp.runImport()[:2]
        finally:
            db.disconnect()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run, paths))
    assert sorted(results) == [(0, 1), (1, 0)]
    assert counts(fresh_db)["Hands"] == 1


def test_duplicate_tournament_still_marks_embedded_summary(tmp_path, importer, monkeypatch):
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    monkeypatch.setattr(PokerStars, "summaryInFile", True)
    tournament = history("PokerStars", 1001).replace(
        "Hold'em No Limit ($0.05/$0.10 USD) -",
        "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
    )
    first, repeat = tmp_path / "first.txt", tmp_path / "repeat.txt"
    first.write_text(tournament)
    repeat.write_text(tournament)
    declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    assert importer.addImportFile(str(first), source_declaration=declaration)
    assert importer.runImport()[0] == 1
    assert importer.addImportFile(str(repeat), source_declaration=declaration)
    assert importer.runImport()[:2] == (0, 1)
    assert importer.filelist[str(repeat)].ftype == "both"


def test_stored_player_names_and_float_stakes_match_on_repeat():
    from fpdb_3_legacy.hand_admission import _facts, stored_blind_cents

    hand = SimpleNamespace(
        players=[(1, "A" * 40), (2, "B")], startTime="2026-01-01 12:00:00",
        gametype={"type": "ring", "base": "hold", "category": "holdem", "limitType": "nl",
                  "currency": "USD", "sb": 0.29, "bb": 0.58, "ante": 0.0, "mix": "none"},
    )
    facts = _facts(hand)
    assert facts[-1] == ((1, "A" * 32), (2, "B"))
    assert facts[6] == stored_blind_cents(0.29) == 28
    hand.players[0] = (1, "A" * 32)
    assert _facts(hand) == facts
