"""Local-first pushes preserve synthetic hand facts across database engines."""

from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.local_first_sync import LocalFirstSync
from tests.helpers import analytics_golden as golden
from tests.test_stars_room_boundaries_2163 import history
from tests.test_study_provenance_2164 import study_db


def assert_facts_match(local, server):
    for query in (
        "SELECT boardId, boardcard1, boardcard2, boardcard3, boardcard4, boardcard5 FROM Boards",
        "SELECT boardId, street, cardCount, textureMask FROM BoardFeatures",
        "SELECT p.name, a.street, a.actionId, a.actionType, a.amount FROM HandsActions a JOIN Players p ON p.id=a.playerId",
        "SELECT p.name, s.actionNo, s.street, s.response FROM HandsSituations s JOIN Players p ON p.id=s.playerId",
        "SELECT p.name, x.potId, x.collected FROM HandsPots x JOIN Players p ON p.id=x.playerId",
        "SELECT p.name, x.rankId, x.value FROM HandsStove x JOIN Players p ON p.id=x.playerId",
        "SELECT p.name, x.combo, x.cards FROM HandsShowdown x JOIN Players p ON p.id=x.playerId",
        "SELECT p.name, x.amount, x.fee FROM HandsCashout x JOIN Players p ON p.id=x.playerId",
        "SELECT p.name, x.actionNo, x.street FROM HandStates x JOIN Players p ON p.id=x.playerId",
    ):
        left, right = local.get_cursor(), server.get_cursor()
        try:
            left.execute(query)
            right.execute(query)
            expected, actual = left.fetchall(), right.fetchall()
            assert expected, query
            assert sorted(expected, key=repr) == sorted(actual, key=repr)
        finally:
            left.close()
            right.close()


def add_extra_facts(local):
    cursor = local.get_cursor()
    try:
        cursor.execute("SELECT handId, playerId FROM HandsPlayers ORDER BY playerId")
        hand_id, player_id = cursor.fetchone()
        cursor.execute(
            "INSERT INTO Boards (handId, boardId, boardcard1, boardcard2, boardcard3) VALUES (?, 2, 1, 15, 29)",
            (hand_id,),
        )
        for statement in (
            "INSERT INTO HandsPots (handId, playerId, potId, hiLo, collected) VALUES (?, ?, 1, 'h', 20)",
            "INSERT INTO HandsStove (handId, playerId, hiLo, rankId, value) VALUES (?, ?, 'h', 1, 10)",
            "INSERT INTO HandsShowdown (handId, playerId, combo, cards) VALUES (?, ?, 'pair', 'AsKs')",
            "INSERT INTO HandsCashout (handId, playerId, amount, fee) VALUES (?, ?, 5, 1)",
            "INSERT INTO HandStates (handId, playerId, actionNo, street) VALUES (?, ?, 1, 1)",
        ):
            cursor.execute(statement, (hand_id, player_id))
        local.commit()
    finally:
        cursor.close()


def test_push_preserves_board_and_decision_facts(study_db, legacy_config, tmp_path, monkeypatch):
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    params = config.get_db_parameters()
    params.update(
        {"db-server": "sqlite", "db-backend": 4, "db-databaseName": str(tmp_path / "local.sqlite3"), "db-path": ""}
    )
    config.get_db_parameters = lambda: params
    local = Database(config)
    local.recreate_tables()
    sync = LocalFirstSync(local, lambda: Database(legacy_config), local_db_path=local.db_path)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = local
    importer._local_first_sync = sync
    monkeypatch.setattr(sync, "start", lambda: None)
    source = tmp_path / "synthetic.txt"
    text = (
        history("PokerStars", 5101)
        .replace(
            "Aster: folds\nUncalled bet ($0.05) returned to Beryl\nBeryl collected $0.10 from pot\n",
            "Aster: calls $0.05\nBeryl: checks\n*** FLOP *** [2c 3d 4h]\n"
            "Beryl: checks\nAster: bets $0.10\nBeryl: folds\n"
            "Uncalled bet ($0.10) returned to Aster\nAster collected $0.20 from pot\n",
        )
        .replace("Total pot $0.10", "Total pot $0.20")
        .replace(
            "Seat 1: Aster folded before Flop\nSeat 2: Beryl collected ($0.10)",
            "Seat 1: Aster collected ($0.20)\nSeat 2: Beryl folded on the Flop",
        )
    )
    source.write_text(text, encoding="utf-8")
    try:
        assert importer.addImportFile(
            str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        )
        assert importer.runImport()[0] == 1
        # Cover optional fact tables as well as facts produced by the parser.
        add_extra_facts(local)
        assert sync.push_once() == 1
        assert sync.push_once() == 0
        assert_facts_match(local, study_db)
        # A retry after a lost acknowledgement must not duplicate child rows.
        sync._own_conn.execute("UPDATE fpdb_sync_outbox SET pushed=0")
        sync._own_conn.commit()
        assert sync.push_once() == 1
        assert_facts_match(local, study_db)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 1
        cursor.close()
    finally:
        importer._local_first_sync = None
        importer.database = None
        importer.close()
        sync.stop()
        local.disconnect()


__all__ = ['study_db']
