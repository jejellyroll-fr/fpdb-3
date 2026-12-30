"""Measure the synthetic desktop setup and first SQLite import in isolated profiles."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def prepare_profile(root: Path):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    root.mkdir()
    config_path = root / "config.xml"
    shutil.copy(ROOT / "HUD_config.xml", config_path)
    history = root / "hands"
    history.mkdir()
    shutil.copy(ROOT / "tests/fixtures/hands/pokerstars/holdem/cash_nl_6max.txt", history / "synthetic.txt")
    config = Config(file=str(config_path))
    db_path = str(root / "test.sqlite3")
    params = config.get_db_parameters()
    params.update(
        {
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-name": db_path,
            "db-user": "test",
            "db-password": "test",
            "db-backend": 4,
            "db-databaseName": db_path,
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    db = Database(config)
    db.recreate_tables()
    db.disconnect()
    return config, history


def run_case(root: Path, existing: bool, screenshots: Path | None) -> dict:
    from fpdb_3_legacy.desktop_setup import RoomSetup, save_rooms, save_setup_state
    from fpdb_3_legacy.GuiDesktopSetup import DesktopSetup, import_rooms

    config, history = prepare_profile(root)
    room = RoomSetup("PokerStars", "SyntheticHero", str(history))
    if existing:
        save_rooms(config, [room])
        save_setup_state(config, "complete")
    else:
        save_setup_state(config, "pending")
    start = time.monotonic()
    wizard = DesktopSetup(config, {}, detect_on_entry=False)
    wizard.show()
    wizard.next()
    corrections = 0
    if not existing:
        while wizard.table.rowCount():
            wizard.table.removeRow(0)
        wizard._add_room(room)
        corrections = 1
    if screenshots:
        screenshots.mkdir(parents=True, exist_ok=True)
        from PySide6.QtWidgets import QApplication

        QApplication.processEvents()
        wizard.grab().save(str(screenshots / f"{'existing' if existing else 'clean'}-rooms.png"))
    wizard.next()
    if wizard.currentId() != 2:
        raise RuntimeError("The setup wizard did not reach the import page")
    worker = SimpleNamespace(
        importer=None,
        cancelled=False,
        progress=SimpleNamespace(emit=lambda _value: None),
        detail=SimpleNamespace(emit=lambda _value: None),
    )
    try:
        result = import_rooms(worker, config, {"testData": False, "threads": 1}, wizard.rooms, None)
    finally:
        if worker.importer:
            worker.importer.close()
        wizard.close()
    elapsed = time.monotonic() - start
    return {
        "profile": "existing" if existing else "clean",
        "seconds_to_import": round(elapsed, 3),
        "manual_room_entries": corrections,
        "stored": result[0],
        "duplicates": result[1],
        "errors": result[4],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path, help="Optional directory for synthetic screenshots")
    args = parser.parse_args()
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix="fpdb-desktop-benchmark-") as temp:
        results = [
            run_case(Path(temp) / name, existing, args.screenshots)
            for name, existing in (("clean", False), ("existing", True))
        ]
    print(
        json.dumps(
            {
                "platform": platform.platform(),
                "qt_platform": app.platformName(),
                "headless": os.environ.get("QT_QPA_PLATFORM") == "offscreen",
                "results": results,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
