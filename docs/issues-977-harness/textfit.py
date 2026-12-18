#!/usr/bin/env python3
"""Measure text fit and row overflow in the Replayer controls (#977).

For every button and checkbox in the Replayer's control rows, report the text, the
width the widget actually has, the width its text needs, and whether it is clipped.
Also try to resize below the window's minimum and report what the window really did.

    QA977_TREE=<tree> QT_QPA_PLATFORM=offscreen QA977_LOCALE=fr_FR \
        python <this directory>/textfit.py

The import of capture below changes into QA977_TREE, so the tree's own code,
config and locale/ are measured no matter where the script is run from.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# The Qt and fpdb_3_legacy imports below must follow the sys.path/os.chdir setup
# that selects the tree under test, so they intentionally sit below it instead of
# at the top of the module.
# pylint: disable=wrong-import-position

TREE = Path(os.environ.get("QA977_TREE", ".")).resolve()
sys.path.insert(0, str(TREE))

sys.path.insert(0, str(Path(__file__).resolve().parent))
from capture import build_replayer, install_theme_and_language, make_config  # noqa: E402
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication  # noqa: E402


def main() -> int:
    locale = os.environ.get("QA977_LOCALE", "fr_FR")
    theme = os.environ.get("QA977_THEME", "dark_teal.xml")
    app = QApplication.instance() or QApplication([])

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = make_config(root)
        install_theme_and_language(theme, locale, config)
        from fpdb_3_legacy.Database import Database

        db = Database(config)
        db.recreate_tables()
        importers = []
        work = root / "nlhe6max"
        work.mkdir()
        replayer, _hand_id, importer = build_replayer("nlhe6max", config, db, work)
        # Importer.__del__ closes the database connection it was given, so the
        # importer is held for as long as the database is needed.
        importers.append(importer)

        for width in (1400, 900, 760, 700):
            replayer.resize(width, 620)
            app.processEvents()
            app.processEvents()
            print(
                f"\n=== asked {width}px, window is really {replayer.width()}x{replayer.height()}"
                f" (minimum {replayer.minimumWidth()}x{replayer.minimumHeight()})"
            )
            clipped = []
            for button in replayer.findChildren(QAbstractButton):
                if not button.isVisible() or not button.text():
                    continue
                metrics = QFontMetrics(button.font())
                needed = metrics.horizontalAdvance(button.text()) + 16
                have = button.width()
                top_left = button.mapTo(replayer, button.rect().topLeft())
                if needed > have:
                    clipped.append((button.text(), have, needed, top_left.x(), top_left.y()))
            for text, have, needed, x, y in sorted(clipped, key=lambda row: row[3]):
                print(f"  CLIPPED {text!r:42s} has {have:4d}px needs {needed:4d}px  at x={x} y={y}")
            if not clipped:
                print("  no clipped button text")
            row_right = 0
            for button in replayer.findChildren(QAbstractButton):
                if button.isVisible():
                    row_right = max(row_right, button.mapTo(replayer, button.rect().topRight()).x())
            print(
                f"  rightmost control edge: {row_right}px of {replayer.width()}px"
                f" -> overflow {row_right - replayer.width()}px"
            )
        replayer.close()
        db.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
