"""The closed control: one compact button that opens the catalogue (#1083).

Assignment and filtering are its two variants, never mixed; what it says while
closed is the vocabulary the filter sidebar already uses, and it reports when its
list is on screen so whoever plays hands behind it can hold playback.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QHideEvent, QKeyEvent, QResizeEvent
from PySide6.QtWidgets import QFrame, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from fpdb_3_legacy.filter_presentation import Summary, combined
from fpdb_3_legacy.hand_annotation_model import HandTag
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.tag_catalog import ASSIGN, FILTER, TagCatalogView
from fpdb_3_legacy.tag_icons import CONTROL_ICON_PX, tag_icon, theme_colors
from fpdb_3_legacy.tag_presentation import TagVisual, assignment_summary

MIN_CONTROL_HEIGHT = 24
#: How narrow the closed control may get before its value is elided instead.
MIN_CONTROL_WIDTH = 56
ARROW_ROOM = 22


class _TagPopup(QFrame):
    """The picker's own window: a surface outside the pane's stylesheet, so it carries one."""

    #: Fired whenever the window goes away, by any route: Close, Escape, a click outside.
    hidden = Signal()  # noqa: N815

    def __init__(self, owner: TagPicker) -> None:
        super().__init__(owner, Qt.WindowType.Popup)
        self.setObjectName("tagPickerPopup")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.view = TagCatalogView(self, mode=owner.mode, colors=owner.colors)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setSpacing(0)
        layout.addWidget(self.view)
        colors = theme_colors()
        self.setStyleSheet(
            f"QFrame#tagPickerPopup {{ border: 1px solid {colors['border']}; background: {colors['surface_panel']}; }}"
        )

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Announce the end of the popup, however it ended, so a hold can be released."""
        super().hideEvent(event)
        self.hidden.emit()


class TagPicker(QToolButton):  # pylint: disable=too-many-instance-attributes  # a control and its popup
    """The compact closed control: a tag icon, the value it holds, and the whole of it.

    Two variants, kept apart (#1083). In the assignment variant a toggle adds or
    removes that one tag and nothing else -- a mixed selection is never replaced
    wholesale -- and the footer offers a clear action and the one Manage tags
    action. In the filter variant the same list chooses tags to filter by, with
    ANY/ALL and a clear. What it says when closed is the vocabulary of #1089: the
    value in the button, every value in the tooltip and the accessible
    description, and the criterion and its value as the accessible name.
    """

    tagToggled = Signal(int, bool)  # noqa: N815
    clearRequested = Signal()  # noqa: N815
    manageRequested = Signal()  # noqa: N815
    createRequested = Signal(str)  # noqa: N815
    modeChanged = Signal(str)  # noqa: N815
    #: Fired before the list opens, so the owner can re-read the catalogue.
    aboutToOpen = Signal()  # noqa: N815
    #: True when the list is on screen, False when it goes away by any route, so
    #: whoever plays hands behind the picker can hold playback for its lifetime.
    popupOpenChanged = Signal(bool)  # noqa: N815

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        mode: str = ASSIGN,
        label: str | None = None,
        colors: dict[str, str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tagPicker")
        self.mode = mode
        self.colors = colors or theme_colors()
        self._label = _("Tags") if label is None else label
        self._criterion = self._label
        self._summary: Summary = assignment_summary(())
        self._popup = _TagPopup(self)
        self._popup_open = False
        self._popup.hidden.connect(self._popup_hidden)
        self._popup.view.assignedChanged.connect(self._refresh_summary)
        self._popup.view.tagToggled.connect(self._on_toggled)
        self._popup.view.clearRequested.connect(self.clearRequested.emit)
        self._popup.view.manageRequested.connect(self.manageRequested.emit)
        self._popup.view.createRequested.connect(self.createRequested.emit)
        self._popup.view.modeChanged.connect(self.modeChanged.emit)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setArrowType(Qt.ArrowType.DownArrow)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(MIN_CONTROL_HEIGHT)
        self.setMinimumWidth(MIN_CONTROL_WIDTH)
        self.setIcon(tag_icon(TagVisual(id=0, name=self._label), size=CONTROL_ICON_PX, colors=self.colors))
        self.setToolTip(_("Filter: favorite hands by tag") if mode == FILTER else _("Tags of this hand"))
        self._style = ""
        self._styling = False
        self._apply_style()
        self.clicked.connect(self.show_popup)
        self._refresh_summary()

    def _apply_style(self) -> None:
        """Make the closed control look like one that opens a list (#1089, #1083).

        The pairs are the ones ``ThemeManager`` holds to WCAG AA in every built-in
        theme, and the arrow is the button's own: the menu indicator is suppressed,
        because the list this opens is not a ``QMenu``.
        """
        if self._styling:
            return
        self._styling = True
        colors = theme_colors()
        sheet = (
            f"QToolButton#tagPicker {{ background: {colors['surface_panel']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; border-radius: 5px; padding: 0 6px;"
            f" text-align: left; min-height: {MIN_CONTROL_HEIGHT}px; }}"
            f"QToolButton#tagPicker:hover {{ border-color: {colors['accent']}; }}"
            f"QToolButton#tagPicker:focus {{ border: 2px solid {colors['accent']}; }}"
            f"QToolButton#tagPicker:disabled {{ color: {colors['muted_text']}; }}"
            "QToolButton#tagPicker::menu-indicator { image: none; width: 0; }"
        )
        try:
            if sheet != self._style:
                self._style = sheet
                self.setStyleSheet(sheet)
        finally:
            self._styling = False

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Follow a theme change: the control reads its colours from the palette."""
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_style()

    # -- public API ----------------------------------------------------
    def view(self) -> TagCatalogView:
        """The catalogue this picker shows, for a test or an owner that re-reads it."""
        return self._popup.view

    def set_label(self, label: str) -> None:
        """The name drawn beside the value when the control is closed."""
        self._label = label
        self._refresh_summary()

    def set_catalog(self, tags: Sequence[HandTag], assigned: Sequence[int] = ()) -> None:
        """Replace the catalogue and which tags are set."""
        self._popup.view.set_catalog(tags, assigned)
        self._refresh_summary()

    def set_assigned(self, assigned: Sequence[int]) -> None:
        """Mark these tags as set, without re-reading the catalogue."""
        self._popup.view.set_assigned(assigned)
        self._refresh_summary()

    def assigned(self) -> tuple[int, ...]:
        """The ids of the tags shown as set, as the catalogue reports them."""
        return self._popup.view.assigned()

    def summary(self) -> Summary:
        """What the closed control says, and the whole of what it stands for (#1089)."""
        return self._summary

    def set_tag_mode(self, mode: str) -> None:
        """Select ANY or ALL in the filter variant, silently."""
        self._popup.view.set_tag_mode(mode)

    def tag_mode(self) -> str:
        """ANY or ALL, as the filter variant holds them."""
        return self._popup.view.tag_mode()

    def setAccessibleName(self, name: str) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """The criterion's own name; what it holds is said with it (#1089)."""
        self._criterion = name
        super().setAccessibleName(name)
        self._refresh_summary()

    def show_popup(self) -> None:
        """Open the catalogue, asking the owner for a fresh one first."""
        self.aboutToOpen.emit()
        self._popup.view.search.clear()
        self._popup.setMinimumWidth(max(self.width(), 260))
        self._popup.resize(self._popup.minimumWidth(), 320)
        self._popup.move(self.mapToGlobal(self.rect().bottomLeft()))
        self._popup.show()
        self._popup.view.search.setFocus()
        if not self._popup_open:
            self._popup_open = True
            self.popupOpenChanged.emit(True)

    def close_popup(self) -> None:
        """Close the catalogue; the tags it was showing stay as they were."""
        self._popup.close()

    @property
    def popup_open(self) -> bool:
        """Whether the list is on screen, and the hold it took is in place."""
        return self._popup_open

    def focus_list(self) -> None:
        """Give the catalogue list the keyboard."""
        self._popup.view.focus_list()

    def sizeHint(self) -> QSize:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        hint = super().sizeHint()
        return QSize(hint.width() + ARROW_ROOM, max(hint.height(), MIN_CONTROL_HEIGHT))

    # -- internals -----------------------------------------------------
    def _popup_hidden(self) -> None:
        """The list left the screen: say so once, whoever closed it."""
        if self._popup_open:
            self._popup_open = False
            self.popupOpenChanged.emit(False)

    def _on_toggled(self, tag_id: int, checked: bool) -> None:
        self.tagToggled.emit(tag_id, checked)

    def _refresh_summary(self) -> None:
        assigned = set(self._popup.view.assigned())
        names = [tag.name for tag in self._popup.view.tags() if tag.id in assigned]
        self._summary = assignment_summary(names)
        self.setToolTip(self._summary.detail or self._summary.text)
        super().setAccessibleName(self._summary.named(self._criterion))
        self.setAccessibleDescription(self._summary.detail or self._summary.text)
        self._show_summary()

    def _show_summary(self) -> None:
        """Draw the value, shortened with an ellipsis when the control is too narrow."""
        text = combined(self._label, self._summary.text)
        room = self.width() - ARROW_ROOM
        if room > 0:
            text = self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, room)
        if text != self.text():
            self.setText(text)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        self._show_summary()
