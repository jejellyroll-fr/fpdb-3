"""One criterion per row: its name, then its controls, and the rest kept out of the way (#1088).

The sidebar used to give every criterion a heading of its own, above a full-width card:
seven criteria cost fourteen bands of vertical space, and the graph options pushed Apply
and the period below the fold. A criterion is now a *labeled row* -- the name in a column
of their own on the left, the controls beside it -- so the same seven take seven rows.

Two other pieces live here, because they are the same idea:

* :class:`ElidedLabel` -- a name that ends in an ellipsis rather than being cut through a
  glyph. The full text stays in the tooltip and the accessible name, so a language whose
  words are longer, or a text size the reader enlarged, shortens a label instead of losing
  it. Nothing here disables a scroll bar to hide the result: the row a panel cannot fit
  keeps its geometry, and the sidebar's own scroll area still shows what does not fit.
* :class:`CollapsibleGroup` -- the filters and display options that are not needed to read
  a report, folded behind one toggle and closed until asked for (#1088).

Qt only: the geometry they produce is measured in ``tests/qt/test_filter_sidebar_rows.py``.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import (
    QBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOption,
    QStyleOptionButton,
    QStyleOptionToolButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.i18n import gettext as _

__all__ = ["CollapsibleGroup", "ElidedLabel", "LabeledRow", "ResponsiveButtons", "WrappingButton"]

ELLIPSIS = "\u2026"

#: Qt's "no maximum": a widget with this width is only limited by its layout (QWIDGETSIZE_MAX
#: is not exported by PySide6's QtWidgets module, so the value is spelled out).
UNBOUNDED = 16777215

#: How much wider than its inline need a row must get before it unfolds again (#1088).
#:
#: Without the dead band the row could fold and unfold on the same width forever: folding
#: shrinks what the row needs, which makes it wide enough to unfold, which makes it need
#: the room again. The band is what settles it, and it also keeps a resize from shuffling
#: the sidebar at every pixel.
STACK_MARGIN = 8


def _caption_flags(widget: QPushButton | QToolButton, width: int) -> Qt.AlignmentFlag | Qt.TextFlag:
    words = widget.text().split()
    longest = max((widget.fontMetrics().horizontalAdvance(word) for word in words), default=0)
    wrap = Qt.TextFlag.TextWrapAnywhere if longest > width else Qt.TextFlag.TextWordWrap
    return Qt.AlignmentFlag.AlignCenter | wrap


def _caption_height(widget: QPushButton | QToolButton, width: int, padding: int) -> int:
    available = max(1, width - padding)
    metrics = widget.fontMetrics()
    # The multi-line bounding rectangle includes leading even for one line.
    # Use the same single-line height for adjacent actions.
    if "\n" not in widget.text() and metrics.horizontalAdvance(widget.text()) <= available:
        return max(28, metrics.height() + 12)
    bounds = metrics.boundingRect(
        QRect(0, 0, available, 10000), _caption_flags(widget, available), widget.text()
    )
    return bounds.height() + 12


class WrappingButton(QPushButton):
    """A keyboard-accessible action that wraps long translated captions."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def minimumSizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return QSize(60, self.fontMetrics().height() + 12)

    def heightForWidth(self, width: int) -> int:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return _caption_height(self, width, 16)

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        height = self.heightForWidth(self.width())
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)

    def paintEvent(self, _event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        painter = QPainter(self)
        self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, self)
        rect = self.rect().adjusted(8, 6, -8, -6)
        self.style().drawItemText(
            painter,
            rect,
            _caption_flags(self, rect.width()),
            option.palette,
            self.isEnabled(),
            self.text(),
            QPalette.ColorRole.ButtonText,
        )
        painter.end()


class _WrappingToolButton(QToolButton):
    """The collapsible filter toggle, with room for a translated caption."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def minimumSizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return QSize(60, self.fontMetrics().height() + 12)

    def heightForWidth(self, width: int) -> int:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return _caption_height(self, width, 34)

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        height = self.heightForWidth(self.width())
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)

    def paintEvent(self, _event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.text = ""
        option.arrowType = Qt.ArrowType.NoArrow
        painter = QPainter(self)
        self.style().drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option, painter, self)
        arrow = QStyleOption()
        arrow.initFrom(self)
        arrow.rect = QRect(6, (self.height() - 12) // 2, 12, 12)
        primitive = (
            QStyle.PrimitiveElement.PE_IndicatorArrowDown
            if self.isChecked()
            else QStyle.PrimitiveElement.PE_IndicatorArrowRight
        )
        self.style().drawPrimitive(primitive, arrow, painter, self)
        rect = self.rect().adjusted(22, 6, -6, -6)
        self.style().drawItemText(
            painter,
            rect,
            _caption_flags(self, rect.width()),
            option.palette,
            self.isEnabled(),
            self.text(),
            QPalette.ColorRole.ButtonText,
        )
        painter.end()


class ResponsiveButtons(QWidget):
    """Keep action buttons in one row when they fit, and stack them when needed."""

    def __init__(self) -> None:
        super().__init__()
        self._box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(6)
        self._box.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def add_button(self, button: QWidget, stretch: int = 0) -> None:
        self._box.addWidget(button, stretch)

    def _sizes(self) -> list[QSize]:
        return [item.sizeHint() for i in range(self._box.count()) if (item := self._box.itemAt(i)) is not None]

    def _inline_width(self) -> int:
        sizes = self._sizes()
        return sum(size.width() for size in sizes) + max(0, len(sizes) - 1) * self._box.spacing()

    def minimumSizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        sizes = [item.minimumSize() for i in range(self._box.count()) if (item := self._box.itemAt(i)) is not None]
        return QSize(
            max((size.width() for size in sizes), default=0), max((size.height() for size in sizes), default=0)
        )

    def heightForWidth(self, width: int) -> int:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        items = [self._box.itemAt(i) for i in range(self._box.count())]
        widgets: list[QWidget] = []
        for item in items:
            if item is not None:
                widget = item.widget()
                if widget is not None:
                    widgets.append(widget)
        if width >= self._inline_width():
            return max((widget.sizeHint().height() for widget in widgets), default=0)
        heights = [
            max(widget.minimumSizeHint().height(), widget.heightForWidth(width))
            if widget.hasHeightForWidth()
            else widget.sizeHint().height()
            for widget in widgets
        ]
        return sum(heights) + max(0, len(heights) - 1) * self._box.spacing()

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        direction = (
            QBoxLayout.Direction.LeftToRight
            if self.width() >= self._inline_width()
            else QBoxLayout.Direction.TopToBottom
        )
        if self._box.direction() != direction:
            self._box.setDirection(direction)
            self.updateGeometry()


class ElidedLabel(QLabel):
    """A label that shortens itself with an ellipsis when its column is too narrow.

    The readable text is what fits; :meth:`full_text` and the tooltip keep the whole of
    it, and :meth:`text_fits` lets a test or an audit say whether anything was shortened
    at the geometry it measures instead of guessing from the pixels.
    """

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full = text
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        # Preferred, not Ignored: a layout that ignores an item's width gives it none, and
        # then places the controls on top of the name instead of beside it. What keeps a
        # long name from widening the row is the column the panel sets, not the policy.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def full_text(self) -> str:
        return self._full

    def text_fits(self) -> bool:
        """True when the whole text is shown, with no ellipsis standing in for its end."""
        return not super().text().endswith(ELLIPSIS)

    def setText(self, text: str) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        self._full = text
        self.setToolTip(text)
        self.setAccessibleName(text)
        self._shorten()

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        self._shorten()

    def _shorten(self) -> None:
        width = self.contentsRect().width()
        if width <= 0:
            return
        shortened = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, width)
        if shortened != super().text():
            QLabel.setText(self, shortened)


class LabeledRow(QWidget):
    """``[ name ][ controls ]``: one criterion of the sidebar, in one band (#1088).

    The label column is set by the panel, not by the row, so every criterion's controls
    start at the same place however long its name is.

    A row that cannot hold both side by side stacks its controls under its name instead of
    squeezing them: the sidebar keeps the width the reader saved, gets taller instead of
    wider, and the sidebar's own vertical scrolling carries what no longer fits. That is
    the narrow layout and enlarged-text case the issue allows to stack (#1088).
    """

    def __init__(
        self, text: str, content: QWidget, *, label_width: int = 88, spacing: int = 6, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.label = ElidedLabel(text, self)
        self.label.setObjectName("filterTitle")
        self.content = content
        self._label_width = label_width
        self._box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._box.setContentsMargins(0, 0, 0, 0)
        self._box.setSpacing(spacing)
        self._box.addWidget(self.label, 0)
        self._box.addWidget(content, 1)
        # A row is as tall as what it holds: letting it grow made each criterion absorb a
        # share of the sidebar's spare height, which put the name at the top of a band and
        # its control in the middle of one -- two bands again, by another route (#1088).
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.set_label_width(label_width)

    @property
    def stacked(self) -> bool:
        """True when the controls sit under the name, not beside it."""
        return self._box.direction() is QBoxLayout.Direction.TopToBottom

    def label_hint_width(self) -> int:
        """How wide this row's name wants to be, in the font it is drawn in."""
        return self.label.fontMetrics().horizontalAdvance(self.label.full_text())

    def set_label_width(self, width: int) -> None:
        self._label_width = max(width, 1)
        if not self.stacked:
            self.label.setFixedWidth(self._label_width)
        self._fit_direction()

    def set_spacing(self, spacing: int) -> None:
        self._box.setSpacing(spacing)

    def minimumSizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """What the row needs at worst: its controls, its name above them if it must stack.

        Without this the row would ask the sidebar for the room it prefers, and the
        sidebar would then always have it: the floor of a scroll area is what its panel
        says it needs, so a row that needs its controls' width, and no more, is what lets
        the reader keep the sidebar width they saved (#1088).

        The height is the row's own layout minimum, never the height it happens to have:
        a minimum read from the current geometry grows every pass, and the row would
        ratchet itself taller each time the window was laid out.
        """
        content = self.content.minimumSizeHint()
        return QSize(max(content.width(), self._label_width // 2), self._box.minimumSize().height())

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        self._fit_direction()

    def inline_width(self) -> int:
        """The narrowest width at which the name and the controls fit side by side."""
        return self._label_width + self._box.spacing() + self.content.minimumSizeHint().width()

    def _fit_direction(self) -> None:
        needed = self.inline_width()
        width = self.width()
        if self.stacked:
            if width >= needed + STACK_MARGIN:
                self._set_stacked(False)
        elif width < needed:
            self._set_stacked(True)

    def _set_stacked(self, stacked: bool) -> None:
        self._box.setDirection(QBoxLayout.Direction.TopToBottom if stacked else QBoxLayout.Direction.LeftToRight)
        if stacked:
            self.label.setMinimumWidth(0)
            self.label.setMaximumWidth(UNBOUNDED)
        elif self.label.minimumWidth() != self._label_width or self.label.maximumWidth() != self._label_width:
            self.label.setFixedWidth(self._label_width)
        # Only the request to lay the row out again: activating the layout from inside the
        # resize that triggered it re-enters the pass and leaves the name and the controls
        # on top of each other. Qt runs the pass once the resize is over.
        self._box.invalidate()
        self.updateGeometry()


class CollapsibleGroup(QWidget):
    """A toggle and the rows it holds, closed until the reader asks for them (#1088).

    A report says which criteria are everyday ones and which are not; what is behind the
    toggle is still a filter: a value set there shapes the next load and appears as a chip
    above the results, so folding it away hides no state.
    """

    openChanged = Signal(bool)  # noqa: N815

    def __init__(self, title: str, *, spacing: int = 6, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("filterGroup")
        self.toggle = _WrappingToolButton(self)
        self.toggle.setObjectName("filterGroupToggle")
        self.toggle.setCheckable(True)
        self.toggle.setAutoRaise(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.toggle.setText(title)
        self.toggle.setToolTip(_("Show or hide the filters this report does not need on screen"))
        self.toggle.setAccessibleName(title)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.body = QWidget(self)
        self._body_layout = QVBoxLayout(self.body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(spacing)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(spacing)
        outer.addWidget(self.toggle)
        outer.addWidget(self.body)
        self.toggle.toggled.connect(self._opened)
        self.body.hide()

    @property
    def open(self) -> bool:
        return self.toggle.isChecked()

    def add(self, content: QWidget) -> None:
        self._body_layout.addWidget(content)

    def set_spacing(self, spacing: int) -> None:
        self._body_layout.setSpacing(spacing)
        layout = self.layout()
        if layout is not None:
            layout.setSpacing(spacing)

    def set_open(self, open_: bool) -> None:
        """Open or close the group; a rebuild restores the state the reader left."""
        if open_ == self.toggle.isChecked():
            self._opened(open_)
            return
        self.toggle.setChecked(open_)  # emits toggled, which lands in _opened

    def _opened(self, open_: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if open_ else Qt.ArrowType.RightArrow)
        self.body.setVisible(open_)
        self.openChanged.emit(open_)
