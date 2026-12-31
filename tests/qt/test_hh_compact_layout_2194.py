"""Compact history review uses the same validated snapshot as the full layout."""

import pytest
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _inside(dialog, widget):
    return widget.isVisible() and dialog.rect().contains(widget.mapTo(dialog, QPoint(0, 0))) and (
        dialog.rect().contains(widget.mapTo(dialog, widget.rect().bottomRight()))
    )


def test_compact_layout_preserves_review_and_hides_original(qtbot, tmp_path, monkeypatch):
    source = tmp_path / ("long-history-name-" * 8 + ".txt")
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.resize(1000, 650)
    dialog.show()
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    snapshot = dialog._preview
    assert snapshot and snapshot.report.ready
    dialog.hand.setValue(0)
    scroll = dialog.masked.verticalScrollBar()
    scroll.setValue(scroll.maximum() // 2)
    position = scroll.value()
    dialog.highlight.setChecked(False)
    assert scroll.value() == position
    dialog.highlight.setChecked(True)
    assert scroll.value() == position
    dialog.hand.setValue(1)
    dialog.reveal.setChecked(True)
    assert dialog.original.isVisible()
    monkeypatch.setattr(dialog, "_start_preview", lambda: pytest.fail("Layout must not rebuild"))

    for width, height in ((800, 680), (640, 560), (1000, 650)):
        dialog.resize(width, height)
        qtbot.wait(30)
        assert dialog._preview is snapshot
        assert dialog.hand.value() == 1
        assert _inside(dialog, dialog.review_export)
        assert _inside(dialog, dialog.masked)
        if width < 800:
            assert not dialog.settings_scroll.isVisible()
            dialog.settings_toggle.setFocus()
            qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
            assert dialog.settings_scroll.isVisible()
            qtbot.keyClick(dialog.settings_toggle, Qt.Key.Key_Space)
            assert not dialog.settings_scroll.isVisible()

    QApplication.sendEvent(dialog, QEvent(QEvent.Type.WindowDeactivate))
    assert not dialog.reveal.isChecked()
    assert not dialog.original.isVisible()
    dialog.review_export.click()
    assert dialog.pages.currentIndex() == 1
    assert not dialog.save.isEnabled()
    dialog.destination.setText(str(tmp_path / "output"))
    dialog.approve.setChecked(True)
    assert _inside(dialog, dialog.save)
    dialog.back_to_preview.click()
    assert not dialog.approve.isChecked()
    assert dialog._preview is snapshot
    assert not dialog.save.isEnabled()


def test_empty_compact_state_and_profile_controls(qtbot):
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.resize(640, 560)
    dialog.show()
    assert dialog.preview_area.currentIndex() == 0
    assert not dialog.room_row.isVisible()
    dialog.settings_toggle.click()
    dialog.profile.setCurrentIndex(1)
    assert dialog.room_row.isVisible()
    assert dialog.room_warning.isVisible()
    assert not dialog.custom_shift.isVisible()
    dialog.profile.setCurrentIndex(0)
    dialog.custom_shift.setChecked(True)
    assert dialog.shift_weeks.isVisible()
