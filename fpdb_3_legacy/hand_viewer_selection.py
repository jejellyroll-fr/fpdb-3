"""Selection rendering shared by the cash and tournament hand viewers (#1347)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPalette
from PySide6.QtWidgets import QApplication, QStyle, QStyledItemDelegate, QStyleOptionViewItem


def _relative_luminance(color) -> float:
    channels = [color.redF(), color.greenF(), color.blueF()]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _selection_foreground(background):
    """Choose black or white with at least 4.5:1 contrast on a selection."""
    luminance = _relative_luminance(background)
    black_ratio = (luminance + 0.05) / 0.05
    white_ratio = 1.05 / (luminance + 0.05)
    return background.__class__("#000000" if black_ratio >= white_ratio else "#ffffff")


def _selection_background() -> QColor:
    from fpdb_3_legacy.ThemeManager import ThemeManager

    return QColor(ThemeManager().get_legacy_palette()["selection"])


def apply_hand_viewer_selection_style(view, selection_background: QColor | None = None) -> None:
    """Set readable selected text even when the app stylesheet overrides palettes."""
    background = selection_background or _selection_background()
    foreground = _selection_foreground(background)
    view.setStyleSheet(
        f"QTableView {{ selection-background-color: {background.name()}; selection-color: {foreground.name()}; }}"
        f"QTableView::item:selected {{ background-color: {background.name()}; color: {foreground.name()}; }}"
    )


class HandViewerSelectionDelegate(QStyledItemDelegate):
    """Keep selected cells on the theme's readable selection colours.

    Hand rows carry their own result foreground and a subtle result background. Qt's
    standard item delegate lets those model roles win over the table's selected state,
    leaving green/red text and tinted cells on the purple/blue selection. Replacing the
    two paint roles only while selected preserves the normal result styling elsewhere.
    """

    def __init__(self, parent=None, selection_background: QColor | None = None) -> None:
        super().__init__(parent)
        self._selection_background = selection_background or _selection_background()

    def paint(self, painter, option: QStyleOptionViewItem, index) -> None:
        if not option.state & QStyle.StateFlag.State_Selected:
            super().paint(painter, option, index)
            return

        selected = QStyleOptionViewItem(option)
        super().initStyleOption(selected, index)
        foreground = _selection_foreground(self._selection_background)
        selected.backgroundBrush = QBrush(self._selection_background)
        selected.palette.setBrush(QPalette.ColorRole.Text, QBrush(foreground))
        selected.palette.setBrush(QPalette.ColorRole.HighlightedText, QBrush(foreground))
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
            selected.palette.setColor(group, QPalette.ColorRole.Text, foreground)
            selected.palette.setColor(group, QPalette.ColorRole.HighlightedText, foreground)
        painter.save()
        painter.fillRect(selected.rect, self._selection_background)
        # Draw the item's decoration and other content after the selection fill.
        # Street cards and annotations are image-only DecorationRole items; painting
        # a solid rectangle after the base delegate would erase them.
        super().paint(painter, selected, index)
        if not selected.text:
            painter.restore()
            return

        widget = selected.widget
        style = widget.style() if widget is not None else QApplication.style()
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, selected, widget)
        if text_rect.isEmpty():
            painter.restore()
            return

        text = QFontMetrics(selected.font).elidedText(selected.text, selected.textElideMode, text_rect.width())
        painter.setClipRect(text_rect, Qt.ClipOperation.IntersectClip)
        painter.setFont(selected.font)
        painter.setPen(foreground)
        painter.drawText(text_rect, selected.displayAlignment, text)
        painter.restore()
