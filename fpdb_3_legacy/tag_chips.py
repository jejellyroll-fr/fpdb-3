"""The compact row of a hand's tags: chips that fold to ``+N`` (#1083).

One line, whatever the width: the row spells out the tags it has room to name and
counts the rest, and says all of them in its tooltip and accessible description.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.tag_icons import ICON_PX, tag_icon, theme_colors
from fpdb_3_legacy.tag_presentation import MAX_INLINE_TAGS, TagVisual, inline_tags, tags_text

#: Logical pixels: a chip is never shorter than the text it holds, so a scaled-up
#: text size grows the row instead of clipping it.
CHIP_HEIGHT = 24
#: The room one chip needs to be worth drawing: an icon, a readable name, its padding.
CHIP_MIN_WIDTH = 86


# -- the compact renderer -------------------------------------------------


class TagChipRow(QWidget):  # pylint: disable=too-many-instance-attributes  # one reference per chip
    """A hand's tags on one line: an icon and a name each, the rest as ``+N``.

    Folding keeps a table row or a pane header one line high, and the folded tags
    are still named: the cell's tooltip and its accessible description list every
    one of them, so the row never hides which tags a hand carries (#1083).
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        limit: int = MAX_INLINE_TAGS,
        empty_text: str | None = None,
        colors: dict[str, str] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tagChipRow")
        self._limit = int(limit)
        self._empty_text = _("No tags") if empty_text is None else empty_text
        self._tags: tuple[TagVisual, ...] = ()
        self._folding = False
        self._styling = False
        self._chip_style = ""
        self._colors = colors or theme_colors()
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(4)
        self._labels: list[QLabel] = []
        self._full_names: list[str] = []
        self._more: QLabel | None = None
        self._empty: QLabel | None = None
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        # A pane is narrow and a language may be long: the row shrinks and its labels
        # elide rather than pushing the controls beside it out of their parent (#1083).
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self._apply_style()
        self.set_tags(())

    def _apply_style(self) -> None:
        """Draw the chips in the roles the theme holds to a readable contrast (#945, #1083).

        A stylesheet of its own changes the widget's own palette, so the guard keeps
        that change from re-entering here for ever.
        """
        if self._styling:
            return
        self._styling = True
        try:
            colors = theme_colors()
            sheet = (
                f"QFrame#tagChip {{ background: {colors['panel_alt']};"
                f" border: 1px solid {colors['border']}; border-radius: 9px; }}"
                f"QFrame#tagChip QLabel {{ background: transparent; color: {colors['text']}; }}"
                f"QLabel#tagEmpty {{ color: {colors['muted_text']}; font-style: italic; }}"
            )
            if sheet != self._chip_style:
                self._chip_style = sheet
                self.setStyleSheet(sheet)
        finally:
            self._styling = False

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        """Follow a theme change: the chips read their colours from the active palette.

        Only a palette change counts: applying a stylesheet is itself a style change,
        so listening to that one would re-enter this method for ever.
        """
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange:
            self._apply_style()

    # -- public API ----------------------------------------------------
    def set_tags(self, tags: Sequence[TagVisual]) -> None:
        """Show exactly these tags, folding whatever the room and the limit leave out as ``+N``."""
        self._tags = tuple(tags)
        self._folding = True
        try:
            self._rebuild()
        finally:
            self._folding = False
        self._describe()
        self._elide()

    def _rebuild(self) -> None:
        self._clear()
        shown, hidden = inline_tags([tag.name for tag in self._tags], self._room_for_chips())
        by_name = {tag.name: tag for tag in self._tags}
        for name in shown:
            self._add_chip(by_name[name])
        if hidden:
            self._add_overflow(hidden)
        if not self._tags:
            self._add_empty()

    def _room_for_chips(self) -> int:
        """How many chips this width can hold without squashing the names to nothing.

        A narrow pane shows one chip and counts the rest, rather than drawing two the
        reader cannot read (#1083). A row never shows fewer than one: the count alone
        would say nothing about which tag it is.
        """
        width = self.width() if self.width() > 1 else self._layout.totalSizeHint().width()
        return max(1, min(self._limit, int(width) // CHIP_MIN_WIDTH or 1))

    def tags(self) -> tuple[TagVisual, ...]:
        """The tags on the row, folded ones included."""
        return self._tags

    def chip_labels(self) -> list[str]:
        """The names the row spells out, without the ``+N``, in full."""
        return list(self._full_names)

    def overflow_count(self) -> int:
        """How many tags the row folded into ``+N``."""
        return 0 if self._more is None else int(self._more.property("folded") or 0)

    # -- internals -----------------------------------------------------
    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                # Out of the tree at once, not only at the next turn of the event loop:
                # a label waiting to be deleted is still a child, drawn where the old
                # layout put it, and a checker (or a reader) still finds it (#1083).
                widget.setParent(None)
                widget.deleteLater()
        self._labels = []
        self._full_names = []
        self._more = None
        self._empty = None

    def _add_chip(self, tag: TagVisual) -> None:
        """An icon and a name in one rounded chip: the icon labels the name, never replaces it."""
        chip = QFrame(self)
        chip.setObjectName("tagChip")
        chip.setAccessibleName(tag.accessible)
        chip.setToolTip(tag.tooltip)
        row = QHBoxLayout(chip)
        row.setContentsMargins(6, 1, 6, 1)
        row.setSpacing(4)
        icon = QLabel(chip)
        icon.setPixmap(tag_icon(tag, size=ICON_PX, colors=self._colors).pixmap(ICON_PX, ICON_PX))
        icon.setAccessibleName(tag.icon_name)
        icon.setToolTip(tag.tooltip)
        name = QLabel(tag.name, chip)
        name.setObjectName("tagChipName")
        name.setAccessibleName(tag.accessible)
        name.setToolTip(tag.tooltip)
        row.addWidget(icon)
        row.addWidget(name)
        chip.setMinimumHeight(max(CHIP_HEIGHT, name.fontMetrics().height() + 6))
        chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._layout.addWidget(chip)
        self._labels.append(name)
        self._full_names.append(tag.name)

    def _add_overflow(self, hidden: int) -> None:
        label = QLabel(f"+{hidden}", self)
        label.setObjectName("tagOverflow")
        label.setAccessibleName(_("{count} more tags").format(count=hidden))
        label.setMinimumHeight(max(CHIP_HEIGHT, label.fontMetrics().height() + 4))
        label.setProperty("folded", hidden)
        self._layout.addWidget(label)
        self._more = label

    def _add_empty(self) -> None:
        label = QLabel(self._empty_text, self)
        label.setObjectName("tagEmpty")
        label.setMinimumHeight(max(CHIP_HEIGHT, label.fontMetrics().height() + 4))
        label.setToolTip(self._empty_text)
        self._layout.addWidget(label)
        self._empty = label

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802  # pylint: disable=invalid-name  # Qt override
        super().resizeEvent(event)
        if self._folding:
            return
        if min(len(self._tags), self._room_for_chips()) != len(self._labels):
            # The row gained or lost the room for a name: fold the tags again rather
            # than squeezing two of them into one chip's width (#1083).
            self.set_tags(self._tags)
            return
        self._elide()

    def _elide(self) -> None:
        """Shorten a label the row cannot hold; the whole of it stays in its tooltip."""
        room = max(self.width() - 2, 0)
        if self._empty is not None:
            self._empty.setMaximumWidth(room)
            self._empty.setText(
                self._empty.fontMetrics().elidedText(self._empty_text, Qt.TextElideMode.ElideRight, room)
            )
        if not self._labels:
            return
        chrome = self._layout.spacing() * max(len(self._labels) - 1, 0) + 22 * len(self._labels)
        share = max((room - chrome) // max(len(self._labels), 1), 24)
        for name, full in zip(self._labels, self._full_names, strict=False):
            name.setMaximumWidth(share)
            name.setText(name.fontMetrics().elidedText(full, Qt.TextElideMode.ElideRight, share))

    def _describe(self) -> None:
        """Name the whole selection to a screen reader, folded tags included."""
        names = [tag.name for tag in self._tags]
        self.setAccessibleName(_("Tags of this hand"))
        if names:
            detail = _("{count} tags: {names}").format(count=len(names), names=tags_text(names))
        else:
            detail = self._empty_text
        self.setAccessibleDescription(detail)
        self.setToolTip(tags_text(names) if names else self._empty_text)
        if self._more is not None:
            self._more.setToolTip(tags_text(names))
            self._more.setAccessibleDescription(tags_text(names))
