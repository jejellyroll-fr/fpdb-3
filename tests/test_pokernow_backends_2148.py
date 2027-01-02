"""Reload scoped synthetic PokerNow sessions and replay on disposable SQL stores."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.replay_render import build_replay_model
from tests.helpers.analytics_golden import build_config
from tests.test_pokernow_import_2148 import write_csv

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_pokernow_sessions_survive_reconnect_and_replay(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-pokernow-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
            paths = [tmp_path / f"poker_now_log_pgl-session{n}.csv" for n in (1, 2)]
            for path in paths:
                write_csv(path)
            # Incremental imports, followed by a reversed duplicate of each source.
            for path, reverse, expected in (
                (paths[0], False, (1, 0)), (paths[1], False, (1, 0)),
                (paths[1], True, (0, 1)), (paths[0], True, (0, 1)),
            ):
                write_csv(path, reverse=reverse)
                importer = Importer(None, {"testData": False, "threads": 1}, config)
                importer.database.disconnect()
                importer.database = db
                importer.setCallHud(False)
                try:
                    assert importer.addImportFile(str(path), "auto")
                    result = importer.runImport()
                    assert result[:2] == expected
                    assert result[2:5] == (0, 0, 0)
                finally:
                    importer.database = None
                    importer.close()
        finally:
            db.disconnect()
        fresh = Database(config)
        stack.callback(fresh.disconnect)
        cursor = fresh.get_cursor()
        try:
            cursor.execute("SELECT id,siteHandNo FROM Hands ORDER BY id")
            rows = cursor.fetchall()
            assert len(rows) == 2 and rows[0][1] != rows[1][1]
            for hand_id, _ in rows:
                hand = hand_factory(hand_id, config, fresh)
                assert hand.sitename == "PokerNow" and hand.gametype["currency"] == "play"
                hand.calculate_net_collected()
                seats = {player[0]: player[1] for player in hand.players}
                assert hand.net_collected == {seats[1]: -1, seats[2]: 1}
                model = build_replay_model(hand, info="")
                assert [(step.actor, step.action) for step in model.steps if step.kind == "action"] == [
                    (seats[1], "small blind"), (seats[2], "big blind"), (seats[1], "folds"),
                ]
        finally:
            cursor.close()
