"""Source allocations and board identity survive import and reload."""

from decimal import Decimal

import pytest
from test_ipoker_run_it_twice import RIT_FILE

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.iPoker.base import iPoker
from tests.helpers.analytics_golden import build_config

FIRST = '<cards board="board1" type="River">S2</cards>'
SECOND = '<cards board="board2" type="River">HK</cards>'


@pytest.mark.parametrize("reverse", [False, True])
def test_native_run_identity_and_settlement(tmp_path, reverse):
    source = RIT_FILE
    if reverse:
        source = source.replace(FIRST, "TEMP").replace(SECOND, FIRST).replace("TEMP", SECOND)
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    parser = iPoker(config, in_path=str(path), autostart=False)
    hand = parser.processHand(parser.allHandsAsList()[0])
    assert hand.runItTimes == 2
    assert hand.board["FLOP"] == ["6s", "3h", "Tc"]
    assert hand.board["TURN"] == ["Jh"]
    assert (hand.board["RIVER1"], hand.board["RIVER2"]) == (["2s"], ["Kh"])
    assert (hand.totalpot, hand.rake) == (Decimal("916.24"), Decimal("2.50"))
    assert hand.collectees["opp_seat3"] == hand.collectees["opp_seat5"] == Decimal("456.87")

    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), "iPoker")
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        pots = db.connection.execute(
            "SELECT boardId, SUM(collected), SUM(rake) FROM HandsPots WHERE handId=? GROUP BY boardId ORDER BY boardId",
            (hid,),
        ).fetchall()
        assert pots == [(1, 45687, 125), (2, 45687, 125)]
        restored = hand_factory(hid, config, db)
        assert restored.runItTimes == 2
        assert (restored.board["RIVER1"], restored.board["RIVER2"]) == (["2s"], ["Kh"])
        assert len(db.get_board_cards(hid)) == 2
    finally:
        db.close_connection()


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (SECOND, '<cards board="board1" type="River">HK</cards>'),
        (SECOND, '<cards board="board3" type="River">HK</cards>'),
        (SECOND, '<cards board="board2" type="River">S6</cards>'),
        ('board2win="€456,87"', 'board2win="€456,86"'),
    ],
)
def test_invalid_native_board_evidence_is_rejected(tmp_path, before, after):
    source = RIT_FILE.replace(before, after)
    path = tmp_path / "session.xml"
    path.write_text(source, encoding="utf-8")
    parser = iPoker(build_config(tmp_path, config_file="HUD_config.xml.example"), in_path=str(path), autostart=False)
    with pytest.raises(FpdbParseError):
        parser.processHand(parser.allHandsAsList()[0])
