"""The searchable catalogue of tags, shared by every surface (#1083).

Default tags first, then the ones written by hand, each row carrying its icon and
naming itself to a screen reader; the search takes what is typed literally and the
footer offers Clear, Manage and New tag. Filtering by tags adds ANY/ALL.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import (
    QEvent,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRegularExpression,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QFont, QKeyEvent, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QListView,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hand_annotation_model import TAG_ORIGIN_PRESET, HandTag
from fpdb_3_legacy.hand_bookmark_filters import TAGS_ALL, TAGS_ANY
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.tag_icons import ICON_PX, tag_icon, theme_colors
from fpdb_3_legacy.tag_presentation import TagVisual, visual

#: The two jobs a picker can have, kept apart on purpose (#1083): assigning tags
#: to the hands on screen adds and removes single tags, while filtering by tags
#: has ANY/ALL and a clear. One control, two vocabularies, never mixed.
ASSIGN = "assign"
FILTER = "filter"

ID_ROLE = Qt.ItemDataRole.UserRole
HEADER_ROLE = Qt.ItemDataRole.UserRole + 1
GROUP_ROLE = Qt.ItemDataRole.UserRole + 2


# -- the searchable catalogue ---------------------------------------------


class _SearchProxy(QSortFilterProxyModel):
    """Case-insensitive search over a tag's name, its group and its description.

    What is searched is the text the person typed, taken literally: a tag is free
    text and may hold a dot, a bracket or a star, and none of them may match
    anything but themselves (#1089, #1083). A group header stays while one of its
    tags matches.
    """

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._needle = ""

    def set_search(self, text: str) -> None:
        """Narrow the list to the tags holding ``text``; empty text shows all of them."""
        self._needle = text.casefold()
        self.setFilterRegularExpression(QRegularExpression.escape(text))

    def filterAcceptsRow(self, row: int, parent: QModelIndex | QPersistentModelIndex) -> bool:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        model = self.sourceModel()
        needle = self._needle
        if not needle:
            return True

        def matches(index: QModelIndex) -> bool:
            haystack = f"{index.data(Qt.ItemDataRole.DisplayRole)} {index.data(GROUP_ROLE) or ''}"
            haystack += f" {index.data(Qt.ItemDataRole.ToolTipRole) or ''}"
            return needle in haystack.casefold()

        index = model.index(row, 0, parent)
        if not index.data(HEADER_ROLE):
            return matches(index)
        group = index.data(GROUP_ROLE)
        rows = (model.index(r, 0, parent) for r in range(model.rowCount(parent)))
        return any(i.data(GROUP_ROLE) == group and not i.data(HEADER_ROLE) and matches(i) for i in rows)


class _SearchField(QLineEdit):
    """The search box: typing narrows the list, Escape takes back one thing at a time.

    Escape clears what was typed before it closes the popup -- the first press is
    how a reader gets back to the whole catalogue, the second closes it -- and
    Down reaches the list, so no tag needs the mouse (#1089, #1083).
    """

    def __init__(self, owner: TagCatalogView) -> None:
        super().__init__(owner)
        self._owner = owner
        self.setClearButtonEnabled(True)
        self.setPlaceholderText(_("Search tags"))
        self.setAccessibleName(_("Search tags"))
        self.setAccessibleDescription(_("Type to narrow the list of tags"))

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        key = event.key()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._owner.focus_list()
            event.accept()
            return
        if key == Qt.Key.Key_Escape:
            if self.text():
                self.clear()
            else:
                self._owner.dismiss()
            event.accept()
            return
        super().keyPressEvent(event)


class _ModeSwitch(QWidget):
    """The ANY/ALL pair, which only the filter variant puts in its layout (#1083).

    Its own control because it is its own job: two exclusive answers to "does a hand
    match one of these tags or all of them", with the group that keeps them exclusive
    and the accessibility text that says which is which.
    """

    #: The answer that was chosen: TAGS_ANY or TAGS_ALL.
    changed = Signal(str)  # noqa: N815

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.any_button = QPushButton(_("Any of these tags"))
        self.all_button = QPushButton(_("All of these tags"))
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        for index, (button, value) in enumerate(((self.any_button, TAGS_ANY), (self.all_button, TAGS_ALL))):
            button.setCheckable(True)
            button.setProperty("tagMode", value)
            button.setToolTip(
                _("A hand matches when it carries any one of them")
                if value == TAGS_ANY
                else _("A hand matches when it carries every one of them")
            )
            button.setAccessibleName(button.text())
            button.setAccessibleDescription(button.toolTip())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mode_group.addButton(button, index)
            row.addWidget(button)
        self.any_button.setChecked(True)
        self.mode_group.buttonClicked.connect(self._clicked)

    def tag_mode(self) -> str:
        """ANY or ALL, as it is set now."""
        return TAGS_ALL if self.all_button.isChecked() else TAGS_ANY

    def set_tag_mode(self, mode: str) -> None:
        """Select ANY or ALL without announcing a change of its own."""
        self.any_button.setChecked(mode != TAGS_ALL)
        self.all_button.setChecked(mode == TAGS_ALL)

    def _clicked(self, button: object) -> None:
        value = button.property("tagMode") if isinstance(button, QPushButton) else None
        if value:
            self.changed.emit(str(value))


class TagCatalogView(QWidget):  # pylint: disable=too-many-instance-attributes  # one reference per control
    """The searchable catalogue: checkable tags, grouped, with one explicit Manage action.

    It is the body of the picker's popup and the body of the bookmark dialog, so
    a person meets the same list in both places. It holds no repository: the owner
    hands it the catalogue and the ids a hand carries, and commits what the person
    toggles. The assignment variant has no destructive bulk action -- one tag is
    added or removed per toggle, never a whole selection replaced -- while the
    filter variant keeps the ANY/ALL choice and an explicit clear that the filter
    sidebar also offers (#1083).
    """

    tagToggled = Signal(int, bool)  # noqa: N815  # Qt naming: a tag id and whether it is now set
    #: Which tags are set changed, whatever changed it: the closed summary follows.
    assignedChanged = Signal()  # noqa: N815
    clearRequested = Signal()  # noqa: N815
    manageRequested = Signal()  # noqa: N815
    createRequested = Signal(str)  # noqa: N815
    modeChanged = Signal(str)  # noqa: N815

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        mode: str = ASSIGN,
        colors: dict[str, str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tagCatalogView")
        self._mode = mode
        self._colors = colors or theme_colors()
        self._tags: list[TagVisual] = []
        self._assigned: set[int] = set()
        self._updating = False
        self._emitting = False
        self._view_style = ""
        self._styling = False
        # Built here, not in a helper: it is one control with its own job, and holding
        # it as an attribute of the view is all the wiring it needs.
        self.mode_switch = _ModeSwitch(self)
        self.mode_switch.changed.connect(self.modeChanged.emit)

        self._build_controls()
        self._build_layout()
        self._apply_style()
        self._connect()
        self._sync_mode_buttons()
        self._sync_clear_button()

    def _build_controls(self) -> None:
        """Create one control per thing a person can do here, each named for a screen reader."""
        self.search = _SearchField(self)
        self.model = QStandardItemModel(self)
        self.proxy = _SearchProxy(self)
        self.proxy.setSourceModel(self.model)
        self.list = QListView()
        self.list.setObjectName("tagCatalogList")
        self.list.setUniformItemSizes(True)
        self.list.setModel(self.proxy)
        self.list.setAccessibleName(_("Tags"))
        self.list.setAccessibleDescription(_("Space applies or removes the current tag, Escape closes the list"))
        self.list.setSelectionMode(QListView.SelectionMode.SingleSelection)
        self.clear_button = QPushButton(_("Clear tags"))
        self.clear_button.setToolTip(_("Remove every tag from this hand; the tags stay in the catalogue"))
        self.manage_button = QPushButton(_("Manage tags…"))
        self.manage_button.setToolTip(_("Create, rename or delete tag definitions"))
        for button in (self.clear_button, self.manage_button):
            button.setAccessibleName(button.text())
            button.setAccessibleDescription(button.toolTip())
            button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_tag = QLineEdit()
        self.new_tag.setObjectName("tagNewName")
        self.new_tag.setPlaceholderText(_("New tag"))
        self.new_tag.setAccessibleName(_("New tag"))
        self.new_tag.setAccessibleDescription(_("Type a name and press Enter to create it and tag this hand"))
        self.add_button = QPushButton(_("Add"))
        self.add_button.setAccessibleName(_("Create the tag"))
        self.add_button.setCursor(Qt.CursorShape.PointingHandCursor)

    def _build_layout(self) -> None:
        """Search, list, then the row of actions this variant offers."""
        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(4)
        action_row.addWidget(self.mode_switch)
        if self._mode != FILTER:
            action_row.removeWidget(self.mode_switch)
            action_row.addWidget(self.new_tag, 1)
            action_row.addWidget(self.add_button)
        button_row = QHBoxLayout()
        button_row.setContentsMargins(0, 0, 0, 0)
        button_row.setSpacing(4)
        button_row.addWidget(self.clear_button)
        button_row.addStretch(1)
        button_row.addWidget(self.manage_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(3)
        layout.addWidget(self.search)
        layout.addWidget(self.list, 1)
        layout.addLayout(action_row)
        layout.addLayout(button_row)

    def _apply_style(self) -> None:
        """Draw the view in the roles the theme holds to a readable contrast (#945, #1083).

        ``palette(...)`` references alone were not enough: the application stylesheet
        gave these buttons the theme's accent as text over a light button, measured
        1.2:1 in dark_teal. Every pair below is one ``ThemeManager`` keeps at WCAG AA.
        """
        if self._styling:
            return
        self._styling = True
        colors = theme_colors()
        sheet = (
            f"QLineEdit {{ background: {colors['input']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; border-radius: 3px; padding: 2px 4px; }}"
            f"QLineEdit:focus {{ border-color: {colors['accent']}; }}"
            f"QListView {{ background: {colors['base']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; }}"
            "QListView::item { padding: 2px 4px; }"
            f"QListView::item:hover, QListView::item:selected {{ background: {colors['accent']};"
            f" color: {colors['highlighted_text']}; }}"
            f"QPushButton {{ background: {colors['surface_panel']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; border-radius: 3px; padding: 2px 6px; }}"
            f"QPushButton:disabled {{ color: {colors['muted_text']}; }}"
            f"QPushButton:hover, QPushButton:focus {{ border-color: {colors['accent']}; }}"
            f"QPushButton:checked {{ background: {colors['accent']}; color: {colors['highlighted_text']}; }}"
        )
        try:
            if sheet != self._view_style:
                self._view_style = sheet
                self.setStyleSheet(sheet)
        finally:
            self._styling = False

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Follow a theme change: the view reads its colours from the active palette.

        Only a palette change counts, never the style change its own stylesheet causes.
        """
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_style()

    def _connect(self) -> None:
        self.search.textChanged.connect(self._on_search)
        self.model.itemChanged.connect(self._on_item_changed)
        self.clear_button.clicked.connect(self.clearRequested.emit)
        self.manage_button.clicked.connect(self.manageRequested.emit)
        self.new_tag.returnPressed.connect(self._create)
        self.add_button.clicked.connect(self._create)
        self.setTabOrder(self.search, self.list)
        self.setTabOrder(self.list, self.clear_button)
        self.setTabOrder(self.clear_button, self.manage_button)

    # -- public API ----------------------------------------------------
    def mode(self) -> str:
        """Whether this lists tags to assign them or to filter by them."""
        return self._mode

    def set_mode(self, mode: str) -> None:
        """Put the widget in one of its two jobs without rebuilding it (filter only)."""
        self._mode = mode
        self._sync_mode_buttons()

    def tag_mode(self) -> str:
        """ANY or ALL, as the filter variant offers them."""
        return self.mode_switch.tag_mode()

    def set_tag_mode(self, mode: str) -> None:
        """Select ANY or ALL without announcing a change of its own."""
        self.mode_switch.set_tag_mode(mode)

    def set_catalog(self, tags: Sequence[HandTag], assigned: Sequence[int] = ()) -> None:
        """Replace the catalogue, keeping which tags are set.

        Re-reading a catalogue that has not changed only moves the check marks: the
        rows keep their identity, so the list never blinks, never loses its current
        row, and -- because an owner commits a toggle by re-reading -- the row that
        is emitting that toggle is never deleted under its own signal (#1083).
        """
        # The offered catalogue first, then the person's own tags: two groups, each
        # in the order the repository read them, so a position is never reordered here.
        shown = sorted((visual(tag) for tag in tags), key=lambda tag: tag.origin != TAG_ORIGIN_PRESET)
        self._assigned = {int(tag_id) for tag_id in assigned}
        if shown == self._tags:
            self._sync_checks()
            self._sync_clear_button()
            self.assignedChanged.emit()
            return
        self._tags = shown
        self._rebuild()
        self._sync_clear_button()
        self.assignedChanged.emit()

    def set_assigned(self, assigned: Sequence[int]) -> None:
        """Mark these tags as set, without touching the catalogue."""
        self._assigned = {int(tag_id) for tag_id in assigned}
        self._sync_checks()
        self._sync_clear_button()
        self.assignedChanged.emit()

    def assigned(self) -> tuple[int, ...]:
        """The ids of the tags shown as set, in catalogue order."""
        return tuple(tag.id for tag in self._tags if tag.id in self._assigned)

    def tags(self) -> tuple[TagVisual, ...]:
        """The catalogue this view was handed, in display order."""
        return tuple(self._tags)

    def visible_names(self) -> list[str]:
        """The tag names the search currently shows, headers excluded."""
        names = []
        for row in range(self.proxy.rowCount()):
            index = self.proxy.index(row, 0)
            if not index.data(HEADER_ROLE):
                names.append(str(index.data(Qt.ItemDataRole.DisplayRole)))
        return names

    def focus_list(self) -> None:
        """Give the list the keyboard, on the first tag the search still shows."""
        rows = (r for r in range(self.proxy.rowCount()) if not self.proxy.index(r, 0).data(HEADER_ROLE))
        first = next(rows, None)
        if first is not None:
            self.list.setCurrentIndex(self.proxy.index(first, 0))
        self.list.setFocus()

    def dismiss(self) -> None:
        """Close the surface holding this view, if it is a popup; inline it does nothing."""
        window = self.window()
        if window is not self and isinstance(window, QFrame):
            window.close()

    # -- internals -----------------------------------------------------
    def _on_search(self, text: str) -> None:
        self.proxy.set_search(text)

    def _rebuild(self) -> None:
        if self._emitting:
            # An owner that re-read a catalogue holding the tag just toggled lands here
            # from inside that row's own signal: clearing the model would delete the item
            # the signal is coming from. The rebuild waits one turn of the event loop.
            QTimer.singleShot(0, self._rebuild)
            return
        self._updating = True
        try:
            self.model.clear()
            bold = QFont()
            bold.setBold(True)
            group: str | None = None
            for tag in self._tags:
                if tag.origin != group:
                    group = tag.origin
                    header = QStandardItem(tag.group)
                    header.setFlags(Qt.ItemFlag.ItemIsEnabled)
                    header.setFont(bold)
                    header.setData(True, HEADER_ROLE)
                    header.setData(tag.group, GROUP_ROLE)
                    self.model.appendRow(header)
                self.model.appendRow(self._row(tag))
        finally:
            self._updating = False

    def _row(self, tag: TagVisual) -> QStandardItem:
        item = QStandardItem(tag.name)
        item.setCheckable(True)
        item.setEditable(False)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
        item.setCheckState(Qt.CheckState.Checked if tag.id in self._assigned else Qt.CheckState.Unchecked)
        item.setIcon(tag_icon(tag, size=ICON_PX, colors=self._colors))
        item.setData(tag.id, ID_ROLE)
        item.setData(tag.group, GROUP_ROLE)
        item.setData(False, HEADER_ROLE)
        item.setData(tag.accessible, Qt.ItemDataRole.AccessibleTextRole)
        item.setData(tag.tooltip, Qt.ItemDataRole.ToolTipRole)
        return item

    def _sync_checks(self) -> None:
        self._updating = True
        try:
            for row in range(self.model.rowCount()):
                item = self.model.item(row)
                if item is None or item.data(HEADER_ROLE):
                    continue
                checked = (
                    Qt.CheckState.Checked if int(item.data(ID_ROLE)) in self._assigned else Qt.CheckState.Unchecked
                )
                if item.checkState() != checked:
                    item.setCheckState(checked)
        finally:
            self._updating = False

    def _sync_clear_button(self) -> None:
        """Clearing is offered only when there is something to clear."""
        self.clear_button.setEnabled(bool(self._assigned))

    def _sync_mode_buttons(self) -> None:
        self.mode_switch.setVisible(self._mode == FILTER)

    def _on_item_changed(self, item: QStandardItem) -> None:
        if self._updating or item.data(HEADER_ROLE):
            return
        tag_id = int(item.data(ID_ROLE))
        checked = item.checkState() == Qt.CheckState.Checked
        if checked:
            self._assigned.add(tag_id)
        else:
            self._assigned.discard(tag_id)
        self._sync_clear_button()
        self.assignedChanged.emit()
        self._emitting = True
        try:
            self.tagToggled.emit(tag_id, checked)
        finally:
            self._emitting = False

    def _create(self) -> None:
        """Hand the typed name to the owner, which creates and assigns it in one go."""
        name = self.new_tag.text().strip()
        if not name:
            return
        self.createRequested.emit(name)
