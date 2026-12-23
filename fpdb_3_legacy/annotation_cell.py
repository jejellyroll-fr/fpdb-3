"""The compact Annotations cell of the Hand Viewer: what it draws and what it says (#976).

A hand's manual annotations are one narrow column wide: the favorite mark, the
tags it carries, whether it holds a private note, and where it is in the review.
The Flags column keeps the facts of the hand itself (AI, SD, RIT, CO$, Bomb, 2xB)
and stays exactly as it was, so a person reading a row can tell what the program
observed from what they wrote.

Everything here is drawn, never set in a font: the icons come from
:mod:`fpdb_3_legacy.tag_icons`, which draws fpdb's own shapes, so no emoji font or
system glyph is involved (#1082), and the same tag looks the same in the cell, in
the picker and in the Replayer's pane (#1083). The cell is built from the metadata
a page read in advance: nothing here touches a database, and nothing is queried
while a cell is painted.

The words the cell says -- its accessible name and its tooltip -- name every tag
the hand carries, including the ones folded into ``+N``, and say the review state
in words rather than by colour alone. The private note is only ever reported as
present: its text is not read by the query behind the column, so it cannot reach
a cell, a tooltip or a copy.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.cell_colors import row_grounds, theme_palette
from fpdb_3_legacy.hand_annotation_metadata import STAR_IN_FLAGS_COLUMN, HandAnnotations
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.tag_icons import ICON_PX, tag_pixmap
from fpdb_3_legacy.tag_presentation import TagVisual, inline_tags, review_label, tags_text, visual

__all__ = [
    "CELL_TAG_LIMIT",
    "FAVORITE_MARK",
    "MarkInks",
    "annotations_pixmap",
    "annotations_words",
    "exported_annotations",
    "mark_inks",
    "note_paths",
    "star_path",
    "tags_folded",
]

#: How many tag icons a cell draws before counting the rest as ``+N``. Bounded so
#: a hand with a long list of tags cannot widen the column without limit: the
#: folded ones are still named by the tooltip and the accessible name.
CELL_TAG_LIMIT: Final = 3

#: The favorite mark: the same star the Flags column shows when this column is
#: hidden, so the meaning does not change with the layout (#976).
FAVORITE_MARK: Final = STAR_IN_FLAGS_COLUMN

#: The star's own accent, and a reviewed hand's tick, each made readable on the
#: surfaces the cell is drawn over before it is used.
FAVORITE_COLOR: Final = "#e0a526"
REVIEWED_COLOR: Final = "#3f9e63"

STAR_PX: Final = 13
MARK_PX: Final = 12
#: One row high whatever the cell holds, so annotating a hand never grows a row.
CELL_HEIGHT: Final = 16
GAP: Final = 3
_GRID: Final = 24.0


def _ratio() -> float:
    """The device pixel ratio this cell is drawn at, so it stays sharp when scaled."""
    app = QApplication.instance()
    return float(app.devicePixelRatio()) if app is not None else 1.0


def annotations_words(annotations: HandAnnotations | None, *, limit: int = CELL_TAG_LIMIT) -> str:
    """What the cell means in words: the favorite mark, the tags, the note, the review.

    A hand with no annotations says nothing at all, which is what an empty cell
    means. Every tag is named -- the ones folded into ``+N`` included -- because a
    reader who cannot see the icons still has to know which tags a hand carries,
    and the note is reported as present or absent, never by its text.
    """
    if annotations is None:
        return ""
    parts = [_("Favorite")]
    names = annotations.tag_names
    if names:
        shown, extra = inline_tags(names, limit=limit)
        text = tags_text(shown)
        if extra:
            # The folded tags are counted *and* named, so a reader who cannot see
            # the icons -- or the tooltip's width -- still knows which they are.
            text = _("{tags}, +{n} more ({rest})").format(tags=text, n=extra, rest=tags_text(names[len(shown) :]))
        parts.append(text)
    else:
        parts.append(_("No tags"))
    parts.append(_("Note") if annotations.has_note else _("No note"))
    parts.append(review_label(annotations.review_status))
    return " \u00b7 ".join(parts)


def exported_annotations(annotations: HandAnnotations | None) -> str:
    """What a copy or a CSV export may say about a hand's annotations: the star alone.

    A tag name is something the person wrote about a hand and a note is private;
    an export of a table is neither, so by default it carries the favorite mark --
    the same one the Flags column always had -- and nothing else (#976).
    """
    return FAVORITE_MARK if annotations is not None else ""


def tags_folded(annotations: HandAnnotations | None, *, limit: int = CELL_TAG_LIMIT) -> tuple[str, ...]:
    """The tag names a cell folds into ``+N``, still named by its words."""
    if annotations is None:
        return ()
    names = annotations.tag_names
    shown, _extra = inline_tags(names, limit=limit)
    return names[len(shown) :]


# -- the drawn marks ------------------------------------------------------


@dataclass(frozen=True)
class MarkInks:
    """The colours of a cell's own marks; a tag's icon has the tag's."""

    star: str
    note: str
    more: str
    reviewed: str


def mark_inks(palette: dict[str, str], grounds: Sequence[str]) -> MarkInks:
    """The marks' colours made to read on every one of ``grounds`` (#1151).

    ``+N`` is a text and needs more contrast than a shape does.
    """
    text = color_contrast.TEXT_MIN + color_contrast.INK_MARGIN
    graphic = color_contrast.GRAPHIC_MIN + color_contrast.INK_MARGIN
    muted = palette.get("muted_text", "#aab4be")
    return MarkInks(
        star=color_contrast.readable_on(FAVORITE_COLOR, grounds, graphic),
        note=color_contrast.readable_on(muted, grounds, graphic),
        more=color_contrast.readable_on(muted, grounds, text),
        reviewed=color_contrast.readable_on(REVIEWED_COLOR, grounds, graphic),
    )


def star_path() -> QPainterPath:
    """A five-pointed star on the 24x24 grid, from fpdb's own geometry."""
    points = []
    for step in range(10):
        angle = math.pi / 2 + step * math.pi / 5
        radius = 9.6 if step % 2 == 0 else 3.9
        points.append(QPointF(12 + radius * math.cos(angle), 12 - radius * math.sin(angle)))
    path = QPainterPath()
    path.moveTo(points[0])
    for point in points[1:]:
        path.lineTo(point)
    path.closeSubpath()
    return path


def note_paths() -> list[tuple[QPainterPath, bool]]:
    """A page with three ruled lines: the note-presence mark."""
    page = QPainterPath()
    page.addRoundedRect(QRectF(5.4, 3.4, 13.2, 17.2), 2.2, 2.2)
    shapes: list[tuple[QPainterPath, bool]] = [(page, False)]
    for y, width in ((9.4, 8.4), (13.6, 8.4), (17.2, 5.4)):
        line = QPainterPath()
        line.moveTo(8.0, y)
        line.lineTo(8.0 + width, y)
        shapes.append((line, False))
    return shapes


def _check_path() -> QPainterPath:
    """A tick, for a hand marked reviewed."""
    path = QPainterPath()
    path.moveTo(4.6, 12.8)
    path.lineTo(9.8, 18.2)
    path.lineTo(19.4, 6.4)
    return path


def _stroke(painter: QPainter, path: QPainterPath, color: QColor, width: float) -> None:
    """Stroke one shape of the grid at the painter's current scale."""
    pen = QPen(color)
    pen.setWidthF(width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(pen)
    painter.drawPath(path)


def _fill(painter: QPainter, path: QPainterPath, color: QColor) -> None:
    """Fill one shape of the grid at the painter's current scale."""
    painter.setBrush(QColor(color))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawPath(path)


def _scale(painter: QPainter, size: float) -> None:
    """Draw on the grid at ``size`` logical pixels."""
    painter.scale(size / _GRID, size / _GRID)


@dataclass(frozen=True)
class _CellLayout:
    """What one cell holds, laid out: the icons it draws, its ``+N`` and its widths."""

    tags: tuple[TagVisual, ...]
    more: str
    more_width: float
    note_width: float
    reviewed_width: float

    def width(self) -> float:
        """The logical width the cell needs, icons and marks together."""
        return (
            STAR_PX
            + GAP
            + len(self.tags) * (ICON_PX + GAP)
            + self.more_width
            + self.note_width
            + self.reviewed_width
            + 1
        )


def _layout(annotations: HandAnnotations, *, limit: int, font: QFont) -> _CellLayout:
    """Lay one cell out: how many tag icons it draws, the rest counted, the marks after them."""
    tags = [visual(tag) for tag in annotations.tags]
    shown, extra = inline_tags([tag.name for tag in tags], limit=limit)
    more = f"+{extra}" if extra else ""
    return _CellLayout(
        tags=tuple(tags[: len(shown)]),
        more=more,
        more_width=QFontMetricsF(font).horizontalAdvance(more) + GAP if more else 0.0,
        note_width=MARK_PX + GAP if annotations.has_note else 0.0,
        reviewed_width=MARK_PX + GAP if annotations.reviewed else 0.0,
    )


def _paint_cell(
    painter: QPainter,
    annotations: HandAnnotations,
    layout: _CellLayout,
    *,
    palette: dict[str, str],
    grounds: Sequence[str],
    font: QFont,
    ratio: float,
) -> None:
    """Paint the laid-out cell from the left: star, tag icons, ``+N``, note mark, tick."""
    inks = mark_inks(palette, grounds)
    painter.save()
    painter.translate(0.0, (CELL_HEIGHT - STAR_PX) / 2)
    _scale(painter, STAR_PX)
    _fill(painter, star_path(), QColor(inks.star))
    painter.restore()
    x = float(STAR_PX + GAP)
    for tag in layout.tags:
        icon = tag_pixmap(tag, size=ICON_PX, colors=palette, ratio=ratio, grounds=grounds)
        painter.drawPixmap(QPointF(x, (CELL_HEIGHT - ICON_PX) / 2), icon)
        x += ICON_PX + GAP
    if layout.more:
        painter.setPen(QPen(QColor(inks.more)))
        painter.setFont(font)
        painter.drawText(
            QRectF(x, 0, layout.more_width, CELL_HEIGHT),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            layout.more,
        )
        x += layout.more_width
    if annotations.has_note:
        painter.save()
        painter.translate(x, (CELL_HEIGHT - MARK_PX) / 2)
        _scale(painter, MARK_PX)
        for path, _filled in note_paths():
            _stroke(painter, path, QColor(inks.note), 2.0)
        painter.restore()
        x += layout.note_width
    if annotations.reviewed:
        painter.save()
        painter.translate(x, (CELL_HEIGHT - MARK_PX) / 2)
        _scale(painter, MARK_PX)
        _stroke(painter, _check_path(), QColor(inks.reviewed), 2.8)
        painter.restore()


def _blank(ratio: float) -> QPixmap:
    """An empty cell, for a hand with no bookmark at all."""
    pixmap = QPixmap(max(1, int(ratio)), int(CELL_HEIGHT * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    return pixmap


def annotations_pixmap(
    annotations: HandAnnotations | None,
    *,
    limit: int = CELL_TAG_LIMIT,
    colors: dict[str, str] | None = None,
    grounds: Sequence[str] | None = None,
    ratio: float | None = None,
) -> QPixmap:
    """Draw the cell for ``annotations``: star, tag icons, ``+N``, note mark, review tick.

    ``None`` draws nothing -- a hand with no bookmark has no annotations -- and a
    favourite holding no tag, note or review draws the star alone. The pixmap is
    one row high whatever it holds, so a row never grows when a hand is annotated.

    ``colors`` is the theme's palette, read here without one, and ``grounds`` what the
    cell can be drawn over: any row that is not selected, by default.
    """
    palette = colors or theme_palette()
    grounds = grounds or row_grounds(palette)
    ratio = _ratio() if ratio is None else ratio
    if annotations is None:
        return _blank(ratio)
    font = QApplication.font()
    layout = _layout(annotations, limit=limit, font=font)
    pixmap = QPixmap(max(1, int(layout.width() * ratio)), int(CELL_HEIGHT * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        # No painter scale: setDevicePixelRatio already maps the painter's logical
        # coordinates onto the device pixels of this pixmap, so scaling by the same
        # ratio again would draw the marks at double size and clip them (#976).
        _paint_cell(painter, annotations, layout, palette=palette, grounds=grounds, font=font, ratio=ratio)
    finally:
        painter.end()
    return pixmap
