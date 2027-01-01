"""Verify KingsClub variant identity and runout after SQL reload."""

import os
import tempfile
from contextlib import ExitStack
from io import StringIO
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiReplayer import TableState
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.test_atomic_hand_admission_2166 import counts
from tests.test_kingsclub_drawmaha_2140 import HISTORY
from tests.test_kingsclub_super_stud_2143 import SUPER


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_KINGS_VARIANT_ENGINES", "").split(","))])
def variant_db(request, legacy_config):
    with ExitStack() as stack:
        if request.param != "sqlite":
            from tools.wave9_database_parity import _server

            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-kings-variant-", dir="/tmp"))
            params = stack.enter_context(_server(request.param, Path(directory), None))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        yield db


def import_file(config, db, path):
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(path), "KingsClub")
        return importer.runImport()
    finally:
        importer.database = None
        importer.close()


@pytest.mark.parametrize(
    ("source", "category", "profits"),
    [
        (HISTORY.format(game="Drawmaha"), "drawmaha_high", {"Alpha": 13875, "Beta": -14025}),
        (HISTORY.format(game="2-7 Drawmaha"), "drawmaha", {"Alpha": 13875, "Beta": -14025}),
        (HISTORY.format(game="Captain"), "drawmaha_captain", {"Alpha": 13875, "Beta": -14025}),
        (SUPER, "sstudhilo", {"Alpha": 59500, "Bravo": -37500, "Charlie": -7500, "Delta": -7500, "Echo": -7500}),
    ],
    ids=["drawmaha", "2-7-drawmaha", "captain", "super-stud"],
)
def test_variant_persistence(variant_db, legacy_config, tmp_path, source, category, profits):
    path = tmp_path / "synthetic.txt"
    path.write_text(source, encoding="utf-8")
    conflict = tmp_path / "conflict.txt"
    conflict.write_text(source.replace("Alpha", "Other"), encoding="utf-8")
    assert import_file(legacy_config, variant_db, path)[:2] == (1, 0)
    variant_db.commit()
    before = counts(variant_db)
    assert before["Hands"] == 1
    fresh = Database(legacy_config)
    try:
        cursor = fresh.get_cursor()
        try:
            cursor.execute("SELECT id FROM Hands")
            (hand_id,) = cursor.fetchone()
            cursor.execute("SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId")
            actual_profits = dict(cursor.fetchall())
        finally:
            cursor.close()
        assert actual_profits == profits
        hand = hand_factory(hand_id, legacy_config, fresh)
        assert hand.gametype["category"] == category
        if category == "sstudhilo":
            assert hand.superStudDeals["Alpha"] == ["2c", "3c", "4c", "5c", "6c"]
            assert hand.superStudSelections["Bravo"] == ["0x", "0x", "7d"]
            assert hand.superStudShows["Bravo"] == ["0x", "0x", "7d", "Qh", "Ah"]
            assert not hand.actions["SIXTH"] and not hand.actions["SEVENTH"]
        else:
            state = TableState(hand)
            for street in hand.allStreets:
                state.startPhase(street)
            assert [card for street in ("FLOP", "TURN", "RIVER") for card in state.board[street]] == [
                "Kc",
                "9d",
                "7h",
                "Td",
                "Jc",
            ]
        output = StringIO()
        hand.writeHand(output)
        label = {
            "sstudhilo": "Super Stud Hi-Lo",
            "drawmaha_high": "Drawmaha Limit",
            "drawmaha": "2-7 Drawmaha Limit",
            "drawmaha_captain": "Captain Limit",
        }[category]
        assert label in output.getvalue()
        fresh.rebuild_cache(None, None, "HudCache")
        assert import_file(legacy_config, fresh, path)[:2] == (0, 1)
        assert counts(fresh) == before
        assert import_file(legacy_config, fresh, conflict)[0] == 0
        assert counts(fresh) == before
    finally:
        fresh.disconnect()


def test_existing_game_category_column_is_widened(variant_db, legacy_config, tmp_path):
    from fpdb_3_legacy.database_migrations import GAMETYPE_CATEGORY_WIDTH

    path = tmp_path / "existing.txt"
    path.write_text(HISTORY.format(game="2-7 Drawmaha"), encoding="utf-8")
    assert import_file(legacy_config, variant_db, path)[:2] == (1, 0)
    if variant_db.backend != variant_db.SQLITE:
        cursor = variant_db.get_cursor()
        try:
            if variant_db.backend == variant_db.MYSQL_INNODB:
                cursor.execute("ALTER TABLE Gametypes MODIFY category VARCHAR(10) NOT NULL")
            else:
                cursor.execute("ALTER TABLE Gametypes ALTER COLUMN category TYPE VARCHAR(10)")
            variant_db.commit()
        finally:
            cursor.close()
        assert variant_db._column_character_length("Gametypes", "category") == 10
    reopened = Database(legacy_config)
    try:
        reopened._ensure_gametype_category_width()
        if reopened.backend != reopened.SQLITE:
            assert reopened._column_character_length("Gametypes", "category") >= GAMETYPE_CATEGORY_WIDTH
        cursor = reopened.get_cursor()
        try:
            cursor.execute("SELECT category FROM Gametypes")
            assert list(cursor.fetchall()) == [("drawmaha",)]
        finally:
            cursor.close()
    finally:
        reopened.disconnect()
