"""Verify the Winamax Stud8 fold ledger across storage and its consumers."""

import re
from pathlib import Path

import pytest
from test_financial_cross_format_1447 import cents, check_profit_mutation, check_replay, check_report_and_cache

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/7-StudHL-6max-EUR-25-50-201611._8games_.txt"
)


def check_native_source(source):
    # The source posts 5 each, then both commit 10 + 25 + 50.
    # The final 50 is unmatched. The two 114 awards include that return.
    seats = {name: int(seat) for seat, name in re.findall(r"^Seat (\d+): (.+?) \([\d.]+€\)$", source, re.M)}
    lines = re.findall(r"^(.+?) collected ([\d.]+)€ from pot\((HI|LO)\)$", source, re.M)
    assert [(seats[name], cents(amount), side) for name, amount, side in lines] == [(2, 11400, "HI"), (2, 11400, "LO")]
    assert "Total pot 228€ | Rake 2€" in source
    assert "bets 50€" in source and "folds" in source


def check_ordered_actions(restored, names):
    actions = [
        (
            street,
            [(names[a[0]], a[1], cents(a[2]) if len(a) > 2 else None) for a in restored.actions.get(street, [])],
        )
        for street in restored.actionStreets
    ]
    assert actions == [
        ("BLINDSANTES", [(1, "ante", 500), (2, "ante", 500)]),
        ("THIRD", [(1, "bringin", 1000), (2, "calls", 1000)]),
        ("FOURTH", [(2, "checks", None), (1, "bets", 2500), (2, "calls", 2500)]),
        ("FIFTH", [(2, "checks", None), (1, "bets", 5000), (2, "calls", 5000)]),
        ("SIXTH", [(2, "checks", None), (1, "checks", None)]),
        ("SEVENTH", [(2, "bets", 5000), (1, "folds", None)]),
    ]


def check_award_mutation(db, hid, check):
    # A cent moved between seats must fail even when total awards agree.
    update = "UPDATE HandsPlayers SET winnings=winnings+? WHERE handId=? AND seatNo=?"
    db.connection.execute(update, (1, hid, 1))
    db.connection.execute(update, (-1, hid, 2))
    try:
        with pytest.raises(AssertionError):
            check()
    finally:
        db.connection.execute(update, (-1, hid, 1))
        db.connection.execute(update, (1, hid, 2))


def test_native_stud_fold_survives_storage_and_replay(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    check_native_source(source)

    path = tmp_path / "winamax-stud.txt"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "Winamax")
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()

    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()

        def check():
            seats = db.connection.execute(
                "SELECT seatNo, committed, winnings, totalProfit FROM HandsPlayers WHERE handId=? ORDER BY seatNo",
                (hid,),
            ).fetchall()
            assert seats == [(1, 8500, 0, -9000), (2, 8500, 17800, 8800)]
            assert db.connection.execute("SELECT finalPot FROM Hands WHERE id=?", (hid,)).fetchone() == (18000,)
            awards = db.connection.execute(
                "SELECT p.seatNo, SUM(hp.collected) FROM HandsPots hp JOIN HandsPlayers p "
                "ON p.handId=hp.handId AND p.playerId=hp.playerId WHERE hp.handId=? GROUP BY p.seatNo",
                (hid,),
            ).fetchall()
            # An uncontested fold has no stored showdown-pot rows. The
            # economic award is preserved in HandsPlayers above.
            assert awards == []
            restored = hand_factory(hid, config, db)
            assert restored is not None
            restored.assembleHand()
            names = {name: seat for seat, name, *_ in restored.players}
            assert {names[name]: cents(amount) for name, amount in restored.pot.common.items()} == {1: 500, 2: 500}
            check_ordered_actions(restored, names)
            assert {names[name]: cents(amount) for name, amount in restored.pot.returned.items() if amount} == {2: 5000}
            assert {names[name]: cents(amount) for name, amount in restored.collectees.items() if amount} == {2: 17800}
            assert cents(restored.rake) == 200
            check_report_and_cache(
                db, {seat: name for name, seat in names.items()}, {1: (9000, 0, -9000), 2: (9000, 17800, 8800)}
            )
            check_replay(restored)

        check()
        db.rebuild_cache(None, None, "HudCache")
        check()
        check_award_mutation(db, hid, check)
        check_profit_mutation(db, hid, [1, 2])
        check()
    finally:
        db.close_connection()
