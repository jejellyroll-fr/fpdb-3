"""Selection rendering shared by the cash and tournament hand viewers (#1347)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem

from fpdb_3_legacy.cell_colors import CellColorDelegate

#: The picture of a cell for a selected row, when its own does not read on the selection (#1151).
SELECTED_DECORATION_ROLE = Qt.ItemDataRole.UserRole + 42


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


class HandViewerSelectionDelegate(CellColorDelegate):
    """Keep selected cells on the theme's readable selection colours.

    Hand rows carry their own result ink and a subtle result tint, which
    :class:`CellColorDelegate` paints on the rows that are not selected (#1151). A
    selected row shows the selection's pair alone, its cards and annotations included.
    """

    def __init__(self, parent=None, selection_background: QColor | None = None) -> None:
        super().__init__(parent)
        # A supplied colour is useful for deterministic tests; production delegates
        # read the active theme at paint time so an open viewer follows theme changes.
        self._selection_background_override = selection_background

    def paint(self, painter, option: QStyleOptionViewItem, index) -> None:
        super().paint(painter, option, index)
        if not option.state & QStyle.StateFlag.State_Selected:
            return

        selected = QStyleOptionViewItem(option)
        super().initStyleOption(selected, index)
        background = self._selection_background_override or _selection_background()
        foreground = _selection_foreground(background)
        selected.backgroundBrush = QBrush(background)
        selected.palette.setBrush(QPalette.ColorRole.Text, QBrush(foreground))
        selected.palette.setBrush(QPalette.ColorRole.HighlightedText, QBrush(foreground))
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
            selected.palette.setColor(group, QPalette.ColorRole.Text, foreground)
            selected.palette.setColor(group, QPalette.ColorRole.HighlightedText, foreground)
        painter.save()
        painter.fillRect(selected.rect, background)
        # The selection fill covers the base paint. Restore image-only card and
        # annotation cells explicitly; their DisplayRole is empty, so text painting
        # below cannot bring them back.
        decoration = index.data(SELECTED_DECORATION_ROLE)
        if decoration is None:
            decoration = index.data(Qt.ItemDataRole.DecorationRole)
        if decoration is not None:
            widget = selected.widget
            style = widget.style() if widget is not None else QApplication.style()
            decoration_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemDecoration, selected, widget)
            icon = decoration if isinstance(decoration, QIcon) else QIcon(decoration)
            if not icon.isNull() and not decoration_rect.isEmpty():
                icon.paint(painter, decoration_rect, selected.decorationAlignment, QIcon.Mode.Normal, QIcon.State.Off)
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
