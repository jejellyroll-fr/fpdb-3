"""Paint the colours a table cell declares, readable under every theme (#1151).

qt_material's ``QTableView::item, QTreeView::item, QListView::item`` rule sets a text
colour and a border colour. The first replaces the foreground of an item when it is
painted, the second makes Qt draw the rule's own ground instead of the item's: with a
theme applied, ``setForeground`` and ``setBackground`` show nothing at all.

A view that wants its cells coloured takes the delegate of this module
(:func:`install_cell_colors`). The cell is still drawn by the application stylesheet, and
the delegate adds what the stylesheet drops:

* a **tone**, gain or loss (:func:`set_tone`), in the theme's up and down colours. The
  item stores the sign and not a colour, so that a theme switch needs no refill;
* a **tint**, the same pair laid thinly over the row's own ground (:func:`set_tint`);
* the theme's secondary ink, for what matters less (:func:`set_muted`);
* the item's own **foreground**, for colours that are not the theme's;
* the item's own **background**, laid over the theme's ground when it is translucent.

Inks are moved toward black or white as far as the ground requires
(:func:`color_contrast.readable_on`), never further. A selected cell is left to the
stylesheet: the selection has its own pair of colours.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPalette, QStandardItem
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.ThemeManager import ThemeManager

__all__ = [
    "TINT_ROLE",
    "TONE_ROLE",
    "CellColorDelegate",
    "install_cell_colors",
    "row_grounds",
    "set_muted",
    "set_tint",
    "set_tone",
    "theme_palette",
]

#: Clear of the roles the tables keep their own data in, just above ``UserRole``.
TONE_ROLE = Qt.ItemDataRole.UserRole + 40
TINT_ROLE = Qt.ItemDataRole.UserRole + 41

#: The palette role each tone is painted in.
_GAIN, _LOSS = "graph_up", "graph_down"

#: The grounds a cell without a background of its own can have: a plain row, an alternate
#: one, a hovered one, and those of the panes that set theirs (the replayer's sheet).
#: One ink reads on all of them, so that a gain keeps its green from row to row.
_GROUND_ROLES = (*color_contrast.PANE_GROUND_ROLES, "panel_alt")

_MIN_RATIO = color_contrast.TEXT_MIN + color_contrast.INK_MARGIN


def _store(item: Any, role: int, value: Any) -> None:
    """Set the data of a table widget's item or of a model's, which take it in opposite orders."""
    if isinstance(item, QStandardItem):
        item.setData(value, role)
    else:
        item.setData(role, value)


def _tone_of(value: Any) -> str | None:
    return _GAIN if value > 0 else _LOSS if value < 0 else None


def set_tone(item: Any, value: Any) -> None:
    """Mark the cell as a gain or a loss, from the sign of ``value``; zero is neither."""
    _store(item, TONE_ROLE, _tone_of(value))


def set_muted(item: Any) -> None:
    """Write the cell in the theme's secondary ink."""
    _store(item, TONE_ROLE, "muted_text")


def set_tint(item: Any, value: Any, strength: float) -> None:
    """Tint the cell's ground as a gain or a loss; ``strength`` goes from 0 to 1."""
    tone = _tone_of(value)
    _store(item, TINT_ROLE, (tone, strength) if tone else None)


def install_cell_colors(view: QAbstractItemView) -> None:
    """Make ``view`` paint the tones, foregrounds and backgrounds of its cells."""
    view.setItemDelegate(CellColorDelegate(view))


def _over(color: QColor, ground: str) -> str:
    """``color`` laid over an opaque ``ground``, as a ``#rrggbb`` colour."""
    alpha = color.alphaF()
    mixed = [
        round(top * alpha + bottom * (1 - alpha))
        for top, bottom in zip(
            (color.red(), color.green(), color.blue()), color_contrast.rgb(ground), strict=True
        )
    ]
    return f"#{mixed[0]:02x}{mixed[1]:02x}{mixed[2]:02x}"


def _row_ground(option: QStyleOptionViewItem, palette: dict[str, str]) -> str:
    """What the stylesheet paints under a cell: a hovered row, an alternate one or a plain one."""
    if option.state & QStyle.StateFlag.State_MouseOver:
        return palette["panel_alt"]
    base = option.palette.base().color().name()
    if option.features & QStyleOptionViewItem.ViewItemFeature.Alternate:
        return _over(option.palette.alternateBase().color(), base)
    return base


class _ThemeInks:
    """The theme's palette and the inks derived from it, kept until the theme changes.

    Deriving the palette parses the application stylesheet, far too slow for each cell.
    qt_material sets the application's palette with each theme, so its key tells one
    application of a theme from the next, even under the same name.
    """

    def __init__(self) -> None:
        self._key: tuple[Any, ...] | None = None
        self._palette: dict[str, str] = {}
        self._inks: dict[tuple[str, str | None], str] = {}

    def palette(self) -> dict[str, str]:
        app = QApplication.instance()
        key = (app.property("fpdb_qt_material_theme"), QApplication.palette().cacheKey()) if app else None
        if key is None or key != self._key:
            self._key = key
            self._palette = ThemeManager().get_legacy_palette()
            self._inks.clear()
        return self._palette

    def readable(self, color: str, ground: str | None) -> str:
        """``color`` made to read on ``ground``, or on every ground of the theme's rows without one."""
        palette = self.palette()
        ink = self._inks.get((color, ground))
        if ink is None:
            grounds = [ground] if ground else [palette[role] for role in _GROUND_ROLES if role in palette]
            ink = color_contrast.readable_on(color, grounds, _MIN_RATIO)
            self._inks[(color, ground)] = ink
        return ink


_theme_inks = _ThemeInks()


def theme_palette() -> dict[str, str]:
    """The palette of the theme applied, cheap enough to ask for each cell."""
    return _theme_inks.palette()


def row_grounds(palette: dict[str, str], tint: float = 0.0) -> tuple[str, ...]:
    """Every ground an unselected row can have, hovered or tinted at ``tint`` included.

    For what is drawn in advance and cannot know its row, such as a picture (#1151).
    """
    plain = [palette[role] for role in (*_GROUND_ROLES, "surface_panel") if role in palette]
    tinted = []
    for tone in (_GAIN, _LOSS) if tint else ():
        color = QColor(palette[tone])
        color.setAlphaF(tint)
        tinted += [_over(color, ground) for ground in plain]
    return tuple(dict.fromkeys((*plain, *tinted)))


class CellColorDelegate(QStyledItemDelegate):
    """Draws a cell with the stylesheet, then the colours of its own the stylesheet drops."""

    def paint(
        self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> None:
        """Paint the cell (Qt override)."""
        tone = index.data(TONE_ROLE)
        foreground = index.data(Qt.ItemDataRole.ForegroundRole)
        background = index.data(Qt.ItemDataRole.BackgroundRole)
        tint = index.data(TINT_ROLE)
        coloured = any(value is not None for value in (tone, foreground, background, tint))
        if not coloured or option.state & QStyle.StateFlag.State_Selected:
            super().paint(painter, option, index)
            return

        palette = _theme_inks.palette()
        ground = None
        if background is not None:
            hovered = option.state & QStyle.StateFlag.State_MouseOver
            ground = _over(QColor(QBrush(background).color()), palette["panel_alt" if hovered else "base"])
        elif tint is not None:
            tinted, strength = tint
            color = QColor(palette[tinted])
            color.setAlphaF(strength)
            ground = _over(color, _row_ground(option, palette))
        if tone is not None:
            declared = palette[tone]
        else:
            declared = QColor(QBrush(foreground).color()).name() if foreground is not None else palette["text"]
        self._paint_cell(painter, option, index, ground, _theme_inks.readable(declared, ground))

    def _paint_cell(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
        ground: str | None,
        ink: str,
    ) -> None:
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        widget = cell.widget
        style = widget.style() if widget is not None else QApplication.style()
        text_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, cell, widget)
        text = cell.text

        # Everything but the text, as the stylesheet has it.
        cell.text = ""
        cell.backgroundBrush = QBrush(QColor(ground)) if ground else QBrush()
        if ground:
            painter.fillRect(cell.rect, cell.backgroundBrush)
            # The ground is already mixed for the hover, whose rule would cover it.
            cell.state = option.state & ~QStyle.StateFlag.State_MouseOver
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, cell, painter, widget)
        if not text:
            return

        # Then the text alone, by the same style but for no widget: no stylesheet rule
        # applies, so the ink is ours, and Qt still wraps, elides and aligns it.
        label = QStyleOptionViewItem(cell)
        label.text = text
        # The label is clipped to its rectangle, and the stylesheet's text is not: in a row
        # lower than a line and its padding, the line takes the padding.
        if text_rect.height() < cell.fontMetrics.height():
            text_rect.setTop(cell.rect.top())
            text_rect.setBottom(cell.rect.bottom())
        label.rect = text_rect
        label.backgroundBrush = QBrush()
        label.features = QStyleOptionViewItem.ViewItemFeature.HasDisplay | (
            cell.features & QStyleOptionViewItem.ViewItemFeature.WrapText
        )
        label.state = option.state & QStyle.StateFlag.State_Enabled
        for group in (QPalette.ColorGroup.Active, QPalette.ColorGroup.Inactive, QPalette.ColorGroup.Disabled):
            label.palette.setColor(group, QPalette.ColorRole.Text, QColor(ink))
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, label, painter, None)
