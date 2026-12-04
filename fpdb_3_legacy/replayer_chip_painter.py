"""Drawing the replayer's chip stacks and dealer button on the felt (#948).

A bet or a pot keeps its amount pill; its stacks are drawn beside it, on the
side toward the middle of the table first. A group is drawn only where it fits:
on the felt, clear of the amount, the board, the seats and every group already
placed. Where it does not fit, the exact amount alone stays -- never stacks
over a number.

The dealer button gets the same care (:func:`place_marker`): it keeps its usual
spot when that is clear, else the nearest clear spot on the felt, and the chips
then go around it.

Chips have a stable colour per denomination (``replayer_chips.CHIP_COLORS``),
whatever the theme, and the top chip of each stack prints its value.

After thecrawler1's fork (``replayer_chip_renderer.py``, commits 91d131a,
4a6d168, ba75a24, 4206207, 45fb2c5, 635021c), drawn here on the current
``ReplayCanvas`` layout.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from math import cos, pi, sin
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSizeF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from fpdb_3_legacy.replayer_chips import ChipStack, denomination_text

#: Chips drawn per stack at most; the tooltip gives the full count.
MAX_CHIPS_SHOWN = 4
#: Space kept between a group and anything else.
GAP = 4.0


@dataclass(frozen=True)
class ChipGeometry:
    """The size of one chip and of the steps between chips and stacks."""

    diameter: float
    face_height: float
    step: float
    stride: float


@dataclass
class ChipFrame:  # pylint: disable=too-many-instance-attributes  # one frame's chip state
    """The chips of one painted frame: what they avoid, and what was drawn.

    ``obstacles`` starts with every seat's cards, panel, dealer button and bet
    amount; the board, the pot and each group placed are added as they are
    drawn, so no two groups overlap.
    """

    geometry: ChipGeometry
    felt: QRectF
    quantum: Decimal
    layout: Any
    obstacles: list[QRectF] = field(default_factory=list)
    #: Each stack drawn and its composition, for the tooltip.
    hits: list[tuple[QRectF, str]] = field(default_factory=list)
    #: Each group drawn: where, the amount it belongs to, and its stacks.
    groups: list[tuple[QRectF, QRectF, list[ChipStack]]] = field(default_factory=list)
    #: The pot's amount and pill, drawn after the bets, which have less room.
    pending_pot: tuple[Decimal, QRectF] | None = None
    #: Where the dealer button is drawn, clear of the bets; None without one.
    dealer_rect: QRectF | None = None


def chip_geometry(card_scale: float) -> ChipGeometry:
    """Chips sized with the cards, so a small replayer gets small chips."""
    diameter = max(20.0, round(26 * card_scale))
    return ChipGeometry(diameter, round(diameter * 0.55), max(2.0, round(diameter * 0.14)), diameter + 3)


def group_size(stacks: Sequence[ChipStack], geometry: ChipGeometry) -> QSizeF:
    """The room ``stacks`` take side by side."""
    if not stacks:
        return QSizeF()
    tallest = min(MAX_CHIPS_SHOWN, max(stack.count for stack in stacks))
    width = geometry.diameter + (len(stacks) - 1) * geometry.stride
    height = geometry.face_height + (tallest - 1) * geometry.step + geometry.step
    return QSizeF(width, height)


def inside_ellipse(rect: QRectF, ellipse: QRectF) -> bool:
    """Whether every corner of ``rect`` is inside ``ellipse``."""
    rx, ry = ellipse.width() / 2, ellipse.height() / 2
    if rx <= 0 or ry <= 0:
        return False
    cx, cy = ellipse.center().x(), ellipse.center().y()
    for corner in (rect.topLeft(), rect.topRight(), rect.bottomLeft(), rect.bottomRight()):
        x, y = (corner.x() - cx) / rx, (corner.y() - cy) / ry
        if x * x + y * y > 1:
            return False
    return True


def place_group(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # a rectangle and its surroundings
    size: QSizeF,
    pill: QRectF,
    toward: QPointF,
    felt: QRectF,
    obstacles: Sequence[QRectF],
    clearance: float = GAP,
) -> QRectF | None:
    """Where to draw a group of ``size`` beside its amount ``pill``, or None if nowhere.

    The sides are tried toward ``toward`` (the middle of the table) first: beside
    the pill, then above or below it. A place must be on the felt, :data:`GAP`
    from its own pill, and ``clearance`` from every obstacle -- wider than the
    gap to its pill, so a group never reads as part of a neighbour's amount.
    """
    if size.isEmpty():
        return None
    width, height = size.width(), size.height()
    middle_y = pill.center().y() - height / 2
    middle_x = pill.center().x() - width / 2
    left = QRectF(pill.left() - GAP - width, middle_y, width, height)
    right = QRectF(pill.right() + GAP, middle_y, width, height)
    above = QRectF(middle_x, pill.top() - GAP - height, width, height)
    below = QRectF(middle_x, pill.bottom() + GAP, width, height)
    beside = [left, right] if toward.x() <= pill.center().x() else [right, left]
    vertical = [above, below] if toward.y() <= pill.center().y() else [below, above]
    margin = max(GAP, clearance)
    others = [other for other in obstacles if other != pill]  # its own amount is in the list too
    for candidate in (*beside, *vertical):
        near = candidate.adjusted(-GAP, -GAP, GAP, GAP)
        far = candidate.adjusted(-margin, -margin, margin, margin)
        if (
            inside_ellipse(candidate, felt)
            and not near.intersects(pill)
            and not any(far.intersects(other) for other in others)
        ):
            return candidate
    return None


def _rings_around(preferred: QPointF, size: float) -> list[QPointF]:
    """``preferred``, then points around it in rings of half a marker, up to two markers away."""
    step = max(1.0, size / 2)
    points = [preferred]
    for ring in range(1, 5):
        points.extend(
            QPointF(preferred.x() + ring * step * cos(i * pi / 8), preferred.y() + ring * step * sin(i * pi / 8))
            for i in range(16)
        )
    return points


def _beside(panel: QRectF, gap: float, preferred: QPointF) -> list[QPointF]:
    """Left and right of ``panel`` first (nearest ``preferred`` first), then above and below."""
    middle = panel.center()
    sides = sorted(
        (QPointF(panel.left() - gap, middle.y()), QPointF(panel.right() + gap, middle.y())),
        key=lambda point: (point - preferred).manhattanLength(),
    )
    ends = sorted(
        (QPointF(middle.x(), panel.top() - gap), QPointF(middle.x(), panel.bottom() + gap)),
        key=lambda point: (point - preferred).manhattanLength(),
    )
    return [*sides, *ends]


def place_marker(  # pylint: disable=too-many-arguments  # a marker and its surroundings
    size: float,
    preferred: QPointF,
    felt: QRectF,
    obstacles: Sequence[QRectF],
    *,
    clearance: float = GAP,
    seat_panel: QRectF | None = None,
    bounds: QRectF | None = None,
) -> QRectF:
    """Where to draw a round marker of ``size`` (the dealer button), near its seat.

    At ``preferred`` when that spot is on the felt and ``clearance`` from every
    obstacle; else at the nearest such spot within two markers of it, so it
    still reads as that seat's button; else just beside the seat's panel, off
    the felt but inside ``bounds``; at ``preferred`` anyway when nothing is clear.
    """

    def square(center: QPointF) -> QRectF:
        return QRectF(center.x() - size / 2, center.y() - size / 2, size, size)

    def clear(rect: QRectF, *, on_felt: bool) -> bool:
        far = rect.adjusted(-clearance, -clearance, clearance, clearance)
        return (
            (not on_felt or inside_ellipse(rect, felt))
            and (bounds is None or bounds.contains(rect))
            and not any(far.intersects(other) for other in obstacles)
        )

    for center in _rings_around(preferred, size):
        if clear(square(center), on_felt=True):
            return square(center)
    if seat_panel is not None:
        for center in _beside(seat_panel, clearance + size / 2, preferred):
            if clear(square(center), on_felt=False):
                return square(center)
    return square(preferred)


def stack_rects(stacks: Sequence[ChipStack], area: QRectF, geometry: ChipGeometry) -> list[QRectF]:
    """The rectangle each stack takes in ``area``, left to right (for tooltips)."""
    rects = []
    for column, stack in enumerate(stacks):
        shown = min(MAX_CHIPS_SHOWN, stack.count)
        height = geometry.face_height + shown * geometry.step
        rects.append(QRectF(area.left() + column * geometry.stride, area.bottom() - height, geometry.diameter, height))
    return rects


def _print_value(painter: QPainter, stack: ChipStack, face: QRectF, color: QColor) -> None:
    text = denomination_text(stack.denomination)
    font = QFont("Helvetica")
    font.setBold(True)
    size = max(6, round(face.height() * 0.62))
    font.setPixelSize(size)
    painter.setFont(font)
    while painter.fontMetrics().horizontalAdvance(text) > face.width() - 4 and size > 6:
        size -= 1
        font.setPixelSize(size)
        painter.setFont(font)
    if painter.fontMetrics().horizontalAdvance(text) > face.width() - 2:
        return  # too long for this chip even at 6 px: the tooltip has it
    painter.setPen(QColor("#17212a") if color.lightness() > 140 else QColor("#ffffff"))
    painter.drawText(face, Qt.AlignmentFlag.AlignCenter, text)


def draw_stacks(painter: QPainter, stacks: Sequence[ChipStack], area: QRectF, geometry: ChipGeometry) -> list[QRectF]:
    """Draw ``stacks`` in ``area`` and return each stack's rectangle."""
    rects = stack_rects(stacks, area, geometry)
    painter.save()
    for stack, rect in zip(stacks, rects, strict=True):
        color = QColor(stack.color)
        rim = QColor("#3f474f") if color.lightness() > 170 else QColor("#e4e7e9")
        shown = min(MAX_CHIPS_SHOWN, stack.count)
        face = QRectF()
        for number in range(shown):
            face = QRectF(
                rect.left(),
                rect.bottom() - geometry.face_height - geometry.step - number * geometry.step,
                geometry.diameter,
                geometry.face_height,
            )
            painter.setPen(QPen(color.darker(170), 1))
            painter.setBrush(color.darker(140))
            painter.drawEllipse(face.translated(0, geometry.step))  # the chip's edge
            painter.setBrush(color)
            painter.drawEllipse(face)
            painter.setPen(QPen(rim, 1.4))
            for angle in (20, 110, 200, 290):
                painter.drawArc(face.adjusted(1, 1, -1, -1), angle * 16, 30 * 16)
        _print_value(painter, stack, face, color)
    painter.restore()
    return rects
