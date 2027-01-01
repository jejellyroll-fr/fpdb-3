"""Menu labels retain space for the arrow after a font change."""

from PySide6.QtWidgets import QStyle

from fpdb_3_legacy.hh_batch_dialog import _MenuToolButton


def test_menu_button_refits_after_font_change(qtbot):
    button = _MenuToolButton()
    qtbot.addWidget(button)
    button.setText("Add files or folders")
    font = button.font()
    font.setPointSize(10)
    button.setFont(font)
    before = button.minimumWidth()
    font.setPointSize(24)
    button.setFont(font)
    indicator = button.style().pixelMetric(QStyle.PixelMetric.PM_MenuButtonIndicator, None, button)
    expected = button.fontMetrics().horizontalAdvance(button.text()) + 2 * indicator + 12
    assert button.minimumWidth() == expected
    assert button.minimumWidth() > before
