"""Lowball ranking survives SQL reload and an unavailable external evaluator."""

from pathlib import Path

from fpdb_3_legacy import derived_stats_allin
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config
from tests.helpers.declared_history import NATIVE_POKERSTARS

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/triple_draw.txt"


def _snapshot(folder, source):
    folder.mkdir()
    config = build_config(folder, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
        assert importer.runImport()[0] == 1
    finally:
        importer.close()

    db = Database(config)
    cursor = db.get_cursor()
    try:
        def rows(sql):
            cursor.execute(sql)
            return sorted(tuple(row) for row in cursor.fetchall())

        stove = rows("""SELECT p.name, s.streetId, s.boardId, s.hiLo, s.rankId, s.value, s.cards
                        FROM HandsStove s JOIN Players p ON p.id = s.playerId""")
        money = rows("""SELECT p.name, hp.totalProfit, hp.rake, hp.handString
                        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId""")
        pots = rows("""SELECT p.name, s.potId, s.boardId, s.hiLo, s.pot, s.collected, s.rake
                       FROM HandsPots s JOIN Players p ON p.id = s.playerId""")
        hand_money = rows("SELECT finalPot FROM Hands")
        cursor.execute("SELECT id FROM Hands")
        ((hand_id,),) = cursor.fetchall()
        hand = hand_factory(hand_id, config, db)
        hand.prepInsert(db)
        hand.assembleHand()
        rebuilt = sorted(tuple(row[1:8]) for row in hand.handsstove)
        cursor.execute("SELECT playerId, streetId, boardId, hiLo, rankId, value, cards FROM HandsStove")
        stored = sorted(tuple(row) for row in cursor.fetchall())
        assert rebuilt == stored
        return stove, money, pots, hand_money
    finally:
        cursor.close()
        db.disconnect()


def test_unrestricted_lowball_sql_without_external_engine(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.txt"
    source.write_text(FIXTURE.read_text(encoding="utf-8").replace("35839001292", "98000001581", 1),
                      encoding="utf-8")
    enabled = _snapshot(tmp_path / "enabled", source)
    monkeypatch.setattr(derived_stats_allin, "pokereval", None)
    disabled = _snapshot(tmp_path / "disabled", source)
    assert enabled == disabled
    stove, money, pots, hand_money = disabled
    assert any(row[3] == "l" and row[5] > 0 for row in stove)
    assert hand_money == [(211,)]
    assert sum(row[1] for row in money) == -10
    assert sum(row[2] for row in money) == 10
    assert pots == []  # This single-pot history has no separate pot layers.
