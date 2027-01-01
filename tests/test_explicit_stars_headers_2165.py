"""Explicit headers must never silently become PokerStars identities."""

import itertools

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, load_hand_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


@pytest.mark.parametrize("room", ["MPLPoker", "SupremaPoker"])
def test_required_room_dispatch(room, legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    for symbol, currency in (("$", "USD"), ("€", "EUR"), ("₹", "INR")):
        hand = parser.processHand(history(room, 1001).replace("$", symbol).replace("USD", currency))
        assert hand.sitename == room
        assert hand.source_provenance.reason == SourceReason.EXPLICIT


@pytest.mark.parametrize(
    ("header", "owner"),
    [
        ("MPLPoker", "MPLPoker"),
        ("SupremaPoker", "SupremaPoker"),
        ("888Poker", "888Poker"),
        ("Hive Poker", "Hive Poker"),
        ("PokerBros", "PokerBros"),
        ("PokerMaster", "PokerMaster"),
    ],
)
def test_explicit_header_identity_is_independent_of_currency(header, owner, legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    for symbol, currency in (("$", "USD"), ("€", "EUR"), ("₹", "INR")):
        text = history(header, 1001).replace("$", symbol).replace("USD", currency)
        hand = parser.processHand(text)
        assert hand.sitename == owner
        assert hand.source_provenance.reason == SourceReason.EXPLICIT
        assert not hand.source_provenance.resolved


@pytest.mark.parametrize("header", ["1WinPoker", "BetPlay", "PokerPlanets", "StockPoker", "Weplay"])
def test_evenbet_headers_keep_their_own_identity(header, legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(header, 1001))
    assert hand.sitename == header
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert not hand.source_provenance.resolved
    assert parser.processHand(history("MPLPoker", 1002)).sitename == "MPLPoker"


def test_unsupported_header_cannot_inherit_previous_room(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    parser.processHand(history("MPLPoker", 1001))
    with pytest.raises(FpdbParseError):
        parser.processHand(history("MysteryPoker", 1002))
    assert parser.processHand(history("SupremaPoker", 1003)).sitename == "SupremaPoker"


def test_foreign_headers_and_rejected_hand_in_mixed_import(tmp_path, importer, fresh_db):
    samples = [history("MPLPoker", 1001), history("SupremaPoker", 1002), history("PokerBros", 1003)]
    invalid = history("888Poker", 1004).replace("Hold'em No Limit", "Unknown No Limit")
    for index, order in enumerate(itertools.permutations(samples)):
        path = tmp_path / f"mixed-{index}.txt"
        path.write_text("\n".join([invalid, *order]), encoding="utf-8")
        assert importer.addImportFile(str(path))
        assert importer.runImport()[0] == (3 if index == 0 else 0)
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute(
            "SELECT h.id, h.siteHandNo, s.name, h.sourceResolved FROM Hands h "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo"
        )
        rows = cursor.fetchall()
        assert [(number, owner, bool(resolved)) for _, number, owner, resolved in rows] == [
            (1001, "MPLPoker", False), (1002, "SupremaPoker", False), (1003, "PokerBros", False)
        ]
        assert all(load_hand_provenance(fresh_db, row[0]).reason == SourceReason.EXPLICIT for row in rows)
        cursor.execute("SELECT COUNT(*) FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
                       "JOIN Hands h ON h.id=hp.handId JOIN Gametypes g ON g.id=h.gametypeId "
                       "WHERE p.siteId<>g.siteId")
        assert cursor.fetchone() == (0,)
        cursor.execute("SELECT COALESCE(SUM(n), 0) FROM HudCache")
        assert cursor.fetchone() == (0,)
    finally:
        cursor.close()


def test_explicit_tournament_owners_and_conflicting_declaration(tmp_path, importer, fresh_db):
    from tests.test_atomic_hand_admission_2166 import counts

    def tournament(room, number):
        return history(room, number).replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        )

    path = tmp_path / "tournaments.txt"
    path.write_text("\n".join([tournament("MPLPoker", 2001), tournament("SupremaPoker", 2002)]))
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute(
            "SELECT s.name FROM Tourneys t JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
            "JOIN Sites s ON s.id=tt.siteId ORDER BY s.name"
        )
        assert cursor.fetchall() == [("MPLPoker",), ("SupremaPoker",)]
    finally:
        cursor.close()
    before = counts(fresh_db)
    path = tmp_path / "conflict.txt"
    path.write_text(tournament("MPLPoker", 2003))
    assert importer.addImportFile(
        str(path), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 0
    assert importer.provenance_counts[SourceReason.CONFLICT.value] >= 1
    assert counts(fresh_db) == before
