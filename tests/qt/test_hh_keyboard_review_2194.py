"""Keyboard and focus privacy checks for the compact history review."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def test_compact_review_is_reachable_by_keyboard_and_hides_original(qtbot, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.resize(640, 680)
    with qtbot.waitActive(dialog, timeout=5000):
        dialog.show()
        dialog.activateWindow()
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready

    def tab_to(widget):
        qtbot.waitUntil(dialog.isActiveWindow, timeout=5000)
        for _ in range(80):
            if QApplication.focusWidget() is widget:
                return
            qtbot.keyClick(QApplication.focusWidget() or dialog, Qt.Key.Key_Tab)
        pytest.fail(f"Keyboard focus did not reach {widget.objectName() or type(widget).__name__}")

    tab_to(dialog.settings_toggle)
    qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
    assert dialog.settings_scroll.isVisible()
    qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
    tab_to(dialog.reveal)
    qtbot.keyClick(dialog.reveal, Qt.Key.Key_Space)
    assert dialog.original.isVisible()

    other = QWidget()
    qtbot.addWidget(other)
    other.show()
    other.activateWindow()
    qtbot.waitUntil(lambda: not dialog.reveal.isChecked(), timeout=5000)
    assert not dialog.original.isVisible()
    other.close()
    with qtbot.waitActive(dialog, timeout=5000):
        dialog.activateWindow()
    tab_to(dialog.review_export)
    qtbot.keyClick(dialog.review_export, Qt.Key.Key_Space)
    assert dialog.pages.currentIndex() == 1
    assert not dialog.approve.isChecked()
