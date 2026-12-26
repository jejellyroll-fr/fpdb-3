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

from PySide6.QtCore import QEvent, QRect, QSize, Qt, Signal
from PySide6.QtGui import QPainter, QTextLayout, QTextOption
from PySide6.QtWidgets import (
    QBoxLayout,
    QFormLayout,
    QGroupBox,
    QLabel,
    QLayout,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.i18n import gettext as _

__all__ = ["CollapsibleGroup", "ElidedLabel", "LabeledRow", "ResponsiveButtons", "ResponsiveFormGroup", "WrappingButton"]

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


class ResponsiveFormGroup(QGroupBox):
    """Stack labels above fields when their combined minimum width cannot fit."""

    def __init__(self, title: str) -> None:
        super().__init__()
        self.setAccessibleName(title)
        self.form = QFormLayout(self)
        # Start with the narrow minimum so the parent can actually shrink.
        self.form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        heading = QLabel(title)
        heading.setWordWrap(True)
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)
        self.form.addRow(heading)

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        labels: list[int] = []
        fields: list[int] = []
        for row in range(self.form.rowCount()):
            for role, widths in ((QFormLayout.ItemRole.LabelRole, labels), (QFormLayout.ItemRole.FieldRole, fields)):
                item = self.form.itemAt(row, role)
                if item is not None:
                    widths.append(item.minimumSize().width())
        margins = self.form.contentsMargins()
        needed = max(labels, default=0) + max(fields, default=0) + margins.left() + margins.right()
        needed += max(0, self.form.horizontalSpacing())
        policy = QFormLayout.RowWrapPolicy.WrapLongRows if self.width() >= needed else QFormLayout.RowWrapPolicy.WrapAllRows
        if self.form.rowWrapPolicy() != policy:
            self.form.setRowWrapPolicy(policy)


class WrappingButton(QPushButton):
    """A native push button whose translated caption may wrap at word boundaries."""

    def __init__(self, caption: str) -> None:
        super().__init__(caption)
        self.setAccessibleName(caption)
        self.setToolTip(caption)
        policy = self.sizePolicy()
        policy.setHorizontalPolicy(QSizePolicy.Policy.Preferred)
        policy.setVerticalPolicy(QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def setText(self, text: str) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().setText(text)
        self.setAccessibleName(text)
        self.setToolTip(text)
        self.updateGeometry()
        self._fit_height()
        parent = self.parentWidget()
        if isinstance(parent, ResponsiveButtons):
            parent.fit_direction()

    def _fit_height(self) -> None:
        height = self.heightForWidth(self.width())
        if self.minimumHeight() != height:
            self.setMinimumHeight(height)
            parent = self.parentWidget()
            if isinstance(parent, ResponsiveButtons):
                parent.updateGeometry()

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        self._fit_height()

    def changeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._fit_height()

    def _lines(self, width: int) -> list[str]:
        # Qt handles word boundaries and falls back to grapheme boundaries for
        # a single word wider than the button. QTextLine offsets are UTF-16.
        lines = []
        option = QTextOption()
        option.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        for paragraph in self.text().split("\n"):
            if not paragraph:
                lines.append("")
                continue
            layout = QTextLayout(paragraph, self.font())
            layout.setTextOption(option)
            encoded = paragraph.encode("utf-16-le")
            layout.beginLayout()
            while (line := layout.createLine()).isValid():
                line.setLineWidth(max(1, width))
                start = line.textStart() * 2
                end = start + line.textLength() * 2
                lines.append(encoded[start:end].decode("utf-16-le"))
            layout.endLayout()
        return lines or [""]

    def _content_rect(self, width: int) -> QRect:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.rect = QRect(0, 0, width, 1000)
        return self.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, option, self)

    def paintEvent(self, _event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = "\n".join(self._lines(self._content_rect(self.width()).width()))
        painter = QPainter(self)
        self.style().drawControl(QStyle.ControlElement.CE_PushButton, option, painter, self)

    def minimumSizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        option = QStyleOptionButton()
        self.initStyleOption(option)
        option.text = ""
        metrics = self.fontMetrics()
        # A long unbroken translation must be able to shrink and wrap too.
        width = metrics.horizontalAdvance("MMM")
        return self.style().sizeFromContents(QStyle.ContentsType.CT_PushButton, option, QSize(width, metrics.height()), self)

    def heightForWidth(self, width: int) -> int:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        content = self._content_rect(width)
        lines = self._lines(content.width())
        return max(self.minimumSizeHint().height(), len(lines) * self.fontMetrics().lineSpacing() + 1000 - content.height())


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
        heights = [size.height() for size in sizes]
        height = max(heights, default=0)
        if self._box.direction() == QBoxLayout.Direction.TopToBottom:
            height = sum(heights) + max(0, len(heights) - 1) * self._box.spacing()
        return QSize(max((size.width() for size in sizes), default=0), height)

    def heightForWidth(self, width: int) -> int:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        sizes = self._sizes()
        if width >= self._inline_width():
            return max((size.height() for size in sizes), default=0)
        heights = [max(size.height(), item.heightForWidth(width)) if item.hasHeightForWidth() else size.height()
                   for i, size in enumerate(sizes) if (item := self._box.itemAt(i)) is not None]
        return sum(heights) + max(0, len(sizes) - 1) * self._box.spacing()

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        self.fit_direction()

    def event(self, event) -> bool:
        result = super().event(event)
        if event.type() == QEvent.Type.LayoutRequest and hasattr(self, "_box"):
            self.fit_direction()
        return result

    def fit_direction(self) -> None:
        """Reflow after a resize or a change to a button's text or font."""
        if getattr(self, "_fitting", False):
            return
        self._fitting = True
        try:
            self._fit_direction()
        finally:
            self._fitting = False

    def _fit_direction(self) -> None:
        direction = QBoxLayout.Direction.LeftToRight if self.width() >= self._inline_width() else QBoxLayout.Direction.TopToBottom
        if self._box.direction() != direction:
            self._box.setDirection(direction)
            self.updateGeometry()
        footer = self.parentWidget()
        footer_layout = footer.layout() if footer is not None else None
        if footer is not None and footer.objectName() == "filterSidebar" and footer_layout is not None:
            margins = footer_layout.contentsMargins()
            height = self.heightForWidth(self.width()) + margins.top() + margins.bottom()
            if footer.minimumHeight() != height:
                footer.setMinimumHeight(height)
                parent = footer.parentWidget()
                outer = parent.layout() if parent is not None else None
                if outer is not None:
                    outer.invalidate()
                    outer.activate()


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


class _GroupToggle(QToolButton):
    """Keep the full accessible group name when its caption needs an ellipsis."""

    def __init__(self, title: str, parent: QWidget) -> None:
        super().__init__(parent)
        self._title = title
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setText(title)
        self.setAccessibleName(title)
        description = _("Show or hide the filters this report does not need on screen")
        self.setToolTip(f"{title}\n{description}")

    def minimumSizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        hint = super().minimumSizeHint()
        return QSize(min(hint.width(), self.fontMetrics().horizontalAdvance("…") + 32), hint.height())

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        text = self.fontMetrics().elidedText(self._title, Qt.TextElideMode.ElideRight, max(1, self.width() - 32))
        if self.text() != text:
            self.setText(text)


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
        self.toggle = _GroupToggle(title, self)
        self.toggle.setObjectName("filterGroupToggle")
        self.toggle.setCheckable(True)
        self.toggle.setAutoRaise(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setArrowType(Qt.ArrowType.RightArrow)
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
