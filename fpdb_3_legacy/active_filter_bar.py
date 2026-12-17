"""Removable chips above the results, for the applied filters (#951)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtWidgets import QLabel, QLayout, QLayoutItem, QSizePolicy, QToolButton, QWidget

from fpdb_3_legacy.filter_chips import Chip
from fpdb_3_legacy.i18n import gettext as _

__all__ = ["ActiveFilterBar"]


class _FlowLayout(QLayout):
    """Chips wrap onto further lines instead of widening the report."""

    def __init__(self, parent: QWidget | None = None, spacing: int = 4) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item: QLayoutItem) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> QLayoutItem | None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def hasHeightForWidth(self) -> bool:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        return self._place(QRect(0, 0, width, 0), apply=False)

    def setGeometry(self, rect: QRect) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().setGeometry(rect)
        self._place(rect, apply=True)

    def sizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Every chip side by side, on one row.

        A layout that has height-for-width owes Qt two answers that agree: this
        hint, and ``heightForWidth`` at the width it returned. Answering with
        ``minimumSize()`` -- as the Qt flow layout example does -- claimed a
        one-chip-wide bar and therefore a stack of rows as its preferred height;
        Qt then made the widget's hint that tall, and every container that sizes
        by a hint rather than by height-for-width (a splitter, a stacked page)
        reserved that band of blank space above the report (#1084).
        """
        height = 0
        width = 0
        for item in self._items:
            hint = item.sizeHint()
            width += hint.width() + (self.spacing() if width else 0)
            height = max(height, hint.height())
        margins = self.contentsMargins()
        return QSize(
            width + margins.left() + margins.right(),
            height + margins.top() + margins.bottom(),
        )

    def minimumSize(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return size + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _place(self, rect: QRect, *, apply: bool) -> int:
        margins = self.contentsMargins()
        area = rect.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x, y, line_height = area.x(), area.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            if x + hint.width() > area.right() + 1 and line_height > 0:
                x, y, line_height = area.x(), y + line_height + self.spacing(), 0
            if apply:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x += hint.width() + self.spacing()
            line_height = max(line_height, hint.height())
        return y + line_height - rect.y() + margins.bottom()


class ActiveFilterBar(QWidget):
    """Chips for the population on screen; a removable one asks for its criterion to be cleared.

    A load that produced no result leaves the previous chips in place and says why here,
    so an empty bar is never mistaken for an empty population (#1087).

    Actions of the report live here too (#1088): an action that works on what the results
    show -- exporting the graph to a file -- belongs beside them, not under the filters
    where it competes with the one button that runs a query.
    """

    chipRemoveRequested = Signal(str)  # noqa: N815
    sidebarToggleRequested = Signal()  # noqa: N815

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("activeFilterBar")
        self.setAccessibleName(_("Applied filters"))
        # A plain QWidget paints a background from a stylesheet only when it is told to:
        # the bar has one of its own now, so that it is never drawn on whatever ground the
        # report's results pane happens to use (#1124).
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._flow = _FlowLayout(self)
        self._chips: tuple[Chip, ...] = ()
        self._pending = False
        self._pending_names: tuple[str, ...] = ()  # the criteria that differ, by name (#1089)
        self._toggle: QToolButton | None = None
        self._actions: list[QToolButton] = []  # the report's own actions, kept across rebuilds
        self._pending_label = QLabel(_("Changes not applied"))
        self._pending_label.setObjectName("mutedLabel")
        self._pending_label.setToolTip(_("The filters changed since the results were loaded."))
        self._status_label = QLabel("")
        self._status_label.setObjectName("mutedLabel")
        self._status = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        # Theme-aware through the palette; nothing here is a fixed colour.
        self.setStyleSheet(
            "QToolButton#filterChip, QLabel#filterChipFixed {"
            " border: 1px solid palette(mid); border-radius: 10px;"
            " padding: 1px 8px; background: palette(base); }"
            "QToolButton#filterChip:hover, QToolButton#filterChip:focus {"
            " border-color: palette(highlight); }"
            "QToolButton#filterBarAction {"
            " border: 1px solid palette(mid); border-radius: 4px;"
            " padding: 1px 8px; background: palette(base); }"
            "QToolButton#filterBarAction:hover, QToolButton#filterBarAction:focus {"
            " border-color: palette(highlight); }",
        )
        self.hide()

    def add_action(self, text: str, tooltip: str, callback: Callable[[], None]) -> QToolButton:
        """Add an action of the report to the bar, and keep it across every rebuild (#1088).

        The bar rebuilds its row whenever the chips change, so the buttons of the report
        have to outlive that: they are held here and put back with the chips, instead of
        being deleted with them.
        """
        button = QToolButton(self)
        button.setObjectName("filterBarAction")
        button.setText(text)
        button.setToolTip(tooltip or text)
        button.setAccessibleName(text)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False: callback())
        self._actions.append(button)
        self._rebuild()
        return button

    def enable_sidebar_toggle(self, collapsed: bool = False) -> None:
        """Show a button that hides or shows the sidebar; the bar then stays visible.

        It is drawn as a button rather than as flat text on the bar: the theme gives it a
        field, a ring and a state for each way it can be pointed at, so it reads on the
        bar's own ground and shows where the keyboard is (#1124).
        """
        if self._toggle is None:
            self._toggle = QToolButton(self)
            self._toggle.setObjectName("filterSidebarToggle")
            self._toggle.setCursor(Qt.CursorShape.PointingHandCursor)
            self._toggle.clicked.connect(lambda _checked=False: self.sidebarToggleRequested.emit())
        self.set_sidebar_collapsed(collapsed)
        self._rebuild()

    def set_sidebar_collapsed(self, collapsed: bool) -> None:
        if self._toggle is None:
            return
        self._toggle.setText(_("Show filters") if collapsed else _("Hide filters"))
        self._toggle.setToolTip(_("Show the filter sidebar") if collapsed else _("Hide the filter sidebar"))
        self._toggle.setAccessibleName(self._toggle.toolTip())

    @property
    def chips(self) -> tuple[Chip, ...]:
        return self._chips

    @property
    def pending(self) -> bool:
        return self._pending

    @property
    def status(self) -> str:
        """What the bar says about a load that produced no result (#1087)."""
        return self._status

    def set_chips(self, chips: Sequence[Chip]) -> None:
        self._chips = tuple(chips)
        self._rebuild()

    def set_pending(self, pending: bool, names: Sequence[str] = ()) -> None:
        """Say that the sidebar holds edits the results do not show, and which ones (#1089).

        ``names`` are the criteria that differ; naming them is what makes the state
        readable with the sidebar collapsed, where the chips and this line are all
        that is left of the filters.
        """
        labeled = tuple(names)
        if pending != self._pending or labeled != self._pending_names:
            self._pending = pending
            self._pending_names = labeled
            self._rebuild()

    def set_status(self, text: str) -> None:
        """Say why a load left the previous results on screen; empty clears it (#1087)."""
        if text != self._status:
            self._status = text
            self._status_label.setText(text)
            self._rebuild()

    def _rebuild(self) -> None:
        while (item := self._flow.takeAt(0)) is not None:
            widget = item.widget()
            if widget is not None and widget not in (
                self._pending_label,
                self._status_label,
                self._toggle,
                *self._actions,
            ):
                widget.setParent(None)
                widget.deleteLater()
        self._pending_label.setParent(None)
        self._status_label.setParent(None)
        if self._toggle is not None:
            self._flow.addWidget(self._toggle)
            self._toggle.show()
        for chip in self._chips:
            widget = self._button(chip)
            self._flow.addWidget(widget)
            widget.show()
        if self._pending:
            self._pending_label.setText(
                _("Changes not applied: {names}").format(names=", ".join(self._pending_names))
                if self._pending_names
                else _("Changes not applied")
            )
            self._pending_label.setAccessibleName(self._pending_label.text())
            self._flow.addWidget(self._pending_label)
            self._pending_label.show()  # re-parenting hid it
        if self._status:
            self._flow.addWidget(self._status_label)
            self._status_label.show()
        for action in self._actions:
            self._flow.addWidget(action)
            action.show()
        self._flow.invalidate()
        self.setVisible(
            bool(self._chips) or self._pending or bool(self._status) or self._toggle is not None or bool(self._actions)
        )

    def _button(self, chip: Chip) -> QWidget:
        if not chip.removable:  # e.g. the hero: shown, not removable
            label = QLabel(chip.text, self)
            label.setObjectName("filterChipFixed")
            label.setToolTip(chip.tooltip or chip.text)
            return label
        button = QToolButton(self)
        button.setObjectName("filterChip")
        button.setProperty("criterion", chip.criterion)
        button.setToolTip(chip.tooltip or chip.text)
        button.setText(f"{chip.text}  ×")
        button.setAccessibleName(_("Remove filter: {name}").format(name=chip.text))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, c=chip.criterion: self.chipRemoveRequested.emit(c))
        return button
