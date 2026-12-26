"""Movable table columns whose order and widths survive a reload and a restart (#944).

The Hand Viewer remembered which columns were shown (#917), but a dragged or
resized header was lost on the next page or the next start. A
:class:`ColumnLayout` makes a table's header movable and keeps, under the table's
own name in the user's config (``Configuration.get_table_layout``):

* the order of the columns, once the user has moved one;
* the width of each column the user has resized. The others keep fitting their
  contents, as the tables did before: :meth:`ColumnLayout.fit` fits every column,
  then puts the user's widths back.

A table can open with a display order of its own (``default_order``): the columns a
reader needs first, so they are still on screen at half width (#1378). It is what
shows until the user moves a column, and what Reset columns goes back to; it is
never saved, so it does not count as the user's choice.

Columns are named by a key that does not change between versions (a stat alias, a
column name), never by position. A saved layout is restored only for the columns
it names that the table still has: a column added in a new version takes its
default place after them, and none of the others shifts.

After an idea of thecrawler1's fork (``table_columns.py``).
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator, Sequence
from typing import Any

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QMenu, QTableView

from fpdb_3_legacy import help_links, stat_glossary
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("table_columns")

MIN_WIDTH = 20
MAX_WIDTH = 2000
SAVE_DELAY_MS = 400  # a drag resizes many times: save once it stops


def merged_order(saved: list[str], keys: list[str]) -> list[int]:
    """The logical columns in display order: the saved ones first, then the new ones.

    ``keys[logical]`` names each column. Keys the table no longer has are dropped;
    a column the saved order does not name keeps its default (logical) order after
    the named ones, so a new column never moves the columns the user placed.
    """
    position = {key: logical for logical, key in enumerate(keys)}
    named = [position[key] for key in dict.fromkeys(saved) if key in position]
    placed = set(named)
    return named + [logical for logical in range(len(keys)) if logical not in placed]


class ColumnLayout(QObject):  # pylint: disable=too-many-instance-attributes  # view, storage, debounce
    """The saved column order and widths of one table view."""

    def __init__(
        self,
        view: QTableView,
        name: str,
        config: Any,
        key_for: Callable[[int], str | None] | None = None,
        default_order: Sequence[str] = (),
        previous_default_order: Sequence[str] = (),
    ) -> None:
        super().__init__(view)
        self.view = view
        self.name = name
        self._config = config
        self._key_for = key_for
        self._default_order = list(default_order)
        self._order: list[str] = []
        self._widths: dict[str, int] = {}
        self._programmatic = 0
        self._remember_order_on_resize = bool(previous_default_order)
        self._load(previous_default_order)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.save)

        header = view.horizontalHeader()
        header.setSectionsMovable(True)
        header.sectionMoved.connect(self._section_moved)
        header.sectionResized.connect(self._section_resized)

    # ------------------------------------------------------------------ keys
    def keys(self) -> list[str]:
        """The key of each logical column of the current model."""
        model = self.view.model()
        if model is None:
            return []
        keys = []
        for logical in range(model.columnCount()):
            key = self._key_for(logical) if self._key_for is not None else None
            if not key:
                key = str(model.headerData(logical, Qt.Orientation.Horizontal) or f"#{logical}")
            keys.append(str(key))
        return keys

    # --------------------------------------------------------------- storage
    def _load(self, previous_default_order: Sequence[str] = ()) -> None:
        getter = getattr(self._config, "get_table_layout", None)
        layout = getter(self.name) if callable(getter) else None
        if not isinstance(layout, dict):
            return
        order = layout.get("order")
        if isinstance(order, list):
            self._order = [str(key) for key in order]
        widths = layout.get("widths")
        if isinstance(widths, dict):
            self._widths = {
                str(key): int(width)
                for key, width in widths.items()
                if isinstance(width, int) and MIN_WIDTH <= width <= MAX_WIDTH
            }
        # Older layouts could save widths without recording their visible order.
        if self._widths and not self._order and previous_default_order:
            self._order = list(previous_default_order)

    def save(self) -> None:
        """Write the layout to the config now."""
        self._save_timer.stop()
        setter = getattr(self._config, "set_table_layout", None)
        if not callable(setter):
            return
        layout = {key: value for key, value in (("order", self._order), ("widths", self._widths)) if value}
        try:
            setter(self.name, layout or None)
        except Exception:  # noqa: BLE001 # pylint: disable=broad-exception-caught  # a layout is not worth an error
            log.exception("Could not save the column layout of %s", self.name)

    # ---------------------------------------------------------------- applying
    @contextlib.contextmanager
    def programmatic(self) -> Iterator[None]:
        """Moves and resizes the code makes, not the user: they are not saved."""
        self._programmatic += 1
        try:
            yield
        finally:
            self._programmatic -= 1

    def restore(self) -> None:
        """Put the saved order and widths on the current model's columns."""
        keys = self.keys()
        if not keys:
            return
        with self.programmatic():
            order = self._order or self._default_order
            if order:
                self._arrange(merged_order(order, keys))
            self._apply_widths(keys)

    def _arrange(self, logicals: list[int]) -> None:
        header = self.view.horizontalHeader()
        for visual, logical in enumerate(logicals):
            header.moveSection(header.visualIndex(logical), visual)

    def fit(self) -> None:
        """Fit the columns to their contents, keeping the widths the user chose."""
        with self.programmatic():
            self.view.resizeColumnsToContents()
            self._apply_widths(self.keys())

    def fit_column(self, logical: int) -> None:
        """Fit one column (just shown again), unless the user sized it."""
        with self.programmatic():
            self.view.resizeColumnToContents(logical)
            self._apply_widths(self.keys())

    def apply_saved_widths(self) -> None:
        """Put the user's widths back after the table sized its columns itself."""
        with self.programmatic():
            self._apply_widths(self.keys())

    def _apply_widths(self, keys: list[str]) -> None:
        header = self.view.horizontalHeader()
        for logical, key in enumerate(keys):
            width = self._widths.get(key)
            if width is not None and not self.view.isColumnHidden(logical):
                header.resizeSection(logical, width)

    def forget_widths(self) -> None:
        """Fit columns to contents from now on ("Fit columns to contents")."""
        self._widths.clear()
        self.fit()
        self.save()

    def reset(self) -> None:
        """Default order and widths, and forget the saved layout (Reset columns)."""
        self._order = []
        self._widths.clear()
        with self.programmatic():
            self._arrange(merged_order(self._default_order, self.keys()))
            self.view.resizeColumnsToContents()
        self.save()

    # ------------------------------------------------------------ user changes
    def _section_moved(self, *_args) -> None:
        if self._programmatic:
            return
        header = self.view.horizontalHeader()
        keys = self.keys()
        self._order = [keys[header.logicalIndex(visual)] for visual in range(header.count()) if visual < len(keys)]
        self._save_timer.start()

    def _section_resized(self, logical: int, old_size: int, new_size: int) -> None:
        # Hiding a column resizes it to 0 and showing it back from 0: not the user.
        if self._programmatic or not old_size or not new_size:
            return
        keys = self.keys()
        if logical >= len(keys):
            return
        if self._remember_order_on_resize and not self._order:
            self._section_moved()
        self._widths[keys[logical]] = max(MIN_WIDTH, min(MAX_WIDTH, new_size))
        self._save_timer.start()

    # ------------------------------------------------------------------- menus
    def add_header_actions(self, menu: QMenu) -> None:
        """Add Fit columns to contents and Reset columns to a header menu."""
        fit = menu.addAction(_("Fit columns to contents"))
        fit.triggered.connect(self.forget_widths)
        reset = menu.addAction(_("Reset columns"))
        reset.triggered.connect(self.reset)

    def add_stat_help_action(self, menu: QMenu, key: str) -> None:
        """Add "What is this stat?" for a column the glossary documents (#1137).

        The reports name their columns with stat aliases and legacy XML
        titles, and the glossary resolves both to the reviewed page of the
        stat. A column whose key the glossary cannot resolve to exactly one
        page -- a header that is not a stat, or an abbreviation several stats
        share -- gets no action rather than a guessed page. Opening the page
        reads no configuration and no database.
        """
        result = stat_glossary.lookup(key)
        if result.kind != stat_glossary.RESOLVED:
            return
        action = menu.addAction(_("What is this stat?"))
        action.setToolTip(result.title)
        action.triggered.connect(lambda: help_links.open_stat_help(key))

    def install_header_menu(self) -> None:
        """A header menu with the layout actions, for a table that has none."""
        header = self.view.horizontalHeader()
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        def show_menu(position) -> None:
            menu = QMenu(self.view)
            self.add_header_actions(menu)
            logical = header.logicalIndexAt(position)
            keys = self.keys()
            if 0 <= logical < len(keys):
                self.add_stat_help_action(menu, keys[logical])
            menu.exec(header.viewport().mapToGlobal(position))

        header.customContextMenuRequested.connect(show_menu)
