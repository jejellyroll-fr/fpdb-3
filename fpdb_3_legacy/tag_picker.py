"""The closed control: one compact button that opens the catalogue (#1083).

Assignment and filtering are its two variants, never mixed; what it says while
closed is the vocabulary the filter sidebar already uses, and it reports when its
list is on screen so whoever plays hands behind it can hold playback.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication, QHideEvent, QKeyEvent, QResizeEvent
from PySide6.QtWidgets import QFrame, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from fpdb_3_legacy.filter_presentation import Summary, combined
from fpdb_3_legacy.hand_annotation_model import HandTag
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.tag_catalog import ASSIGN, FILTER, TagCatalogView
from fpdb_3_legacy.tag_icons import CONTROL_ICON_PX, tag_icon, tag_strip_icon, theme_colors
from fpdb_3_legacy.tag_presentation import TagVisual, assignment_summary

MIN_CONTROL_HEIGHT = 24
#: The floor of a control whose label and value are both shorter than this: a tag
#: icon, the arrow, and a couple of characters, never less. The real floor is the
#: one that still shows the label and the value whole, measured in
#: :meth:`TagPicker._minimum_summary_width`; this is only a last resort.
MIN_CONTROL_WIDTH = 56
#: The room the arrow takes at the right of the control, on top of what the style
#: reserves for the icon and the margins.
ARROW_ROOM = 22
#: What the style's own box model may round up for a value, over the room it is drawn
#: in: a floor measured exactly can come out a pixel short of the hint it must meet.
ROUNDING_PX = 2


def popup_position(size: QSize, control: QRect, anchor: QPoint | None = None) -> QPoint:
    """Where a popup of ``size`` opens, in global coordinates, whole on the screen.

    Under ``control`` when there is room, above it when there is not -- the rows these
    controls sit in are at the bottom of their windows, and a list opened downwards
    there put its *New tag* field below the edge of the screen. ``anchor`` is the point
    a menu was opened on and takes the control's place.
    """
    at = QRect(anchor, QSize(0, 0)) if anchor is not None else control
    screen = QGuiApplication.screenAt(at.topLeft()) or QGuiApplication.primaryScreen()
    below = QPoint(at.left(), at.top() + at.height())
    if screen is None:
        return below
    room = screen.availableGeometry()
    y = below.y()
    if y + size.height() > room.top() + room.height():
        y = at.top() - size.height()
    x = min(below.x(), room.left() + room.width() - size.width())
    return QPoint(max(x, room.left()), max(y, room.top()))


def takes_activation_key(event: QEvent) -> bool:
    """Whether ``event`` asks if a focused control wants Space or Return for itself.

    A window may bind Space to something else (the Replayer plays with it). A control
    reached with Tab has to keep the key that presses it, or it cannot be used without
    a mouse; Qt asks with a ShortcutOverride before it runs the window's shortcut.
    """
    return (
        event.type() == QEvent.Type.ShortcutOverride
        and isinstance(event, QKeyEvent)
        and event.key() in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
        and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)
    )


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
        compact: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tagPicker")
        self.mode = mode
        #: A compact control writes no value: it draws the icons of the tags it holds (a
        #: plain tag when there is none) and an arrow, and what they are is said in its
        #: tooltip and its accessible name. A row of controls that
        #: is already too wide for a small window (#976, #1088) cannot take a labelled
        #: control, and a labelled one below its legible width is the defect #976 fixed.
        self.compact = bool(compact)
        self._exact_height: int | None = None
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
        style = Qt.ToolButtonStyle.ToolButtonIconOnly if self.compact else Qt.ToolButtonStyle.ToolButtonTextBesideIcon
        self.setToolButtonStyle(style)
        # An arrow type is drawn in place of the icon, so a compact control, which has
        # nothing else to show, draws its own arrow after its icons instead.
        self.setArrowType(Qt.ArrowType.NoArrow if self.compact else Qt.ArrowType.DownArrow)
        self.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(MIN_CONTROL_HEIGHT)
        self.setIcon(tag_icon(TagVisual(id=0, name=self._label), size=CONTROL_ICON_PX, colors=self.colors))
        self.setToolTip(_("Filter: favorite hands by tag") if mode == FILTER else _("Tags of this hand"))
        self._style = ""
        self._styling = False
        self._apply_style()
        # ``clicked`` carries the checked state, which would arrive as the anchor and
        # be handed to QWidget.move(): the control opens its list itself, under itself
        # (#976). A surface opening it elsewhere passes the point explicitly.
        self.clicked.connect(self._open_from_click)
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
        exact = self._exact_height
        # The frame is 1 px on each side and the theme's own margin goes.
        box = ""
        if exact is not None:
            inner = exact - 2
            box = f" margin: 0; height: {inner}px; min-height: {inner}px; max-height: {inner}px;"
        sheet = (
            f"QToolButton#tagPicker {{ background: {colors['surface_panel']}; color: {colors['text']};"
            f" border: 1px solid {colors['border']}; border-radius: 5px; padding: 0 6px;"
            f" text-align: left; min-height: {MIN_CONTROL_HEIGHT}px;{box} }}"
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
            self._draw_strip()

    def event(self, event: QEvent) -> bool:  # Qt override
        """Keep Space and Return for the focused control, whatever the window binds them to."""
        if takes_activation_key(event):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Return opens the list as Space does."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            return
        super().keyPressEvent(event)

    # -- public API ----------------------------------------------------
    def view(self) -> TagCatalogView:
        """The catalogue this picker shows, for a test or an owner that re-reads it."""
        return self._popup.view

    def set_exact_height(self, pixels: int) -> None:
        """Be exactly this tall, whatever height the theme gives a tool button.

        For a control set among icons of one size; a height set on the widget alone is
        overruled by the stylesheet and the control comes out clipped.
        """
        self._exact_height = int(pixels)
        self._apply_style()
        self.setFixedHeight(self._exact_height)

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

    def show_popup(self, anchor: QPoint | None = None) -> None:
        """Open the catalogue, asking the owner for a fresh one first.

        ``anchor`` places the popup at a global point instead of under the closed
        control, which is what a surface opening the picker from a table row or a
        context menu needs (#976): the control itself may be elsewhere in a toolbar.
        """
        if anchor is not None and not isinstance(anchor, QPoint):
            raise TypeError(f"show_popup takes a QPoint or None, not {type(anchor).__name__}")
        self.aboutToOpen.emit()
        self._popup.view.search.clear()
        # The preferred width follows the labels, longer in a translation. The minimum does not:
        # a host stylesheet's own min-width (the replayer's is 78 px) stands in for it. What the
        # hidden list cached may predate the theme, so it is measured again.
        self._popup.view.updateGeometry()
        self._popup.setMinimumWidth(max(self.width(), 260, self._popup.sizeHint().width()))
        self._popup.resize(self._popup.minimumWidth(), max(320, self._popup.minimumSizeHint().height()))
        control = QRect(self.mapToGlobal(QPoint(0, 0)), self.size())
        self._popup.move(popup_position(self._popup.size(), control, anchor))
        self._popup.show()
        self._popup.view.search.setFocus()
        if not self._popup_open:
            self._popup_open = True
            self.popupOpenChanged.emit(True)

    def _open_from_click(self) -> None:
        """Open the list under the control when the control itself is clicked."""
        self.show_popup()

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
        """The width the value would need whole, never the shortened one it may be drawing.

        A hint read off the shortened string is smaller, so the layout around the
        control would keep it at that width and the value would stay shortened even
        after room appears (#976). The arrow and the style's own room come on top.
        """
        hint = super().sizeHint()
        whole = combined(self._label, self._summary.text)
        shortened = self.text()
        if not self.compact and whole != shortened:
            metrics = self.fontMetrics()
            hint = QSize(
                hint.width() + metrics.horizontalAdvance(whole) - metrics.horizontalAdvance(shortened),
                hint.height(),
            )
        extra = 0 if self.compact else ARROW_ROOM  # a compact control's arrow is part of its icon
        height = self._exact_height or max(hint.height(), MIN_CONTROL_HEIGHT)
        return QSize(hint.width() + extra, height)

    def _reserved_width(self) -> int:
        """What the style keeps for the icon, the margins and the frame, text aside.

        A ``QToolButton`` draws its text beside its icon with its own margins, so the
        width the text may use is neither the control's width nor the width less the
        arrow: the style's own reservation has to come off too, or the string elided
        for the room left still overflows the control it was elided for (#976).
        The style is asked what it adds around an empty value, so what comes back is
        the icon, the spacing and the frame and nothing of the text drawn now.
        """
        # What the hint asks for over the value it is asked to draw: a constant, since
        # the style adds the same icon, spacing and frame whatever the value is, so this
        # does not move as the value is shortened (#976).
        return max(0, super().sizeHint().width() - self.fontMetrics().horizontalAdvance(self.text()))

    def text_room(self, width: int | None = None) -> int:
        """The pixels a closed control ``width`` wide (its own by default) gives its text."""
        total = self.width() if width is None else width
        return max(0, total - self._reserved_width() - ARROW_ROOM)

    def _minimum_summary_width(self) -> int:
        """The narrowest control that still shows its label and the value "None" whole.

        Measured, never guessed: the label and the catalogue's own word for an empty
        selection, in the font in use. Below this the control would say "Tag…", which
        is not a value; the row around it has to make room or scroll instead (#976).
        """
        shortest = combined(self._label, _("None"))
        return self._reserved_width() + ARROW_ROOM + self.fontMetrics().horizontalAdvance(shortest) + ROUNDING_PX

    def _apply_minimum_width(self) -> None:
        """Keep the control wide enough for a legible value, and no wider than it must be.

        A compact control draws no value at all, so it needs neither the label nor the
        word for an empty selection: the icon, the arrow and the padding are its width.
        """
        if self.compact:
            self.setMinimumWidth(MIN_CONTROL_WIDTH)
            return
        self.setMinimumWidth(max(MIN_CONTROL_WIDTH, self._minimum_summary_width()))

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
        self.setToolTip(self._hint() if self.compact else self._summary.detail or self._summary.text)
        super().setAccessibleName(self._summary.named(self._criterion))
        self.setAccessibleDescription(self._summary.detail or self._summary.text)
        self._draw_strip()
        self._apply_minimum_width()
        self._show_summary()

    def _hint(self) -> str:
        """The tooltip of a control that only draws icons: what it is, and every tag it holds."""
        whole = self._summary.named(self._criterion)
        detail = self._summary.detail
        return whole if not detail or detail in whole else f"{whole}\n{detail}"

    def _draw_strip(self) -> None:
        """Draw the tags a compact control holds, in place of the words it has no room for."""
        if not self.compact:
            return
        assigned = set(self._popup.view.assigned())
        icon, size = tag_strip_icon([tag for tag in self._popup.view.tags() if tag.id in assigned])
        self.setIconSize(size)
        self.setIcon(icon)

    def _show_summary(self) -> None:
        """Draw the value, shortened with an ellipsis when the control is too narrow.

        The room is what is left once the style's own reservation and the arrow are
        taken off, so the text drawn is never wider than the box that draws it: the
        elided string is a value that fits, not one that spills past the frame.
        """
        if self.compact:
            # Nothing is drawn beside the icon: the value lives in the tooltip and the
            # accessible name, which _refresh_summary has just set.
            if self.text():
                self.setText("")
            return
        text = combined(self._label, self._summary.text)
        self.setText(text)
        # A control as wide as the hint the style computes for this very value draws it
        # whole; one narrower than that draws what is left, shortened. Asking the style
        # first is what keeps a value that fits from being shortened anyway (#976).
        if self.width() >= self.sizeHint().width():
            return
        room = self.text_room()
        if room <= 0:
            self.setText("")
            return
        fm = self.fontMetrics()
        if fm.horizontalAdvance(text) <= room:
            # It fits: asking the ellipsis for a width the string fits in exactly can
            # still hand back a shortened one, so what fits is never asked (#976).
            return
        elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, room)
        while elided and fm.horizontalAdvance(elided) > room:
            room -= 1
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, room)
        self.setText(elided)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        self._show_summary()
