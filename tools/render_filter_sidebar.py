"""Render the filter sidebar at every density and width, for a human to look at (#951).

    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/render_filter_sidebar.py --out /tmp/filters

Uses a throwaway in-memory database and never touches the configuration. The pictures are for review, not
for comparison: fonts differ per platform, so the automated check is the geometry test
(tests/qt/test_filter_sidebar_layout_regression.py).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path(tempfile.gettempdir()) / "fpdb-filter-sidebar")
    args = parser.parse_args()

    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.filter_density import DENSITIES
    from fpdb_3_legacy.Filters import Filters
    from fpdb_3_legacy.ThemeManager import ThemeManager

    work = Path(tempfile.mkdtemp(prefix="fpdb-filter-render-"))
    template = ROOT / "HUD_config.xml"  # a copy: the real configuration is never opened
    config_file = work / "HUD_config.xml"
    config_file.write_bytes(template.read_bytes())
    config = Config(file=str(config_file))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-name": str(work / "demo.sqlite3"),
            "db-databaseName": str(work / "demo.sqlite3"),
            "db-host": "localhost",
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    db = Database(config)
    db.recreate_tables()

    app = QApplication.instance() or QApplication([])
    args.out.mkdir(parents=True, exist_ok=True)
    manager = ThemeManager()
    original = manager.get_filter_density()
    try:
        for density in DENSITIES:
            manager.set_filter_density(density, save=False)
            for width in (240, 320):
                filters = Filters(
                    db,
                    {
                        "Heroes": True,
                        "Sites": True,
                        "Games": True,
                        "Limits": True,
                        "Dates": True,
                        "Button2": True,
                        "Presets": True,
                        "UseType": "ring",
                    },
                )
                filters.apply_density()
                sidebar = filters.build_sidebar()
                sidebar.resize(width, 640)
                sidebar.show()
                app.processEvents()
                target = args.out / f"sidebar-{density}-{width}.png"
                sidebar.grab().save(str(target))
                print(target)
                sidebar.close()
    finally:
        manager.set_filter_density(original, save=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
