#!/usr/bin/env python3
"""Footprint of the optional editors (#977 acceptance additions).

"Expanded editor is optional and its footprint is controlled; opening tag picker
never persistently reduces canvas size." This measures the canvas before, during
and after each editor is open, so a transient overlay is distinguished from a
layout change that stays.

    QA977_TREE=<tree> QT_QPA_PLATFORM=offscreen \
        python <this directory>/footprint.py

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
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def stroke(widget, key, text=""):
    for kind in (QKeyEvent.Type.KeyPress, QKeyEvent.Type.KeyRelease):
        QApplication.sendEvent(widget, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier, text))
        QApplication.processEvents()


def main() -> int:
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = make_config(root)
        install_theme_and_language("dark_teal.xml", os.environ.get("QA977_LOCALE", "en"), config)
        from fpdb_3_legacy.Database import Database
        from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

        db = Database(config)
        db.recreate_tables()
        importers = []
        work = root / "nlhe6max"
        work.mkdir()
        replayer, hand_id, importer = build_replayer("nlhe6max", config, db, work)
        # Importer.__del__ closes the database connection it was given, so the
        # importer is held for as long as the database is needed.
        importers.append(importer)
        repo = HandBookmarkRepository(db)
        repo.mark(hand_id)
        repo.set_tags(hand_id, ("thin value", "bad beat", "river call"))
        pane = replayer.review_pane
        pane.set_hand(hand_id, "")
        replayer.resize(1400, 900)
        app.processEvents()

        def canvas() -> list[int]:
            app.processEvents()
            return [replayer.canvas.width(), replayer.canvas.height()]

        print(f"canvas at rest:                {canvas()}")
        tags = getattr(pane, "tags_picker", None)
        if tags is not None:
            tags.setFocus()
            stroke(tags, Qt.Key.Key_Space, " ")
            print(f"tag picker open:             {canvas()}  list_open={bool(getattr(tags, 'popup_open', False))}")
            stroke(tags, Qt.Key.Key_Escape)
            print(f"tag picker closed again:     {canvas()}  list_open={bool(getattr(tags, 'popup_open', False))}")
        note_button = getattr(pane, "note_button", None)
        popup = getattr(pane, "note_popup", None)
        if note_button is not None and popup is not None:
            note_button.setFocus()
            stroke(note_button, Qt.Key.Key_Space, " ")
            box = popup.geometry() if popup.isVisible() else None
            print(f"note editor open:            {canvas()}  visible={popup.isVisible()} geometry={box}")
            stroke(popup, Qt.Key.Key_Escape)
            print(f"note editor closed again:    {canvas()}  visible={popup.isVisible()}")
        toggle = getattr(pane, "toggle", None)
        if toggle is not None:
            toggle.setChecked(True)
            print(f"old form expanded:           {canvas()}  pane={pane.width()}x{pane.height()}")
            toggle.setChecked(False)
            print(f"old form folded again:       {canvas()}  pane={pane.width()}x{pane.height()}")
        replayer.close()
        db.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
