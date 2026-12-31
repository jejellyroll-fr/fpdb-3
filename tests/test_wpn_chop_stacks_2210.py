"""Certify legacy WPN seat stacks with repeated chop markers."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_fpdb3_parser_regressions import WINNING, Winning, parse

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.helpers.disposable_repair_sql import open_disposable_server
from tests.test_atomic_hand_admission_2166 import counts

ROOT = Path(__file__).resolve().parents[1]


def history(suffixes=0, name="Blue", stack="2.10", number="9000123"):
    # WINNING is a synthetic, independently written legacy history.
    return (WINNING.replace("9000123", number).replace("Blue", name)
            .replace(f"Seat 1: {name} (5.00).", f"Seat 1: {name} ({stack})" + " (chop is on)" * suffixes + "."))


@pytest.mark.parametrize("name", ["Blue", "Blue (123)"])
@pytest.mark.parametrize("suffixes", [0, 1, 2])
def test_legacy_chop_preserves_seat_name_and_depth(name, suffixes):
    hand = parse(Winning, history(suffixes, name))
    assert [(p[0], p[1], Decimal(p[2])) for p in hand.players] == [
        (1, name, Decimal("2.10")), (2, "Green", Decimal("4.10")),
        (3, "Hero", Decimal("8.80")), (4, "Red", Decimal("4.00")), (5, "Gold", Decimal("6.00")),
    ]
    stats = DerivedStats()
    stats.getStats(hand)
    assert (stats.handsplayers[name]["startCash"], stats.handsplayers[name]["effStack"]) == (210, 210)
    assert hand.actions["PREFLOP"][0][0] == name


def test_unknown_stack_is_rejected_and_explicit_zero_is_preserved():
    reader = Winning.__new__(Winning)
    captured = []
    hand = SimpleNamespace(handText="Seat 1: Blue (0.00) (chop is on).\n------ Summary ------",
                           addPlayer=lambda *args: captured.append(args))
    reader._readPlayerStacks1(hand)
    assert captured == [(1, "Blue", "0.00")]
    hand.handText = "Seat 1: Blue (unknown) (chop is on).\n------ Summary ------"
    with pytest.raises(FpdbHandPartial, match="seat stack"):
        reader._readPlayerStacks1(hand)
    assert len(captured) == 1


def _certify(tmp_path, config, db):
    path = tmp_path / "HH20160510 G9000123.txt"

    def run(source):
        path.write_text(source, encoding="utf-8")
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            assert importer.addImportFile(str(path), "WinningPoker")
            return importer.runImport()
        finally:
            importer.close()

    assert run(history(1))[0] == 1
    def row_counts():
        result = counts(db)
        db.rollback()
        return result

    before = row_counts()

    def check_seats(connection):
        cursor = connection.get_cursor()
        cursor.execute("SELECT hp.seatNo, p.name, hp.startCash, hp.effStack FROM HandsPlayers hp "
                       "JOIN Players p ON p.id=hp.playerId ORDER BY hp.seatNo")
        rows = cursor.fetchall()
        connection.rollback()
        assert [(seat, name, cash) for seat, name, cash, _ in rows] == [
            (1, "Blue", 210), (2, "Green", 410), (3, "Hero", 880), (4, "Red", 400), (5, "Gold", 600),
        ]
        assert rows[0][3] == 210

    check_seats(db)
    fresh = Database(config)
    try:
        check_seats(fresh)
        cursor = fresh.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        [(hand_id,)] = cursor.fetchall()
        restored = hand_factory(hand_id, config, fresh)
        restored.assembleHand()
        assert (restored.handsplayers["Blue"]["startCash"], restored.handsplayers["Blue"]["effStack"]) == (210, 210)
    finally:
        fresh.disconnect()
    for suffixes in (0, 1, 2):
        assert run(history(suffixes))[:2] == (0, 1)
        assert row_counts() == before
        check_seats(db)
    conflict = run(history(2, stack="2.11"))
    assert conflict[0] == 0 and conflict[2] == 1
    assert row_counts() == before
    check_seats(db)


def test_sqlite_import_reload_and_retry(tmp_path):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    db = Database(config)
    try:
        db.recreate_tables()
        _certify(tmp_path, config, db)
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ["postgresql", "mysql84", "mariadb"])
def test_server_import_reload_and_retry(tmp_path, backend):
    config, db = open_disposable_server(tmp_path, backend, ROOT)
    try:
        db.recreate_tables()
        _certify(tmp_path, config, db)
    finally:
        try:
            db.drop_tables()
        finally:
            db.disconnect()
