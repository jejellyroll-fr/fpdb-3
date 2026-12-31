"""Explicit room names retain their own identities in PokerStars-format imports."""

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, native_room_names
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.IdentifySite import IdentifySite
from fpdb_3_legacy.pokerstars_export import export_file
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


@pytest.mark.parametrize(("room", "site_id"), [("MPLPoker", 166), ("SupremaPoker", 167), ("888Poker", 169), ("Hive Poker", 170)])
def test_explicit_room_detection_and_import(tmp_path, legacy_config, importer, fresh_db, room, site_id):
    source = tmp_path / "synthetic.txt"
    source.write_text(history(room, 1001), encoding="utf-8")
    assert room in native_room_names()
    identifier = IdentifySite(legacy_config)
    identifier.processFile(str(source))
    assert identifier.get_fobj(str(source)).site.name == room

    parser = PokerStars(legacy_config, in_path=str(source), autostart=False)
    hand = parser.processHand(source.read_text())
    assert (hand.sitename, hand.siteId) == (room, site_id)
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    declaration = SourceDeclaration(room, SourceKind.NATIVE)
    assert importer.addImportFile(str(source), source_declaration=declaration)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute(
            "SELECT s.id, s.name FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId "
            "JOIN Sites s ON s.id = g.siteId WHERE h.siteHandNo = 1001"
        )
        assert cursor.fetchall() == [(site_id, room)]
    finally:
        cursor.close()


@pytest.mark.parametrize("room", ["MPLPoker", "SupremaPoker", "888Poker", "Hive Poker"])
def test_conflicting_declaration_is_refused(legacy_config, room):
    parser = PokerStars(
        legacy_config,
        in_path="synthetic.txt",
        autostart=False,
        source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE),
    )
    with pytest.raises(FpdbParseError, match="Conflicting"):
        parser.processHand(history(room, 1001))


@pytest.mark.parametrize("room", ["MPLPoker", "SupremaPoker", "888Poker", "Hive Poker"])
def test_export_retains_source_in_provenance(tmp_path, legacy_config, room):
    source = tmp_path / "source.txt"
    destination = tmp_path / "converted.txt"
    source.write_text(history(room, 1001), encoding="utf-8")
    manifest = export_file(source, destination, legacy_config)
    assert manifest["source_room"] == room
    assert len(manifest["hands"]) == 1
    assert destination.read_text(encoding="utf-8").startswith(("PokerStars Hand #", "PokerStars Game #"))
    assert destination.with_name(destination.name + ".provenance.json").is_file()


def test_existing_database_registers_sites_without_overwriting_conflicts(fresh_db):
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("DELETE FROM Sites WHERE id IN (166, 167)")
        fresh_db.commit()
        fresh_db.ensure_sites_rows()
        cursor.execute("SELECT id, name FROM Sites WHERE id IN (166, 167) ORDER BY id")
        assert cursor.fetchall() == [(166, "MPLPoker"), (167, "SupremaPoker")]
        cursor.execute("UPDATE Sites SET name = 'Existing site' WHERE id = 166")
        fresh_db.commit()
        with pytest.raises(ValueError, match="already assigned"):
            fresh_db.ensure_sites_rows()
        cursor.execute("SELECT name FROM Sites WHERE id = 166")
        assert cursor.fetchone() == ("Existing site",)
    finally:
        cursor.close()


def test_new_rooms_register_on_existing_database(fresh_db):
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("DELETE FROM Sites WHERE id IN (169, 170)")
        fresh_db.commit()
        fresh_db.ensure_sites_rows()
        cursor.execute("SELECT id, name FROM Sites WHERE id IN (169, 170) ORDER BY id")
        assert cursor.fetchall() == [(169, "888Poker"), (170, "Hive Poker")]
        cursor.execute("UPDATE Sites SET name = 'Other site' WHERE id = 170")
        fresh_db.commit()
        with pytest.raises(ValueError, match="already assigned"):
            fresh_db.ensure_sites_rows()
    finally:
        cursor.close()


def test_888_five_card_omaha(legacy_config):
    source = history("888Poker", 1001).replace("Hold'em No Limit", "5 Card Omaha Pot Limit")
    source = source.replace("[As Kc]", "[As Kc Qd Jh Ts]")
    hand = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(source)
    assert (hand.sitename, hand.gametype["category"]) == ("888Poker", "5_omahahi")


def test_equal_hand_numbers_keep_distinct_rooms(tmp_path, importer, fresh_db):
    path = tmp_path / "mixed.txt"
    path.write_text("\n".join(history(room, 1001) for room in ("888Poker", "Hive Poker")), encoding="utf-8")
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute(
            "SELECT s.name FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId "
            "JOIN Sites s ON s.id = g.siteId WHERE h.siteHandNo = 1001 ORDER BY s.name"
        )
        assert cursor.fetchall() == [("888Poker",), ("Hive Poker",)]
    finally:
        cursor.close()
