"""Synthetic offline club exports and source boundaries."""

import itertools
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.offline_club_rooms import OFFLINE_CLUB_SITES
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


def test_unspaced_pokerrr_header(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history("Pokerrr2", 5000))
    assert (hand.sitename, hand.siteId) == ("Pokerrr 2", OFFLINE_CLUB_SITES["Pokerrr 2"][0])
    assert hand.source_provenance.reason == SourceReason.EXPLICIT


@pytest.mark.parametrize("room", OFFLINE_CLUB_SITES)
def test_explicit_and_declared_club_identity(legacy_config, room):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history(room.swapcase(), 5001))
    assert (hand.sitename, hand.siteId) == (room, OFFLINE_CLUB_SITES[room][0])
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert not hand.source_provenance.resolved
    parser.source_declaration = SourceDeclaration(room.swapcase(), SourceKind.NATIVE, id_namespace=room)
    declared = parser.processHand(history("PokerStars", 5002))
    assert (declared.sitename, declared.siteId) == (room, OFFLINE_CLUB_SITES[room][0])
    assert declared.source_provenance.resolved
    assert declared.source_provenance.room == room
    assert declared.source_provenance.id_namespace == room
    other = next(name for name in OFFLINE_CLUB_SITES if name != room)
    with pytest.raises(FpdbParseError, match="Conflicting"):
        parser.processHand(history(other, 5003))


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_CLUB_2215_ENGINES", "").split(","))])
def club_db(request, legacy_config):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-club-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def test_club_import_mixed_retry_and_conflict(club_db, legacy_config, tmp_path, monkeypatch):
    import fpdb_3_legacy.Importer as importer_module
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.test_atomic_hand_admission_2166 import counts

    notifications = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            notifications.append(hand_id)

    monkeypatch.setattr(importer_module, "ZMQSender", Sender)

    def run(db, filename, content, declaration=None):
        path = tmp_path / filename
        path.write_text(content, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = db
        importer.setCallHud(True)
        try:
            assert importer.addImportFile(str(path), source_declaration=declaration)
            return importer.runImport()
        finally:
            importer.database = None
            importer.close()

    rooms = tuple(OFFLINE_CLUB_SITES)
    mixed = [history(room, 6000) for room in rooms]
    assert run(club_db, "mixed.txt", "\n".join(mixed))[:2] == (len(rooms), 0)
    for index, room in enumerate(rooms):
        declaration = SourceDeclaration(room, SourceKind.NATIVE, id_namespace=room)
        assert run(club_db, f"declared-{index}.txt", history("PokerStars", 6100), declaration)[:2] == (1, 0)
    club_db.commit()
    before = counts(club_db)
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        cursor.execute(
            "SELECT h.siteHandNo, s.name, h.sourceResolved FROM Hands h "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId"
        )
        assert {(str(number), room, bool(resolved)) for number, room, resolved in cursor.fetchall()} == {
            (number, room, resolved) for number, resolved in (("6000", False), ("6100", True)) for room in rooms
        }
        cursor.execute(
            "SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=hp.playerId WHERE p.siteId<>g.siteId"
        )
        assert cursor.fetchone() == (0,)
        cursor.close()
        assert run(fresh, "reversed.txt", "\n".join(reversed(mixed)))[:2] == (0, len(rooms))
        assert counts(fresh) == before
        declaration = SourceDeclaration(rooms[0], SourceKind.NATIVE, id_namespace=rooms[0])
        conflict = history("PokerStars", 6100).replace("$10.00 in chips", "$11.00 in chips", 1)
        assert run(fresh, "conflict.txt", conflict, declaration)[0] == 0
        assert counts(fresh) == before
        assert not notifications
    finally:
        fresh.disconnect()


def test_club_boundaries_do_not_depend_on_order(legacy_config):
    rooms = tuple(OFFLINE_CLUB_SITES)
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    for order in itertools.permutations(rooms[:3]):
        for room in order:
            hand = parser.processHand(history(room, 7000))
            assert (hand.sitename, hand.siteId) == (room, OFFLINE_CLUB_SITES[room][0])


def test_unspaced_pokerrr2_header(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history("Pokerrr2", 7001))
    assert (hand.sitename, hand.siteId) == ("Pokerrr 2", OFFLINE_CLUB_SITES["Pokerrr 2"][0])


def omaha_side_pot(room, cards, tournament=False):
    game = f"{cards} Card Omaha Pot Limit"
    if tournament:
        game = f"Tournament #123456789, $5.50+$0.50 USD {game} - Level I (5/10)"
    else:
        game += " ($0.05/$0.10 USD)"
    return f"""{room} Hand #8001: {game} - 2026/01/01 12:00:00 ET
Table 'Synthetic' 3-max Seat #1 is the button
Seat 1: Alpha ($8.00 in chips)
Seat 2: Beta ($10.00 in chips)
Seat 3: Gamma ($10.00 in chips)
Beta: posts small blind $0.05
Gamma: posts big blind $0.10
*** HOLE CARDS ***
Alpha: raises $7.90 to $8.00 and is all-in
Beta: raises $2.00 to $10.00 and is all-in
Gamma: calls $9.90 and is all-in
*** FLOP *** [2c 3d 4h]
*** TURN *** [2c 3d 4h] [5s]
*** RIVER *** [2c 3d 4h 5s] [9c]
Alpha collected $24.00 from main pot
Beta collected $4.00 from side pot
*** SUMMARY ***
Total pot $28.00 Main pot $24.00. Side pot $4.00. | Rake $0.00
Board [2c 3d 4h 5s 9c]
Seat 1: Alpha collected ($24.00)
Seat 2: Beta collected ($4.00)
Seat 3: Gamma lost
"""


@pytest.mark.parametrize(("room", "cards", "tournament"), [
    ("ClubGG", 5, False), ("ClubGG", 5, True), ("PPPoker", 6, True),
])
def test_omaha_side_pot_and_tournament(legacy_config, room, cards, tournament):
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(
        omaha_side_pot(room, cards, tournament)
    )
    assert hand.gametype["category"] == f"{cards}_omahahi"
    assert hand.gametype["type"] == ("tour" if tournament else "ring")
    assert str(hand.tourNo) == "123456789" if tournament else hand.tourNo is None
    assert set(hand.board["FLOP"]) == {"2c", "3d", "4h"}
    assert hand.totalpot == 28
    assert dict(hand.collectees) == {"Alpha": 24, "Beta": 4}


def test_clubgg_two_boards_preserve_each_board(legacy_config):
    source = omaha_side_pot("ClubGG", 5).replace("5 Card Omaha", "Split 5 Card Omaha")
    source = source.replace(
        "*** FLOP *** [2c 3d 4h]\n*** TURN *** [2c 3d 4h] [5s]\n*** RIVER *** [2c 3d 4h 5s] [9c]",
        "*** FIRST FLOP *** [2c 3d 4h]\n*** SECOND FLOP *** [6c 7d 8h]\n"
        "*** FIRST TURN *** [2c 3d 4h] [5s]\n*** SECOND TURN *** [6c 7d 8h] [Tc]\n"
        "*** FIRST RIVER *** [2c 3d 4h 5s] [9c]\n*** SECOND RIVER *** [6c 7d 8h Tc] [Jd]",
    ).replace("Board [2c 3d 4h 5s 9c]", "Board 1 [2c 3d 4h 5s 9c]\nBoard 2 [6c 7d 8h Tc Jd]")
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.gametype["split"]
    assert hand.runItTimes == 2
    assert hand.board["FLOP1"] == ["2c", "3d", "4h"]
    assert hand.board["FLOP2"] == ["6c", "7d", "8h"]
    assert hand.totalpot == 28
    assert dict(hand.collectees) == {"Alpha": 24, "Beta": 4}


def test_clubgg_ante_bomb_pot_has_no_preflop_betting(legacy_config):
    source = omaha_side_pot("ClubGG", 5).replace("Alpha ($8.00", "Alpha ($10.00")
    source = source.replace(
        "Beta: posts small blind $0.05\nGamma: posts big blind $0.10",
        "Alpha: posts the ante $10.00\nBeta: posts the ante $10.00\nGamma: posts the ante $10.00",
    ).replace(
        "Alpha: raises $7.90 to $8.00 and is all-in\n"
        "Beta: raises $2.00 to $10.00 and is all-in\nGamma: calls $9.90 and is all-in\n", "",
    )
    source = source.replace("Alpha collected $24.00", "Alpha collected $15.00")
    source = source.replace("Beta collected $4.00", "Beta collected $15.00")
    source = source.replace("Total pot $28.00 Main pot $24.00. Side pot $4.00.", "Total pot $30.00")
    source = source.replace("($24.00)", "($15.00)").replace("($4.00)", "($15.00)")
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.totalpot == 30
    assert dict(hand.collectees) == {"Alpha": 15, "Beta": 15}
    assert not hand.actions.get("PREFLOP")
