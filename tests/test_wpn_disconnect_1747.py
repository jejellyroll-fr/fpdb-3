"""Reconcile the public WPN disconnect against its independent seat summary."""

from decimal import Decimal
from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import Winning, parse
from test_pt4_database import FakeConn, export_database

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop"
    / "PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


def test_disconnected_amountless_action_uses_the_seat_summary():
    hand = parse(Winning, SOURCE.read_text(encoding="utf-8"))
    assert getattr(hand, "wpnDisconnectedPlayers", set()) == {"Player0"}
    assert hand.pot.committed["Player0"] == Decimal("80")
    assert (hand.totalpot, hand.totalcollected, hand.rake) == (Decimal("480"), Decimal("477"), Decimal("3"))
    assert hand.collectees["Player0"] == Decimal("198.50")
    assert sum(pot for pot, _players in hand.pot.pots) == Decimal("480")
    assert ("Player0", "calls", Decimal(0), True) in hand.actions["FLOP"]


def test_explicit_allin_keeps_its_amount():
    source = SOURCE.read_text(encoding="utf-8")
    source = source.replace("Player Player0 allin\n", "Player Player0 allin (40)\n")
    source = source.replace("Pot: 477.", "Pot: 517.").replace(
        "Bets: 80. Collects: 198.50. Wins: 118.50.",
        "Bets: 120. Collects: 238.50. Wins: 118.50.",
    )
    hand = parse(Winning, source)
    assert hand.pot.committed["Player0"] == Decimal("120")
    assert hand.collectees["Player0"] == Decimal("238.50")


def test_disconnected_allin_can_have_a_proven_call_or_short_stack():
    source = SOURCE.read_text(encoding="utf-8")
    for debit, stack in ((40, 1017), (15, 95)):
        variant = source.replace("Player0 (1017)", f"Player0 ({stack})")
        variant = variant.replace(
            "Bets: 80. Collects: 198.50. Wins: 118.50.",
            f"Bets: {80 + debit}. Collects: {198.50 + debit:.2f}. Wins: 118.50.",
        )
        hand = parse(Winning, variant)
        assert hand.pot.committed["Player0"] == Decimal(80 + debit)
        assert hand.stacks["Player0"] == Decimal(stack - 80 - debit)
        assert ("Player0", "calls", Decimal(debit), True) in hand.actions["FLOP"]


def test_disconnected_short_allin_accounts_for_pending_return():
    path = SOURCE.parent / "PLO8-6max-USD-3-6-201701.short.HH20170115 G31084891.txt"
    source = path.read_text(encoding="utf-8").replace(
        "Player Player2 allin (402.40)",
        "Player Player2 is disconnected and ALL IN.\nPlayer Player2 allin",
    )
    hand = parse(Winning, source)
    assert hand.pot.committed["Player2"] == Decimal("12")
    assert hand.stacks["Player2"] == Decimal("393.40")
    assert ("Player2", "raises", Decimal("393.40"), Decimal("405.40"), Decimal("9"), True) in hand.actions["PREFLOP"]


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("Bets: 80. Collects: 198.50. Wins: 118.50.", "Bets: 80."),
        ("Bets: 80. Collects: 198.50. Wins: 118.50.", "Bets: 80. Collects: 198.50. Wins: 118.49."),
        ("Bets: 80. Collects: 198.50. Wins: 118.50.", "Bets: 79. Collects: 198.50. Wins: 119.50."),
    ],
)
def test_unproven_disconnect_is_not_charged(before, after):
    source = SOURCE.read_text(encoding="utf-8").replace(before, after)
    with pytest.raises(FpdbHandPartial):
        parse(Winning, source)


def test_pt4_export_import_duplicate_and_reopen(tmp_path):
    source = SOURCE.read_text(encoding="utf-8")
    export = export_database(FakeConn(cash=[(1, "Yatahay Network", None, source)]), tmp_path / "export")
    [(path)] = list(Path(export.folder).rglob("*.txt"))
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()

    def run_import():
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(str(path), "WinningPoker")
            return importer.runImport()
        finally:
            importer.close()

    assert run_import()[0] == 1
    assert run_import()[:2] == (0, 1)
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        assert db.connection.execute(
            "SELECT SUM(pot), SUM(collected), SUM(rake) FROM HandsPots WHERE handId=?", (hid,)
        ).fetchone() == (48000, 47700, 300)
        expected = {"Hero": 0, "Player0": 11850, "Player1": 11850, "Player2": -8000, "Player3": -8000, "Player4": -8000}
        report = run_query(db, Query(metric="total_profit", group_by=("player",)))
        assert {row.group["player"]: row.value for row in report.rows} == expected
        db.rebuild_cache(None, None, "HudCache")
        restored = hand_factory(hid, config, db)
        assert (restored.totalpot, restored.rake) == (Decimal("480"), Decimal("3"))
    finally:
        db.close_connection()
