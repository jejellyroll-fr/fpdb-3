"""A disposable multi-table worker keeps importing after a simulated HUD exit."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiAutoImport import AutoImportThread
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import NATIVE_POKERSTARS
from tests.helpers.stake_hands import cash_hand

pytestmark = pytest.mark.qt


def test_multitable_import_continues_after_hud_exit(qapp, tmp_path):
    assert qapp is not None
    config = golden.build_config(tmp_path, config_file=Path(__file__).parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.caller = SimpleNamespace(addText=lambda *_args: None)
    class HudSender:
        def __init__(self):
            self.alive = True
            self.sent = []
            self.failed = []

        def send_hand_id(self, hand_id):
            if not self.alive:
                self.failed.append(hand_id)
                raise OSError("HUD exited")
            self.sent.append(hand_id)

    sender = HudSender()
    importer.zmq_sender = sender
    importer.setCallHud(True)
    paths = [tmp_path / f"table-{n}.txt" for n in (1, 2)]

    def hand(number, table):
        return cash_hand(number, "nl", "0.50", "1.00").replace("Test Table", f"Table {table}")

    def cycle():
        errors = []
        worker = AutoImportThread(importer)
        worker.error.connect(errors.append, Qt.ConnectionType.DirectConnection)
        worker.db_offline.connect(lambda: errors.append("offline"), Qt.ConnectionType.DirectConnection)
        worker.start()
        assert worker.wait(10_000)
        assert not errors

    def rows():
        cursor = db.get_cursor()
        cursor.execute("SELECT tableName, COUNT(*), COUNT(DISTINCT siteHandNo) FROM Hands GROUP BY tableName")
        return sorted(tuple(row) for row in cursor.fetchall())

    try:
        for table, path in enumerate(paths, 1):
            path.write_text(hand(9100000000 + table, table), encoding="utf-8")
            assert importer.addImportFile(str(path), "PokerStars", live=True, source_declaration=NATIVE_POKERSTARS)
        # The first scan registers newly observed files for the next cycle.
        cycle()
        cycle()
        assert rows() == [("Table 1", 1, 1), ("Table 2", 1, 1)]
        assert len(sender.sent) == 2
        sender.alive = False
        for table, path in enumerate(paths, 1):
            with path.open("a", encoding="utf-8") as stream:
                stream.write("\n\n" + hand(9100000010 + table, table))
        cycle()
        assert rows() == [("Table 1", 2, 2), ("Table 2", 2, 2)]
        assert len(sender.failed) == 2
        cycle()
        assert rows() == [("Table 1", 2, 2), ("Table 2", 2, 2)]
        cursor = db.get_cursor()
        cursor.execute("SELECT COUNT(DISTINCT handId) FROM HandsPlayers")
        assert cursor.fetchone()[0] == 4
    finally:
        db.disconnect()
