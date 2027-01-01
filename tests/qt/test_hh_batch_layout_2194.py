"""Constrained anonymization layouts with a real synthetic worker preview."""

import builtins
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt
from PySide6.QtGui import QPalette

from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from fpdb_3_legacy.i18n_compile import parse_po
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
ROOT = Path(__file__).resolve().parents[2]


def _inside(dialog, widget):
    origin = widget.mapTo(dialog, QPoint(0, 0))
    return widget.isVisible() and dialog.rect().contains(origin) and dialog.rect().contains(
        origin + QPoint(widget.width() - 1, widget.height() - 1)
    )


@pytest.mark.parametrize("size", [(1000, 650), (800, 680), (640, 480)])
@pytest.mark.parametrize("theme", ["light_blue", "dark_teal"])
@pytest.mark.parametrize("language", ["en", "fr_FR"])
def test_review_controls_remain_reachable(qtbot, qapp, tmp_path, monkeypatch, size, theme, language):
    qt_material = pytest.importorskip("qt_material")
    original_style, original_palette = qapp.styleSheet(), QPalette(qapp.palette())
    messages = parse_po(ROOT / "locale" / "fpdb-fr_FR.po") if language == "fr_FR" else {}
    monkeypatch.setattr(builtins, "_", lambda text: messages.get(text, text), raising=False)
    # Theme rendering must not generate icon files in the user's home directory.
    monkeypatch.setattr(qt_material, "set_icons_theme", lambda *args, **kwargs: None)
    monkeypatch.setattr(qt_material, "add_fonts", lambda *args, **kwargs: None)
    qt_material.apply_stylesheet(qapp, theme=f"{theme}.xml", style=None)
    try:
        source = tmp_path / ("synthetic-" + "long-name-" * 8 + ".txt")
        source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
        dialog = HandHistoryBatchDialog()
        qtbot.addWidget(dialog)
        dialog.show()
        qtbot.waitExposed(dialog)
        qtbot.wait(30)
        dialog.resize(*size)
        qtbot.wait(30)
        assert _inside(dialog, dialog.close_button)
        dialog._add([str(source)])
        qtbot.wait(30)
        assert _inside(dialog, dialog.review)
        dialog.destination.setText(str(tmp_path / "reviewed"))
        dialog.review.click()
        qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
        assert dialog._preview and dialog._preview.report.ready
        assert _inside(dialog, dialog.review_export)
        assert _inside(dialog, dialog.close_button)
        assert not dialog.original.isVisible()
        if dialog._compact:
            dialog.settings_toggle.click()
            assert dialog.settings_scroll.isVisible()
            dialog.settings_toggle.click()
        dialog.reveal.click()
        assert dialog.original.isVisible()
        dialog.review_export.click()
        assert not dialog.reveal.isChecked()
        assert _inside(dialog, dialog.back_to_preview)
        assert _inside(dialog, dialog.save)
        dialog.approve.setFocus()
        qtbot.keyClick(dialog.approve, Qt.Key.Key_Space)
        assert dialog.save.isEnabled()
        dialog.back_to_preview.click()
        assert not dialog.approve.isChecked()
        assert _inside(dialog, dialog.review_export)
        dialog.close()
    finally:
        qapp.setStyleSheet(original_style)
        qapp.setPalette(original_palette)


def test_original_is_cleared_on_window_deactivation(qtbot, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitExposed(dialog)
    dialog._add([str(source)])
    dialog.review.click()
    qtbot.waitUntil(lambda: dialog._active is None, timeout=30000)
    assert dialog._preview and dialog._preview.report.ready
    masked = dialog.masked.toPlainText()
    dialog.reveal.setChecked(True)
    assert dialog.original.isVisible() and "Alice" in dialog.original.toPlainText()

    QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.WindowDeactivate))
    assert not dialog.reveal.isChecked()
    assert not dialog.original.isVisible()
    assert dialog.original.toPlainText() == ""
    assert dialog.masked.toPlainText() == masked

    QCoreApplication.sendEvent(dialog, QEvent(QEvent.Type.WindowActivate))
    assert not dialog.reveal.isChecked() and not dialog.original.isVisible()
    dialog.close()
