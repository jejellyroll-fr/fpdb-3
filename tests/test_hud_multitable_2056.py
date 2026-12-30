"""A disposable multi-table worker keeps importing after a simulated HUD exit."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtCore import Qt

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiAutoImport import AutoImportThread
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden
from tests.helpers.stake_hands import cash_hand


def test_multitable_import_continues_after_hud_exit(qapp, tmp_path):
    assert qapp is not None
    config = golden.build_config(tmp_path, config_file=Path(__file__).parents[1] / "HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    importer.caller = SimpleNamespace(addText=lambda *_args: None)
    importer.setCallHud(False)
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

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # nosec B603
    try:
        for table, path in enumerate(paths, 1):
            path.write_text(hand(9100000000 + table, table), encoding="utf-8")
            assert importer.addImportFile(str(path), "PokerStars", live=True)
        # The first scan registers newly observed files for the next cycle.
        cycle()
        cycle()
        assert rows() == [("Table 1", 1, 1), ("Table 2", 1, 1)]
        child.kill()
        child.wait(timeout=5)
        for table, path in enumerate(paths, 1):
            with path.open("a", encoding="utf-8") as stream:
                stream.write("\n\n" + hand(9100000010 + table, table))
        cycle()
        assert rows() == [("Table 1", 2, 2), ("Table 2", 2, 2)]
        cycle()
        assert rows() == [("Table 1", 2, 2), ("Table 2", 2, 2)]
        cursor = db.get_cursor()
        cursor.execute("SELECT COUNT(DISTINCT handId) FROM HandsPlayers")
        assert cursor.fetchone()[0] == 4
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)
        db.disconnect()
