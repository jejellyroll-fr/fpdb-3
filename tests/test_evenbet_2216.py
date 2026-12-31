"""Synthetic EvenBet exports and GG controls."""

import os
import re
import tempfile
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.evenbet_rooms import EVENBET_ROOMS, normalize_evenbet
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


def export(room, number=9001):
    source = history(room, number).replace(" USD)", ")")
    return re.sub(r"\$(\d+(?:\.\d+)?)", r"\1 $", source)


@pytest.mark.parametrize("room", EVENBET_ROOMS)
def test_named_skin_and_explicit_declaration(legacy_config, room):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(export(room))
    assert (hand.sitename, hand.siteId) == (room, EVENBET_ROOMS[room])
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert not hand.source_provenance.resolved
    assert hand.gametype["currency"] == ("COP" if room == "BetPlay" else "USD")
    parser.source_declaration = SourceDeclaration(room, SourceKind.NATIVE)
    generic = parser.processHand(export("Poker", 9002))
    assert generic.source_provenance.resolved
    assert generic.source_provenance.network == "EvenBet"
    assert generic.sitename == room
    other = next(name for name in EVENBET_ROOMS if name != room)
    with pytest.raises(FpdbParseError):
        parser.processHand(export(other, 9003))


def test_generic_header_never_proves_evenbet_or_gg(legacy_config):
    source = export("Poker")
    assert normalize_evenbet(source)[1] is None
    with pytest.raises(FpdbParseError, match="Ambiguous"):
        GGPoker(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    gg_source = history("Poker", 9004)
    gg = GGPoker(
        legacy_config, in_path="synthetic.txt", autostart=False,
        source_declaration=SourceDeclaration("GGPoker", SourceKind.NATIVE),
    ).processHand(gg_source)
    assert gg.source_provenance.resolved and gg.sitename == "GGPoker"


def test_betplay_tournament_buyin_does_not_change_chip_currency(legacy_config):
    source = re.sub(r"\$(\d+(?:\.\d+)?)", lambda m: str(Decimal(m[1]) * 100), history("BetPlay", 9022))
    source = source.replace(
        "Hold'em No Limit (5.00/10.00 USD)",
        "Tournament #123456789, $5.50+$0.50 USD Hold'em No Limit - Level I (5/10)",
    )
    normalized, _room = normalize_evenbet(source)
    assert "(5/10 COP)" not in normalized
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.gametype["currency"] == "T$"


def test_named_evenbet_files_are_rejected_for_live_import(evenbet_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = evenbet_db
    try:
        for room in EVENBET_ROOMS:
            path = tmp_path / f"{room}.txt"
            path.write_text(export(room), encoding="utf-8")
            assert not importer.addImportFile(str(path), live=True), room
            assert importer.addImportFile(str(path)), room
    finally:
        importer.database = None
        importer.close()


def test_origin_preview_handles_generic_declarations(legacy_config):
    from fpdb_3_legacy.import_origin_preview import PreviewStatus, preview_stars_origins

    source = export("Poker")
    ambiguous = preview_stars_origins(source, legacy_config)
    declared = preview_stars_origins(source, legacy_config, SourceDeclaration("BetPlay", SourceKind.NATIVE))
    assert ambiguous.hands[0].status == PreviewStatus.AMBIGUOUS
    assert declared.hands[0].status == PreviewStatus.DECLARED
    gg = preview_stars_origins(history("Poker", 9004), legacy_config, SourceDeclaration("GGPoker", SourceKind.NATIVE))
    assert gg.hands[0].status == PreviewStatus.DECLARED


def test_gross_award_is_deducted_once_only_with_evidence(legacy_config):
    source = history("Weplay", 9005)
    source = source.replace("Uncalled bet ($0.05) returned to Beryl\n", "")
    source = source.replace("$0.10 from pot", "$0.15 from pot")
    source = source.replace("Total pot $0.10 | Rake $0.00", "Total pot $0.15 | Rake $0.01")
    source = source.replace("collected ($0.10)", "collected ($0.15)")
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.rake == Decimal("0.01")
    assert dict(hand.collectees) == {"Beryl": Decimal("0.14")}
    unchanged, room = normalize_evenbet(source, None)
    assert room == "Weplay"
    assert normalize_evenbet(unchanged, None)[0] == unchanged


def test_gross_split_without_rake_allocation_is_refused():
    source = (
        "Weplay Hand #9006: Hold'em No Limit ($1/$2 USD) - 2026/01/01 12:00:00 ET\n"
        "Alpha collected $2 from pot\nBeta collected $2 from pot\n"
        "*** SUMMARY ***\nTotal pot $4 | Rake $1\n"
    )
    from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

    with pytest.raises(FpdbHandPartial, match="rake allocation"):
        normalize_evenbet(source)


def test_walk_returns_only_unmatched_blind_and_normalizes_streets(legacy_config):
    source = history("1WinPoker", 9007)
    source = source.replace("Uncalled bet ($0.05) returned to Beryl\n", "")
    source = source.replace("$0.10 from pot", "$0.15 from pot")
    source = source.replace("Total pot $0.10", "Total pot $0.15").replace("collected ($0.10)", "collected ($0.15)")
    source = source.replace("*** HOLE CARDS ***", "HOLE CARDS").replace("*** SUMMARY ***", "SUMMARY")
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert hand.totalpot == Decimal("0.10")
    assert hand.pot.returned["Beryl"] == Decimal("0.05")
    assert dict(hand.collectees) == {"Beryl": Decimal("0.10")}


def test_conflicting_declared_namespace_is_refused(legacy_config):
    parser = PokerStars(
        legacy_config, in_path="synthetic.txt", autostart=False,
        source_declaration=SourceDeclaration("BetPlay", SourceKind.NATIVE, network="GGPoker"),
    )
    with pytest.raises(FpdbParseError, match="Conflicting"):
        parser.processHand(export("Poker"))


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_EVENBET_2216_ENGINES", "").split(","))])
def evenbet_db(request, legacy_config):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-evenbet-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def test_evenbet_import_restart_and_skin_ownership(evenbet_db, legacy_config, tmp_path):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.test_atomic_hand_admission_2166 import counts

    def run(db, name, source, room):
        path = tmp_path / name
        path.write_text(source)
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = db
        try:
            declaration = SourceDeclaration(room, SourceKind.NATIVE) if room else None
            assert importer.addImportFile(str(path), source_declaration=declaration)
            return importer.runImport()[:2]
        finally:
            importer.database = None
            importer.close()

    for room in ("BetPlay", "1WinPoker"):
        assert run(evenbet_db, room + ".txt", export("Poker"), room) == (1, 0)
    evenbet_db.commit()
    before = counts(evenbet_db)
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        cursor.execute(
            "SELECT s.name, g.currency, h.finalPot FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "JOIN Sites s ON s.id=g.siteId ORDER BY s.name"
        )
        assert list(cursor.fetchall()) == [("1WinPoker", "USD", 10), ("BetPlay", "COP", 10)]
        cursor.close()
        assert run(fresh, "retry.txt", export("Poker"), "BetPlay") == (0, 1)
        assert counts(fresh) == before
        conflict = export("Poker").replace("10.00 $ in chips", "11.00 $ in chips", 1)
        assert run(fresh, "conflict.txt", conflict, "BetPlay") == (0, 0)
        assert counts(fresh) == before
        tournament = history("Poker", 9010)
        tournament = re.sub(
            r"\$(\d+(?:\.\d+)?)", lambda m: str(Decimal(m[1]) * 100), tournament
        ).replace(
            "Hold'em No Limit (5.00/10.00 USD)",
            "Tournament #123456789, $5.50+$0.50 USD Hold'em No Limit - Level I (5/10)",
        )
        for room in ("BetPlay", "1WinPoker"):
            assert run(fresh, room + "-tour.txt", tournament, room) == (1, 0)
        cursor = fresh.get_cursor()
        cursor.execute(
            "SELECT s.name, t.siteTourneyNo FROM Tourneys t JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
            "JOIN Sites s ON s.id=tt.siteId ORDER BY s.name"
        )
        assert [(name, str(number)) for name, number in cursor.fetchall()] == [
            ("1WinPoker", "123456789"), ("BetPlay", "123456789"),
        ]
        cursor.close()
        assert run(fresh, "gg.txt", history("Poker", 9020), "GGPoker") == (1, 0)
        assert run(fresh, "gg-retry.txt", history("Poker", 9020), "GGPoker") == (0, 1)
        before_refusal = counts(fresh)
        assert run(fresh, "unknown.txt", export("Poker", 9021), None) == (0, 0)
        assert counts(fresh) == before_refusal
    finally:
        fresh.disconnect()
