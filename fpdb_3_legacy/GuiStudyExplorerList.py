"""Compact, keyboard-accessible catalog rows for Study Explorer."""

# Qt requires camelCase virtual methods and the module names follow the desktop UI convention.
# pylint: disable=invalid-name

from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache

from PySide6.QtCore import QPoint, QRect, QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeyEvent, QMouseEvent, QPainter, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QListWidget,
    QListWidgetItem,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.color_contrast import theme_ink
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.research_study_explorer import StudyListRow
from fpdb_3_legacy.ring_stats.styles import get_theme_palette

_ID = Qt.ItemDataRole.UserRole
_CONTEXT = int(_ID) + 1
_FAVORITE = int(_ID) + 2


def _wrapped_lines(text: str, font: QFont, width: int) -> list[str]:
    """Wrap catalog text at word boundaries, including long unbroken words."""
    if not text:
        return []
    layout = QTextLayout(text, font)
    option = QTextOption()
    option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)
    encoded = text.encode("utf-16-le")
    lines = []
    layout.beginLayout()
    while True:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max(1, width))
        start = line.textStart() * 2
        end = start + line.textLength() * 2
        lines.append(encoded[start:end].decode("utf-16-le").rstrip())
    layout.endLayout()
    return lines


@lru_cache(maxsize=16384)
def _wrapped_line_count(text: str, font: QFont, width: int, _font_height: int) -> int:
    """Reuse row measurements across catalog refreshes and keyboard searches."""
    return len(_wrapped_lines(text, font, width))


class _StudyRowDelegate(QStyledItemDelegate):
    """Use the native item background and palette for both theme modes."""

    def sizeHint(self, option: QStyleOptionViewItem, _index) -> QSize:  # noqa: ANN001, N802
        metrics = option.fontMetrics
        view = self.parent()
        width = view.viewport().width() if isinstance(view, QListWidget) else option.rect.width()
        text_width = self._text_width(width, metrics)
        bold = QFont(option.font)
        bold.setBold(True)
        height = metrics.height()
        title = _wrapped_line_count(str(_index.data() or ""), bold, text_width, height)
        context = _wrapped_line_count(str(_index.data(_CONTEXT) or ""), QFont(option.font), text_width, height)
        return QSize(1, (title + context) * height + 14)

    @classmethod
    def _text_width(cls, width: int, metrics: QFontMetrics) -> int:
        return max(1, width - cls.star_rect(QRect(), metrics).width() - 11)

    @staticmethod
    def star_rect(rect: QRect, metrics: QFontMetrics) -> QRect:
        width = max(30, metrics.height() + 14)
        return QRect(rect.right() - width + 1, rect.top(), width, rect.height())

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index) -> None:  # noqa: ANN001
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        title = opt.text
        context = str(index.data(_CONTEXT) or "")
        favorite = bool(index.data(_FAVORITE))
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        # QSS paints the theme selection, which can differ from Qt's palette.
        colors = get_theme_palette()
        ink = QColor(colors["highlighted_text"] if selected else theme_ink(colors, "text"))
        painter.setPen(ink)
        metrics = QFontMetrics(opt.font)
        star = self.star_rect(opt.rect, metrics)
        text_rect = opt.rect.adjusted(8, 5, -(star.width() + 3), -5)
        bold = QFont(opt.font)
        bold.setBold(True)
        painter.setFont(bold)
        y = text_rect.top()
        for line in _wrapped_lines(title, bold, text_rect.width()):
            painter.drawText(QRect(text_rect.left(), y, text_rect.width(), metrics.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            y += metrics.height()
        painter.setFont(opt.font)
        for line in _wrapped_lines(context, opt.font, text_rect.width()):
            painter.drawText(QRect(text_rect.left(), y, text_rect.width(), metrics.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, line)
            y += metrics.height()
        painter.drawText(star, Qt.AlignmentFlag.AlignCenter, "★" if favorite else "☆")
        painter.restore()


class _StudyRowsWidget(QListWidget):
    favorite_requested = Signal(str)

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802
        top = self.itemAt(QPoint(1, 1))
        top_id = top.data(_ID) if top else None
        offset = self.visualItemRect(top).top() if top else 0
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.doItemsLayout()
            if top_id is not None:
                for index in range(self.count()):
                    item = self.item(index)
                    if item.data(_ID) == top_id:
                        self.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtTop)
                        scrollbar = self.verticalScrollBar()
                        scrollbar.setValue(scrollbar.value() - offset)
                        break

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        item = self.itemAt(event.position().toPoint())
        if item is not None and event.button() == Qt.MouseButton.LeftButton:
            rect = self.visualItemRect(item)
            if _StudyRowDelegate.star_rect(rect, self.fontMetrics()).contains(event.position().toPoint()):
                self.favorite_requested.emit(str(item.data(_ID)))
                event.accept()
                return
        super().mousePressEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem() is not None:
            self.itemActivated.emit(self.currentItem())
            event.accept()
            return
        if event.key() == Qt.Key.Key_Space and self.currentItem() is not None:
            self.favorite_requested.emit(str(self.currentItem().data(_ID)))
            event.accept()
            return
        super().keyPressEvent(event)


class GuiStudyExplorerList(QWidget):
    """Browse rows without executing studies. Space or the star toggles a favorite."""

    study_selected = Signal(str)
    study_activated = Signal(str)
    favorite_toggled = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: tuple[StudyListRow, ...] | None = None
        self.list_widget = _StudyRowsWidget(self)
        self.list_widget.setItemDelegate(_StudyRowDelegate(self.list_widget))
        self.list_widget.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list_widget.setUniformItemSizes(False)
        self.list_widget.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.setAccessibleName(_("Studies"))
        self.list_widget.setAccessibleDescription(
            _("Use the arrow keys to browse, Space to toggle a favorite, and Enter to open.")
        )
        self.list_widget.currentItemChanged.connect(self._selection_changed)
        self.list_widget.itemActivated.connect(lambda item: self.study_activated.emit(str(item.data(_ID))))
        self.list_widget.favorite_requested.connect(self.favorite_toggled)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.list_widget)

    def _selection_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is not None:
            self.study_selected.emit(str(current.data(_ID)))

    def selected_id(self) -> str | None:
        item = self.list_widget.currentItem()
        return str(item.data(_ID)) if item is not None else None

    def select_id(self, study_id: str) -> bool:
        """Select a visible row by ID, without opening it."""
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if item.data(_ID) == study_id:
                self.list_widget.setCurrentItem(item)
                return True
        return False

    def set_rows(self, rows: Sequence[StudyListRow], selected_id: str | None = None) -> None:
        """Refresh rows without emitting selection changes or moving keyboard focus."""
        snapshot = tuple(rows)
        if snapshot == self._rows and (selected_id is None or selected_id == self.selected_id()):
            return
        previous_id = selected_id if selected_id is not None else self.selected_id()
        scroll = self.list_widget.verticalScrollBar().value()
        with QSignalBlocker(self.list_widget):
            self.list_widget.clear()
            for row in snapshot:
                item = QListWidgetItem(row.title)
                item.setData(_ID, row.study_id)
                item.setData(_CONTEXT, row.context)
                item.setData(_FAVORITE, row.favorite)
                item.setData(Qt.ItemDataRole.AccessibleTextRole, row.accessible_name)
                favorite = _("Favorite") if row.favorite else _("Not a favorite")
                item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, favorite)
                item.setToolTip(row.accessible_name + "\n" + _("Click the star or press Space to toggle favorite."))
                self.list_widget.addItem(item)
            if previous_id is None or not self.select_id(previous_id):
                if self.list_widget.count():
                    self.list_widget.setCurrentRow(0)
            self.list_widget.verticalScrollBar().setValue(scroll)
        self._rows = snapshot

    def set_favorite(self, study_id: str, favorite: bool) -> None:
        """Update the displayed state after the owner has saved the preference."""
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if item.data(_ID) == study_id:
                self._rows = None
                item.setData(_FAVORITE, favorite)
                item.setData(
                    Qt.ItemDataRole.AccessibleDescriptionRole, _("Favorite") if favorite else _("Not a favorite")
                )
                self.list_widget.viewport().update(self.list_widget.visualItemRect(item))
                break


__all__ = ["GuiStudyExplorerList"]
