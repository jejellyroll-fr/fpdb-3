from decimal import Decimal
from pathlib import Path

import pytest
from test_fpdb3_parser_regressions import Winning, parse
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.financial_diagnostic import diagnose_financial_hand
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPoker.base import iPoker
from tests.helpers.analytics_golden import build_config

WPN = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winning/Flop/PLO8-6max-USD-40-80-201610.disconnected.allin.HH00000000 G0.txt"
)


def stored_boards(db, hand_id):
    rows = db.connection.execute(
        "SELECT p.name, hp.boardId, SUM(hp.collected) FROM HandsPots hp "
        "JOIN Players p ON p.id=hp.playerId WHERE hp.handId=? "
        "GROUP BY p.name, hp.boardId ORDER BY p.name, hp.boardId",
        (hand_id,),
    ).fetchall()
    result = {}
    for name, board, amount in rows:
        assert board in (1, 2)
        result.setdefault(name, [Decimal(0), Decimal(0)])[board - 1] = Decimal(amount) / 100
    return result


@pytest.mark.parametrize("room", ["WinningPoker", "iPoker"])
def test_diagnostic_separates_parsed_and_reopened_evidence(tmp_path, room):
    source = WPN.read_text(encoding="utf-8") if room == "WinningPoker" else RIT_FILE
    path = tmp_path / ("HH20161002 G741631166.txt" if room == "WinningPoker" else "session.xml")
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    if room == "WinningPoker":
        parsed = parse(Winning, source)
    else:
        parser = iPoker(config, in_path=str(path), autostart=False)
        parsed = parser.processHand(parser.allHandsAsList()[0])
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), room)
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        stored = hand_factory(hid, config, db)
        assert stored is not None
        stored.assembleHand()
        boards = stored_boards(db, hid) if room == "iPoker" else None
        result = diagnose_financial_hand(room, source, parsed, stored=stored, stored_board_awards=boards)
        assert result.stored is not None
        assert result.parsed.ledger.status == "totals_balanced"
        assert result.parsed.native.status == ("balanced" if room == "WinningPoker" else "totals_balanced")
        assert result.stored.ledger.status == "totals_balanced"
        assert result.stored.native.status == result.parsed.native.status
        if room == "iPoker":
            without_boards = diagnose_financial_hand(room, source, parsed, stored=stored)
            assert without_boards.stored is not None
            assert without_boards.stored.native.reason == "missing_board_awards"
            db.connection.execute(
                "UPDATE HandsPots SET collected=collected-1 WHERE id=("
                "SELECT MIN(hp.id) FROM HandsPots hp JOIN Players p ON p.id=hp.playerId "
                "WHERE hp.handId=? AND hp.boardId=1 AND p.name=? AND hp.collected>0)",
                (hid, "opp_seat3"),
            )
            changed = diagnose_financial_hand(
                room, source, parsed, stored=stored, stored_board_awards=stored_boards(db, hid)
            )
            assert changed.stored is not None
            assert changed.parsed.native.status == "totals_balanced"
            assert changed.stored.native.status == "conflicting"
            assert [(seat, field) for seat, field, _, _ in changed.stored.native.differences] == [(3, "board1")]
        assert diagnose_financial_hand(room, source, parsed).stored is None
    finally:
        db.close_connection()


def test_native_disagreement_does_not_change_internal_ledger():
    source = WPN.read_text(encoding="utf-8")
    parsed = parse(Winning, source)
    result = diagnose_financial_hand("WinningPoker", source.replace("Collects: 198.50", "Collects: 198.51"), parsed)
    assert result.parsed.native.status == "conflicting"
    assert result.parsed.ledger.status == "totals_balanced"
    assert diagnose_financial_hand("Other", source, parsed).parsed.native.status == "unsupported"
