"""Keyboard and French accessibility for both review viewers (#976)."""

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtWidgets import QApplication, QMenu

from fpdb_3_legacy import i18n_compile
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED
from tests.qt.test_review_annotation_parity_976 import _seed_reviews
from tools.hand_review_certification.harness import create_viewer, no_dialogs, no_empty_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.parametrize("kind", ["cash", "tournament"])
def test_french_review_controls_and_keyboard_menu(
    kind, tmp_path, importer, fresh_db, legacy_config, qtbot, monkeypatch
):
    catalogue = Path(__file__).resolve().parents[2] / "locale" / "fpdb-fr_FR.po"
    messages = i18n_compile.parse_po(catalogue)
    monkeypatch.setattr("builtins._", lambda text: messages.get(text, text), raising=False)
    hands, repo, _tags = _seed_reviews(kind, tmp_path, importer, fresh_db)
    viewer, module = create_viewer(kind, legacy_config, fresh_db, 2)
    qtbot.addWidget(viewer)
    with no_dialogs(module), no_empty_state(module):
        viewer.resize(1200, 800)
        viewer.show()
        viewer.activateWindow()
        review_bar = viewer.review_bar
        assert review_bar.accessibleName() == "Filtre de revue"
        assert [button.text() for button in review_bar.buttons.values()] == [
            "Toutes les mains",
            "Favoris",
            "À revoir",
            "Revue faite",
        ]
        favorite = review_bar.buttons["favorites"]
        favorite.setFocus()
        qtbot.keyClick(favorite, Qt.Key.Key_Space)
        assert set(viewer.all_handids) == set(hands[:3])
        assert favorite.accessibleName() == "Favoris"
        viewer._select_hand_row(hands[0])
        assert (
            int(viewer.view.currentIndex().sibling(viewer.view.currentIndex().row(), viewer.colnum["HandId"]).data())
            == hands[0]
        )

        # A keyboard context event must target the current row. Navigate the
        # actual popup with keys and close it even if an assertion fails.
        observed = []

        def use_menu():
            menu = QApplication.activePopupWidget()
            try:
                if isinstance(menu, QMenu):
                    observed.extend(action.text() for action in menu.actions())
                    for _ in range(len(menu.actions()) + 1):
                        qtbot.keyClick(menu, Qt.Key.Key_Down)
                        action = menu.activeAction()
                        if action and action.text() == "Marquer comme revue":
                            observed.append("keyboard navigation")
                            qtbot.keyClick(menu, Qt.Key.Key_Return)
                            break
            finally:
                if isinstance(menu, QMenu):
                    menu.close()

        QTimer.singleShot(0, use_menu)
        event = QContextMenuEvent(
            QContextMenuEvent.Reason.Keyboard, QPoint(0, 0), viewer.view.mapToGlobal(QPoint(0, 0))
        )
        QApplication.sendEvent(viewer.view.viewport(), event)
        assert "keyboard navigation" in observed
        assert "Modifier les tags…" in observed
        assert "Modifier la note…" in observed
        assert "Marquer comme revue" in observed
        assert repo.get(hands[0]).review_status == REVIEW_REVIEWED
