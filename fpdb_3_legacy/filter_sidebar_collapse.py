"""Collapse and remember the filter sidebar of a report (#951).

Every report puts its sidebar first in a ``QSplitter``. This controller finds
that splitter when the sidebar is added to it and adds three things: a
double-click on the handle collapses or restores the sidebar, a toggle (the
button in the applied-filter bar) does the same, and the width and collapsed
state are remembered, shared by all the reports. Collapsing keeps the chips
visible, so the applied filters stay readable with the sidebar out of the way.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import shiboken6
from PySide6.QtCore import QEvent, QObject, QTimer, Signal
from PySide6.QtWidgets import QSplitter, QWidget

__all__ = ["SidebarCollapse"]

DEFAULT_WIDTH = 280
MIN_WIDTH = 120
SAVE_DELAY_MS = 300  # a drag is saved once it stops, not at every pixel (each save rewrites the configuration)


class SidebarCollapse(QObject):  # pylint: disable=too-many-instance-attributes  # a controller: widgets, state, store, timer
    collapsedChanged = Signal(bool)  # noqa: N815

    def __init__(
        self,
        sidebar: QWidget,
        load: Callable[[], Any] | None = None,
        save: Callable[[dict[str, Any] | None], None] | None = None,
    ) -> None:
        super().__init__(sidebar)
        self._sidebar = sidebar
        self._load = load
        self._save = save
        self._splitter: QSplitter | None = None
        self._handle: QWidget | None = None
        self._width = DEFAULT_WIDTH
        self._collapsed = False
        saved = self._saved()
        try:
            self._width = max(MIN_WIDTH, int(saved.get("width", DEFAULT_WIDTH)))
        except (TypeError, ValueError):
            self._width = DEFAULT_WIDTH
        self._collapsed = bool(saved.get("collapsed", False))
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._remember)
        sidebar.installEventFilter(self)
        if isinstance(sidebar.parent(), QSplitter):
            QTimer.singleShot(0, self, self._attach)

    # -- state ----------------------------------------------------------------

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    @property
    def attached(self) -> bool:
        return self._splitter is not None

    def _saved(self) -> dict[str, Any]:
        try:
            value = self._load() if self._load else None
        except Exception:  # noqa: BLE001 - a bad saved layout is no layout
            return {}
        return value if isinstance(value, dict) else {}

    def _remember(self) -> None:
        """Save the width and state now."""
        self._save_timer.stop()
        if self._save is not None:
            self._save({"width": self._width, "collapsed": self._collapsed})

    def flush(self) -> None:
        """Save at once what a drag has changed and not yet saved (the window is closing)."""
        if self._save_timer.isActive():
            self._remember()

    # -- splitter -------------------------------------------------------------

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        if obj is self._sidebar and event.type() == QEvent.Type.ParentChange and self._splitter is None:
            if isinstance(self._sidebar.parent(), QSplitter):
                QTimer.singleShot(0, self, self._attach)  # the splitter has not indexed it yet
        elif obj is self._handle and event.type() == QEvent.Type.MouseButtonDblClick:
            self.toggle()
            return True
        return False

    def _attach(self) -> None:
        splitter = self._sidebar.parent()
        if not isinstance(splitter, QSplitter) or self._splitter is not None:
            return
        index = splitter.indexOf(self._sidebar)
        if index < 0:
            return
        self._splitter = splitter
        splitter.setCollapsible(index, True)
        if index + 1 < splitter.count():
            self._handle = splitter.handle(index + 1)
            self._handle.installEventFilter(self)
            self._handle.setToolTip(self.tooltip())
        splitter.splitterMoved.connect(self._moved)
        QTimer.singleShot(0, self, self._apply)

    def tooltip(self) -> str:
        from fpdb_3_legacy.i18n import gettext as _

        return _("Double-click to hide or show the filters")

    def _index(self) -> int:
        return self._splitter.indexOf(self._sidebar) if self._splitter is not None else -1

    def _apply(self) -> None:
        """Put the splitter in the remembered state."""
        # Deferred calls are bound to this controller, so Qt drops them when the
        # report is destroyed; the splitter check covers a report torn down
        # while the controller's wrapper is still alive.
        if self._splitter is None or not shiboken6.isValid(self._splitter):
            return
        sizes = self._splitter.sizes()
        index = self._index()
        total = sum(sizes) or 1000
        width = 0 if self._collapsed else min(self._width, max(total - MIN_WIDTH, MIN_WIDTH))
        sizes[index] = width
        rest = max(total - width, 1)
        if len(sizes) == 2:
            sizes[1 - index] = rest
        self._splitter.setSizes(sizes)
        self.collapsedChanged.emit(self._collapsed)

    def _moved(self, *_args: object) -> None:
        """The user dragged the handle: follow what they did."""
        if self._splitter is None:
            return
        width = self._splitter.sizes()[self._index()]
        collapsed = width <= 0
        if not collapsed:
            self._width = max(MIN_WIDTH, width)
        if collapsed != self._collapsed:
            self._collapsed = collapsed
            self.collapsedChanged.emit(collapsed)
        self._save_timer.start()  # in memory now, on disk once the drag stops

    def toggle(self) -> None:
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed: bool, *, remember: bool = True) -> None:
        if collapsed == self._collapsed and self._splitter is not None:
            return
        self._collapsed = collapsed
        self._apply()
        if remember:
            self._remember()
