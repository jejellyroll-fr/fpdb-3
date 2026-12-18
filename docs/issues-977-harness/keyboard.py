#!/usr/bin/env python3
"""Keyboard-only reach of the four review controls (#977 acceptance).

Walks focus with Tab alone from the Replayer window and records every stop, then
activates each review control with the keyboard only and reports what changed.

    QA977_TREE=<tree> QT_QPA_PLATFORM=offscreen QA977_LOCALE=en \
        python <this directory>/keyboard.py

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


def key(widget, key, text=""):
    """A real key stroke: press and release. QAbstractButton fires Space on the
    release and Return on the press, so sending only one of them tests nothing."""
    for event_type in (QKeyEvent.Type.KeyPress, QKeyEvent.Type.KeyRelease):
        event = QKeyEvent(event_type, key, Qt.KeyboardModifier.NoModifier, text)
        QApplication.sendEvent(widget, event)
        QApplication.processEvents()


def describe(widget) -> str:
    if widget is None:
        return "<none>"
    name = widget.objectName() or type(widget).__name__
    parent = widget.parentWidget()
    chain = []
    while parent is not None and len(chain) < 3:
        chain.append(parent.objectName() or type(parent).__name__)
        parent = parent.parentWidget()
    text = getattr(widget, "text", lambda: "")()
    return f"{type(widget).__name__}#{name} text={text!r} in {' < '.join(chain)}"


def main() -> int:  # noqa: C901, PLR0915  # linear probe: one block per control, then a report
    app = QApplication.instance() or QApplication([])
    locale = os.environ.get("QA977_LOCALE", "en")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        config = make_config(root)
        install_theme_and_language("dark_teal.xml", locale, config)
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
        # note and reviewed are disabled until the hand carries a bookmark, by design
        # (_show: "for widget in (self.note, self.note_button, self.reviewed):
        # setEnabled(marked)"), so mark it before asking what Tab can reach.
        repo.mark(hand_id)
        replayer.review_pane.set_hand(hand_id, "")
        replayer.resize(1400, 900)
        app.processEvents()

        pane = replayer.review_pane
        targets = {
            "favorite": getattr(pane, "favorite", None),
            "tags": getattr(pane, "tags_picker", None),
            "note": getattr(pane, "note_button", None),
            "reviewed": getattr(pane, "reviewed", None),
        }
        print("review controls present:", {k: (v is not None) for k, v in targets.items()})

        # Tab alone, from the window, until every control has been seen or we loop.
        replayer.setFocus()
        app.processEvents()
        seen = {}
        stops = []
        for step in range(60):
            focused = app.focusWidget()
            stops.append(describe(focused))
            for name, widget in targets.items():
                if widget is not None and focused is widget and name not in seen:
                    seen[name] = step
            key(replayer, Qt.Key.Key_Tab, "\t")
            app.processEvents()
            if len(seen) == len([v for v in targets.values() if v is not None]) and step > 4:
                break
        print(f"\nTab stops ({len(stops)}):")
        for index, stop in enumerate(stops):
            print(f"  {index:2d}. {stop}")
        print("\nfirst Tab stop reaching each control:", seen)

        # Activate each control with the keyboard only.
        print("\nkeyboard activation:")
        if targets["favorite"] is not None:
            repo.unmark(hand_id)
            pane.set_hand(hand_id, "")
            app.processEvents()
            marked_before = repo.is_marked(hand_id)
            targets["favorite"].setFocus()
            key(targets["favorite"], Qt.Key.Key_Space, " ")
            app.processEvents()
            print(f"  favorite: Space -> marked {marked_before} -> {repo.is_marked(hand_id)}")
        if targets["reviewed"] is not None:
            bookmark = repo.get(hand_id)
            before = bookmark.review_status if bookmark else None
            targets["reviewed"].setFocus()
            key(targets["reviewed"], Qt.Key.Key_Return, "\r")
            app.processEvents()
            bookmark = repo.get(hand_id)
            after = bookmark.review_status if bookmark else None
            print(f"  reviewed: Return -> status {before!r} -> {after!r}")
        if targets["note"] is not None:
            targets["note"].setFocus()
            key(targets["note"], Qt.Key.Key_Space, " ")
            app.processEvents()
            popup = getattr(pane, "note_popup", None)
            print(f"  note: Space -> editor visible={bool(popup and popup.isVisible())}")
            if popup is not None and popup.isVisible():
                key(popup, Qt.Key.Key_Escape)
                app.processEvents()
        if targets["tags"] is not None:
            targets["tags"].setFocus()
            key(targets["tags"], Qt.Key.Key_Space, " ")
            app.processEvents()
            picker = targets["tags"]
            popup_open = bool(getattr(picker, "popup_open", False))
            print(f"  tags: Space -> list open={popup_open}")
        replayer.close()
        db.disconnect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
