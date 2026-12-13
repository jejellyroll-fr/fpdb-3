"""A :class:`MultiSelect` as the view of a legacy dict of check boxes (#951).

``Filters`` keeps one ``QCheckBox`` per value in ``cbGames``, ``cbLimits``...
and every getter, the hero/site cascade (``setChecked``, ``setEnabled``,
``setVisible``) and many tests read or drive those boxes. They stay the source
of truth: they are moved into a hidden holder, and the multi-select shows the
ones that are offered (enabled and not hidden) and writes the user's choice
back to them. The boxes are never shown themselves, so the cascade can keep
calling ``setVisible(True)`` on them without opening a stray window.

The view refreshes on the next event-loop turn after any box changes, so a
cascade touching fifty boxes rebuilds the list once.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QCheckBox, QVBoxLayout, QWidget

from fpdb_3_legacy.filter_model import Selection
from fpdb_3_legacy.filter_model.state import Mode
from fpdb_3_legacy.filter_multiselect import MultiSelect, Option

__all__ = ["CheckboxMirror"]

_WATCHED = (QEvent.Type.EnabledChange, QEvent.Type.ShowToParent, QEvent.Type.HideToParent)


class CheckboxMirror(QObject):
    def __init__(
        self,
        frame: QWidget,
        layout: QVBoxLayout,
        boxes: dict[str, QCheckBox],
        *,
        group_of: Callable[[str], str | None] | None = None,
        sort_key_of: Callable[[str], tuple[Any, ...] | None] | None = None,
        name: str = "",
    ) -> None:
        super().__init__(frame)
        self.boxes = boxes
        self._group_of = group_of
        self._sort_key_of = sort_key_of
        self._busy = False
        self._pending = False
        self.holder = QWidget(frame)
        self.holder.hide()
        for box in boxes.values():
            box.setParent(self.holder)
            box.setVisible(True)  # explicit "shown": a hidden parent keeps it off screen
            box.toggled.connect(self.schedule)
            box.installEventFilter(self)
        self.select = MultiSelect(frame)
        if name:
            self.select.setAccessibleName(name)
        self.select.selectionChanged.connect(self._write_back)
        layout.addWidget(self.select)
        self.refresh()

    def eventFilter(self, _obj: QObject, event: QEvent) -> bool:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        if event.type() in _WATCHED:
            self.schedule()
        return False

    def schedule(self, *_args: object) -> None:
        if self._busy or self._pending:
            return
        self._pending = True
        QTimer.singleShot(0, self, self._deferred)

    def _deferred(self) -> None:
        self._pending = False
        self.refresh()

    def offered(self) -> list[str]:
        return [key for key, box in self.boxes.items() if box.isEnabled() and not box.isHidden()]

    def refresh(self) -> None:
        """Rebuild the view from the boxes' current state."""
        keys = self.offered()
        options = [
            Option(
                key,
                self.boxes[key].text(),
                self._group_of(key) if self._group_of else None,
                self._sort_key_of(key) if self._sort_key_of else None,
            )
            for key in keys
        ]
        checked = [key for key in keys if self.boxes[key].isChecked()]
        self._busy = True
        try:
            self.select.set_options(options)
            if keys and len(checked) == len(keys):
                selection = Selection.all()
            else:
                selection = Selection.subset(checked)
            self.select.set_selection(selection)
        finally:
            self._busy = False

    def _write_back(self) -> None:
        if self._busy:
            return
        selection = self.select.selection()
        self._busy = True
        try:
            for key in self.offered():
                self.boxes[key].setChecked(selection.mode is Mode.ALL or selection.contains(key))
        finally:
            self._busy = False
